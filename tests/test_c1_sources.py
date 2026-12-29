"""C1.1 source selection without services, data stores or models."""
import importlib.util
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("offline_sources", Path(__file__).with_name("test_ab_sources.py"))
fixtures = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixtures)
src, catalog = fixtures.sources, fixtures.catalog
OLD, NEW = fixtures.OLD, fixtures.NEW
citation, day, edition = fixtures.citation, fixtures.day, fixtures.edition
batches = fixtures.BATCHES


def date_row(raw, level="整份文书", obj="", label="试验日期", page="1.1"):
    return dict(日期原文=raw, 适用层级=level, 适用对象原文=obj, 原栏目=label, 来源页=page)


class C1Sources(unittest.TestCase):
    def setUp(self):
        self.history = {"GB100": [edition(OLD), edition(NEW, "2026-06-01", previous=OLD)],
                        "GB200": [edition("GB200-2018", title="另一项标准")]}
        patch.object(catalog, "histories", return_value=self.history).start()
        self.titles = patch.object(catalog, "title_candidates", return_value=([OLD, NEW], self.history)).start()
        self.addCleanup(patch.stopall)

    def resolve(self, refs, dates, trials=()):
        return src.resolve(dict(规范号=refs, 试验日期=dates, 记录试验参数=trials), batches)

    def trial(self, rows, code, **values):
        original = [dict(所属页=["1.1"], 试验项目=[dict(项目名称="强度", 引用规范=[code], **values)])]
        result = src.search_items(original, "A", rows, ["1.1"], batches)
        self.assertEqual(original[0]["试验项目"][0]["引用规范"], [code])
        return result

    def test_measurement_columns_do_not_multiply_edition_rows(self):
        dates = [dict(date_row("2026-05-19", "特定对象", "试件1"), 适用项目="强度")]
        trials = [dict(所属页=["1.1"], 试验项目=[
            dict(项目名称="强度", 测定子项=["原始荷载", "时间"], 引用规范=[OLD])])]
        rows, _, _ = self.resolve([citation(OLD, 引用ID="ref", 适用范围="")], dates, trials)
        self.assertEqual([r["适用范围"] for r in rows], ["强度"])

    def test_common_reference_on_separate_header_page(self):
        rows, _, _ = self.resolve([citation(OLD, 引用ID="header"),
                                   citation(NEW, page="2.1", 引用ID="other")], [])
        item = dict(所属页=["1.2"], 试验项目=[dict(项目名称="强度", 规范引用ID=["header", "other"])])
        copy, = src.search_items([item], "A", rows, ["1.1", "1.2"], batches)
        self.assertEqual(copy["试验项目"][0]["引用规范"], [OLD])
        self.assertEqual(copy["_editionNotes"][OLD][0]["来源页"], ["1.1"])
        self.assertNotIn("引用规范", item["试验项目"][0])

    def test_explicit_link_retains_specimen_scope_and_version(self):
        dates = [date_row("2026-05-19", "特定对象", "试件1")]
        rows, _, _ = self.resolve([citation(NEW, 引用ID="x", 适用范围="试件1")], dates)
        query, = self.trial(rows, NEW, 规范引用ID=["x"])
        self.assertEqual(query["试验项目"][0]["引用规范"], [OLD, NEW])
        self.assertEqual(query["_editionNotes"][OLD][0]["版本核查"], "试验时尚未实施")

    def test_citation_date_matches_project_and_object_separately(self):
        refs = [citation("GB100", 引用ID="x", 适用范围="强度", 适用对象原文="试件1", 条款定位="表2")]
        dates = [dict(date_row(day, "特定对象", specimen), 适用项目=name)
                 for day, specimen, name in [("2026-05-19", "试件1", "强度"),
                                             ("2026-06-02", "试件1", "密度"),
                                             ("2026-06-02", "试件2", "强度")]]
        rows, _, _ = self.resolve(refs, dates)
        item, = self.trial(rows, "GB100", 规范引用ID=["x"])
        self.assertEqual(item["试验项目"][0]["引用规范"], [OLD])
        self.assertEqual(item["_editionNotes"][OLD][0]["条款定位"], "表2")
        self.assertEqual(item["_editionNotes"][OLD][0]["适用对象原文"], "试件1")
        self.assertNotIn("2026-06-02", rows[0]["日期依据"])

    def test_shared_references_only_by_explicit_id_in_same_review(self):
        rows, _, _ = self.resolve([citation(OLD, 引用ID="x"),
                                   citation(NEW, page="2.1", 引用ID="y")], [])
        item = dict(文书ID="D1", 所属页=["1.1"], 试验项目=[dict(项目名称="强度", 规范引用ID=["x"])])
        query, = src.search_items([item], "A", rows, ["1.1", "2.1"], batches)
        self.assertEqual(query["试验项目"][0]["引用规范"], [OLD])
        item["试验项目"][0]["规范引用ID"] = ["y"]
        query, = src.search_items([item], "A", rows, ["1.1", "2.1"], batches)
        self.assertEqual(query["试验项目"][0]["引用规范"], [NEW])

    def test_report_item_specific_reference_and_common_fallback(self):
        rows, _, _ = self.resolve([citation(OLD, 引用ID="x"),
                                   citation("GB200-2018", title="另一项标准", 引用ID="y")], [])
        report = dict(判定依据引用ID=["x", "y"], 检测项目=[
            dict(项目名称="强度", 判定依据引用ID=["x"]),
            dict(项目名称="密度", 判定依据引用ID=["y"]),
            dict(项目名称="外观", 判定依据引用ID=[])])
        q, = src.search_items([report], "B", rows, ["1.1"], batches)
        self.assertEqual([p["_codes"] for p in q["检测项目"]],
                         [[OLD], ["GB200-2018"], [OLD, "GB200-2018"]])
        self.assertNotIn("_codes", report["检测项目"][0])

    def test_title_not_in_quote_and_verified_conflict(self):
        ref = citation("GB200-2018")
        dates = [date_row("2026-05-19")]
        rows, issues, _ = self.resolve([dict(ref, 引用原文="GB200‑2018")], dates)
        self.assertFalse(issues)
        self.assertEqual(rows[0]["检索适用规范号"], "GB200-2018")
        self.assertIn("未见", rows[0]["题名核对"])
        self.titles.assert_not_called()
        rows, issues, _ = self.resolve([ref], dates)
        self.assertFalse(issues)
        self.assertFalse(rows[0]["检索适用规范号"])
        self.assertEqual(rows[0]["题名候选"], OLD)
        self.assertEqual(rows[0]["编号版本核查"], "符合")

    def test_title_only_and_id_binding(self):
        refs = [citation("", 引用ID="t"), citation("GB200-2018", title="另一项标准", 引用ID="x")]
        rows, _, _ = self.resolve(refs, [date_row("2026-05-29")])
        item = self.trial(rows, fixtures.TITLE, 规范引用ID=["t"])[0]
        self.assertEqual(item["试验项目"][0]["引用规范"], [OLD])
        self.assertEqual(item["_editionNotes"][OLD][0]["引用ID"], "t")
        self.assertFalse(self.trial(rows, OLD, 规范引用ID=[])[0]["_editionNotes"])

    def test_local_number_keeps_regional_separator_in_audit_and_lookup(self):
        key = "DBJ42/T-025"
        code = key + "-2022"
        raw = "DBJ42/T－025—2022"
        self.history[key] = [edition(code, "2022-05-01")]
        ref = citation(raw, 引用ID="ref")
        rows, _, gaps = self.resolve([ref], [date_row("2025-01-01")])
        self.assertFalse(gaps)
        self.assertEqual(rows[0]["原编号"], raw)
        self.assertEqual(rows[0]["检索适用规范号"], code)
        self.assertEqual(catalog.retrieval_codes(raw, prose=True), [code])
        self.assertEqual(catalog.codes(raw), [code])
        with patch.object(catalog, "search", return_value=self.history[key]) as find:
            self.assertEqual(catalog.version(raw, "2025-01-01")["state"], "日期匹配")
            find.assert_called_once_with(key)
            self.assertEqual(catalog.version(key, "2025-01-01")["state"], "缺年份")
        self.assertFalse(catalog.CODE.fullmatch("GB/T-205-2022"))
        self.assertFalse(catalog.CODE.fullmatch("DB31/T--105-2022"))
        self.assertFalse(catalog.CODE.fullmatch("DB31/T-105-22"))
        self.assertEqual(src.family("DB42/T-1056"), "DB42/T-1056")
        self.assertEqual(src.family("DB42/T-1056-2024"), "DB42/T-1056")

    def test_project_drawing_is_retained_without_guessing_an_edition(self):
        for title in ("《河道工程防护段设计图纸》", "某站主体施工图设计"):
            ref = citation("", title=title, 引用ID="plan", 用途="判定")
            rows, issues, gaps = self.resolve([ref], [date_row("2025-06-01")])
            self.assertFalse(issues or gaps)
            self.assertEqual(rows[0]["题名"], title)
            self.assertEqual(rows[0]["来源页"], ["1.1"])
            self.assertIn("项目图纸", rows[0]["核查结果"])
            self.assertFalse(rows[0]["检索适用规范号"])
        self.titles.assert_not_called()

    def test_title_only_standard_or_unverified_drawing_is_still_audited(self):
        for ref in (citation("", title="道路设计图集", 引用ID="x"),
                    dict(citation("", title="施工图设计", 引用ID="x"), 引用原文="未列题名"),
                    citation("GB200-2018", title="站点设计图纸", 引用ID="x")):
            rows, _, gaps = self.resolve([ref], [date_row("2025-06-01")])
            self.assertTrue(gaps)
            self.assertNotIn("项目图纸", rows[0]["核查结果"])

    def test_missing_original_edition_never_uses_a_future_version(self):
        self.history["GB100"] = [edition(NEW, "2026-06-01", previous=OLD)]
        self.titles.return_value = [NEW], self.history
        rows, _, gaps = self.resolve([citation(OLD)], [date_row("2026-05-31")])
        self.assertIn("目录未收录原引版本", str(gaps))
        self.assertIn("未找到覆盖试验期的同名版本", rows[0]["候选说明"])
        self.assertEqual(rows[0]["检索适用规范号"], "")
        self.assertEqual(rows[0]["规范编号"], OLD)

    def test_shared_id_audits_versions_against_each_local_period(self):
        ref = citation(OLD, 引用ID="r", page="1.1")
        ref["来源页"].append("2.1")
        rows, _, gaps = self.resolve([ref], [date_row("2026-05-31"),
                                            date_row("2026-06-02", page="2.1")])
        self.assertEqual([r["来源页"] for r in rows], [["1.1"], ["2.1"]])
        self.assertEqual([r["检索适用规范号"] for r in rows], [OLD, NEW])
        self.assertEqual(len(gaps), 1)
        self.assertIn("试验时已被替代", gaps[0])

    def test_unknown_or_non_test_event_not_promoted(self):
        for label in ["委托日期", "收样", "校准", "签发日期", "受理日期", "标定"]:
            dates = [date_row("2026-04-01", label=label), date_row("2026-04-20", "未确认")]
            rows, issues, _ = self.resolve([citation(NEW)], dates)
            self.assertFalse(issues)
            self.assertFalse(rows[0]["日期依据"])
            self.assertEqual(len(rows[0]["日期线索"]), 2)

    def test_c1_scoped_dates_override_crossing_document_range(self):
        dates = [date_row("2026-05-01至2026-06-02", page="1.2"),
                 date_row("2026-05-01", "特定对象", "强度试验"),
                 date_row("2026-06-02", "特定对象", "密度")]
        trials = [dict(所属页=["1.1"], 试验项目=[dict(项目名称=t, 引用规范=["GB100"]) for t in ("强度", "密度")])]
        rows, issues, _ = self.resolve([citation("GB100")], dates, trials)
        self.assertEqual({r["适用范围"]: r["检索适用规范号"] for r in rows}, {"强度": OLD, "密度": NEW})
        self.assertFalse(issues)
        rows, issues, _ = self.resolve([citation(NEW)], dates[:1])
        self.assertFalse(issues)
        self.assertIn("跨实施日", rows[0]["核查结果"])

    def test_b_local_label_and_malformed_range(self):
        record = dict(day("2026 年 5 月 19 日", "试验检测日期"), 起止日期原文="15时20分～15时28分")
        rows, issues, _ = self.resolve([citation(NEW), citation(OLD, page="1.2")], [record])
        self.assertEqual(rows[0]["检索适用规范号"], OLD)
        self.assertFalse(rows[1]["日期依据"])
        self.assertFalse(issues)
        record["起止日期原文"] = "2026-05-19至日期不明"
        self.assertFalse(self.resolve([citation(NEW)], [record])[1])

    def test_partial_and_ambiguous_references(self):
        rows, _, _ = self.resolve([citation(OLD)], [])
        self.assertEqual(list(self.trial(rows, "GB100-")[0]["_editionNotes"]), [OLD])
        rows, _, _ = self.resolve([citation(OLD), citation(NEW)], [])
        self.assertCountEqual(self.trial(rows, "GB100-")[0]["_editionNotes"], [OLD, NEW])
        refs = [citation("GB100-", 引用ID="a"), citation(OLD, page="2.1", 引用ID="b")]
        rows, _, _ = self.resolve(refs, [])
        self.assertEqual(rows[0]["原编号"], "GB100-")
        self.assertFalse(rows[0]["检索适用规范号"])
        self.assertEqual(rows[0]["同卷完整引用"][0]["批次"], "报告组1")
        refs[1]["来源页"] = ["1.2"]
        rows, _, _ = self.resolve(refs, [])
        self.assertEqual(rows[0]["检索适用规范号"], OLD)
        self.assertIn("未确认", rows[0]["确认状态"])

    def test_both_uses_and_decision_only_method_evidence(self):
        for use in ("检测依据、判定依据", "方法、判定"):
            rows, _, _ = self.resolve([citation(OLD, 用途=use)], [])
            self.assertIn(OLD, self.trial(rows, OLD)[0]["_editionNotes"])
            report = src.search_items([dict(判定依据=[OLD])], "B", rows, ["1.1"], batches)
            self.assertEqual(report[0]["判定依据"], [OLD])
        rows, _, _ = self.resolve([citation(OLD, 用途="判定")], [])
        queries = self.trial(rows, OLD)
        for body, expected in (("强度合格指标", True), ("附录A（规范性）强度试验方法", True)):
            materials = [dict(标准号=OLD, 原文片段=[dict(出处="A.1", 原文=body)])]
            with patch.object(src, "prepare", return_value=(materials, [], [])), patch.object(
                    src, "structured", return_value=([], [])):
                actual, _, _ = src.retrieve(queries, "A")
            self.assertEqual(bool(actual), expected)


if __name__ == "__main__":
    unittest.main()
