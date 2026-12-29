"""Offline contract tests for C1 → per-document dispatch."""

from copy import deepcopy
import unittest

from backend import model_dispatch
from backend.c1_frame import normalize


def page(p, role, group):
    return dict(页ID=p, 文书类型=role, 文书名称="", 关联页=[],
                报告组=group if role == "报告" else "",
                记录组=group if role == "记录" else "")


def cite(key, page, code, *uses):
    return dict(引用ID=key, 规范编号=code, 题名="", 用途=list(uses),
                引用原文="GB 100-2000、GB 200-2010", 来源页=[page])


def relation(scope, ids, **changes):
    row = dict(关联范围=scope, 相关项目ID=ids, 报告组="R", 用途="直接记录",
               说明="直接对照", 依据页=["2.1"])
    row.update(changes)
    return row


def frame(*relations):
    return dict(
        文书身份=[page("1.1", "报告", "R"), page("1.2", "报告", "S"),
                  page("2.1", "记录", "T"), page("2.2", "记录", "T"),
                  page("3.1", "记录", "U"), page("4.1", "委托单", "")],
        规范信息=dict(
            规范号=[cite("A", "1.1", "GB 100-2000", "方法", "判定"),
                    cite("B", "2.2", "GB 200-2010", "方法"),
                    cite("C", "1.2", "GB 300-2020", "判定")],
            试验日期=[dict(日期原文="2025年1月1日", 原栏目="检测日期", 来源页="1.1",
                           适用层级="整份文书", 适用对象原文="")]),
        报告核心数据=[dict(报告组="R", 判定依据引用ID=["A"], 检测项目=[dict(来源页="1.1")])],
        报告总结论=[dict(报告组="R", 原件位置="页ID 1.1 结论栏")],
        记录试验参数=[dict(记录组="T", 所属页=["2.1", "2.2"], 未确认说明="原注",
                          试验项目=[dict(项目ID=k, 规范引用ID=["B"]) for k in ("P", "Q")],
                          报告关系=list(relations))])


def dispatch(f):
    copy, gaps = normalize(f)
    plan = model_dispatch.ledger()
    pages = {row["页ID"] for row in f["文书身份"]}
    _, docs, _ = model_dispatch.assemble(copy, plan, pages)
    audit = dict(modelRouting=plan,
                 requestStates=[dict(role="技术", batch=1, images=["2.1", "2.2"], state="已返回")],
                 modelResults=[dict(组=1, 项目ID=k, 试验项目="项目", 原件位置="2.2")
                               for k in ("P", "Q")])
    data = [model_dispatch.payload(audit, d)[0] for d in docs]
    return data, plan, gaps + [n["reason"] for n in plan["notes"]]


