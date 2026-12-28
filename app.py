#!/usr/bin/env python3
"""ThesisPrecheck desktop window — modern dark UI, tkinter only, zero deps."""
import json
import threading
import tkinter as tk
import urllib.request
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk

from precheck import Options, analyze, render_html, render_markdown, summary_cards

VERSION = "v0.3.0"
REPO = "tianzhenyu516-alt/thesis-precheck"
BG, CARD, CARD2 = "#111318", "#1B1E26", "#232733"
FG, MUTED, ACCENT = "#F2F4F8", "#9AA3B2", "#FF7A59"
FONT = "Microsoft YaHei UI"


def label(parent, text, size=11, bold=False, color=FG, **kw):
    return tk.Label(parent, text=text, bg=kw.pop("bg", parent.cget("bg")),
                    fg=color, font=(FONT, size, "bold" if bold else "normal"), **kw)


def button(parent, text, command, primary=False, **kw):
    return tk.Button(parent, text=text, command=command, relief="flat", bd=0, highlightthickness=0,
                     cursor="hand2", padx=16, pady=8, font=(FONT, 11, "bold" if primary else "normal"),
                     bg=ACCENT if primary else CARD2, fg="#16181D" if primary else FG,
                     activebackground=ACCENT if primary else "#2C3140",
                     activeforeground="#16181D" if primary else FG, **kw)


def entry(parent, var, width=None, show=""):
    e = tk.Entry(parent, textvariable=var, show=show, relief="flat", bd=0, highlightthickness=0,
                 bg="#0D0F13", fg=FG, insertbackground=FG, font=(FONT, 11))
    if width:
        e.config(width=width)
    return e


def card(parent, title=None):
    c = tk.Frame(parent, bg=CARD, padx=18, pady=16,
                 highlightbackground="#262B38", highlightthickness=1)
    if title:
        label(c, title, 12, True).pack(anchor="w", pady=(0, 10))
    return c


