import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from precheck import (Options, aigc_signals, analyze, citation_check,  # noqa: E402
                      compare, fee_estimate, ngram_sensitivity,
                      optional_aigc_classifier, render_html, run,
                      search_links, semantic_hints, split_sentences,
                      structure_summary)
from benchmark import run_benchmark  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


class TestLiteral(unittest.TestCase):
    def test_internal_duplicate_found(self):
        text = ("智能灌溉系统能够根据土壤含水量自动控制水泵的启停，从而实现节水灌溉的目标。\n\n"
                "中间段落讲了别的内容，传感器采集温度和湿度数据并上传到服务器。\n\n"
                "智能灌溉系统能够根据土壤含水量自动控制水泵的启停，从而实现节水灌溉的目标。")
        hits = compare(split_sentences(text), split_sentences(text), internal=True)
        self.assertTrue(hits)
        self.assertGreaterEqual(hits[0][0], 0.9)

    def test_sample_report(self):
        report = run(ROOT / "examples/sample_thesis.txt",
                     [ROOT / "examples/refs/ref1.txt"])
        self.assertIn("高风险句", report)
        self.assertIn("内部重复", report)
        self.assertIn("ref1.txt", report)
        self.assertIn("不等于知网", report)
        self.assertNotIn("预测重复率", report.replace("不能预测", "").replace("不预测", ""))


class TestStructure(unittest.TestCase):
    TEXT = ("摘要：本文研究智能灌溉系统的设计与实现方法问题。\n\n"
            "第一章 绪论\n灌溉自动化是农业现代化的重要组成部分之一。\n\n"
            "第二章 设计\n系统由传感器和控制器两部分共同组成。\n\n"
            "结论\n系统达到了预期的设计目标和节水效果。\n\n"
            "参考文献\n[1] 张伟. 智能灌溉综述[J]. 农业工程学报, 2023.\n\n"
            "致谢\n感谢指导老师的帮助和同学们的支持鼓励。")

    def test_sections_detected(self):
        sents = split_sentences(self.TEXT, structured=True)
        names = [name for name, _, _ in structure_summary(sents)]
        for expected in ("摘要", "绪论", "正文", "结论", "致谢"):
            self.assertIn(expected, names)

    def test_ref_section_excluded_from_internal(self):
        # 参考文献条目与正文句子相同也不应报内部重复
        text = ("张伟智能灌溉技术综述农业工程学报的研究成果显著。\n\n"
                "参考文献\n[1] 张伟智能灌溉技术综述农业工程学报的研究成果显著。")
        result = analyze_text(text)
        self.assertEqual(result["internal"], [])


def analyze_text(text, refs=(), options=None):
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False,
                                     encoding="utf-8") as f:
        f.write(text)
        path = Path(f.name)
    try:
        return analyze(path, list(refs), options)
    finally:
        path.unlink(missing_ok=True)


class TestCitation(unittest.TestCase):
    def test_bidirectional_and_anomaly(self):
        text = ("已有研究表明滴灌节水效果明显[1]，也有工作讨论了传感器标定[3-4]。\n\n"
                "参考文献\n"
                "[1] 张伟. 滴灌技术综述[J]. 农业工程学报, 2023, 39(5): 1-10.\n"
                "[2] 王强. 物联网传感器网络研究. 某出版社.\n"
                "[4] 李娜. 土壤湿度监测方法[D]. 某大学, 2022.")
        sents = split_sentences(text, structured=True)
        cit = citation_check(text, sents)
        self.assertEqual(cit["uncited"], [2])
        self.assertEqual(cit["missing"], [3])
        self.assertEqual([n for n, _, _ in cit["anomalies"]], [2])

    def test_sample_citation_findings(self):
        result = analyze(ROOT / "examples/sample_thesis.txt",
                         [ROOT / "examples/refs/ref1.txt"])
        self.assertEqual(result["citation"]["uncited"], [2])
        self.assertEqual(result["citation"]["missing"], [3])


