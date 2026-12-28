"""Only synthetic receipts. No dependency on any running database or service."""
import unittest
from io import BytesIO
from types import SimpleNamespace

from openpyxl import load_workbook

from backend import public_report as public, public_excel, print_report


def sample(new=True, count=1):
    pages = [dict(file=i, page=1) for i in range(2)]
    reports = [dict(报告编号="报告X", 样品名称="同名") for _ in pages]
    audit = dict(回执协议版本="V5.1.10-B" if new else "V5.1.10",
                 modelRouting=dict(reports=[dict(pages=[f"{i+1}.1"]) for i in range(2)]),
                 standardRows=[dict(规范编号="A-2000", 检索适用规范号="A-2010", 来源页=["1.1"])])
    job = SimpleNamespace(name="合成验证", result=dict(pages=pages, professionalReview=audit),
                          state="部分完成", plan={})
    items = [dict(sectionNo=5, opinionId=f"key-{i}", kind="未分类", scope=["2.1"],
                  location="2.1", detail=f"试件第{i}号的3.2%超过2.5%，与结论冲突。复核原始数据及判定。")
             for i in range(count)]
    view = dict(documents=[dict(name="同名.pdf", pages=1, selected=1) for _ in pages],
                scope=["1.1", "2.1"], reports=reports, groups=[], core=[], originals=[],
                generalOnly=False, opinions=[dict(内容=row["detail"], 类型="结论问题") for row in items],
                resultNotice=dict(kind="partial", emptyText="部分完成"), issues=items,
                standardSummary=dict(text="版本未确认"), cited=["A-2000"],
                coverage=[dict(state="部分完成", gaps=["缺少试件读数"])])
    return public.project(job, view)


class DisplayTests(unittest.TestCase):
    def test_current_issue_links_and_standards(self):
        from backend.workbench import manifest
        from test_c2_display import synthetic

        report = manifest(synthetic())["report"]
        report["issues"][1]["initialDetail"] = "原始说明"
        report["core"] = [dict(
            **dict.fromkeys(public.CORE_VALUES, "2"),
            indicator="", compliance="", transfer="", decision="不合格",
            issues=["X-2", "X-3"], location=dict(text="1.1"))]
        report["reading"].update(
            results=["不合格"], widths=[15, 15, 15, 15, 15, 10, 15],
            versionReview=dict(groups=[], summary="1 处异常"),
            standardIssues=[dict(number="S1", detail="规范已被替代", basis="试验日期",
                                 location=dict(text="报告第 1 页"))])
        with print_report.pdf.open(stream=print_report.build_pdf(report, "a" * 64), filetype="pdf") as doc:
            body = "".join(doc[0].get_text().split())
            self.assertIn("不合格详见问题2详见问题3", body)
            self.assertEqual(len(doc[0].get_links()), 2)
            self.assertEqual(body.count("规范已被替代"), 1)
        book = load_workbook(BytesIO(public_excel.workbook(report, "v")))
        try:
            self.assertEqual(book["问题清单"]["M3"].value, "原始说明")
            self.assertEqual(book["问题清单"]["B6"].value, "S1")
            self.assertEqual(book["问题清单"]["N6"].value, "规范核查")
            self.assertEqual(book["核心数据"]["I2"].value, "不合格")
            self.assertEqual(book["核心数据"]["L2"].hyperlink.location, "'问题清单'!A3")
            self.assertEqual(book["核心数据"]["M2"].hyperlink.location, "'问题清单'!A4")
        finally:
            book.close()

    def test_summary_and_original(self):
        report = sample()
        issue = report["issues"][0]
        self.assertIn("文件2", issue["listSummary"])
        self.assertTrue(issue["listSummary"].endswith(issue["detail"]))
        self.assertEqual(issue["summary"], report["opinions"][0]["content"])
        self.assertIn("复核原始", issue["detail"])
        self.assertIn("缺口", report["bounds"])
        self.assertIn("A-2010", report["versionChecks"][0])
        self.assertFalse(report["standards"][0]["evidence"])
        self.assertNotIn("listSummary", sample(False)["issues"][0])
        book = load_workbook(BytesIO(public_excel.workbook(report, "version")))
        self.assertEqual(book["问题清单"]["C2"].value, issue["detail"])
        self.assertEqual(book["问题清单"]["H2"].value, "key-0")
        book.close()

    def test_paginated(self):
        report = sample(count=58)
        report["technicalNotes"] = ["依据专业推理，核算值为 4.32 MPa。" * 160]
        report["issues"][0]["listSummary"] += "较长的试件标识" * 190 + "行末位置"
        payload = print_report.build_pdf(report, "b" * 64)
        with print_report.pdf.open(stream=payload, filetype="pdf") as doc:
            text = "".join("".join(page.get_text().split()) for page in doc)
            self.assertGreater(len(doc), 1)
            self.assertGreaterEqual(text.count("问题分类"), 2)
            self.assertEqual(text.count("复核原始数据及判定。"), 58)
            self.assertEqual(text.count("3.2%超过2.5%"), 58)
            self.assertIn("缺少试件读数", text)
            self.assertIn("行末位置", text)
            self.assertEqual(text.count("4.32MPa"), 160)
            self.assertEqual(doc.metadata["subject"], "b" * 64)
        with print_report.pdf.open(stream=print_report.build_pdf(sample(False), "a" * 64), filetype="pdf") as doc:
            self.assertEqual(len(doc), 1)


if __name__ == "__main__":
    unittest.main()
