# ThesisPrecheck — 知网查重前，先免费预检一遍

Free, local pre-check for Chinese theses before paid CNKI/VIP/Wanfang
plagiarism and AIGC checks. Your paper never leaves your computer.
It finds obvious risks first; it does **not** predict official scores.

知网查重按字数收费，改一版查一版就是反复交钱。ThesisPrecheck 在本地
先把明显风险找出来，改干净之后，付费查重只查一次定稿。

## 下载（双击就能用）

到 [Releases](https://github.com/tianzhenyu516-alt/thesis-precheck/releases)
下载对应系统的文件：`ThesisPrecheck.exe`（Windows）、
`ThesisPrecheck-macos`、`ThesisPrecheck-linux`，双击打开，
选论文、选参考文献、点预检。第一次打开 Windows 可能弹“未知发布者”
警告（无代码签名证书），点“更多信息 → 仍要运行”。

> 定位（系统调研结论）：**提交前自查排雷，不是预测知网/维普百分比。**
> 官方壁垒是私有联合比对库、校自建库/同批次互检与不公开的 AIGC 分类器，
> 本地工具拿不到。本地指标命名为「字面重合占比（对自备库）/ 语义疑似 /
> AI 特征信号」，与官方分数不可换算。民间「连续 13 字算抄袭」无官方依据。

## 能做 / 不能做

**能做**
- 内部重复（摘要↔正文、绪论↔结论等）与自备参考文献字面比对
- 语义疑似：抓同义改写（默认零依赖字符 TF-IDF；可选本地 bge 模型）
- 引用与参考文献双向检查：漏引、缺条目、GB/T 7714 格式线索
- AI 特征信号：句长变异、连接词密度、标点/词汇多样性、套话（仅提示）
- 多档 n-gram（8/10/13）敏感性、网络短语手动抽查链接、费用估算
- 目标阈值对照（默认查重率约10%±3为健康区、上限13%，AI率不超过14%；可按学校通知改，只做风险提示）
- Markdown + 单文件 HTML 离线报告

**不能做**
- 不能预测知网/维普/万方重复率或 AIGC 率，不能保证过线
- 不爬知网/维普库、不代查、不抓搜索引擎（只生成手动检索链接）
- 不一键降重/降 AIGC：只指出问题，由你理解后重写（学术诚信边界）

## 模块表

| 模块 | 方法 | 局限 |
|---|---|---|
| 结构识别 | 标题模式识别摘要/绪论/正文/结论/参考文献/致谢/附录；参考文献段不计入内部重复 | 排版混乱时可能误判 |
| 字面比对 | 字符 n-gram 指纹 + 最长公共子串定位 | 只查文内与自备库，无联合比对库 |
| 语义疑似 | 字符 TF-IDF 余弦；可选 sentence-transformers 本地 bge | 精确率有限，只提示不计入重合占比 |
| 引用检查 | [n] 双向核对 + 年份/类型标识线索 | 弱提示，不作造假判定 |
| AI 特征信号 | 可解释风格特征汇总风险段；可选本地分类器接口 | 模板化真人写作会误报，与官方分数不可换算 |
| 费用估算 | 知网个人版 1.5 元/千字符查重、2 元/千字符 AIGC（高校转述口径） | 以官网实时页为准；学校名额优先 |

## 用法

桌面窗口（零依赖，Python 3.9+）：

```bash
python app.py
```

命令行：

```bash
python precheck.py 我的论文.docx --refs 参考文献文件夹/ --out 报告.md --html 报告.html
python precheck.py examples/sample_thesis.txt --refs examples/refs \
  --school-system 知网 --dup-threshold 13 --aigc-threshold 14 \
  --out out/sample-report.md --html out/sample-report.html
```

支持 .docx / .txt / .md（零依赖）；.pdf 需要 `pip install pypdf`。
可选语义模型：装了 sentence-transformers 且模型已在本地时
`--semantic-model BAAI/bge-small-zh-v1.5`（不会自动下载，没装自动降级 TF-IDF）。
可选 AIGC 分类器：环境变量 `THESISPRECHECK_AIGC_MODEL` 指向本地模型路径
且装了 transformers 时启用，否则跳过并在报告中说明。

## 验证方法

```bash
python benchmark.py          # 合成埋雷基准：复制/拆句/改写召回 + 模板化误报
python -m unittest discover -s tests -v
```

benchmark 用固定种子构造已知埋雷样本，测片段召回与模板化真人误报率。
它只证明对已知埋雷的检出能力，不代表与官方结果一致——后者需授权文本实测。

## 建议流程

1. 本工具预检 → 改掉 🔴 字面重合、补引用、处理语义疑似与信号段
2. 免费额度交叉验证（学校名额留给终检；学信网应届免费 1 次；
   免费平台注意上传泄露风险，尽量传改过的版本）
3. 最后用学校指定系统查一次定稿

## 合规定位

本地运行、不上传、不内置受版权保护语料、不抓搜索引擎、不承诺过检、
不卖降重。报告带「预检提示，非官方检测结果」水印声明。

MIT License.