class TestNgramSemanticFee(unittest.TestCase):
    def test_ngram_sensitivity_monotonic(self):
        text = ("智能灌溉系统能够根据土壤含水量自动控制水泵的启停实现节水目标。\n\n"
                "完全不同的另一段内容讲述传感器标定与误差分析的方法。\n\n"
                "智能灌溉系统能够根据土壤含水量自动控制水泵的启停实现节水目标。")
        sents = split_sentences(text, structured=True)
        stats = ngram_sensitivity(sents, [])
        self.assertEqual([d["k"] for d in stats], [8, 10, 13])
        ratios = [d["ratio"] for d in stats]
        self.assertEqual(ratios, sorted(ratios, reverse=True))
        self.assertGreater(ratios[0], 0)

    def test_semantic_paraphrase_hint(self):
        thesis = split_sentences(
            "与漫灌不同，滴灌把水送到作物根部附近，蒸发和深层渗漏造成的水量损失因此大幅降低。",
            structured=True)
        refs = split_sentences(
            "滴灌技术将水直接输送到作物根系区域，与漫灌相比可以显著减少蒸发和深层渗漏损失。",
            source="ref.txt")
        hits, note = semantic_hints(thesis, refs, [])
        self.assertTrue(hits)
        self.assertIn("TF-IDF", note)

    def test_semantic_model_missing_falls_back(self):
        thesis = split_sentences("滴灌把水送到作物根部附近，减少蒸发损失效果明显。",
                                 structured=True)
        refs = split_sentences("滴灌技术将水输送到作物根系区域，减少蒸发和渗漏损失。",
                               source="ref.txt")
        hits, note = semantic_hints(thesis, refs, [], model_name="no-such-model-xyz")
        self.assertIn("降级", note)

    def test_fee_estimate(self):
        fee = fee_estimate(15000)
        self.assertEqual(fee["units"], 15)
        self.assertAlmostEqual(fee["dup"], 22.5)
        self.assertAlmostEqual(fee["aigc"], 30.0)
        self.assertEqual(fee_estimate(15001)["units"], 16)

    def test_search_links(self):
        baidu, bing = search_links("智能灌溉系统能够根据土壤含水量自动控制水泵的启停。")
        self.assertIn("baidu.com", baidu)
        self.assertIn("bing.com", bing)
        self.assertIn("%22", baidu)  # 精确短语引号已编码


