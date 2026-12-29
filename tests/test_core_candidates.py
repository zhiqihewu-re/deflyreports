"""Offline safeguards for carrying candidate text to the matching report only."""
from copy import deepcopy
from unittest import TestCase

from backend.core_candidates import FIELD, MAX_CHARS, method_candidates


class MethodCandidates(TestCase):
    def setUp(self):
        code = "GB1234-2021"
        self.table = dict(出处="5.1", 原文="<table><tr><td>厚度</td><td>20</td></tr></table>")
        self.citation = dict(批次="文书 R", 引用ID="X", 用途="方法", 来源页=["1.1"],
                             规范编号=code, 检索适用规范号=code, 候选来源="原引版本",
                             核查结果="符合", 目录题名="建筑用绝热板")
        record = dict(self.citation, 批次="文书 T", 引用ID="Y", 来源页=["2.1"])
        self.text = dict(标准号=code, 检索依据=[dict(批次="文书 T", 引用ID="Y", 来源="原引版本")],
                         原文片段=[self.table, dict(出处="5.2", 原文="<table>导热率</table>")])
        trial = dict(项目名称="尺寸", 规范引用ID=["Y"], 测定子项=["厚度"])
        self.rec = dict(params=[dict(文书ID="T", 试验项目=[trial])], pages=["2.1"])
        self.audit = dict(standardRows=[self.citation, record], modelRouting=dict(records=[self.rec]),
                          sources=[dict(板块=3, 组=1, 资料=[self.text])])
        self.core = dict(样品名称="绝热板", 检测项目=[dict(项目名称="尺寸", 子项名称="厚度(mm)")])
        self.report = dict(pages=["1.1"], context=dict(主审文书=[dict(文书ID="R")]),
                           core=[self.core], material=[], routes={
                               (1, "直接记录", 1): dict(whole=True, relation=dict(来源文书ID="T", 依据页=["2.1"]))
                           })

    def test_separate_candidate_no_mutation(self):
        self.text["原文片段"].extend([
            self.table, dict(出处="5.3", 原文="<table>厚度"),
            dict(出处="5.4", 原文="<table>厚度" + "长" * MAX_CHARS + "</table>"),
        ])
        before = deepcopy((self.audit, self.report))
        self.assertEqual(method_candidates(self.audit, self.report), {
            FIELD: [dict(标准号="GB1234-2021", 报告引用ID="X", 记录引用ID="Y",
                         记录文书ID="T", 原文片段=[self.table])]
        })
        self.assertEqual(before, (self.audit, self.report))

    def test_no_fallback_over_explicit_or_unresolved_criteria(self):
        for change in [dict(判定依据=["图纸"]), dict(判定依据引用ID=["未知"]),
                       dict(检测项目=[dict(判定依据引用ID=["另引"])])]:
            self.assertFalse(method_candidates(self.audit, dict(self.report, core=[dict(self.core, **change)])))
        self.assertFalse(method_candidates(self.audit, dict(self.report, material=[self.text])))
        self.audit["standardRows"].append(dict(self.citation, 用途="判定"))
        self.assertFalse(method_candidates(self.audit, self.report))

    def test_require_original_edition_and_both_owners(self):
        for change in [dict(批次="文书 U"), dict(来源页=["3.1"]), dict(核查结果="已被替代"),
                       dict(目录题名="其他材料"), dict(适用范围="其他项目"), dict(候选来源="同号历版")]:
            audit = dict(self.audit, standardRows=[dict(self.citation, **change), self.audit["standardRows"][1]])
            self.assertFalse(method_candidates(audit, self.report))
        self.text["检索依据"][0]["引用ID"] = "其他"
        self.assertFalse(method_candidates(self.audit, self.report))

    def test_ambiguous_or_support_only_never_crosses(self):
        route = next(iter(self.report["routes"].values()))
        self.assertFalse(method_candidates(self.audit, dict(self.report, routes={(1, "支撑记录", 1): route})))
        self.rec["params"].append(dict(文书ID="other", 试验项目=[]))
        self.assertFalse(method_candidates(self.audit, self.report))
