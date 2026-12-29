"""No model, database, or live catalog required."""
import unittest
from unittest.mock import patch

from test_c1_sources import src, citation, date_row, edition, OLD, NEW


class StandardIssueTests(unittest.TestCase):
    def test_drawing_stays_locatable_without_alert_or_standard_count(self):
        from backend.public_report import standard_issues, version_review
        from backend.c1_frame import PROJECT_DRAWING

        plan = dict(number="", code="《厂房施工图设计》", result=PROJECT_DRAWING, start="2023-01-01",
                    end="2023-01-01", dateScope="同页", location=dict(text="1.2"))
        review = version_review([plan])
        self.assertEqual(review["groups"][0]["references"][0]["location"]["text"], "1.2")
        self.assertFalse(review["alerts"] or review["exceptions"] or standard_issues(review))
        self.assertEqual(review["period"], "")
        self.assertNotIn("版本适用", review["summary"])
        self.assertIn("图纸引用 1 处", review["summary"])
        standard = dict(plan, number="GB/T 100-2026", result="版本适用", start="2026-02-01", end="2026-02-01")
        review = version_review([plan, standard])
        self.assertIn("1 项规范，1 处引用", review["summary"])
        self.assertEqual(review["period"], "2026-02-01")
        self.assertFalse(standard_issues(review))

    def test_group_by_edition_and_preserve_all_locations(self):
        from backend.public_report import version_review, standard_issues

        def citation(code, page, date, result="试验时已被替代"):
            return dict(number=code, code=code, result=result, effective="", replaced="2025-01-01",
                        start=date, end=date, dateScope="同页",
                        location=dict(text=page, links=[dict(ref=page, label=page)]))

        reviews = version_review([
            citation("GB/T 1-2020", "1.1", "2026-01-01"),
            citation("GB/T1-2020", "1.1", "2026-01-01"),
            citation("GB/T1-2020", "2.1", "2026-02-01"),
            citation("GB/T1-2020", "3.1", "2024-01-01", "版本适用"),
            citation("GB/T1", "4.1", "", "未写版本年份"),
        ])
        a, b = standard_issues(reviews)
        self.assertEqual(len(reviews["alerts"]), 4)
        self.assertEqual(a["citationCount"], 3)
        self.assertEqual([r["ref"] for r in a["location"]["links"]], ["1.1", "2.1"])
        self.assertIn("2026-01-01", a["basis"])
        self.assertIn("2026-02-01", a["basis"])
        self.assertEqual(b["reason"], "版本号缺年份")
        self.assertEqual(b["number"], "S2")


class TrialDateTests(unittest.TestCase):
    def setUp(self):
        self.docs = [
            dict(页ID="1.1", 文书ID="report", 文书类型="报告", 审查归属=[dict(角色="报告", 组号="A")]),
            dict(页ID="2.1", 文书ID="record", 文书类型="记录", 审查归属=[dict(角色="记录", 组号="R")]),
            dict(页ID="3.1", 文书ID="order", 文书类型="委托单"),
            dict(页ID="4.1", 文书ID="certificate", 文书类型="产品合格证"),
        ]
        self.catalog = {"GB100": [edition(OLD), edition(NEW, "2026-06-01", previous=OLD)]}

    def check_row(self, dates, page="3.1", **fields):
        info = dict(文书身份=self.docs, 试验日期=dates, 规范号=[citation(OLD, page=page, **fields)],
                    记录试验参数=[dict(文书ID="record", 报告关系=[dict(报告组="A", 用途="直接记录")])])
        batches = {d["页ID"]: "文书 " + d["文书ID"] for d in self.docs}
        with patch.object(src.standards, "histories", return_value=self.catalog):
            return src.resolve(info, batches)[0][0]

    def test_shared_span_and_boundary(self):
        dates = [date_row("2026-05-30"), date_row("2026-05-31", page="2.1")]
        r = self.check_row(dates)
        self.assertEqual((r["试验开始"], r["试验结束"], r["核查结果"]), ("2026-05-30", "2026-05-31", "符合"))
        dates[1]["日期原文"] = "2026-06-01"
        self.assertIn("跨实施日", self.check_row(dates)["核查结果"])
        self.assertEqual(self.check_row(dates, "1.1")["核查结果"], "符合")

    def test_same_page_and_specific_object(self):
        self.docs.append(dict(self.docs[1], 页ID="2.2"))
        dates = [dict(date_row(day, "特定对象", name, page=page), 适用项目="强度")
                 for day, name, page in [("2026-05-30", "编号1", "2.1"), ("2026-06-02", "编号2", "2.2")]]
        r = self.check_row(dates, "2.1", 适用范围="强度", 适用对象原文="材料")
        self.assertEqual((r["核查结果"], r["日期范围来源"]), ("符合", "同页同项目"))
        r = self.check_row(dates, "2.1", 适用范围="强度", 适用对象原文="编号2")
        self.assertEqual(r["核查结果"], "试验时已被替代")

    def test_no_cross_report_or_factory_borrowing(self):
        dates = [date_row("2026-05-31")]
        self.assertEqual(self.check_row(dates, "2.1")["日期范围来源"], "同一报告组")
        self.assertEqual(self.check_row(dates, "4.1")["核查结果"], "厂家材料单独核查")
        self.docs.append(dict(页ID="5.1", 文书ID="other", 文书类型="报告", 审查归属=[dict(角色="报告", 组号="B")]))
        self.assertEqual(self.check_row(dates)["核查结果"], "试验日期归属未确定")
        self.assertFalse(self.check_row(dates, "5.1")["日期依据"])

    def test_missing_dates_are_distinct(self):
        days = [date_row("2026-05-30", label=x) for x in ["收样日期", "委托日期", "出厂日期", "报告日期"]]
        self.assertEqual(self.check_row(days)["核查结果"], "未取得试验日期")
        self.catalog["GB100"][0]["implement_date"] = None
        self.assertEqual(self.check_row([date_row("2026-05-31")])["核查结果"], "规范实施日期待核实")

    def test_project_dates_do_not_widen_another_citation(self):
        days = [date_row("2026-06-12至2026-07-01", page="2.1"),
                dict(date_row("2026-05-14", "特定对象", "龄期试件", page="2.1"), 适用项目="强度")]
        for page in ("1.1", "2.1", "3.1"):
            for scope in ("", "细度"):
                r = self.check_row(days, page, 适用范围=scope)
                self.assertEqual((r["试验开始"], r["核查结果"]), ("2026-06-12", "试验时已被替代"))
        self.assertEqual(self.check_row(days, "2.1", 适用范围="强度")["试验开始"], "2026-05-14")
        self.assertFalse(self.check_row(days[1:], "3.1")["日期依据"])