class FrameTests(unittest.TestCase):
    def test_compound_citation_retains_incomplete_code_and_source(self):
        f = frame()
        source = f["规范信息"]["规范号"][1]
        source["规范编号"] = "GB 100-2000、GB/T 200-"
        copy, gaps = normalize(f)
        self.assertEqual(gaps, [])
        self.assertEqual(copy["记录试验参数"][0]["试验项目"][0]["引用规范"],
                         ["GB 100-2000", "GB/T 200-"])
        parts = [x for x in copy["规范信息"]["规范号"] if x["引用ID"] == "B"]
        self.assertEqual(len(parts), 2)
        self.assertTrue(all(x["引用原文"] == source["引用原文"] for x in parts))
        source["规范编号"] = "GB 100-2000、疑似条款"
        self.assertEqual(len(normalize(f)[0]["规范信息"]["规范号"]), 3)

    def test_full_scope_with_redundant_exact_ids(self):
        original = frame(relation("全组", ["Q", "P"]))
        clean, gaps = normalize(original)
        self.assertEqual(gaps, [])
        self.assertEqual(clean["记录试验参数"][0]["报告关系"], original["记录试验参数"][0]["报告关系"])
        self.assertEqual(len(dispatch(original)[0][0]["核算结果"]), 2)
        self.assertEqual(original["记录试验参数"][0]["报告关系"][0]["相关项目ID"], ["Q", "P"])
        for ids in (["P"], ["P", "P"], ["Q", "P", "Z"], ["P", "Q", "Q"]):
            data, _, gaps = dispatch(frame(relation("全组", ids)))
            self.assertTrue(gaps)
            self.assertFalse(data[0]["核算结果"])

    def test_copy_preserves_ids_raw_codes_and_dual_use(self):
        raw = frame(relation("全组", []))
        saved = deepcopy(raw)
        copy, gaps = normalize(raw)
        self.assertEqual(gaps, [])
        self.assertEqual(raw, saved)
        self.assertEqual(copy["规范信息"]["规范号"][0]["用途"], "方法、判定")
        self.assertEqual(copy["报告核心数据"][0]["判定依据"], ["GB 100-2000"])
        item = copy["记录试验参数"][0]["试验项目"][0]
        self.assertEqual(item["规范引用ID"], ["B"])
        self.assertEqual(item["引用规范"], ["GB 200-2010"])
        item["规范引用ID"].clear()
        self.assertEqual(raw, saved)

    def test_no_raw_column_fallback_or_cross_group_loan(self):
        f = frame()
        rows = f["规范信息"]["规范号"]
        rows += [dict(cite("D", "1.1", "", "判定"), 题名="只有题名"),
                 cite("E", "1.1", "GB 500", "方法"),
                 cite("F", "1.1", "", "判定"),
                 dict(cite("G", "1.1", "GB 600", "判定"), 来源页=["1.1", "1.2"])]
        f["报告核心数据"][0]["判定依据引用ID"] = ["C", "B", "E", "A", "D", "F", "G", "Z"]
        row, gaps = normalize(f)
        core = row["报告核心数据"][0]
        self.assertEqual(core["判定依据引用ID"], f["报告核心数据"][0]["判定依据引用ID"])
        self.assertEqual(core["判定依据"], ["GB 500", "GB 100-2000", "只有题名"])
        self.assertTrue(gaps)

    def test_duplicate_definition_invalidates_both_not_unique_neighbor(self):
        f = frame()
        f["规范信息"]["规范号"] += [cite("B", "3.1", "GB 1", "方法"),
                                cite("X", "2.1", "GB 2", "检测依据用途未明")]
        f["记录试验参数"][0]["试验项目"][0]["规范引用ID"] = ["B", "X", "X", "[]", ""]
        row, gaps = normalize(f)
        items = row["记录试验参数"][0]["试验项目"]
        self.assertEqual([x["引用规范"] for x in items], [["GB 2"], []])
        self.assertIn("重复", str(gaps))

    def test_shared_printed_code_binds_only_explicit_source_groups(self):
        raw = frame()
        entry = raw["规范信息"]["规范号"][1]
        entry.update(来源页=["1.1", "2.2"], 引用原文="《试验方法》GB 200—2010")
        raw["报告核心数据"][0]["判定依据引用ID"] = ["B"]
        copy, gaps = normalize(raw)
        self.assertFalse(gaps)
        self.assertEqual(copy["报告核心数据"][0]["判定依据"], ["GB 200-2010"])
        self.assertEqual(copy["记录试验参数"][0]["试验项目"][0]["引用规范"], ["GB 200-2010"])
        self.assertEqual(copy["规范信息"]["规范号"][1]["来源页"], ["1.1", "2.2"])
        raw["报告核心数据"][0]["报告组"] = "S"
        copy, gaps = normalize(raw)
        self.assertTrue(gaps)
        self.assertEqual(copy["报告核心数据"][0]["判定依据"], [])

    def test_shared_sources_reject_mixed_codes_or_invalid_evidence(self):
        for quote, pages in (("GB 200-2010、GB 300-2016", ["1.1", "2.1"]),
                             ("GB 200-2010", ["1.1", "4.1"]),
                             ("GB 200-2010", ["2.1", "5.1"]),
                             ("GB 200", ["1.1", "2.1"])):
            f = frame()
            f["规范信息"]["规范号"][1].update(来源页=pages, 引用原文=quote)
            copy, gaps = normalize(f)
            self.assertTrue(gaps)
            self.assertEqual(copy["记录试验参数"][0]["试验项目"][0]["引用规范"], [])

    def test_legacy_reference_fields_survive(self):
        f = frame(dict(报告组="R", 用途="直接记录", 说明="", 相关项目ID=[], 依据页=["2.1"]))
        f["报告核心数据"][0].pop("判定依据引用ID")
        f["报告核心数据"][0]["判定依据"] = ["旧依据"]
        item = f["记录试验参数"][0]["试验项目"][0]
        item.pop("规范引用ID")
        item["引用规范"] = ["旧方法"]
        copy, gaps = normalize(f)
        self.assertEqual(copy["报告核心数据"][0]["判定依据"], ["旧依据"])
        self.assertEqual(copy["记录试验参数"][0]["试验项目"][0]["引用规范"], ["旧方法"])
        self.assertEqual(copy["记录试验参数"][0]["报告关系"], f["记录试验参数"][0]["报告关系"])

    def test_unconfirmed_evidence_survives_but_not_as_route(self):
        data, plan, gaps = dispatch(frame(relation("未确认", [], 说明="无法区分试件")))
        self.assertEqual(data[0]["核算结果"], [])
        self.assertIn("无法区分试件", str(data[0]["关联说明"]))
        self.assertIn("原注", str(plan["records"][0]["remarks"]))
        self.assertIn("未确认", str(gaps))

    def test_empty_like_values_never_authorize_whole(self):
        for scope, ids in (("全组", "[]"), ("全组", [""]), ("全组", ["P"]),
                           ("部分", []), ("部分", ["[]"]), ("部分", [" P "]),
                           ("部分", None), ("未确认", ["P"]), ("", [])):
            with self.subTest(scope=scope, ids=ids):
                data, _, gaps = dispatch(frame(relation(scope, ids)))
                self.assertEqual(data[0]["核算结果"], [])
                self.assertTrue(gaps)

    def test_partial_and_support_routes_are_independent(self):
        data, _, gaps = dispatch(frame(
            relation("部分", ["P", "P", "?", "[]"]),
            relation("部分", ["Q"], 报告组="S", 用途="支撑记录", 说明="计算参数"),
            relation("全组", [], 报告组="未知"), relation("全组", [], 依据页=["3.1"]),
            relation("全组", [], 用途="支撑记录", 说明="")))
        self.assertEqual([x["项目ID"] for x in data[0]["核算结果"]], ["P", "Q"])
        self.assertEqual(data[0]["核算结果"][0]["关系序号"], [1, 4])
        self.assertEqual(len(data[0]["支撑资料"][0]["核算结果"]), 2)
        self.assertEqual(data[1]["核算结果"], [])
        self.assertEqual([x["项目ID"] for x in data[1]["支撑资料"][0]["核算结果"]], ["Q"])
        self.assertTrue(gaps)

    def test_valid_whole_and_ambiguous_project(self):
        f = frame(relation("全组", []))
        data, _, gaps = dispatch(f)
        self.assertFalse(gaps)
        self.assertEqual(len(data[0]["核算结果"]), 2)
        f["记录试验参数"][0]["试验项目"].append(dict(项目ID="Q", 规范引用ID=[]))
        data, _, gaps = dispatch(f)
        self.assertEqual([r["项目ID"] for r in data[0]["核算结果"]], ["P", "Q"])
        self.assertTrue(gaps)

    def test_page_and_summary_isolation(self):
        f = frame()
        f["文书身份"].append(page("2.2", "记录", "U"))
        f["报告核心数据"][0]["检测项目"].append(dict(来源页="1.2"))
        f["报告总结论"][0]["原件位置"] = "页ID 1.2 结论栏"
        row, gaps = normalize(f)
        self.assertEqual(row["报告总结论"], f["报告总结论"])
        self.assertEqual(row["报告核心数据"][0]["检测项目"], f["报告核心数据"][0]["检测项目"])
        self.assertEqual(row["记录试验参数"][0]["所属页"], ["2.1", "2.2"])
        self.assertEqual(row["记录试验参数"][0]["试验项目"][0]["引用规范"], [])
        self.assertTrue(gaps)

    def test_date_level_never_from_column_label(self):
        f = frame()
        dates = f["规范信息"]["试验日期"]
        dates.extend([dict(dates[0], 适用层级="特定对象", 适用对象原文="试件1"),
                      dict(dates[0], 适用层级="特定对象"), dict(dates[0], 来源页="9.9")])
        copy, gaps = normalize(f)
        values = copy["规范信息"]["试验日期"]
        self.assertEqual([d["适用范围"] for d in values], ["", "试件1", ""])
        self.assertEqual(values[-1]["适用层级"], "未确认")
        self.assertEqual(values[0]["起止日期原文"], dates[0]["日期原文"])
        self.assertTrue(gaps)

    def test_only_input_pages_may_supply_citations_relations_or_dates(self):
        f = frame(relation("全组", [], 依据页=["2.2"]), relation("部分", ["P"]))
        f["文书身份"][0]["关联页"] = ["1.2", "2.2"]
        f["规范信息"]["试验日期"].append(dict(f["规范信息"]["试验日期"][0], 来源页="2.2"))
        f["报告总结论"].append(dict(报告组="R", 原件位置="页2.2 结论"))
        copy, gaps = normalize(f, {"1.1", "1.2", "2.1"})
        self.assertIn("不在输入范围", str(gaps))
        self.assertEqual(copy["文书身份"], f["文书身份"])
        self.assertEqual(copy["文书身份"][0]["关联页"], ["1.2", "2.2"])
        self.assertEqual(len(copy["规范信息"]["试验日期"]), 1)
        self.assertEqual(len(copy["报告总结论"]), 2)
        rec = copy["记录试验参数"][0]
        self.assertEqual(rec["所属页"], ["2.1", "2.2"])
        self.assertEqual(rec["试验项目"][0]["引用规范"], [])
        self.assertEqual(rec["报告关系"], f["记录试验参数"][0]["报告关系"])
        self.assertEqual(len(f["文书身份"]), 6)

    def test_no_fallback_to_all_pages_for_empty_input(self):
        copy, gaps = normalize(frame(relation("全组", [])), [])
        self.assertTrue(gaps)
        plan = model_dispatch.ledger()
        _, docs, _ = model_dispatch.assemble(copy, plan, {})
        self.assertEqual(docs, [])
        self.assertEqual(plan["records"], [])
        self.assertTrue(copy["文书身份"])

    def test_detected_role_does_not_override_explicit_group(self):
        f = frame(relation("全组", []))
        copy, gaps = normalize(f, {"1.1": "报告", "2.1": "记录", "2.2": "报告"})
        self.assertTrue(gaps)
        rec = copy["记录试验参数"][0]
        self.assertEqual(rec["所属页"], ["2.1", "2.2"])
        self.assertEqual(rec["试验项目"][0]["引用规范"], ["GB 200-2010"])
