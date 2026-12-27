#!/usr/bin/env python3
"""ThesisPrecheck desktop window (tkinter, zero dependencies).

GUI 未在无显示器环境目视验证；逻辑与 precheck.analyze 共用。
"""
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext

from precheck import Options, analyze, render_html, render_markdown


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("ThesisPrecheck — 知网查重前本地免费预检（排雷，非官方结果）")
        self.geometry("900x700")
        self.thesis = tk.StringVar()
        self.refs = []
        self.school_system = tk.StringVar()
        self.dup_threshold = tk.StringVar(value="13")
        self.aigc_threshold = tk.StringVar(value="14")

        tk.Label(self, text="论文文件（.docx/.pdf/.txt/.md）").pack(anchor="w", padx=10, pady=(10, 0))
        row = tk.Frame(self); row.pack(fill="x", padx=10)
        tk.Entry(row, textvariable=self.thesis).pack(side="left", fill="x", expand=True)
        tk.Button(row, text="选择", command=self.pick_thesis).pack(side="left", padx=6)

        tk.Label(self, text="参考文献（可多选，你下载的参考论文）").pack(anchor="w", padx=10, pady=(10, 0))
        row2 = tk.Frame(self); row2.pack(fill="x", padx=10)
        self.ref_label = tk.Label(row2, text="未选择（只查内部重复/引用/信号）")
        self.ref_label.pack(side="left", fill="x", expand=True)
        tk.Button(row2, text="选择", command=self.pick_refs).pack(side="left", padx=6)

        tk.Label(self, text="学校阈值（可选，只做风险提示，不预测官方百分比）").pack(
            anchor="w", padx=10, pady=(10, 0))
        row3 = tk.Frame(self); row3.pack(fill="x", padx=10)
        tk.Label(row3, text="指定系统").pack(side="left")
        tk.Entry(row3, textvariable=self.school_system, width=10).pack(side="left", padx=4)
        tk.Label(row3, text="重复率线 %").pack(side="left")
        tk.Entry(row3, textvariable=self.dup_threshold, width=6).pack(side="left", padx=4)
        tk.Label(row3, text="AIGC 线 %").pack(side="left")
        tk.Entry(row3, textvariable=self.aigc_threshold, width=6).pack(side="left", padx=4)

        self.btn = tk.Button(self, text="开始预检（本地运行，不上传）", command=self.start)
        self.btn.pack(pady=12)
        self.out = scrolledtext.ScrolledText(self, wrap="word")
        self.out.pack(fill="both", expand=True, padx=10, pady=(0, 10))

    def pick_thesis(self):
        p = filedialog.askopenfilename(filetypes=[("论文", "*.docx *.pdf *.txt *.md")])
        if p:
            self.thesis.set(p)

    def pick_refs(self):
        ps = filedialog.askopenfilenames(filetypes=[("参考文献", "*.docx *.pdf *.txt *.md")])
        if ps:
            self.refs = [Path(p) for p in ps]
            self.ref_label.config(text=f"已选 {len(ps)} 份")

    def _options(self):
        def parse(var):
            v = var.get().strip()
            return float(v) if v else None
        return Options(school_system=self.school_system.get().strip(),
                       dup_threshold=parse(self.dup_threshold),
                       aigc_threshold=parse(self.aigc_threshold))

    def start(self):
        if not self.thesis.get():
            messagebox.showwarning("ThesisPrecheck", "先选论文文件")
            return
        try:
            options = self._options()
        except ValueError:
            messagebox.showwarning("ThesisPrecheck", "阈值请填数字，如 30")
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
        except Exception as e:  # surface errors in the window
            text = f"出错：{e}"
        self.after(0, self.show, text)

    def show(self, text):
        self.out.delete("1.0", "end")
        self.out.insert("1.0", text)
        self.btn.config(state="normal", text="开始预检（本地运行，不上传）")


if __name__ == "__main__":
    App().mainloop()
