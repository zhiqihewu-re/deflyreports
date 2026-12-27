"""Method text selection only. Never access a catalog, service or model."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from backend import v5_sources as sources
from backend.v51_method import method_sections
from backend.v5_method_sources import section_layout


CODE = "GB/T100-2024"


def items(name, **conditions):
    trial = dict(项目名称=name, 试验方法="", 引用规范=[CODE], 相关参数及条件=conditions)
    return [dict(试验项目=[trial])]


def blocks(*titles):
    return [dict(条款=t, 出处=f"文档 · {t}", 原文="## " + t) for t in titles]


class MethodRetrieval(TestCase):
    def test_unqualified_parent_in_mixed_record_reaches_final_packet(self):
        # A separate, unambiguous method already triggers the old priority
        # path, which disables generic neighbouring-text supplementation.
        original = blocks(
            "2 凝结时间术语", "3 凝结时间测定仪", "4 凝结时间测定方法",
            "4.1 制备", "4.2 初凝时间的测定", "4.3 终凝时间的测定",
            "5 密度", "5.1 计算",
        )
        original[4]["原文"] += "\n初态应复测。"
        original[5]["原文"] += "\n终态应复测。"
        query = items("凝结时间") + items("密度")
        before = deepcopy(query)
        with patch.object(sources, "published", return_value=original) as load, \
                patch.object(sources, "structured", return_value=([], [])):
            packet, _, gaps = sources.retrieve(query, "A")
        self.assertFalse(gaps)
        load.assert_called_once_with(CODE)
        parts = packet[0]["原文片段"]
        for index in (2, 3, 4, 5, 6, 7):
            self.assertEqual(parts.count(original[index]), 1)
        self.assertEqual(query, before)

    def test_measurement_labels_in_tight_budget(self):
        original = blocks("6 粘结性能的检测方法", "6.1 厚度的测定",
                          "6.2 拉伸强度的测定", "6.3 其他步骤", "7 厚度的测定")
        query = items("粘结性能", **{"拉伸强度（MPa）": "厚度"})
        selected = method_sections(CODE, section_layout(original), query)
        self.assertEqual(selected, [0, 2, 1, 3])
        budget = sum(len(original[i]["原文"]) for i in (0, 2))
        citation = dict(原文检索版本=CODE, 关联项目="粘结性能")
        with patch.object(sources, "published", return_value=original):
            packet, _, _ = sources.prepare([citation], [], "A", budget, query)
        self.assertEqual(packet[0]["原文片段"], [original[0], original[2]])

    def test_cannot_promote_other_edition_or_similar_branch(self):
        query = items("氯离子含量", 氯离子="0.1")
        query[0]["试验项目"][0]["试验方法"] = "容量法"
        layout = section_layout(blocks(
            "2 氯离子含量的测定——容量法", "3 氯离子含量的测定——色谱法",
            "3.1 氯离子的测定", "4 氯离子含量测定仪",
        ))
        self.assertEqual(method_sections(CODE, layout, query), [])
        layout = section_layout(blocks("5 氯离子含量测定方法"))
        self.assertEqual(method_sections("GB/T100-2018", layout, query), [])

    def test_explicit_branch_and_measurement_priority(self):
        query = items("吸水率")
        trial = query[0]["试验项目"][0]
        trial.update(试验方法="加热法", 测定子项=["质量变化"])
        layout = section_layout(blocks("2 吸水率试验方法", "2.1 浸泡法", "2.2 其他",
                                       "2.3 质量变化的测定", "2.4 加热法", "2.4.1 步骤"))
        self.assertEqual(method_sections(CODE, layout, query), [0, 4, 5, 3, 1, 2])

    def test_exact_locators_only_in_original_edition(self):
        data = blocks("3.1 步骤", "3.10 其他", "4.2 要求", "附录 A", "A.1 参数", "附录 B",
                      "表1 数据", "表 10 细节", "表11 其他")
        query = [{"_editionNotes": {CODE: [dict(原引=CODE, 条款定位="第3.1条、附录A，表10")]}}]
        self.assertEqual(sources._located(CODE, data, query), [0, 3, 4, 7])
        query[0]["_editionNotes"][CODE][0]["原引"] = "GB/T100-2018"
        self.assertEqual(sources._located(CODE, data, query), [])

    def test_condition_names_belong_to_their_own_method(self):
        inputs = items("流动度", 水量="225") + items("强度", 配合比="1:2")
        other = "GB/T200-2026"
        inputs[0]["试验项目"][0]["引用规范"] = [other]
        for index, item in enumerate(inputs):
            item["文书ID"] = str(index)
        source = blocks("1 基础", "2 文字", "3 数据", "4 条件")
        source[1]["原文"] += "实际配合比"
        with patch.object(sources, "published", return_value=source), patch.object(
                sources, "structured", return_value=([], [])):
            packet, _, _ = sources.retrieve(inputs, "A")
        selected = {entry["标准号"]: entry["原文片段"] for entry in packet}
        self.assertIn(source[1], selected[CODE])
        self.assertNotIn(source[1], selected.get(other, []))

    def test_method_formula_and_conditions_outrank_unrelated_equipment(self):
        # A project can have a longer name than the method heading, while
        # the measured indicator is printed only in the procedure body.
        companion = "GB/T200-2026"
        main = blocks("6 试验方法", "6.1 试验条件", "6.1.1 试件制备", "6.2 载荷试验")
        main.append(dict(条款="6.2.1 加载步骤", 出处="L8", 原文="加载至破坏。载荷效率系数按公式(1)计算。"))
        extra = blocks("1 范围", "2 伸长试验", "2.1 试验设备", "2.1.1 仪器量程",
                       "3 疲劳试验", "3.1 试验设备", "3.1.1 容器尺寸")
        q = items("持荷载荷特性")
        q[0]["试验项目"][0].update(测定子项=["载荷效率系数ηa", "试件制备"], 引用规范=[companion, CODE])
        with patch.object(sources, "published", side_effect={CODE:main, companion:extra}.get), patch.object(
                sources, "structured", return_value=([], [])):
            packet, _, _ = sources.retrieve(q, "A")
        found = {x["标准号"]:x["原文片段"] for x in packet}
        for x in main[1:]:
            self.assertIn(x, found[CODE])
        self.assertIn(extra[0], found[companion])
        self.assertNotIn(extra[6], found[companion])

    def test_indicator_body_preserves_table_notes_and_decision_exceptions(self):
        data = blocks("3 技术要求")
        for i, raw in enumerate(["效率系数 $x$ 按下表", "表 1 指标", "<table>指标</table>",
                                 "注：湿态除外", "# 7 判定规则", "复检应取双倍样本"]):
            data.append(dict(条款="7 判定规则" if i >= 4 else "3 要求", 出处=str(i), 原文=raw))
        hits, extra = sources._body_hits(data, [{"项目":"效率系数η"}], "B")
        self.assertEqual(hits, [1])
        self.assertEqual(extra, [2, 3, 4, 5, 6])

    def test_ambiguous_or_reused_number_does_not_extend_focus(self):
        query = items("强度")
        repeated = section_layout(blocks("1 强度试验方法", "2 强度试验方法"))
        self.assertEqual(method_sections(CODE, repeated, query), [])
        appendix = section_layout(blocks("1 强度试验方法", "1.1 结果", "附录", "1.2 其他材料"))
        self.assertEqual(method_sections(CODE, appendix, query), [0, 1])
