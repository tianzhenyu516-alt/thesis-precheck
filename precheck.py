#!/usr/bin/env python3
"""ThesisPrecheck — 本地免费论文预检（知网/维普付费查重与 AIGC 检测前自查排雷）。

定位（见调研报告 §7）：提交前自查与排雷，**不预测知网/维普/万方重复率或
AIGC 率**——官方壁垒是私有联合比对库、校自建库/互检与不公开的 AIGC 分类器。
本地分数命名为「字面重合占比（对自备库）/ 语义疑似 / AI 特征信号」。

零依赖核心：docx/txt/md 标准库解析，pdf 可选 pypdf；语义默认字符 TF-IDF，
装了 sentence-transformers 时可选用本地 bge 模型；AIGC 分类器为可选接口，
仅当环境变量 THESISPRECHECK_AIGC_MODEL 指定本地模型路径时尝试加载。
不爬库、不抓搜索引擎（只生成手动检索链接）、不下载大模型、不一键降重。
"""
from __future__ import annotations

import argparse
import difflib
import html as html_lib
import math
import os
import re
import statistics
import sys
import urllib.parse
import zipfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree as ET

SHINGLE = 8
MIN_SENTENCE = 12
HIGH_SIM = 0.50
MID_SIM = 0.30
SEMANTIC_THRESHOLD = 0.20        # 字符 TF-IDF 余弦量纲（benchmark 标定：改写对 0.21–0.46，无关对 ≤0.07）
SEMANTIC_THRESHOLD_MODEL = 0.65  # embedding 余弦量纲不同，单独阈值

BOILERPLATE = [
    r"随着.{0,12}的(快速|不断|飞速)?发展", r"在当今.{0,10}背景下",
    r"众所周知", r"不言而喻", r"综上所述", r"总而言之", r"由此可见",
    r"具有(十分|非常)?重要的(现实)?意义", r"发挥着.{0,8}作用",
    r"越来越受到.{0,6}重视", r"得到了广泛的应用", r"广阔的应用前景",
    r"本文(主要)?(研究|探讨|分析)了", r"首先.{0,30}其次.{0,30}最后",
    r"一方面.{0,30}另一方面", r"不仅.{0,20}而且", r"值得注意的是",
    r"需要指出的是", r"换句话说", r"也就是说", r"在一定程度上",
]
CONNECTIVES = ["首先", "其次", "再次", "最后", "此外", "另外", "同时", "因此",
               "然而", "但是", "总之", "综上", "由此", "进一步", "值得注意"]

# 结构识别：段落开头命中即切换当前章节
SECTION_PATTERNS = [
    ("参考文献", re.compile(r"^\s*(参考文献|references)\s*[:：]?\s*$", re.I)),
    ("致谢", re.compile(r"^\s*(致谢|致\s*谢|acknowledg\w*)\s*[:：]?\s*$", re.I)),
    ("附录", re.compile(r"^\s*(附录|appendix)", re.I)),
    ("摘要", re.compile(r"^\s*(摘要|abstract)\s*[:：]", re.I)),
    ("结论", re.compile(r"^\s*(第[一二三四五六七八九十\d]+章\s*)?(结论|总结|结语|conclusion)", re.I)),
    ("绪论", re.compile(r"^\s*(第[一二三四五六七八九十\d]+章\s*)?(绪论|引言|前言|introduction)", re.I)),
]
CHAPTER_RE = re.compile(r"^\s*第[一二三四五六七八九十\d]+章")


@dataclass
class Sentence:
    text: str
    norm: str
    para: int
    source: str = "论文"
    section: str = "正文"
    shingles: set = field(default_factory=set)


@dataclass
class Options:
    school_system: str = ""
    dup_threshold: float | None = 13.0    # 目标上限：查重率约10%±3为健康区，即≤13%
    aigc_threshold: float | None = 14.0   # AI率越低越好，目标不超过14%
    semantic_model: str = ""


def normalize(text: str) -> str:
    return re.sub(r"[^0-9a-zA-Z\u4e00-\u9fff]", "", text).lower()


def shingles(norm: str, k: int = SHINGLE) -> set:
    if len(norm) < k:
        return {norm} if norm else set()
    return {norm[i:i + k] for i in range(len(norm) - k + 1)}


