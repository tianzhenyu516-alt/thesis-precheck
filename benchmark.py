#!/usr/bin/env python3
"""ThesisPrecheck 验证基准（调研报告 §7.2 的本地可重复版）。

构造埋雷样本并测：
1. 整段复制召回（字面比对）
2. 拆句复制召回（字面比对）
3. 同义改写召回（语义疑似 TF-IDF，单独报告不夸大）
4. 模板化真人段落的 AI 特征信号误报率（headline 指标）
5. 普通真人段落误报率（对照）

固定种子、可重复运行：python benchmark.py
注意：这是合成样本基准，只证明工具对已知埋雷的检出能力，
不代表与知网/维普官方结果的一致性（那需要授权文本实测，见调研 §7.2.3）。
"""
from __future__ import annotations

import random

from precheck import (HIGH_SIM, aigc_signals, compare, semantic_hints,
                      split_sentences)

SEED = 20261226

SOURCE_SENTENCES = [
    "土壤湿度传感器通过测量土壤介电常数的变化来推算体积含水量，其精度受土壤质地和盐分影响明显。",
    "无线传感器网络由大量低成本节点组成，节点之间通过多跳路由将采集数据汇聚到网关设备。",
    "滴灌技术将水直接输送到作物根系区域，与漫灌相比可以显著减少蒸发和深层渗漏损失。",
    "嵌入式控制器在低功耗模式下仅消耗微安级电流，适合由太阳能电池板供电的野外监测站。",
    "边缘计算把数据处理任务下沉到靠近数据源的设备端，从而降低云端传输的带宽压力和延迟。",
    "作物蒸腾量受太阳辐射、空气湿度、风速和温度共同影响，是灌溉决策模型的核心输入变量。",
    "LoRa 调制技术以扩频方式换取链路预算，在开阔地带可以实现数公里的低速率无线通信。",
    "水肥一体化系统把肥料溶解后随灌溉水一同输送，能够提高肥料利用率并减少人工施肥次数。",
    "时间序列预测模型利用历史观测数据估计未来土壤含水量变化趋势，为提前灌溉提供依据。",
    "传感器标定需要在不同含水量梯度下采集样本，再用回归方法建立读数与真实值之间的映射。",
]

# 同义改写：换词、换语序，保留核心信息（源句 -> 改写句）
PARAPHRASES = [
    ("土壤湿度传感器通过测量土壤介电常数的变化来推算体积含水量，其精度受土壤质地和盐分影响明显。",
     "体积含水量可以由土壤介电常数的变化反推得到，土壤质地与盐分会明显影响这种传感器的测量精度。"),
    ("滴灌技术将水直接输送到作物根系区域，与漫灌相比可以显著减少蒸发和深层渗漏损失。",
     "与漫灌不同，滴灌把水送到作物根部附近，蒸发和深层渗漏造成的水量损失因此大幅降低。"),
    ("边缘计算把数据处理任务下沉到靠近数据源的设备端，从而降低云端传输的带宽压力和延迟。",
     "把处理任务放到离数据源更近的设备上执行，就是边缘计算的做法，它能减轻云端带宽负担并缩短延迟。"),
    ("水肥一体化系统把肥料溶解后随灌溉水一同输送，能够提高肥料利用率并减少人工施肥次数。",
     "肥料先溶解再随灌溉水一起送到田间，这种水肥一体化方式既提高了肥效，又省去了多次人工施肥。"),
    ("传感器标定需要在不同含水量梯度下采集样本，再用回归方法建立读数与真实值之间的映射。",
     "标定传感器时要先在多个含水量水平下取样，然后用回归拟合出读数和真实含水量之间的对应关系。"),
    ("嵌入式控制器在低功耗模式下仅消耗微安级电流，适合由太阳能电池板供电的野外监测站。",
     "野外监测站常用太阳能供电，因为嵌入式控制器在低功耗状态下电流只有微安量级，耗电极低。"),
]

TEMPLATE_PARAS = [
    "首先，本文介绍了系统的总体设计方案。其次，本文分析了各个模块的功能划分。再次，本文说明了硬件电路的连接方式。最后，本文总结了软件流程的执行步骤。",
    "首先，实验准备阶段完成了设备调试工作。其次，数据采集阶段记录了多组观测数值。再次，结果分析阶段对比了不同方案的差异。最后，结论总结阶段归纳了主要研究发现。",
    "一方面，该方法具有结构简单和成本低廉的优点。另一方面，该方法也存在精度有限和稳定性不足的问题。因此，需要进一步优化设计参数。综上所述，该方法仍有改进空间。",
    "随着技术的不断发展，该领域受到了越来越多的重视。相关研究得到了广泛的应用，具有十分重要的意义。由此可见，未来的发展前景十分广阔。值得注意的是，仍需解决若干关键问题。",
    "首先，传感器负责采集环境中的各类数据。其次，控制器负责处理采集到的原始信息。再次，执行器负责完成相应的控制动作。最后，显示模块负责呈现系统的运行状态。",
    "本文主要研究了系统的设计与实现方法。首先，完成了需求分析和方案论证工作。其次，完成了硬件选型和电路设计工作。再次，完成了程序编写和功能调试工作。最后，完成了整机测试和结果分析工作。",
]

