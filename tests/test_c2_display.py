"""Isolated C2 delivery cases; no service, user sessions or live database."""
import unittest
from copy import deepcopy
from io import BytesIO
from types import SimpleNamespace

from fastapi import HTTPException
from openpyxl import load_workbook

from backend import display, print_report, public_excel, public_report, workbench


def synthetic():
    cite = dict(用途="报告判定", 组=1, 来源页=["1.1"], 规范编号="A-001",
                适用范围="范围", 出处="片段", 原文引文="引文")
    audit = dict(engine="V5.1", version=1, publicationVersion=5,
                 回执协议版本=public_report.C2,
                 modelRouting=dict(reports=[], records=[], notes=[]),
                 sections=[dict(section=label, state="已完成") for label in public_report.SECTIONS],
                 errors=[], standardRows=[], modelCitations=[cite, dict(cite), dict(cite, 组=2)],
                 applicableStandards=[dict(cite)], technicalGroups=[dict(组=1, 页=["1.1"])],
                 unassignedIssues=["X-1"], modelResults=[
                    dict(组=1, 结果条件=[dict(条件名称="标识", 原文="甲组", 单位="")],
                         记录表原值="不可辨认", 核算说明="计算注释", 复算结果="23.20")
                 ], reportSummaries=[dict(报告总结论原文="", 结论附注及限定条件="未提供")])
    items = []
    for num, raw in enumerate([
        dict(问题项="相同的标题", 问题说明="位置页ID 1.1。保留第二句。", 原件位置=["页ID 1.1", "页ID 3.5"]),
        dict(检测项目="指标", 子项名称="数值", 问题描述="=测试", 原件位置=["不存在"]),
        dict(问题项="相同的标题", 问题说明="", 依据="有依据"),
        dict(问题描述="报告总结论称。此处原件编号为01‐A-02‑B。", 原件位置=[]),
    ], 1):
        items.append(dict(opinionId=f"X-{num}", section=public_report.SECTIONS[[0, 3, 0, 4][num-1]],
                         original=raw, title="", detail=raw.get("问题说明", raw.get("问题描述", "")),
                         kind="未分类", classification="classification_unavailable", refs=["1.1"]))
    result = dict(findings=items, professionalReview=audit, pages=[dict(file=0, page=1)])
    return SimpleNamespace(id="SYNTH", name="合成", result=result, created=0, ended=1,
                           generation=1, names=["合成.pdf"], plan={}, state="已完成",
                           pending={}, decisions={})


class DeliveryTests(unittest.TestCase):
    def test_dispatch_categories(self):
        report = dict(id="R", pages=["1.1"], direct=[1], support=[2])
        old = display.dispatch_rows(dict(dispatch=dict(reports=[report])))[0]["detail"]
        self.assertNotIn("用途未确认", old)
        report["uncertain"] = [3]
        current = display.dispatch_rows(dict(dispatch=dict(reports=[report])))[0]["detail"]
        self.assertIn("直接记录 1，支撑记录 2，用途未确认 3", current)

    def test_core_and_historical_originals(self):
        for legacy in (False, True):
            job = synthetic()
            audit = job.result["professionalReview"]
            original = dict(报告编号="BG-7", 报告总结论原文="符合要求", 结论附注及限定条件="仅限送检样品")
            if legacy:
                audit.pop("reportSummaries")
                audit["sectionOutputs"] = {"框架-1": {"报告总结论": [original]}}
            else:
                audit["reportSummaries"] = [original]
            row, = workbench.manifest(job)["report"]["originals"]
            self.assertEqual(row["content"], "符合要求")
            self.assertEqual(row["conditions"], "仅限送检样品")

    def test_source_fields(self):
        job = synthetic()
        before = deepcopy(job.result)
        report = workbench.manifest(job)["report"]
        self.assertEqual(job.result, before)
        first, second, third, fourth = report["issues"]
        self.assertEqual(first["listSummary"], "相同的标题\n位置页ID 1.1。保留第二句。")
        self.assertEqual(first["location"]["text"], "页ID 1.1、页ID 3.5")
        self.assertEqual([r["ref"] for r in first["location"]["links"]], ["1.1"])
        self.assertEqual(second["listSummary"], "指标 · 数值\n=测试")
        self.assertFalse(second["location"]["links"])
        self.assertEqual(third["basis"], "有依据")
        self.assertEqual(third["detail"], "")
        self.assertTrue(third["notice"])
        self.assertIn("01‐A-02‑B", fourth["listSummary"])
        self.assertEqual(report["originals"][0]["conditions"], "未提供")
        self.assertIn("甲组", report["technicalNotes"][0])
        self.assertIn("不可辨认", report["technicalNotes"][0])
        self.assertIn("X-1", str(report["sections"][4]["gaps"]))
        self.assertEqual([c["status"] for c in report["standards"][0]["evidence"]],
                         ["已匹配", "已匹配", "未匹配"])

    def test_export(self):
        report = workbench.manifest(synthetic())["report"]
        data = print_report.build_pdf(report, "c" * 64)
        with print_report.pdf.open(stream=data, filetype="pdf") as doc:
            body = "".join("".join(p.get_text().split()) for p in doc)
            for text in ("01‐A-02‑B", "相同的标题", "保留第二句", "已匹配", "未匹配", "X-4"):
                self.assertIn(text, body)
        long = "=A1" + "连续文字" * 9000 + "结束"
        report["issues"][1]["detail"] = long
        book = load_workbook(BytesIO(public_excel.workbook(report, "v")))
        cell = book["问题清单"]["G3"]
        self.assertEqual(cell.data_type, "s")
        parts = list(book["超长文本续行"].iter_rows(min_row=2, values_only=True))
        self.assertEqual(long, cell.value + "".join(x[-1] for x in parts))
        self.assertTrue(all(x[1] == "X-2" and x[3] == "问题说明" for x in parts))
        book.close()

    def test_conflicting_index(self):
        job = synthetic()
        job.result["findings"][1]["opinionId"] = "X-1"
        data = workbench.manifest(job, require_export=False)
        self.assertTrue(data["readOnly"])
        self.assertEqual(len(set(i["key"] for i in data["report"]["issues"])), 4)
        self.assertEqual(job.result["findings"][1]["opinionId"], "X-1")
        with self.assertRaises(HTTPException):
            workbench.manifest(job)
