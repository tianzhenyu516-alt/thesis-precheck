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
MIN_SENTENCE = 8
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
EXCLUDED_SECTIONS = {"参考文献", "致谢", "附录", "目录", "标题"}
SECTION_PATTERNS = [
    ("目录", re.compile(r"^\s*(目录|目\s*录|contents)\s*[:：]?\s*$", re.I)),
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
    calibration_delta: float | None = None  # 实际查重% - 当时本地中性估计%（本地保存，不上传）


def normalize(text: str) -> str:
    return re.sub(r"[^0-9a-zA-Z\u4e00-\u9fff]", "", text).lower()


def char_len(sentence) -> int:
    """字符数口径：含标点、去空白（与知网计费字符口径接近）。"""
    return len(re.sub(r"\s+", "", sentence.text))


def body_sentences(sentences):
    """送检口径：摘要计入，剔除参考文献/致谢/附录/目录/标题。"""
    return [s for s in sentences if s.section not in EXCLUDED_SECTIONS]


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
    if CHAPTER_RE.search(para) and current in ("摘要", "绪论", "结论", "目录"):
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
        # 保护小数点/千分位/版本号，避免 0.617、6,011、v1.0.3 被断句
        protected = re.sub(r"(?<=\d)\.(?=\d)", "\ue000", para)
        protected = re.sub(r"(?<=\d),(?=\d)", "\ue001", protected)
        for raw in re.split(r"(?<=[。！？；.!?;])\s*", protected):
            raw = raw.strip().replace("\ue000", ".").replace("\ue001", ",")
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


# ---------- 降噪：图表标题 / 变量名 / 章节标题不算高风险 ----------
CAPTION_RE = re.compile(r"^\s*(图|表|figure|table|fig\.)\s*\d", re.I)
HEADING_RE = re.compile(
    r"^\s*(第[一二三四五六七八九十\d]+[章节]|"
    r"[一二三四五六七八九十]+[、．.]|（[一二三四五六七八九十\d]+）|"
    r"\d+(\.\d+)*\s+\S{2,20}$)")


def noise_reason(sentence) -> str | None:
    """返回可忽略原因；None 表示正常句子。"""
    text = sentence.text.strip()
    if CAPTION_RE.match(text):
        return "图表标题"
    if sentence.section == "标题" or HEADING_RE.match(text):
        return "章节标题"
    norm = sentence.norm
    if len(norm) < 20:
        ascii_n = sum(c.isascii() and c.isalnum() for c in norm)
        if norm and ascii_n / len(norm) > 0.6:
            return "变量名/英文短语"
    if len(norm) < 20 and not re.search(r"[。！？；]", text) and len(text) < 25:
        return "短标题/片段"
    return None


def _partition_noise(hits):
    """hits: (sim, longest, a, b) -> (真实命中, 可忽略命中)"""
    real, ignored = [], []
    for h in hits:
        (ignored if noise_reason(h[2]) or noise_reason(h[3]) else real).append(h)
    return real, ignored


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


def ngram_sensitivity(sentences, ref_sentences, ks=(8, 10, 13), peer_sentences=()):
    """多档 n-gram：每档下与内部/自备库共享片段的句子字数占比。

    13 字说法无知网官方依据（调研 §2.2），仅作自查敏感性参数。
    """
    body = body_sentences(sentences)
    total = sum(char_len(s) for s in body) or 1
    results = []
    for k in ks:
        index = defaultdict(set)  # shingle -> 来源标识（段号或 ref 句 id）
        for s in body:
            for sh in shingles(s.norm, k):
                index[sh].add(("self", s.para))
        for idx, s in enumerate(ref_sentences):
            for sh in shingles(s.norm, k):
                index[sh].add(("ref", idx))
        for idx, s in enumerate(peer_sentences):
            for sh in shingles(s.norm, k):
                index[sh].add(("peer", idx))
        covered_chars = covered_sents = 0
        for s in body:
            hit = any(len(index[sh] - {("self", s.para)}) > 0
                      for sh in shingles(s.norm, k))
            if hit:
                covered_chars += char_len(s)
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
    body_text = "\n".join(s.text for s in body_sentences(sentences))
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
    body = body_sentences(sentences)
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
        if s.section not in EXCLUDED_SECTIONS:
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
    starters = Counter(s.norm[:4] for s in body_sentences(sentences) if len(s.norm) > 10)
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
    body = body_sentences(sentences)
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
def analyze(thesis_path: Path, ref_paths: list[Path], options: Options | None = None,
            peer_paths: list[Path] | None = None) -> dict:
    options = options or Options()
    text = extract_text(thesis_path)
    sentences = split_sentences(text, structured=True)
    body = body_sentences(sentences)
    total_chars = sum(char_len(s) for s in body) or 1
    all_chars = len(re.sub(r"\s+", "", text))

    internal = compare(body, body, internal=True)
    ref_sentences, ref_hits = [], []
    for rp in ref_paths:
        rs = split_sentences(extract_text(rp), source=rp.name)
        ref_sentences += rs
        ref_hits += compare(body, rs, internal=False)
    ref_hits.sort(key=lambda h: (h[0], h[1]), reverse=True)

    peer_sentences, peer_hits = [], []
    for pp in (peer_paths or []):
        ps = split_sentences(extract_text(pp), source=pp.name)
        peer_sentences += ps
        peer_hits += compare(body, ps, internal=False)
    peer_hits.sort(key=lambda h: (h[0], h[1]), reverse=True)

    internal, ignored_internal = _partition_noise(internal)
    ref_hits, ignored_ref = _partition_noise(ref_hits)
    peer_hits, ignored_peer = _partition_noise(peer_hits)
    flagged = {id(h[2]) for h in internal + ref_hits + peer_hits
               if h[0] >= HIGH_SIM or h[1] >= 20}
    flagged_chars = sum(char_len(s) for s in body if id(s) in flagged)
    semantic, semantic_note = semantic_hints(
        sentences, ref_sentences, internal + ref_hits, options.semantic_model)
    semantic = [(sim, a, b) for sim, a, b in semantic
                if not noise_reason(a) and not noise_reason(b)]

    return {
        "name": thesis_path.name, "options": options, "text": text,
        "sentences": sentences, "body": body, "total_chars": total_chars,
        "structure": structure_summary(sentences),
        "internal": internal, "ref_hits": ref_hits, "ref_count": len(ref_paths),
        "ignored_count": len(ignored_internal) + len(ignored_ref) + len(ignored_peer),
        "ignored": ignored_internal + ignored_ref + ignored_peer,
        "peer_hits": peer_hits, "peer_count": len(peer_paths or []),
        "flagged_count": len(flagged), "flagged_ratio": flagged_chars / total_chars,
        "ngram": ngram_sensitivity(sentences, ref_sentences, peer_sentences=peer_sentences),
        "citation": citation_check(text, sentences),
        "semantic": semantic, "semantic_note": semantic_note,
        "boiler": boilerplate_hits(text),
        "aigc": aigc_signals(sentences),
        "aigc_classifier_note": optional_aigc_classifier(sentences),
        "fee": fee_estimate(all_chars),
    }


DISCLAIMER = "本地预检非官方结果，不等于知网/维普，不能预测其重复率或 AIGC 率。"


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


# ---------- 报告汇总：两张大卡片 + 按风险排序的问题清单 ----------
def dup_level(ratio: float):
    """(等级, 颜色名) 健康区 10%±3：≤7% 绿，7–13% 黄，>13% 红。"""
    if ratio <= 0.07:
        return "健康", "green"
    if ratio <= 0.13:
        return "接近上限", "amber"
    return "偏高", "red"


def ai_level(r: dict):
    dist = r["aigc"]["distribution"]
    total = max(1, sum(dist.values()))
    high, mid = dist.get("高", 0), dist.get("中", 0)
    if high >= 2 or high / total > 0.10:
        return "高", "red"
    if high >= 1 or mid >= 3 or mid / total > 0.15:
        return "中", "amber"
    return "低", "green"


def _advice(kind, a, b=None):
    if kind == "文献撞句":
        return "核对是否引用：补引用标注，或用自己的话重写并保留出处。"
    if kind == "语义疑似":
        return "疑似换词不换义：换结构、加自己的数据/例子，实质性重写。"
    if kind == "AI信号":
        return "句长/句式太整齐：长短句错开，删套话，加入具体数据与个人判断。"
    secs = {a.section, b.section} if b else {a.section}
    if secs & {"摘要", "绪论"} and "结论" in secs:
        return "摘要/绪论与结论重复：结论处换说法，只留结论本身，别整句照抄前文。"
    if a.section == (b.section if b else ""):
        return "同一章节内重复：删掉一处或合并成一句。"
    return "两处说法太像：改写其中一处，保留数据、换句式和语序。"


def build_issues(r: dict) -> list[dict]:
    """统一问题清单，按风险从高到低。level: 高/中/低。"""
    issues = []
    for kind, hits in (("内部重复", r["internal"]), ("文献撞句", r["ref_hits"])):
        for sim, longest, a, b in hits:
            level = "高" if sim >= HIGH_SIM or longest >= 20 else "中"
            issues.append({
                "level": level, "kind": kind, "score": sim,
                "sim_text": f"相似度 {sim:.0%} · 连续相同 {longest} 字",
                "text": a.text, "where": f"{a.section} 第{a.para + 1}段",
                "against": f"对照 {b.source} {b.section} 第{b.para + 1}段：{b.text}",
                "advice": _advice(kind, a, b)})
    for sim, a, b in r["semantic"]:
        issues.append({
            "level": "中" if sim >= 0.35 else "低", "kind": "语义疑似",
            "score": sim * 0.8, "sim_text": f"语义相似度 {sim:.2f}",
            "text": a.text, "where": f"{a.section} 第{a.para + 1}段",
            "against": f"对照 {b.source} 第{b.para + 1}段：{b.text}",
            "advice": _advice("语义疑似", a, b)})
    para_text = {}
    for s in r["body"]:
        para_text.setdefault(s.para, s.text)
    for p in r["aigc"]["paras"]:
        if p["level"] in ("高", "中"):
            issues.append({
                "level": p["level"], "kind": "AI信号", "score": 0.4,
                "sim_text": "；".join(p["reasons"]),
                "text": para_text.get(p["para"], ""), "where": f"{p['section']} 第{p['para'] + 1}段",
                "against": "", "advice": _advice("AI信号", type("S", (), {"section": p["section"]})())})
    rank = {"高": 0, "中": 1, "低": 2}
    issues.sort(key=lambda i: (rank[i["level"]], -i["score"]))
    return issues


def dup_interval(r: dict) -> dict:
    """三档口径区间：宽松=高风险句占比，标准=k13覆盖，严格=k8覆盖。"""
    by_k = {d["k"]: d["ratio"] for d in r["ngram"]}
    tiers = {"宽松": r["flagged_ratio"], "标准": by_k.get(13, r["flagged_ratio"]),
             "严格": by_k.get(8, r["flagged_ratio"])}
    vals = sorted(tiers.values())
    low, neutral, high = vals[0], vals[1], vals[2]
    delta = r["options"].calibration_delta
    corrected = None
    if delta is not None:
        corrected = {"low": max(0.0, low * 100 + delta),
                     "neutral": max(0.0, neutral * 100 + delta),
                     "high": max(0.0, high * 100 + delta), "delta": delta}
    return {"tiers": {k: v * 100 for k, v in tiers.items()},
            "low": low * 100, "neutral": neutral * 100, "high": high * 100,
            "corrected": corrected}


def overlap_histogram(r: dict) -> list[dict]:
    """连续重合字数直方图：知网会标红多少字的直观分布。"""
    bins = [(8, 12), (13, 19), (20, 29), (30, 49), (50, None)]
    hits = r["internal"] + r["ref_hits"] + r.get("peer_hits", [])
    out = []
    for lo, hi in bins:
        n = sum(1 for _, longest, _, _ in hits
                if longest >= lo and (hi is None or longest <= hi))
        out.append({"label": f"{lo}–{hi}字" if hi else f"{lo}字以上", "count": n})
    return out


def summary_cards(r: dict) -> dict:
    interval = dup_interval(r)
    d_level, d_color = dup_level(interval["neutral"] / 100)
    a_level, a_color = ai_level(r)
    dist = r["aigc"]["distribution"]
    return {
        "dup_pct": interval["neutral"], "dup_level": d_level, "dup_color": d_color,
        "interval": interval, "histogram": overlap_histogram(r),
        "ai_level": a_level, "ai_color": a_color,
        "ai_detail": f"高信号 {dist.get('高', 0)} 段 · 中信号 {dist.get('中', 0)} 段",
        "issues": build_issues(r),
    }


LEVEL_ICON = {"高": "🔴", "中": "🟠", "低": "🟡"}


def render_markdown(r: dict) -> str:
    c = summary_cards(r)
    L = [f"# ThesisPrecheck 预检报告：{r['name']}\n",
         f"## 查重预检：本地估计约 {c['interval']['low']:.1f}%–{c['interval']['high']:.1f}%"
         f"（中性 {c['interval']['neutral']:.1f}%，{c['dup_level']}）",
         "三档口径：宽松（长段整句）{:.1f}% · 标准（13字覆盖）{:.1f}% · 严格（8字覆盖）{:.1f}%。"
         .format(c['interval']['tiers']['宽松'], c['interval']['tiers']['标准'], c['interval']['tiers']['严格']),
         "区间基于本地可见重合，官方库仍有联合比对库/校自建库/网络文库等不可见来源；非知网结果。"
         "健康参考约 10%±3（≤7% 绿 / 7–13% 黄 / >13% 红）。",
         (f"按你回填的实际结果修正（{c['interval']['corrected']['delta']:+.1f} 个百分点）："
          f"约 {c['interval']['corrected']['low']:.1f}%–{c['interval']['corrected']['high']:.1f}%"
          f"（中性 {c['interval']['corrected']['neutral']:.1f}%）。\n"
          if c['interval']['corrected'] else ""),
         f"## AI 预检：信号等级 {c['ai_level']}",
         f"非 AIGC 率。{c['ai_detail']}；目标 AI 率越低越好、别超过 14%。\n",
         f"> {DISCLAIMER}\n",
         f"正文 {len(r['body'])} 句约 {r['total_chars']} 字 · 高风险句 {r['flagged_count']} 句 · "
         f"内部重复 {len(r['internal'])} 对 · 文献撞句 {len(r['ref_hits'])} 对"
         f"（参考文献 {r['ref_count']} 份）· 语义疑似 {len(r['semantic'])} 对 · "
         f"已忽略图表标题/变量名/章节标题等误报 {r.get('ignored_count', 0)} 对\n",
         "## 问题清单（按风险从高到低）\n"]
    if not c["issues"]:
        L.append("✅ 没发现明显问题。\n")
    for i, it in enumerate(c["issues"][:40], 1):
        L.append(f"### {LEVEL_ICON[it['level']]} {i}. [{it['kind']}] {it['sim_text']}（{it['where']}）")
        L.append(f"- 原文：{it['text']}")
        if it["against"]:
            L.append(f"- {it['against']}")
        L.append(f"- 怎么改：{it['advice']}\n")
    if len(c["issues"]) > 40:
        L.append(f"（其余 {len(c['issues']) - 40} 条风险较低，未展开）\n")
    L.append("## 连续重合字数分布\n")
    peak = max((h["count"] for h in c["histogram"]), default=0) or 1
    for h in c["histogram"]:
        L.append(f"- {h['label']}：{'█' * round(h['count'] / peak * 20)} {h['count']} 对")
    L.append("")
    if r.get("peer_count"):
        L.append(f"## 同批次互检（同学论文 {r['peer_count']} 份）\n")
        if not r["peer_hits"]:
            L.append("✅ 与导入的同学论文未发现明显重合。\n")
        for sim, longest, a, b in r["peer_hits"][:20]:
            icon = "🔴" if sim >= HIGH_SIM or longest >= 20 else "🟠"
            L.append(f"### {icon} 相似度 {sim:.0%} · 连续相同 {longest} 字（{a.section} 第{a.para + 1}段）")
            L.append(f"- 原文：{a.text}")
            L.append(f"- 对照 {b.source} 第{b.para + 1}段：{b.text}")
            L.append("- 怎么改：同批次互检最容易被标红，务必换说法或删改，别和同学撞车。\n")
    if r.get("ignored_count"):
        L.append(f"## 可忽略（{r['ignored_count']} 对）\n")
        L.append("图表标题、变量名/英文短语、章节标题之间的相同属正常，已不计入高风险。\n")

    L += _threshold_lines(r)
    L.append("## 明细\n")
    L.append("| 章节 | 句数 | 字数 |")
    L.append("|---|---|---|")
    L += [f"| {name} | {n} | {ch} |" for name, n, ch in r["structure"]]
    L.append("")
    L.append("| n-gram | 共享片段句数 | 字面重合占比 |")
    L.append("|---|---|---|")
    L += [f"| {d['k']} 字 | {d['sentences']} | {d['ratio']:.1%} |" for d in r["ngram"]]
    L.append("\n注：民间「连续 13 字算抄袭」无知网官方依据，13 档仅为自查敏感性参数。\n")

    cit = r["citation"]
    L.append("### 引用检查\n")
    if not cit["has_ref_section"]:
        L.append("未识别到参考文献表（需「参考文献」标题 + [n] 条目），跳过。\n")
    else:
        L.append(f"- 漏引（表中有、正文未引用）：{cit['uncited'] or '无'}；"
                 f"缺条目（正文引用、表中无）：{cit['missing'] or '无'}")
        L += [f"- 格式疑似异常 [{n}] {issues}：{e}" for n, e, issues in cit["anomalies"]]
        L.append("")

    high = [h for h in r["internal"] + r["ref_hits"] if h[0] >= HIGH_SIM or h[1] >= 20]
    if high:
        L.append("### 网络短语抽查（手动，点击会把该句发给搜索引擎）\n")
        seen = set()
        for _, _, a, _ in high[:5]:
            if a.text in seen:
                continue
            seen.add(a.text)
            baidu, bing = search_links(a.text)
            L.append(f"- {a.text[:50]}… [百度精确检索]({baidu}) / [Bing 精确检索]({bing})")
        L.append("")

    if r["boiler"]:
        L.append("### 套话\n")
        L += [f"- 「{p}」× {n}" for p, n in r["boiler"].most_common(10)]
        L.append("")

    L.append("### AI 信号说明\n")
    L.append("误报声明：模板化真人写作也会触发信号（研究中检测器平均误报率曾达 61%），"
             "信号只提示「读起来像模板」，不证明 AI 生成。")
    L += [f"- 有 {n} 句以「{k}」开头，句式重复。" for k, n in r["aigc"]["repeated_starters"]]
    L.append(f"- {r['aigc_classifier_note']}\n")

    fee = r["fee"]
    L.append("### 费用估算（知网个人版口径）\n")
    L.append(f"全文约 {fee['chars']} 字符：查重约 ¥{fee['dup']:.1f}，AIGC 约 ¥{fee['aigc']:.1f}，"
             f"双查约 ¥{fee['total']:.1f}。学校免费名额优先，留给接近定稿时。\n")
    L.append("改完红色问题后重跑一遍，确认占比下降，再送正式检测。")
    return "\n".join(L)


def render_html(r: dict) -> str:
    c = summary_cards(r)
    esc = html_lib.escape
    colors = {"green": "#2e9e5b", "amber": "#e8a13a", "red": "#e05252"}
    level_colors = {"高": "#e05252", "中": "#e8863a", "低": "#d9b23a"}
    issues_html = []
    for i, it in enumerate(c["issues"][:40], 1):
        col = level_colors[it["level"]]
        against = f'<div class="against">{esc(it["against"])}</div>' if it["against"] else ""
        issues_html.append(
            f'<div class="issue" style="border-left:6px solid {col}">'
            f'<div class="head"><span class="badge" style="background:{col}">{it["level"]}风险</span>'
            f'<b>{i}. {esc(it["kind"])}</b> {esc(it["sim_text"])}'
            f'<span class="where">{esc(it["where"])}</span></div>'
            f'<div class="text">{esc(it["text"])}</div>{against}'
            f'<div class="advice">怎么改：{esc(it["advice"])}</div></div>')
    if not issues_html:
        issues_html = ['<div class="issue" style="border-left:6px solid #2e9e5b">'
                       '✅ 没发现明显问题。</div>']
    corr = c["interval"]["corrected"]
    corrected_html = (f"<br>按你回填的实际结果修正（{corr['delta']:+.1f} 个百分点）："
                      f"约 {corr['low']:.1f}%–{corr['high']:.1f}%（中性 {corr['neutral']:.1f}%）"
                      if corr else "")
    peak = max((h["count"] for h in c["histogram"]), default=0) or 1
    hist_html = "".join(
        f'<div>{esc(h["label"])} <span style="display:inline-block;height:14px;'
        f'background:#e8863a;width:{round(h["count"] / peak * 260)}px"></span> {h["count"]} 对</div>'
        for h in c["histogram"])
    peer_html = ""
    if r.get("peer_count"):
        items = []
        for sim, longest, a, b in r["peer_hits"][:20]:
            col = "#e05252" if sim >= HIGH_SIM or longest >= 20 else "#e8863a"
            items.append(f'<div class="issue" style="border-left:6px solid {col}">'
                         f'<div class="head"><b>相似度 {sim:.0%} · 连续相同 {longest} 字</b>'
                         f'<span class="where">{esc(a.section)} 第{a.para + 1}段</span></div>'
                         f'<div class="text">{esc(a.text)}</div>'
                         f'<div class="against">对照 {esc(b.source)} 第{b.para + 1}段：{esc(b.text)}</div>'
                         f'<div class="advice">怎么改：同批次互检最容易被标红，务必换说法或删改。</div></div>')
        peer_html = (f"<h2>同批次互检（同学论文 {r['peer_count']} 份）</h2>"
                     + ("".join(items) or '<div class="issue">✅ 未发现明显重合。</div>'))
    rows = "".join(f"<tr><td>{esc(n)}</td><td>{k}</td><td>{ch}</td></tr>"
                   for n, k, ch in r["structure"])
    fee = r["fee"]
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>ThesisPrecheck 预检报告：{esc(r['name'])}</title>
<style>
body{{font-family:system-ui,"Microsoft YaHei",sans-serif;max-width:900px;margin:2em auto;padding:0 1em;line-height:1.65;color:#222;background:#fafafa}}
.card{{border-radius:14px;padding:20px 24px;margin:14px 0;color:#fff}}
.card .big{{font-size:30px;font-weight:800}}
.card .sub{{opacity:.92;font-size:14px;margin-top:4px}}
.disclaimer{{color:#888;font-size:13px}}
.issue{{background:#fff;border-radius:10px;padding:14px 18px;margin:10px 0;box-shadow:0 1px 4px rgba(0,0,0,.07)}}
.badge{{color:#fff;border-radius:6px;padding:2px 8px;font-size:12px;margin-right:8px}}
.where{{color:#999;font-size:13px;margin-left:10px}}
.text{{margin:8px 0;font-weight:600}}
.against{{color:#666;font-size:14px}}
.advice{{color:#2e7d4f;margin-top:6px}}
table{{border-collapse:collapse;margin:1em 0;background:#fff}}
th,td{{border:1px solid #ddd;padding:.3em .9em}}
.watermark{{position:fixed;right:1em;bottom:1em;color:#999;font-size:.85em;border:1px solid #ddd;padding:.3em .7em;border-radius:6px;background:rgba(255,255,255,.92)}}
@media(prefers-color-scheme:dark){{body{{background:#16181d;color:#e8eaf0}}
.issue,table{{background:#1e2129}}.against{{color:#aab}}th,td{{border-color:#333}}}}
</style></head><body>
<h1>ThesisPrecheck 预检报告</h1>
<p>{esc(r['name'])}</p>
<div class="card" style="background:{colors[c['dup_color']]}">
<div class="big">查重预检：本地估计约 {c['interval']['low']:.1f}%–{c['interval']['high']:.1f}%（中性 {c['interval']['neutral']:.1f}%，{c['dup_level']}）</div>
<div class="sub">宽松 {c['interval']['tiers']['宽松']:.1f}% · 标准 {c['interval']['tiers']['标准']:.1f}% · 严格 {c['interval']['tiers']['严格']:.1f}%<br>
区间基于本地可见重合，官方库仍有不可见来源；非知网结果 · 健康参考约 10%±3{corrected_html}</div></div>
<div class="card" style="background:{colors[c['ai_color']]}">
<div class="big">AI 预检：信号等级 {c['ai_level']}</div>
<div class="sub">非 AIGC 率 · {esc(c['ai_detail'])} · 目标越低越好、别超过 14%</div></div>
<p class="disclaimer">{esc(DISCLAIMER)} 已忽略图表标题/变量名/章节标题等误报 {r.get('ignored_count', 0)} 对。</p>
<h2>问题清单（按风险从高到低）</h2>
{''.join(issues_html)}
<h2>连续重合字数分布</h2>
{hist_html}
{peer_html}
<h2>明细</h2>
<table><tr><th>章节</th><th>句数</th><th>字数</th></tr>{rows}</table>
<p>费用估算（知网个人版）：查重约 ¥{fee['dup']:.1f}，AIGC 约 ¥{fee['aigc']:.1f}，双查约 ¥{fee['total']:.1f}。</p>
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
    ap.add_argument("--peer-dir", default="", help="同批次互检：同学论文文件夹（本地比对）")
    ap.add_argument("--calibration-delta", type=float, default=None,
                    help="实际查重%%减当时本地中性估计%%（本地校准，不上传）")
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
    peer_paths = []
    if args.peer_dir and Path(args.peer_dir).is_dir():
        peer_paths = sorted(q for q in Path(args.peer_dir).iterdir()
                             if q.suffix.lower() in (".docx", ".pdf", ".txt", ".md"))
    options = Options(school_system=args.school_system,
                      calibration_delta=args.calibration_delta,
                      dup_threshold=args.dup_threshold,
                      aigc_threshold=args.aigc_threshold,
                      semantic_model=args.semantic_model)
    result = analyze(Path(args.thesis), ref_paths, options, peer_paths=peer_paths)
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