def check_update(parent, status_var):
    status_var.set("正在检查更新…")

    def work():
        try:
            req = urllib.request.Request(
                f"https://api.github.com/repos/{REPO}/releases/latest",
                headers={"Accept": "application/vnd.github+json", "User-Agent": "ThesisPrecheck"})
            with urllib.request.urlopen(req, timeout=8) as r:
                data = json.load(r)
            tag = data.get("tag_name", "")
            url = data.get("html_url", f"https://github.com/{REPO}/releases")
            if tag and tag != VERSION:
                parent.after(0, lambda: (status_var.set(f"有新版本 {tag}（当前 {VERSION}）"),
                                         messagebox.askyesno("检查更新", f"发现新版本 {tag}，打开下载页？")
                                         and webbrowser.open(url)))
            else:
                parent.after(0, lambda: status_var.set(f"已是最新版本 {VERSION}"))
        except Exception:
            parent.after(0, lambda: status_var.set("检查失败：无网络或 GitHub 暂时不可达，不影响使用"))

    threading.Thread(target=work, daemon=True).start()


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"ThesisPrecheck {VERSION} — 论文预检")
        self.geometry("1040x720")
        self.minsize(900, 600)
        self.configure(bg=BG)
        self.thesis = tk.StringVar()
        self.refs = []
        self.peer_paths = []
        self.last_neutral = None
        self.config = self._load_config()
        self.school_system = tk.StringVar()
        self.dup_threshold = tk.StringVar(value="13")
        self.aigc_threshold = tk.StringVar(value="14")
        self.update_status = tk.StringVar(value=f"当前版本 {VERSION}")
        self.actual_dup = tk.StringVar(value=str(self.config.get("actual_dup", "")))
        self.local_dup = tk.StringVar(value=str(self.config.get("local_dup", "")))
        self.calib_status = tk.StringVar(value=self._calib_text())
        self.pages, self.nav_btns = {}, {}
        self._build()
        self.show_page("home")

    def _config_path(self):
        return Path.home() / ".thesisprecheck.json"

    def _load_config(self):
        try:
            return json.loads(self._config_path().read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _calib_delta(self):
        d = self.config.get("calibration_delta")
        return float(d) if isinstance(d, (int, float)) else None

    def _calib_text(self):
        d = self._calib_delta()
        if d is None:
            return "未校准。正式查重后把实际结果填回来，下次报告会显示修正区间（只存本地，不上传）。"
        return f"已校准：实际比本地估计 {d:+.1f} 个百分点，报告卡片会显示修正区间（只存本地）。"

    def save_calibration(self):
        try:
            actual = float(self.actual_dup.get())
            local = float(self.local_dup.get()) if self.local_dup.get().strip() else self.last_neutral
            if local is None:
                raise ValueError
        except (ValueError, TypeError):
            messagebox.showwarning("ThesisPrecheck", "填实际查重率%，并先跑一次预检或填当时本地估计%", parent=self)
            return
        self.config.update({"actual_dup": actual, "local_dup": local,
                            "calibration_delta": round(actual - local, 2)})
        try:
            self._config_path().write_text(json.dumps(self.config, ensure_ascii=False), encoding="utf-8")
        except Exception as e:
            messagebox.showwarning("ThesisPrecheck", f"保存失败：{e}", parent=self)
            return
        self.calib_status.set(self._calib_text())
        messagebox.showinfo("ThesisPrecheck", "已保存到本地，下次预检报告显示修正区间。", parent=self)

    # ---------- layout ----------
    def _build(self):
        nav = tk.Frame(self, bg="#0D0F13", width=190)
        nav.pack(side="left", fill="y")
        nav.pack_propagate(False)
        label(nav, "检", 26, True, ACCENT, bg="#0D0F13").pack(pady=(26, 2))
        label(nav, "ThesisPrecheck", 13, True, bg="#0D0F13").pack()
        label(nav, "论文本地预检", 10, color=MUTED, bg="#0D0F13").pack(pady=(2, 24))
        for key, text in [("home", "主页"), ("check", "预检"), ("report", "报告"), ("settings", "设置"), ("about", "关于")]:
            b = tk.Button(nav, text=text, command=lambda k=key: self.show_page(k),
                          relief="flat", bd=0, highlightthickness=0, cursor="hand2", anchor="w",
                          padx=22, pady=11, font=(FONT, 12), bg="#0D0F13", fg=MUTED,
                          activebackground=CARD, activeforeground=FG)
            b.pack(fill="x", padx=12, pady=2)
            self.nav_btns[key] = b
        label(nav, VERSION, 10, color=MUTED, bg="#0D0F13").pack(side="bottom", pady=16)

        self.content = tk.Frame(self, bg=BG)
        self.content.pack(side="left", fill="both", expand=True)
        for key in ("home", "check", "report", "settings", "about"):
            page = tk.Frame(self.content, bg=BG, padx=28, pady=24)
            page.place(relx=0, rely=0, relwidth=1, relheight=1)
            self.pages[key] = page
        self._page_home(self.pages["home"])
        self._page_check(self.pages["check"])
        self._page_report(self.pages["report"])
        self._page_settings(self.pages["settings"])
        self._page_about(self.pages["about"])

    def show_page(self, key):
        self.pages[key].tkraise()
        for k, b in self.nav_btns.items():
            b.config(bg=CARD if k == key else "#0D0F13",
                     fg=ACCENT if k == key else MUTED)

    def _header(self, page, title, sub):
        label(page, title, 20, True).pack(anchor="w")
        label(page, sub, 11, color=MUTED).pack(anchor="w", pady=(4, 18))

    # ---------- pages ----------
    def _page_home(self, page):
        self._header(page, "知网查重前，先免费预检一遍",
                     "本地运行，论文不上传。查内部重复、与自备文献撞句、引用缺口和 AI 味信号。")
        c = card(page, "它能帮你做什么")
        c.pack(fill="x", pady=6)
        for t in ("内部重复：摘要、绪论、结论之间整句重复一眼揪出",
                  "文献比对：和你下载的参考文献逐句比对",
                  "引用检查：漏引、缺条目、格式异常提醒",
                  "费用估算：正式查重前心里有数，少花冤枉钱"):
            label(c, "·  " + t, 11, color=MUTED, bg=CARD).pack(anchor="w", pady=3)
        c2 = card(page, "说清楚的边界")
        c2.pack(fill="x", pady=6)
        label(c2, "这是提交前自查排雷，不能预测知网/维普的官方百分比。\n健康参考：重复率约 10%（±3）为健康，AI 率越低越好、别超过 14%。",
              11, color=MUTED, bg=CARD, justify="left").pack(anchor="w")
        button(page, "开始预检 →", lambda: self.show_page("check"), primary=True).pack(anchor="w", pady=16)

    def _page_check(self, page):
        self._header(page, "预检", "选论文，可选参考文献，点开始。报告自动保存到用户目录。")
        c = card(page, "论文文件")
        c.pack(fill="x", pady=6)
        row = tk.Frame(c, bg=CARD); row.pack(fill="x")
        entry(row, self.thesis).pack(side="left", fill="x", expand=True, ipady=7)
        button(row, "选择文件", self.pick_thesis, primary=True).pack(side="left", padx=(10, 0))
        self.thesis_label = label(c, "未选择文件（支持 .docx / .pdf / .txt / .md）",
                                  10, color=MUTED, bg=CARD)
        self.thesis_label.pack(anchor="w", pady=(8, 0))

        c2 = card(page, "参考文献（可选）")
        c2.pack(fill="x", pady=6)
        row2 = tk.Frame(c2, bg=CARD); row2.pack(fill="x")
        self.ref_label = label(row2, "未选择（只查内部重复 / 引用 / 信号）", 11, color=MUTED, bg=CARD)
        self.ref_label.pack(side="left", fill="x", expand=True)
        button(row2, "选择文件", self.pick_refs).pack(side="left", padx=(10, 0))

        c3 = card(page, "同批次互检（可选）")
        c3.pack(fill="x", pady=6)
        row3 = tk.Frame(c3, bg=CARD); row3.pack(fill="x")
        self.peer_label = label(row3, "未导入（同学自愿交换、本地比对，不上传）", 11, color=MUTED, bg=CARD)
        self.peer_label.pack(side="left", fill="x", expand=True)
        button(row3, "导入同学论文文件夹", self.pick_peers).pack(side="left", padx=(10, 0))

        self.btn = button(page, "开始预检（本地运行，不上传）", self.start, primary=True)
        self.btn.pack(anchor="w", pady=14)
        self.status = label(page, "预检完成后自动打开「报告」页；Markdown/HTML 报告同时保存到用户目录。",
                            11, color=MUTED)
        self.status.pack(anchor="w", pady=8)

    # ---------- 报告页 ----------
    def _page_report(self, page):
        self._header(page, "报告", "先看两张大卡片，再按红色 → 橙色 → 黄色顺序改。")
        wrap = tk.Frame(page, bg=BG)
        wrap.pack(fill="both", expand=True)
        canvas = tk.Canvas(wrap, bg=BG, highlightthickness=0)
        bar = ttk.Scrollbar(wrap, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        self.report_body = tk.Frame(canvas, bg=BG)
        win = canvas.create_window((0, 0), window=self.report_body, anchor="nw")
        self.report_body.bind("<Configure>",
                              lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfig(win, width=e.width))
        canvas.bind_all("<MouseWheel>",
                        lambda e: canvas.yview_scroll(int(-e.delta / 120), "units"))
        label(self.report_body, "还没跑预检。去「预检」页选论文，点开始。",
              12, color=MUTED).pack(anchor="w", pady=20)

    def show_report(self, result, md_path=None, html_path=None):
        for w in self.report_body.winfo_children():
            w.destroy()
        c = summary_cards(result)
        colors = {"green": "#2E9E5B", "amber": "#D98E2B", "red": "#D64545"}
        level_colors = {"高": "#D64545", "中": "#E8863A", "低": "#C9A227"}
        body = self.report_body
        card1 = tk.Frame(body, bg=colors[c["dup_color"]], padx=22, pady=18)
        card1.pack(fill="x", pady=(0, 12))
        iv = c["interval"]
        self.last_neutral = round(iv["neutral"], 1)
        if not self.local_dup.get().strip():
            self.local_dup.set(str(self.last_neutral))
        label(card1, f"查重预检：约 {iv['low']:.1f}%–{iv['high']:.1f}%（中性 {iv['neutral']:.1f}%，{c['dup_level']}）",
              20, True, "#FFFFFF", bg=colors[c["dup_color"]]).pack(anchor="w")
        label(card1, f"宽松 {iv['tiers']['宽松']:.1f}% · 标准 {iv['tiers']['标准']:.1f}% · 严格 {iv['tiers']['严格']:.1f}%",
              11, color="#FFFFFF", bg=colors[c["dup_color"]]).pack(anchor="w", pady=(4, 0))
        label(card1, "区间基于本地可见重合，官方库仍有不可见来源；非知网结果 · 健康参考约 10%±3",
              10, color="#FFFFFF", bg=colors[c["dup_color"]]).pack(anchor="w", pady=(2, 0))
        if iv["corrected"]:
            corr = iv["corrected"]
            label(card1, f"按你回填的实际结果修正（{corr['delta']:+.1f} 个百分点）："
                         f"约 {corr['low']:.1f}%–{corr['high']:.1f}%（中性 {corr['neutral']:.1f}%）",
                  11, True, "#FFFFFF", bg=colors[c["dup_color"]]).pack(anchor="w", pady=(4, 0))
        card2 = tk.Frame(body, bg=colors[c["ai_color"]], padx=22, pady=18)
        card2.pack(fill="x", pady=(0, 12))
        label(card2, f"AI 预检：信号等级 {c['ai_level']}",
              22, True, "#FFFFFF", bg=colors[c["ai_color"]]).pack(anchor="w")
        label(card2, f"非 AIGC 率 · {c['ai_detail']} · 目标越低越好、别超过 14%",
              11, color="#FFFFFF", bg=colors[c["ai_color"]]).pack(anchor="w", pady=(4, 0))
        label(body, f"本地预检非官方结果，不等于知网/维普。已忽略图表标题/变量名/章节标题等误报 "
                    f"{result.get('ignored_count', 0)} 对。",
              10, color=MUTED).pack(anchor="w", pady=(0, 14))
        if not c["issues"]:
            label(body, "✅ 没发现明显问题。", 13, True).pack(anchor="w")
        for i, it in enumerate(c["issues"][:40], 1):
            col = level_colors[it["level"]]
            row = tk.Frame(body, bg=CARD, padx=16, pady=12,
                           highlightbackground=col, highlightthickness=2)
            row.pack(fill="x", pady=5)
            head = tk.Frame(row, bg=CARD); head.pack(fill="x")
            tk.Label(head, text=f" {it['level']}风险 ", bg=col, fg="#FFFFFF",
                     font=(FONT, 10, "bold")).pack(side="left")
            label(head, f"  {i}. {it['kind']}  {it['sim_text']}   {it['where']}",
                  11, True, bg=CARD).pack(side="left")
            label(row, it["text"], 11, bg=CARD, wraplength=660, justify="left").pack(anchor="w", pady=(8, 0))
            if it["against"]:
                label(row, it["against"], 10, color=MUTED, bg=CARD,
                      wraplength=660, justify="left").pack(anchor="w", pady=(4, 0))
            label(row, "怎么改：" + it["advice"], 11, color="#7CFC9A", bg=CARD,
                  wraplength=660, justify="left").pack(anchor="w", pady=(6, 0))
        label(body, "连续重合字数分布", 14, True).pack(anchor="w", pady=(16, 8))
        peak = max((h["count"] for h in c["histogram"]), default=0) or 1
        for h in c["histogram"]:
            row = tk.Frame(body, bg=BG); row.pack(fill="x", pady=2)
            label(row, h["label"], 11, color=MUTED).pack(side="left")
            bar = tk.Frame(row, bg="#E8863A", height=14, width=max(2, round(h["count"] / peak * 300)))
            bar.pack(side="left", padx=10); bar.pack_propagate(False)
            label(row, f"{h['count']} 对", 11).pack(side="left")
        if result.get("peer_count"):
            label(body, f"同批次互检（同学论文 {result['peer_count']} 份）", 14, True).pack(anchor="w", pady=(16, 8))
            if not result["peer_hits"]:
                label(body, "✅ 与导入的同学论文未发现明显重合。", 12).pack(anchor="w")
            for sim, longest, a, b in result["peer_hits"][:20]:
                col = "#D64545" if sim >= 0.5 or longest >= 20 else "#E8863A"
                row = tk.Frame(body, bg=CARD, padx=16, pady=12, highlightbackground=col, highlightthickness=2)
                row.pack(fill="x", pady=5)
                label(row, f"相似度 {sim:.0%} · 连续相同 {longest} 字   {a.section} 第{a.para + 1}段",
                      11, True, bg=CARD).pack(anchor="w")
                label(row, a.text, 11, bg=CARD, wraplength=660, justify="left").pack(anchor="w", pady=(8, 0))
                label(row, f"对照 {b.source} 第{b.para + 1}段：{b.text}", 10, color=MUTED, bg=CARD,
                      wraplength=660, justify="left").pack(anchor="w", pady=(4, 0))
                label(row, "怎么改：同批次互检最容易被标红，务必换说法或删改。", 11,
                      color="#7CFC9A", bg=CARD).pack(anchor="w", pady=(6, 0))
        if md_path:
            label(body, f"报告文件：{md_path} / {html_path}", 10, color=MUTED).pack(anchor="w", pady=14)
        self.btn.config(state="normal", text="开始预检（本地运行，不上传）")
        self.status.config(text="预检完成，已打开报告页。", fg=MUTED)
        self.show_page("report")


    def _page_settings(self, page):
        self._header(page, "设置", "学校阈值只做风险提示，不预测官方百分比。")
        c = card(page, "学校阈值")
        c.pack(fill="x", pady=6)
        for text, var in [("指定系统（如 知网 / 维普）", self.school_system),
                          ("重复率线 %", self.dup_threshold),
                          ("AIGC 线 %", self.aigc_threshold)]:
            row = tk.Frame(c, bg=CARD); row.pack(fill="x", pady=6)
            label(row, text, 11, bg=CARD).pack(side="left")
            entry(row, var, width=18).pack(side="right", ipady=6)
        c2 = card(page, "我的实际查重结果（校准）")
        c2.pack(fill="x", pady=6)
        for text, var in [("实际查重率 %（知网/维普查完填）", self.actual_dup),
                          ("当时本地中性估计 %", self.local_dup)]:
            row = tk.Frame(c2, bg=CARD); row.pack(fill="x", pady=6)
            label(row, text, 11, bg=CARD).pack(side="left")
            entry(row, var, width=18).pack(side="right", ipady=6)
        button(c2, "保存校准（只存本地）", self.save_calibration, primary=True).pack(anchor="w", pady=(8, 4))
        tk.Label(c2, textvariable=self.calib_status, bg=CARD, fg=MUTED, font=(FONT, 10),
                 wraplength=640, justify="left").pack(anchor="w")
        label(page, "默认：重复率线 13%（健康区 7%–13%），AI 线 14%。学校通知另有线就改这里。",
              10, color=MUTED).pack(anchor="w", pady=10)

    def _page_about(self, page):
        self._header(page, "关于", "ThesisPrecheck — 本地论文预检，论文不离开你的电脑。")
        c = card(page, "版本")
        c.pack(fill="x", pady=6)
        label(c, f"当前版本：{VERSION}", 12, bg=CARD).pack(anchor="w")
        label(c, f"开源仓库：github.com/{REPO}", 11, color=MUTED, bg=CARD).pack(anchor="w", pady=(6, 12))
        button(c, "检查更新", lambda: check_update(self, self.update_status), primary=True).pack(anchor="w")
        label(c, "", 11, color=MUTED, bg=CARD).pack(anchor="w", pady=(10, 0))
        # status label bound to var
        tk.Label(c, textvariable=self.update_status, bg=CARD, fg=MUTED,
                 font=(FONT, 11)).pack(anchor="w")
        c2 = card(page, "路线图")
        c2.pack(fill="x", pady=6)
        label(c2, "内置迷你比对库（公共语料）是下个大版本的核心，正在准备；\n"
                  "本版先用区间估计 + 同批次互检 + 实际结果校准缩小差距。\n"
                  "校准数据只存你电脑本地，不上传、不汇总。",
              11, color=MUTED, bg=CARD, justify="left").pack(anchor="w")

    # ---------- actions ----------
    def _initial_dir(self):
        for p in (Path.home() / "Desktop", Path.home() / "Documents", Path.home()):
            if p.exists():
                return str(p)
        return str(Path.home())

    def pick_thesis(self):
        p = filedialog.askopenfilename(
            parent=self, title="选择论文文件", initialdir=self._initial_dir(),
            filetypes=[("论文文件", "*.docx *.pdf *.txt *.md"), ("全部文件", "*.*")])
        if p:
            self.thesis.set(p)
            self.thesis_label.config(text="已选：" + p, fg=ACCENT)

    def pick_peers(self):
        d = filedialog.askdirectory(parent=self, title="选择同学论文文件夹", initialdir=self._initial_dir())
        if d:
            self.peer_paths = sorted(q for q in Path(d).iterdir()
                                      if q.suffix.lower() in (".docx", ".pdf", ".txt", ".md"))
            self.peer_label.config(text=f"已导入 {len(self.peer_paths)} 份同学论文（{Path(d).name}）")

    def pick_refs(self):
        ps = filedialog.askopenfilenames(
            parent=self, title="选择参考文献（可多选）", initialdir=self._initial_dir(),
            filetypes=[("参考文献", "*.docx *.pdf *.txt *.md"), ("全部文件", "*.*")])
        if ps:
            self.refs = [Path(p) for p in ps]
            self.ref_label.config(text=f"已选 {len(ps)} 份：" + "、".join(Path(p).name for p in ps))

    def _make_options(self):
        def parse(var):
            v = var.get().strip()
            return float(v) if v else None
        return Options(school_system=self.school_system.get().strip(),
                       dup_threshold=parse(self.dup_threshold),
                       aigc_threshold=parse(self.aigc_threshold),
                       calibration_delta=self._calib_delta())

    def start(self):
        if not self.thesis.get():
            messagebox.showwarning("ThesisPrecheck", "先选论文文件", parent=self)
            return
        try:
            options = self._make_options()
        except ValueError:
            messagebox.showwarning("ThesisPrecheck", "阈值请填数字，如 30", parent=self)
            return
        self.btn.config(state="disabled", text="预检中…")
        threading.Thread(target=self.work, args=(options,), daemon=True).start()

    def work(self, options):
        try:
            result = analyze(Path(self.thesis.get()), self.refs, options, peer_paths=self.peer_paths)
            md_path = Path.home() / "ThesisPrecheck报告.md"
            html_path = Path.home() / "ThesisPrecheck报告.html"
            md_path.write_text(render_markdown(result), encoding="utf-8")
            html_path.write_text(render_html(result), encoding="utf-8")
            self.after(0, self.show_report, result, md_path, html_path)
        except Exception as e:
            self.after(0, self.show_error, str(e))

    def show_error(self, msg):
        self.status.config(text="出错：" + msg, fg="#E05252")
        self.btn.config(state="normal", text="开始预检（本地运行，不上传）")


if __name__ == "__main__":
    App().mainloop()