class TestAigcSignals(unittest.TestCase):
    def test_template_para_flagged(self):
        text = ("首先，本文介绍了系统的总体设计方案。其次，本文分析了各个模块的功能划分。"
                "再次，本文说明了硬件电路的连接方式。最后，本文总结了软件流程的执行步骤。")
        result = aigc_signals(split_sentences(text, structured=True))
        self.assertIn(result["paras"][0]["level"], ("高", "中"))
        self.assertTrue(result["paras"][0]["reasons"])

    def test_classifier_interface_skips_without_env(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            note = optional_aigc_classifier(split_sentences("测试文本内容足够长的一句话。"))
        self.assertIn("未启用", note)

    def test_classifier_interface_skips_when_unavailable(self):
        with mock.patch.dict(os.environ,
                             {"THESISPRECHECK_AIGC_MODEL": "/nonexistent/model"}):
            note = optional_aigc_classifier(split_sentences("测试文本内容足够长的一句话。"))
        self.assertIn("跳过", note)


class TestReportAndBenchmark(unittest.TestCase):
    def test_threshold_and_html(self):
        options = Options(school_system="知网", dup_threshold=30, aigc_threshold=30)
        result = analyze(ROOT / "examples/sample_thesis.txt",
                         [ROOT / "examples/refs/ref1.txt"], options)
        html = render_html(result)
        self.assertIn("非官方检测结果", html)
        self.assertIn("<table>", html)
        from precheck import render_markdown
        md = render_markdown(result)
        self.assertIn("学校指定系统：知网", md)
        self.assertIn("13 字", md)
        self.assertIn("无知网官方依据", md)
        self.assertIn("误报声明", md)
        self.assertIn("费用估算", md)
        self.assertIn("baidu.com", md)

    def test_benchmark_metrics(self):
        r = run_benchmark()
        self.assertGreaterEqual(r["verbatim_recall"], 0.8)
        self.assertGreaterEqual(r["split_recall"], 0.8)
        self.assertGreaterEqual(r["paraphrase_recall"], 0.5)
        # 模板化真人误报应显著高于普通真人（信号的已知局限）
        self.assertGreater(r["template_fp"], r["clean_fp"])


if __name__ == "__main__":
    unittest.main()


class TestNoiseAndSplitting(unittest.TestCase):
    def test_decimal_and_thousands_not_split(self):
        text = ("样本企业平均技术效率为0.617，覆盖6,011家上市公司进行分析。"
                "仪器仪表制造业效率最高（0.823），软件业次之。")
        sents = split_sentences(text)
        self.assertEqual(len(sents), 2)
        self.assertIn("0.617", sents[0].text)
        self.assertIn("6,011", sents[0].text)

    def test_caption_variable_heading_ignored(self):
        text = ("图 7 Bootstrap稳健性检验分布\n\n"
                "图 7 Bootstrap稳健性检验分布\n\n"
                "Ln TotalAssets\n\nLn Total Assets\n\n"
                "（七）Bootstrap稳健性检验\n\n（七）Bootstrap稳健性检验\n\n"
                "智能灌溉系统能够根据土壤含水量自动控制水泵的启停实现节水目标。\n\n"
                "智能灌溉系统能够根据土壤含水量自动控制水泵的启停实现节水目标。")
        result = analyze_text(text)
        self.assertGreaterEqual(result["ignored_count"], 1)
        for _, _, a, b in result["internal"]:
            self.assertNotIn("图 7", a.text)
            self.assertNotIn("TotalAssets", a.text)
        self.assertTrue(result["internal"])  # 真重复仍报

    def test_summary_cards_and_issues_sorted(self):
        from precheck import summary_cards
        result = analyze(ROOT / "examples/sample_thesis.txt",
                         [ROOT / "examples/refs/ref1.txt"])
        c = summary_cards(result)
        self.assertIn(c["dup_color"], ("green", "amber", "red"))
        self.assertIn(c["ai_level"], ("低", "中", "高"))
        self.assertTrue(c["issues"])
        self.assertEqual(c["issues"][0]["level"], "高")
        self.assertIn("怎么改", render_html(result))


class TestV030(unittest.TestCase):
    def test_interval_tiers_and_histogram(self):
        from precheck import dup_interval, overlap_histogram, summary_cards
        result = analyze(ROOT / "examples/sample_thesis.txt",
                         [ROOT / "examples/refs/ref1.txt"])
        iv = dup_interval(result)
        self.assertLessEqual(iv["low"], iv["neutral"])
        self.assertLessEqual(iv["neutral"], iv["high"])
        self.assertEqual(set(iv["tiers"]), {"宽松", "标准", "严格"})
        hist = overlap_histogram(result)
        self.assertEqual(len(hist), 5)
        self.assertGreater(sum(h["count"] for h in hist), 0)
        md = __import__("precheck").render_markdown(result)
        self.assertIn("本地估计约", md)
        self.assertIn("连续重合字数分布", md)
        self.assertIn("官方库仍有", md)

    def test_denominator_excludes_ack_appendix_toc(self):
        text = ("目录\n第一章 绪论 ........ 1\n第二章 设计 ........ 5\n\n"
                "摘要：本文研究智能灌溉系统的设计与实现方法问题。\n\n"
                "第一章 绪论\n灌溉自动化是农业现代化的重要组成部分之一，值得深入研究。\n\n"
                "参考文献\n[1] 张伟. 智能灌溉综述[J]. 农业工程学报, 2023.\n\n"
                "致谢\n感谢指导老师的帮助和同学们的支持鼓励与陪伴。\n\n"
                "附录\n附录里放的是完整的源代码和测试数据记录表格。")
        result = analyze_text(text)
        sections = {s.section for s in result["body"]}
        self.assertTrue(sections <= {"摘要", "绪论", "正文", "结论"})
        self.assertIn("摘要", sections)

    def test_short_sentence_included(self):
        sents = split_sentences("滴灌节水效果非常明显。")
        self.assertEqual(len(sents), 1)  # 9字，MIN_SENTENCE=8 后进比对

    def test_peer_check_and_calibration(self):
        import tempfile
        peer_text = "智能灌溉系统能够根据土壤含水量自动控制水泵的启停，从而实现节水灌溉的目标。"
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False,
                                         encoding="utf-8") as f:
            f.write(peer_text); peer = Path(f.name)
        try:
            result = analyze(ROOT / "examples/sample_thesis.txt", [],
                             Options(calibration_delta=3.0), peer_paths=[peer])
        finally:
            peer.unlink(missing_ok=True)
        self.assertEqual(result["peer_count"], 1)
        self.assertTrue(result["peer_hits"])
        from precheck import dup_interval, render_markdown
        iv = dup_interval(result)
        self.assertAlmostEqual(iv["corrected"]["neutral"], iv["neutral"] + 3.0)
        md = render_markdown(result)
        self.assertIn("同批次互检", md)
        self.assertIn("修正", md)