def extract_text(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in (".txt", ".md"):
        return path.read_text(encoding="utf-8", errors="ignore")
    if suffix == ".docx":
        with zipfile.ZipFile(path) as z:
            xml = z.read("word/document.xml")
        root = ET.fromstring(xml)
        ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        paras = ["".join(t.text or "" for t in p.iter("{%s}t" % ns))
                 for p in root.iter("{%s}p" % ns)]
        return "\n".join(paras)
    if suffix == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError:
            raise SystemExit(f"读取 PDF 需要 pypdf：pip install pypdf（文件 {path.name}）")
        return "\n".join((p.extract_text() or "") for p in PdfReader(str(path)).pages)
    raise SystemExit(f"不支持的文件类型：{path.name}（支持 .docx/.pdf/.txt/.md）")


def detect_section(para: str, current: str) -> str:
    for name, pat in SECTION_PATTERNS:
        if pat.search(para):
            return name
    if CHAPTER_RE.search(para) and current in ("摘要", "绪论", "结论"):
        return "正文"
    return current


def split_sentences(text: str, source: str = "论文", structured: bool = False) -> list[Sentence]:
    out = []
    section = "正文"
    paras = [p.strip() for p in re.split(r"\n+", text) if p.strip()]
    for pi, para in enumerate(paras):
        if structured:
            if pi > 0 and section == "标题":
                section = "正文"
            section = detect_section(para, section)
            if pi == 0 and len(para) < 40 and not re.search(r"[。！？；.!?;]", para):
                section = "标题"
        for raw in re.split(r"(?<=[。！？；.!?;])\s*", para):
            raw = raw.strip()
            norm = normalize(raw)
            if len(norm) >= MIN_SENTENCE:
                out.append(Sentence(raw, norm, pi, source, section, shingles(norm)))
    return out


def structure_summary(sentences: list[Sentence]) -> list[tuple[str, int, int]]:
    """[(章节, 句数, 字数)]，按首次出现顺序。"""
    order, agg = [], {}
    for s in sentences:
        if s.section not in agg:
            agg[s.section] = [0, 0]
            order.append(s.section)
        agg[s.section][0] += 1
        agg[s.section][1] += len(s.norm)
    return [(name, agg[name][0], agg[name][1]) for name in order]


def longest_common(a: str, b: str) -> int:
    return difflib.SequenceMatcher(None, a, b, autojunk=False).find_longest_match().size


def compare(left, right, internal: bool):
    index = defaultdict(list)
    for j, s in enumerate(right):
        for sh in s.shingles:
            index[sh].append(j)
    hits, seen = [], set()
    for i, a in enumerate(left):
        counter = Counter()
        for sh in a.shingles:
            for j in index.get(sh, ()):
                if internal and j <= i:
                    continue
                counter[j] += 1
        for j, shared in counter.items():
            b = right[j]
            if internal and a.para == b.para:
                continue
            sim = shared / max(1, min(len(a.shingles), len(b.shingles)))
            if sim < MID_SIM or (i, j) in seen:
                continue
            seen.add((i, j))
            hits.append((sim, longest_common(a.norm, b.norm), a, b))
    hits.sort(key=lambda h: (h[0], h[1]), reverse=True)
    return hits


def ngram_sensitivity(sentences, ref_sentences, ks=(8, 10, 13)):
    """多档 n-gram：每档下与内部/自备库共享片段的句子字数占比。

    13 字说法无知网官方依据（调研 §2.2），仅作自查敏感性参数。
    """
    body = [s for s in sentences if s.section != "参考文献"]
    total = sum(len(s.norm) for s in body) or 1
    results = []
    for k in ks:
        index = defaultdict(set)  # shingle -> 来源标识（段号或 ref 句 id）
        for s in body:
            for sh in shingles(s.norm, k):
                index[sh].add(("self", s.para))
        for idx, s in enumerate(ref_sentences):
            for sh in shingles(s.norm, k):
                index[sh].add(("ref", idx))
        covered_chars = covered_sents = 0
        for s in body:
            hit = any(len(index[sh] - {("self", s.para)}) > 0
                      for sh in shingles(s.norm, k))
            if hit:
                covered_chars += len(s.norm)
                covered_sents += 1
        results.append({"k": k, "sentences": covered_sents,
                        "chars": covered_chars, "ratio": covered_chars / total})
    return results


# ---------- 引用与参考文献双向检查 ----------
CITATION_RE = re.compile(r"\[(\d+(?:\s*[-,，、]\s*\d+)*)\]")
REF_ENTRY_RE = re.compile(r"^\s*\[(\d+)\]\s*(.+)$")
REF_TYPE_RE = re.compile(r"\[(J|M|D|C|N|R|S|P|EB|DB|CP|G|A|Z)(/(OL|DB|MT|CD))?\]")
YEAR_RE = re.compile(r"(19|20)\d{2}")


def expand_citation(group: str) -> list[int]:
    nums = []
    for part in re.split(r"[,，、]", group):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            if a.strip().isdigit() and b.strip().isdigit():
                nums += list(range(int(a), int(b) + 1))
        elif part.isdigit():
            nums.append(int(part))
    return nums


def citation_check(text: str, sentences: list[Sentence]) -> dict:
    body_text = "\n".join(s.text for s in sentences if s.section != "参考文献")
    cited = set()
    for m in CITATION_RE.finditer(body_text):
        cited.update(expand_citation(m.group(1)))

    entries = {}
    in_refs = False
    for line in text.splitlines():
        line = line.strip()
        if re.match(r"^(参考文献|references)\s*[:：]?\s*$", line, re.I):
            in_refs = True
            continue
        if in_refs and re.match(r"^(致谢|附录)", line):
            in_refs = False
        if in_refs:
            m = REF_ENTRY_RE.match(line)
            if m:
                entries[int(m.group(1))] = m.group(2).strip()
    listed = set(entries)
    anomalies = []
    for n in sorted(entries):
        e = entries[n]
        issues = []
        if not YEAR_RE.search(e):
            issues.append("未见年份")
        if not REF_TYPE_RE.search(e):
            issues.append("未见文献类型标识（如 [J]/[M]/[D]）")
        if issues:
            anomalies.append((n, e, "、".join(issues)))
    return {
        "cited": sorted(cited), "listed": sorted(listed),
        "uncited": sorted(listed - cited),       # 表中有、正文无（漏引）
        "missing": sorted(cited - listed),       # 正文有、表中无（缺条目）
        "anomalies": anomalies, "entries": entries,
        "has_ref_section": bool(entries),
    }


# ---------- 语义疑似（疑似改写） ----------
def _tfidf_vectors(sentences):
    docs = []
    df = Counter()
    for s in sentences:
        tokens = [s.norm[i:i + 2] for i in range(len(s.norm) - 1)] or [s.norm]
        tf = Counter(tokens)
        docs.append(tf)
        df.update(tf.keys())
    n = len(sentences) or 1
    vectors = []
    for tf in docs:
        vec = {t: (1 + math.log(c)) * (math.log((n + 1) / (df[t] + 1)) + 1)
               for t, c in tf.items()}
        norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
        vectors.append({t: v / norm for t, v in vec.items()})
    return vectors


def _cosine(a: dict, b: dict) -> float:
    if len(a) > len(b):
        a, b = b, a
    return sum(v * b.get(t, 0.0) for t, v in a.items())


def semantic_hints(sentences, ref_sentences, literal_pairs, model_name=""):
    """返回 (hits, method_note)。hits 与字面重复分开，标注疑似改写。"""
    body = [s for s in sentences if s.section != "参考文献"]
    targets = ref_sentences if ref_sentences else body
    internal_mode = not ref_sentences
    literal_keys = {(id(a), id(b)) for _, _, a, b in literal_pairs}
    note = "字符 TF-IDF 余弦（零依赖）"

    vectors = None
    threshold = SEMANTIC_THRESHOLD
    if model_name:
        try:
            from sentence_transformers import SentenceTransformer
            model = SentenceTransformer(model_name, local_files_only=True)
            emb = model.encode([s.text for s in body + targets],
                               normalize_embeddings=True)
            vectors = [{i: float(v) for i, v in enumerate(row)} for row in emb]
            note = f"sentence-transformers 本地模型 {model_name}"
            threshold = SEMANTIC_THRESHOLD_MODEL
        except Exception as e:  # 未装/模型不在本地：降级，不下载
            note = (f"指定模型 {model_name} 不可用（{type(e).__name__}），"
                    "已降级为字符 TF-IDF 余弦；不会自动下载模型")
    if vectors is None:
        vectors = _tfidf_vectors(body + targets)
    left_vec, right_vec = vectors[:len(body)], vectors[len(body):]

    hits = []
    for i, a in enumerate(body):
        for j, b in enumerate(targets):
            if internal_mode and (j <= i or a.para == b.para):
                continue
            if (id(a), id(b)) in literal_keys:
                continue
            sim = _cosine(left_vec[i], right_vec[j])
            if sim >= threshold:
                hits.append((sim, a, b))
    hits.sort(key=lambda h: h[0], reverse=True)
    return hits[:20], note


# ---------- AIGC 信号 ----------
def aigc_signals(sentences):
    """可解释特征汇总成风险段分布。强制声明：信号≠AIGC 率，模板化真人写作会误报。"""
    by_para = defaultdict(list)
    for s in sentences:
        if s.section != "参考文献":
            by_para[s.para].append(s)
    paras = []
    for para in sorted(by_para):
        group = by_para[para]
        text = "".join(s.text for s in group)
        norm = "".join(s.norm for s in group)
        lengths = [len(s.norm) for s in group]
        mean = statistics.mean(lengths) if lengths else 0
        cv = (statistics.pstdev(lengths) / mean) if len(lengths) >= 3 and mean else None
        conn_density = (sum(text.count(c) for c in CONNECTIVES)
                        / max(1, len(norm)) * 100)
        punct_types = len(set(re.findall(r"[，。；：、！？…—「」『』（）]", text)))
        bigrams = [norm[i:i + 2] for i in range(len(norm) - 1)]
        lexical = len(set(bigrams)) / max(1, len(bigrams))
        boiler = sum(len(re.findall(p, text)) for p in BOILERPLATE)

        # 阈值经 benchmark 校准：普通真人段落不应轻易触发（见 benchmark.py）
        reasons, score = [], 0
        if cv is not None and len(group) >= 4 and cv < 0.12:
            score += 2; reasons.append(f"句长过于整齐（变异系数 {cv:.2f}）")
        elif cv is not None and len(group) >= 4 and cv < 0.18:
            score += 1; reasons.append(f"句长偏整齐（变异系数 {cv:.2f}）")
        if conn_density >= 2.5:
            score += 1; reasons.append(f"连接词密度高（{conn_density:.1f} 次/百字）")
        if len(norm) >= 150 and punct_types <= 1:
            score += 1; reasons.append(f"标点种类少（{punct_types} 种）")
        if len(norm) >= 80 and lexical < 0.70:
            score += 1; reasons.append(f"词汇多样性低（{lexical:.2f}）")
        if boiler >= 2:
            score += 1; reasons.append(f"套话 {boiler} 处")
        level = "高" if score >= 3 else ("中" if score >= 2 else "低")
        paras.append({"para": para, "section": group[0].section, "score": score,
                      "level": level, "reasons": reasons, "chars": len(norm),
                      "cv": cv, "conn_density": conn_density,
                      "punct_types": punct_types, "lexical": lexical})
    starters = Counter(s.norm[:4] for s in sentences
                       if s.section != "参考文献" and len(s.norm) > 10)
    repeated = [(k, n) for k, n in starters.most_common(5) if n >= 4]
    dist = Counter(p["level"] for p in paras)
    return {"paras": paras, "distribution": dict(dist), "repeated_starters": repeated}


def optional_aigc_classifier(sentences):
    """可选本地分类器接口：环境变量指定本地模型路径才尝试，没装/没设就跳过说明。"""
    model_path = os.environ.get("THESISPRECHECK_AIGC_MODEL", "").strip()
    if not model_path:
        return "未启用可选 AIGC 分类器（设置环境变量 THESISPRECHECK_AIGC_MODEL 指向本地模型后启用；本工具不下载模型）。"
    try:
        from transformers import pipeline
        clf = pipeline("text-classification", model=model_path,
                       local_files_only=True, truncation=True)
    except Exception as e:
        return f"可选 AIGC 分类器加载失败（{type(e).__name__}），已跳过；不影响其余信号。"
    body = [s for s in sentences if s.section != "参考文献"]
    chunks = ["".join(s.text for s in body[i:i + 5]) for i in range(0, len(body), 5)]
    try:
        results = clf(chunks[:50])
    except Exception as e:
        return f"可选 AIGC 分类器推理失败（{type(e).__name__}），已跳过。"
    summary = Counter(r["label"] for r in results)
    return (f"可选本地分类器（{model_path}）对 {len(results)} 个文本块的标签分布："
            f"{dict(summary)}。仅作信号参考，与学校系统分数不可换算。")


# ---------- 费用估算 / 检索链接 ----------
def fee_estimate(char_count: int) -> dict:
    units = math.ceil(char_count / 1000)
    return {"chars": char_count, "units": units,
            "dup": units * 1.5, "aigc": units * 2.0,
            "total": units * 3.5}


def search_links(sentence_text: str):
    phrase = re.sub(r"\s+", "", sentence_text)[:60]
    q = urllib.parse.quote(f'"{phrase}"')
    return (f"https://www.baidu.com/s?wd={q}",
            f"https://www.bing.com/search?q={q}")


def boilerplate_hits(text: str):
    found = []
    for pat in BOILERPLATE:
        found += [m.group(0) for m in re.finditer(pat, text)]
    return Counter(found)


# ---------- 分析主流程 ----------
def analyze(thesis_path: Path, ref_paths: list[Path], options: Options | None = None) -> dict:
    options = options or Options()
    text = extract_text(thesis_path)
    sentences = split_sentences(text, structured=True)
    body = [s for s in sentences if s.section != "参考文献"]
    total_chars = sum(len(s.norm) for s in body) or 1
    all_chars = len(re.sub(r"\s+", "", text))

    internal = compare(body, body, internal=True)
    ref_sentences, ref_hits = [], []
    for rp in ref_paths:
        rs = split_sentences(extract_text(rp), source=rp.name)
        ref_sentences += rs
        ref_hits += compare(body, rs, internal=False)
    ref_hits.sort(key=lambda h: (h[0], h[1]), reverse=True)

    flagged = {id(h[2]) for h in internal + ref_hits
               if h[0] >= HIGH_SIM or h[1] >= 20}
    flagged_chars = sum(len(s.norm) for s in body if id(s) in flagged)
    semantic, semantic_note = semantic_hints(
        sentences, ref_sentences, internal + ref_hits, options.semantic_model)

    return {
        "name": thesis_path.name, "options": options, "text": text,
        "sentences": sentences, "body": body, "total_chars": total_chars,
        "structure": structure_summary(sentences),
        "internal": internal, "ref_hits": ref_hits, "ref_count": len(ref_paths),
        "flagged_count": len(flagged), "flagged_ratio": flagged_chars / total_chars,
        "ngram": ngram_sensitivity(sentences, ref_sentences),
        "citation": citation_check(text, sentences),
        "semantic": semantic, "semantic_note": semantic_note,
        "boiler": boilerplate_hits(text),
        "aigc": aigc_signals(sentences),
        "aigc_classifier_note": optional_aigc_classifier(sentences),
        "fee": fee_estimate(all_chars),
    }


DISCLAIMER = ("本地离线预检，只找明显风险，**不等于知网/维普/万方结果，"
              "也不能预测其重复率或 AIGC 率**。本地指标命名为「字面重合占比"
              "（对自备库）/ 语义疑似 / AI 特征信号」，与官方分数不可换算。")


def _threshold_lines(r: dict) -> list[str]:
    o = r["options"]
    lines = []
    if o.school_system or o.dup_threshold is not None or o.aigc_threshold is not None:
        lines.append("## 学校阈值对照（仅风险提示）\n")
        if o.school_system:
            lines.append(f"- 学校指定系统：{o.school_system}（以学校通知为准）")
        if o.dup_threshold is not None:
            lines.append(f"- 查重率目标：约10%±3为健康区，上限≤{o.dup_threshold:g}%。"
                         f"本地高风险句字面重合占比约 {r['flagged_ratio']:.1%}，"
                         "这不是官方重复率，只能提示："
                         + ("本地重合已接近/超过该线量级，务必先改再送检。"
                            if r["flagged_ratio"] * 100 >= o.dup_threshold * 0.7
                            else "本地可见重合不高，但官方库含联合比对库/校自建库，仍不能保证过线。"))
        if o.aigc_threshold is not None:
            dist = r["aigc"]["distribution"]
            lines.append(f"- AI率目标：越低越好，不超过{o.aigc_threshold:g}%。"
                         f"本地 AI 特征信号高风险段 {dist.get('高', 0)} 段、"
                         f"中风险段 {dist.get('中', 0)} 段；信号与官方 AIGC 率不可换算，"
                         "模板化真人写作也会触发信号。")
        lines.append("")
    return lines


def render_markdown(r: dict) -> str:
    L = [f"# ThesisPrecheck 预检报告：{r['name']}\n", f"> {DISCLAIMER}\n",
         "## 总览\n",
         f"- 正文（不含参考文献段）：{len(r['body'])} 句，约 {r['total_chars']} 字",
         f"- 高风险句（字面相似度≥{HIGH_SIM:.0%} 或连续相同≥20字）："
         f"{r['flagged_count']} 句，字面重合占比（对自备库+内部）约 {r['flagged_ratio']:.1%}",
         f"- 内部重复对：{len(r['internal'])}；与自备参考文献相似对：{len(r['ref_hits'])}"
         f"（参考文献文件 {r['ref_count']} 份）",
         f"- 语义疑似（疑似改写）：{len(r['semantic'])} 对；套话命中："
         f"{sum(r['boiler'].values())} 处\n",
         "## 文档结构\n",
         "| 章节 | 句数 | 字数 |", "|---|---|---|"]
    L += [f"| {name} | {n} | {c} |" for name, n, c in r["structure"]]
    L.append("\n（参考文献段不计入内部重复与字面重合，避免条目本身造成误报。）\n")
    L += _threshold_lines(r)

    L.append("## 多档 n-gram 敏感性\n")
    L.append("| n-gram | 共享片段句数 | 字面重合占比（对自备库+内部） |")
    L.append("|---|---|---|")
    L += [f"| {d['k']} 字 | {d['sentences']} | {d['ratio']:.1%} |" for d in r["ngram"]]
    L.append("\n注：民间「连续 13 字算抄袭」无知网官方依据（调研核查），"
             "13 档仅为自查敏感性参数，不是安全线。\n")

    def section(title, hits, limit=20):
        L.append(f"## {title}\n")
        if not hits:
            L.append("未发现明显问题。\n"); return
        for sim, longest, a, b in hits[:limit]:
            level = "🔴" if sim >= HIGH_SIM or longest >= 20 else "🟡"
            L.append(f"{level} 字面相似度 {sim:.0%}，最长连续相同 {longest} 字")
            L.append(f"- 你的句子（{a.section}，第{a.para + 1}段）：{a.text}")
            L.append(f"- 对照（{b.source}，{b.section}，第{b.para + 1}段）：{b.text}\n")

    section("内部重复（自己和自己像）", r["internal"])
    section("与自备参考文献字面相似", r["ref_hits"])

    L.append("## 语义疑似（疑似改写，与字面重复分开）\n")
    L.append(f"方法：{r['semantic_note']}。语义相似只能提示「换词不换义」，"
             "精确率有限，不计入字面重合占比。\n")
    if r["semantic"]:
        for sim, a, b in r["semantic"]:
            L.append(f"🟠 语义相似度 {sim:.2f}")
            L.append(f"- 你的句子（{a.section}，第{a.para + 1}段）：{a.text}")
            L.append(f"- 对照（{b.source}，第{b.para + 1}段）：{b.text}\n")
    else:
        L.append("未发现明显语义疑似对。\n")

    cit = r["citation"]
    L.append("## 引用与参考文献双向检查\n")
    if not cit["has_ref_section"]:
        L.append("未识别到参考文献表（需有「参考文献」标题 + [n] 条目），跳过双向检查。\n")
    else:
        L.append(f"- 正文引用编号：{cit['cited'] or '无'}；参考文献表条目：{cit['listed']}")
        L.append(f"- 漏引（表中有、正文未引用）：{cit['uncited'] or '无'}")
        L.append(f"- 缺条目（正文引用、表中无）：{cit['missing'] or '无'}")
        if cit["anomalies"]:
            L.append("- 疑似格式异常（弱提示，请人工核对 GB/T 7714）：")
            L += [f"  - [{n}] {issues}：{e}" for n, e, issues in cit["anomalies"]]
        else:
            L.append("- 格式线索：条目均含年份与文献类型标识。")
        L.append("\n提示：引用格式不规范时，官方系统可能识别不出引用、把引用计入复制比；"
                 "以上仅为线索，不作造假/漏引的武断判定。\n")

    high = [h for h in r["internal"] + r["ref_hits"] if h[0] >= HIGH_SIM or h[1] >= 20]
    L.append("## 网络短语抽查（手动）\n")
    L.append("⚠️ 点击链接会把该句发送给搜索引擎，未发表的核心句慎搜；"
             "本工具只生成链接，不自动抓取。\n")
    seen = set()
    for _, _, a, _ in high[:10]:
        if a.text in seen:
            continue
        seen.add(a.text)
        baidu, bing = search_links(a.text)
        L.append(f"- {a.text[:50]}… [百度精确检索]({baidu}) / [Bing 精确检索]({bing})")
    if not seen:
        L.append("- 无高风险句，未生成检索链接。")
    L.append("")

    L.append("## 套话提示\n")
    L += [f"- 「{p}」× {n}" for p, n in r["boiler"].most_common(15)] or ["未命中常见套话。"]

    aigc = r["aigc"]
    L.append("\n## AI 特征信号（不是 AIGC 率）\n")
    L.append("⚠️ 误报声明：检测器对模板化/语言受限的真人写作误报严重"
             "（同行评审研究中平均误报率曾达 61%）；以下信号只提示「读起来像模板」，"
             "不证明由 AI 生成，与学校 AIGC 分数不可换算。\n")
    dist = aigc["distribution"]
    L.append(f"- 风险段分布：高 {dist.get('高', 0)} 段 / 中 {dist.get('中', 0)} 段 / "
             f"低 {dist.get('低', 0)} 段")
    for p in aigc["paras"]:
        if p["level"] in ("高", "中"):
            L.append(f"- {'🔴' if p['level'] == '高' else '🟡'} 第{p['para'] + 1}段"
                     f"（{p['section']}）：{'；'.join(p['reasons'])}")
    L += [f"- 有 {n} 句以「{k}」开头，句式重复。" for k, n in aigc["repeated_starters"]]
    L.append(f"- {r['aigc_classifier_note']}\n")

    fee = r["fee"]
    L.append("## 费用估算（知网个人版口径）\n")
    L.append(f"- 全文约 {fee['chars']} 字符（按 {fee['units']} 千字符计费，向上取整）")
    L.append(f"- 查重约 ¥{fee['dup']:.1f}（1.5 元/千字符）；AIGC 约 ¥{fee['aigc']:.1f}"
             f"（2 元/千字符）；双查约 ¥{fee['total']:.1f}")
    L.append("- 口径来源：高校图书馆公开转述的知网个人版定价（调研报告 §1），"
             "以官网实时页为准；学校免费名额优先，留给接近定稿时。\n")

    L.append("## 建议顺序\n")
    L.append("1. 先改 🔴 字面重合段落：换说法、加自己的数据/例子、该引用的补引用标注。")
    L.append("2. 核对引用双向检查结果，补漏引/缺条目、修格式。")
    L.append("3. 处理语义疑似、套话与 AI 特征信号高的段落（实质性重写，而非换词）。")
    L.append("4. 重新跑一遍本工具确认风险下降；再用免费额度交叉验证（注意上传泄露风险）。")
    L.append("5. 最后用学校指定系统查一次定稿；学校免费名额优先。")
    return "\n".join(L)


def render_html(r: dict) -> str:
    md = render_markdown(r)
    # 轻量 Markdown→HTML：标题/列表/表格/引用/粗体/链接，单文件离线
    out, in_table, in_list = [], False, False
    for line in md.splitlines():
        esc = html_lib.escape(line)
        esc = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", esc)
        esc = re.sub(r"\[(.+?)\]\((https?://[^)]+)\)", r'<a href="\2">\1</a>', esc)
        if line.startswith("|") and line.endswith("|"):
            cells = [c.strip() for c in line.strip("|").split("|")]
            if all(set(c) <= set("-: ") for c in cells):
                continue
            tag = "th" if not in_table else "td"
            if not in_table:
                out.append("<table>"); in_table = True
            out.append("<tr>" + "".join(f"<{tag}>{html_lib.escape(c)}</{tag}>"
                                         for c in cells) + "</tr>")
            continue
        if in_table:
            out.append("</table>"); in_table = False
        if line.startswith("## "):
            if in_list: out.append("</ul>"); in_list = False
            out.append(f"<h2>{esc[3:]}</h2>")
        elif line.startswith("# "):
            out.append(f"<h1>{esc[2:]}</h1>")
        elif line.startswith("> "):
            out.append(f"<blockquote>{esc[2:]}</blockquote>")
        elif line.startswith("- ") or line.startswith("  - "):
            if not in_list: out.append("<ul>"); in_list = True
            cls = "red" if "🔴" in line else ("amber" if "🟡" in line or "🟠" in line else "")
            out.append(f'<li class="{cls}">{esc.lstrip("- ").strip()}</li>')
        elif re.match(r"^\d+\. ", line):
            out.append(f"<p>{esc}</p>")
        elif line.strip():
            if in_list: out.append("</ul>"); in_list = False
            cls = "red" if line.startswith("🔴") else ("amber" if line[:1] in "🟡🟠" else "")
            out.append(f'<p class="{cls}">{esc}</p>')
    if in_table: out.append("</table>")
    if in_list: out.append("</ul>")
    body = "\n".join(out)
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>ThesisPrecheck 预检报告：{html_lib.escape(r['name'])}</title>
<style>
body{{font-family:system-ui,"Microsoft YaHei",sans-serif;max-width:900px;margin:2em auto;padding:0 1em;line-height:1.7;color:#222}}
table{{border-collapse:collapse;margin:1em 0}}th,td{{border:1px solid #ccc;padding:.3em .8em}}
blockquote{{background:#fff8e1;border-left:4px solid #f0ad4e;padding:.6em 1em}}
.red{{background:#fdecea}}.amber{{background:#fff8e1}}
.watermark{{position:fixed;right:1em;bottom:1em;color:#999;font-size:.85em;
border:1px solid #ddd;padding:.3em .7em;border-radius:6px;background:rgba(255,255,255,.9)}}
@media(prefers-color-scheme:dark){{body{{background:#1a1a1a;color:#ddd}}
.red{{background:#4a2020}}.amber{{background:#4a3d1a}}blockquote{{background:#333}}}}
</style></head><body>
{body}
<div class="watermark">ThesisPrecheck 预检提示 · 非官方检测结果 · 不预测知网/维普百分比</div>
</body></html>"""


def run(thesis_path: Path, ref_paths: list[Path], options: Options | None = None) -> str:
    return render_markdown(analyze(thesis_path, ref_paths, options))


def run_html(thesis_path: Path, ref_paths: list[Path], options: Options | None = None) -> str:
    return render_html(analyze(thesis_path, ref_paths, options))


def main(argv=None):
    ap = argparse.ArgumentParser(description="本地免费论文预检（字面重合/语义疑似/AI特征信号），不上传论文")
    ap.add_argument("thesis", help="论文文件 .docx/.pdf/.txt/.md")
    ap.add_argument("--refs", nargs="*", default=[], help="参考文献文件或文件夹（可多个）")
    ap.add_argument("--out", default="precheck-report.md", help="Markdown 报告输出路径")
    ap.add_argument("--html", default="", help="同时输出单文件 HTML 报告到此路径")
    ap.add_argument("--school-system", default="", help="学校指定系统，如 知网/维普/万方")
    ap.add_argument("--dup-threshold", type=float, default=13.0, help="查重率目标上限（%%，默认13，即约10%%±3健康区）")
    ap.add_argument("--aigc-threshold", type=float, default=14.0, help="AI率目标上限（%%，默认14）")
    ap.add_argument("--semantic-model", default="",
                    help="可选本地 sentence-transformers 模型名/路径（需已安装且模型在本地，不自动下载）")
    args = ap.parse_args(argv)

    ref_paths = []
    for item in args.refs:
        p = Path(item)
        if p.is_dir():
            ref_paths += sorted(q for q in p.iterdir()
                                  if q.suffix.lower() in (".docx", ".pdf", ".txt", ".md"))
        elif p.is_file():
            ref_paths.append(p)
    options = Options(school_system=args.school_system,
                      dup_threshold=args.dup_threshold,
                      aigc_threshold=args.aigc_threshold,
                      semantic_model=args.semantic_model)
    result = analyze(Path(args.thesis), ref_paths, options)
    report = render_markdown(result)
    Path(args.out).write_text(report, encoding="utf-8")
    print(report)
    print(f"\nMarkdown 报告已保存：{args.out}")
    if args.html:
        Path(args.html).write_text(render_html(result), encoding="utf-8")
        print(f"HTML 报告已保存：{args.html}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