CLEAN_PARAS = [
    "那天去试验田装传感器，土比预想的硬得多，探针插到一半就弯了。后来换了个位置，先浇了点水润土，才勉强埋到二十厘米深。读数倒是稳，就是下午三点多网关断了一次电，查了半天是插头松了。",
    "误差主要出在盐分高的那块地。同一批探头，在沙壤土里测出来和烘干法差不到两个百分点，到了盐碱地就飘了。导师说这很正常，电容式探头本来就怕盐，让我在论文里把适用条件写清楚，别吹过头。",
    "水泵选型纠结了挺久。扬程够的流量太大，流量合适的扬程又差一截。最后加了个变频器降速运行，噪音小了不少，电费也省。缺点是启动时偶尔报故障，重启就好，原因还没找到。",
    "答辩前夜又跑了一遍三十天的数据，发现第七天有一段空白。翻日志才想起来那天下暴雨，太阳能板被树叶盖住了。把这段如实写进论文反而加分，老师说知道自己数据哪儿有问题，比假装完美强。",
    "网关放的位置也有讲究。最初放在大棚东头，西头的节点信号只有两格，丢包率快一成。挪到中间的立柱上之后全满格。无线这东西，理论算得再准，不如实地走一圈。",
    "节水百分之二十五这个数我自己都心虚。对照组是按老农经验浇的，今年雨水又偏多。只能说在同样的天气条件下，自动组确实少开了几次泵。论文里写了局限性，免得答辩被追问时下不来台。",
]


def _flagged_texts(hits):
    return {a.text for sim, longest, a, _ in hits if sim >= HIGH_SIM or longest >= 20}


def run_benchmark() -> dict:
    rng = random.Random(SEED)
    source = split_sentences("\n\n".join(SOURCE_SENTENCES), source="源文献")

    # 1) 整段复制：5 句原样植入
    verbatim = SOURCE_SENTENCES[:5]
    # 2) 拆句复制：后 5 句各拆成两半
    split_planted = []
    for s in SOURCE_SENTENCES[5:]:
        mid = len(s) // 2
        split_planted += [s[:mid] + "。", s[mid:]]
    filler = CLEAN_PARAS[:3]
    thesis_paras = filler + verbatim + split_planted
    rng.shuffle(thesis_paras)
    thesis = split_sentences("\n\n".join(thesis_paras), structured=True)
    hits = compare(thesis, source, internal=False)
    flagged = _flagged_texts(hits)
    verbatim_recall = sum(t in flagged for t in verbatim) / len(verbatim)
    split_recall = sum(t in flagged for t in split_planted) / len(split_planted)

    # 3) 同义改写：语义疑似召回（字面命中的不算语义功劳）
    para_thesis = split_sentences("\n\n".join(p for _, p in PARAPHRASES), structured=True)
    para_source = split_sentences("\n\n".join(s for s, _ in PARAPHRASES), source="源文献")
    literal = compare(para_thesis, para_source, internal=False)
    semantic, note = semantic_hints(para_thesis, para_source, literal)
    semantic_texts = {a.text for _, a, _ in semantic}
    paraphrase_recall = (sum(p in semantic_texts for _, p in PARAPHRASES)
                         / len(PARAPHRASES))

    # 4/5) AI 特征信号误报：模板化真人 vs 普通真人
    def false_positive_rate(paras):
        sents = split_sentences("\n\n".join(paras), structured=True)
        result = aigc_signals(sents)
        flagged_paras = [p for p in result["paras"] if p["level"] in ("高", "中")]
        return len(flagged_paras) / max(1, len(result["paras"])), result

    template_fp, _ = false_positive_rate(TEMPLATE_PARAS)
    clean_fp, _ = false_positive_rate(CLEAN_PARAS)

    return {
        "verbatim_recall": verbatim_recall, "verbatim_n": len(verbatim),
        "split_recall": split_recall, "split_n": len(split_planted),
        "paraphrase_recall": paraphrase_recall, "paraphrase_n": len(PARAPHRASES),
        "semantic_method": note,
        "template_fp": template_fp, "template_n": len(TEMPLATE_PARAS),
        "clean_fp": clean_fp, "clean_n": len(CLEAN_PARAS),
    }


def main():
    r = run_benchmark()
    print(f"ThesisPrecheck 验证基准（合成埋雷样本，种子 {SEED}）\n")
    print("| 指标 | 结果 | 样本量 |")
    print("|---|---|---|")
    print(f"| 整段复制召回（字面） | {r['verbatim_recall']:.0%} | {r['verbatim_n']} 句 |")
    print(f"| 拆句复制召回（字面） | {r['split_recall']:.0%} | {r['split_n']} 句 |")
    print(f"| 同义改写召回（语义疑似，{r['semantic_method']}） | "
          f"{r['paraphrase_recall']:.0%} | {r['paraphrase_n']} 对 |")
    print(f"| 模板化真人段落 AI 信号误报率 | {r['template_fp']:.0%} | {r['template_n']} 段 |")
    print(f"| 普通真人段落 AI 信号误报率 | {r['clean_fp']:.0%} | {r['clean_n']} 段 |")
    print("\n说明：合成样本只证明对已知埋雷的检出能力；模板化真人误报高是预期现象，"
          "所以 AI 特征信号只能作提示、不能当 AIGC 率。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
