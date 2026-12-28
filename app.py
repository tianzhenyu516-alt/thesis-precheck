#!/usr/bin/env python3
"""ThesisPrecheck desktop window — modern dark UI, tkinter only, zero deps."""
import json
import threading
import tkinter as tk
import urllib.request
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk

from precheck import Options, analyze, render_html, render_markdown

VERSION = "v0.2.0"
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
        self.school_system = tk.StringVar()
        self.dup_threshold = tk.StringVar(value="13")
        self.aigc_threshold = tk.StringVar(value="14")
        self.update_status = tk.StringVar(value=f"当前版本 {VERSION}")
        self.pages, self.nav_btns = {}, {}
        self._build()
        self.show_page("home")

    # ---------- layout ----------
    def _build(self):
        nav = tk.Frame(self, bg="#0D0F13", width=190)
        nav.pack(side="left", fill="y")
        nav.pack_propagate(False)
        label(nav, "检", 26, True, ACCENT, bg="#0D0F13").pack(pady=(26, 2))
        label(nav, "ThesisPrecheck", 13, True, bg="#0D0F13").pack()
        label(nav, "论文本地预检", 10, color=MUTED, bg="#0D0F13").pack(pady=(2, 24))
        for key, text in [("home", "主页"), ("check", "预检"), ("settings", "设置"), ("about", "关于")]:
            b = tk.Button(nav, text=text, command=lambda k=key: self.show_page(k),
                          relief="flat", bd=0, highlightthickness=0, cursor="hand2", anchor="w",
                          padx=22, pady=11, font=(FONT, 12), bg="#0D0F13", fg=MUTED,
                          activebackground=CARD, activeforeground=FG)
            b.pack(fill="x", padx=12, pady=2)
            self.nav_btns[key] = b
        label(nav, VERSION, 10, color=MUTED, bg="#0D0F13").pack(side="bottom", pady=16)

        self.content = tk.Frame(self, bg=BG)
        self.content.pack(side="left", fill="both", expand=True)
        for key in ("home", "check", "settings", "about"):
            page = tk.Frame(self.content, bg=BG, padx=28, pady=24)
            page.place(relx=0, rely=0, relwidth=1, relheight=1)
            self.pages[key] = page
        self._page_home(self.pages["home"])
        self._page_check(self.pages["check"])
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

        self.btn = button(page, "开始预检（本地运行，不上传）", self.start, primary=True)
        self.btn.pack(anchor="w", pady=14)
        c3 = card(page, "报告")
        c3.pack(fill="both", expand=True, pady=6)
        self.out = scrolledtext.ScrolledText(c3, wrap="word", relief="flat", bd=0, highlightthickness=0,
                                             bg="#0D0F13", fg=FG, insertbackground=FG,
                                             font=(FONT, 11))
        self.out.pack(fill="both", expand=True)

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
                       aigc_threshold=parse(self.aigc_threshold))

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
            result = analyze(Path(self.thesis.get()), self.refs, options)
            md_path = Path.home() / "ThesisPrecheck报告.md"
            html_path = Path.home() / "ThesisPrecheck报告.html"
            md_path.write_text(render_markdown(result), encoding="utf-8")
            html_path.write_text(render_html(result), encoding="utf-8")
            text = (render_markdown(result)
                    + f"\n\nMarkdown 报告：{md_path}\nHTML 报告：{html_path}")
        except Exception as e:
            text = f"出错：{e}"
        self.after(0, self.show, text)

    def show(self, text):
        self.out.delete("1.0", "end")
        self.out.insert("1.0", text)
        self.btn.config(state="normal", text="开始预检（本地运行，不上传）")


if __name__ == "__main__":
    App().mainloop()
