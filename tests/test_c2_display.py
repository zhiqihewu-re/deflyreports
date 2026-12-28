"""Isolated C2 delivery cases; no service, user sessions or live database."""
import unittest
from copy import deepcopy
from io import BytesIO
from types import SimpleNamespace

from fastapi import HTTPException
from openpyxl import load_workbook

from backend import display, print_report, public_excel, public_report, workbench
from backend import document_groups, model_dispatch, review_summary, v51_coverage, v5_contract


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
    def test_document_groups_keep_reference_scope_and_calculation_identity_in_exports(self):
        job = synthetic()
        job.result["pages"] = [dict(file=0, page=i) for i in range(1, 5)]
        pages = [f"1.{i}" for i in range(1, 5)]
        docs = [
            dict(文书ID=k, 文书名称=k, 文书类型="资料", 文书编号="N-" + k,
                 组成页=[dict(页ID=p, 内容范围="")],
                 对象标识=[dict(标识名称="样品编号", 标识原文="YP-" + k, 来源页=p)])
            for k, p in zip("ABCD", pages)]
        raw = dict(
            文书身份=docs, 规范信息=dict(试验日期=[dict(来源页="1.2", 日期原文="2026-04-06")]),
            报告审查组=[dict(报告组="R", 主审文书=["A"], 参考文书=[dict(文书ID="D")],
                        关联记录=[dict(文书ID=k, 用途="直接记录", 对应范围="试件", 依据页=[p])
                              for k, p in zip("BC", pages[1:3])])],
            记录审查组=[dict(记录组="J", 主审文书=["B", "C"], 参考文书=[dict(文书ID="D")])],
            未确认关联=[], 报告核心数据=[dict(报告组="R", 报告编号="N-A")], 记录试验参数=[])
        frame, _ = document_groups.project_frame(raw, pages)
        plan = model_dispatch.ledger()
        roles, groups, _ = model_dispatch.assemble(frame, plan, pages)
        document_groups.attach(raw, plan, groups, pages)
        plan["reports"][0]["direct"] = [1]
        audit = job.result["professionalReview"]
        calls = {"通用": pages, "框架": pages, "技术": pages[1:], "核心": ["1.1", "1.4"], "结论": []}
        outputs = {role+"-1": {"已回执": "是"} for role in calls}
        outputs["框架-1"] = raw
        audit.update(回执协议版本=v5_contract.REVISION, modelRouting=plan, 页角色=roles,
                     dispatchFrame=frame, sectionOutputs=outputs,
                     generalOnly=False, classificationRequested=False, classificationStatus="无正式问题，未派发",
                     conclusionBatches=1, sources=[], completed=[dict(role=r, batch=1) for r in calls],
                     technicalGroups=[dict(组=1, 页=pages[1:3])],
                     requestStates=[dict(role=r, batch=1, images=imgs, state="已返回")
                                    for r, imgs in calls.items()])
        for part in audit["sections"]:
            part["count"] = 0
        audit["modelResults"][0].update(来源文书ID="C", 来源页=["1.3"])
        coverage = audit["coverage"] = v51_coverage.deliver(job.result, {"pages": pages})
        self.assertEqual(coverage["execution"], "已完成", coverage)
        self.assertEqual(coverage["dispatch"]["records"][0]["referencePages"], ["1.4"])
        self.assertIn("1.4", str(coverage["sections"][2]["reviewed"]))
        _, _, _, dates = review_summary._date_index(audit)
        self.assertEqual(set(dates), {"文书 B"})
        before = deepcopy(job.result)
        report = workbench.manifest(job)["report"]
        self.assertEqual(job.result, before)
        self.assertEqual(report["pageCount"], 4)
        self.assertTrue(report["fullText"])
        self.assertEqual(report["profiles"][0]["样品编号"], "YP-A")
        self.assertIn("来源文书 C", report["technicalNotes"][0])
        self.assertIn("第 3 页", report["technicalNotes"][0])
        self.assertNotIn("第 2 页", report["technicalNotes"][0])
        for index in (2, 3):
            self.assertIn("参考页 1.4", report["sections"][index]["transfers"][0])
        book = load_workbook(BytesIO(public_excel.workbook(report, "v")))
        self.assertIn("来源文书 C", book["试验过程"]["A2"].value)
        self.assertIn("参考页 1.4", book["资料转交"]["B2"].value)
        book.close()
        with print_report.pdf.open(stream=print_report.build_pdf(report, "d" * 64), filetype="pdf") as pdf:
            body = "".join("".join(p.get_text().split()) for p in pdf)
            self.assertNotIn("来源文书C", body)
            self.assertNotIn("参考页1.4", body)
            self.assertEqual(len(pdf), 1)
        # A real extra image still differs from the requested primary + reference union.
        audit["requestStates"][2]["images"] = ["1.2", "1.3", "1.1"]
        status = v51_coverage.execution(audit, job.result["pages"], {"pages": pages})
        self.assertIn("未确认派发 1.4", str(status["pending"]))
        self.assertIn("派发范围不符", str(status["pending"]))

    def test_review_evidence_keeps_sources_in_report(self):
        job = synthetic()
        audit = job.result["professionalReview"]
        audit["回执协议版本"] = v5_contract.REVISION
        audit["modelResults"][0]["对象及测次"] = "乙组复测"
        audit["coreRows"] = [dict(报告组=1, 来源页=["1.1"], 检测项目="比例",
                                  报告原判定="原判甲", 指标比较="要求对照",
                                  报告值比较式="20/30", 记录及复算比较式="20/31")]
        report = workbench.manifest(job)["report"]
        self.assertIn("乙组复测", str(report["technicalNotes"]))
        row, = report["core"]
        self.assertEqual(row["indicator"], "要求对照")
        self.assertIn("原判甲", row["decision"])
        self.assertIn("报告值比较式 20/30", row["compliance"])
        self.assertIn("记录及复算比较式 20/31", row["compliance"])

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
            self.assertEqual(len(doc), 1)
            self.assertEqual(doc.metadata["subject"], "c" * 64)
            for token in ("已匹配", "未匹配", "X-4", "范围说明", "计算注释", "原文引文"):
                self.assertNotIn(token, body)
            for text in ("01‐A-02‑B", "相同的标题", "保留第二句", "问题分级表", "A-001", "有依据"):
                self.assertIn(text, body)
        long = "=A1" + "连续文字" * 9000 + "结束"
        report["issues"][1]["detail"] = long
        report["issues"][1]["display"]["detail"] = long
        report["issues"][1]["display"]["detail"] = long
        book = load_workbook(BytesIO(public_excel.workbook(report, "v")))
        cell = book["问题清单"]["G3"]
        self.assertEqual(cell.data_type, "s")
        parts = list(book["超长文本续行"].iter_rows(min_row=2, values_only=True))
        self.assertEqual(long, cell.value + "".join(x[-1] for x in parts))
        self.assertTrue(all(x[1] == "X-2" and x[3] == "问题说明" for x in parts))
        book.close()

    def test_continuous_review_location_and_full_text(self):
        job = synthetic()
        raw = job.result["findings"][0]["original"]
        raw["原件位置"] = ["页ID: 1.1", "页ID： 3.2"]
        raw["问题说明"] = "连续文字" * 300 + "末尾意见"
        report = workbench.manifest(job)["report"]
        self.assertEqual([x["ref"] for x in report["issues"][0]["location"]["links"]], ["1.1"])
        self.assertEqual(report["reading"]["ranges"], {"未分类": "1–4"})
        self.assertFalse(workbench._paged(report))
        data = print_report.build_pdf(report, "a" * 64)
        workbench._verify_pdf_version(data, "a" * 64, workbench._paged(report))
        with print_report.pdf.open(stream=data, filetype="pdf") as doc:
            self.assertIn(raw["问题说明"], "".join(doc[0].get_text().split()))

    def test_workbench_and_integration_share_reading_order(self):
        from backend.integration.projection import project
        job = synthetic()
        for finding in job.result["findings"]:
            finding["kind"] = "不规范"
            finding["classification"] = "llm"
        data = workbench.manifest(job)
        report = data["report"]
        result = project("review", "2026-12-28", data, [])
        parts = result["three_section_analysis"]
        self.assertEqual(parts, report["reading"]["three_section_analysis"])
        self.assertEqual([p["id"] for p in parts], ["analysis", "issues", "conclusion"])
        self.assertEqual(result["meta"]["issueCount"], len(report["issues"]))
        self.assertEqual(len(result["rule_summary"]), len(report["issues"]))
        for n, (issue, rule) in enumerate(zip(report["issues"], result["rule_summary"], strict=True), 1):
            self.assertEqual(n, issue["number"])
            self.assertEqual(issue["grade"], "不规范")
            self.assertIn(f'{n}. 【不规范行为】{issue["display"]["listSummary"]}', parts[1]["text"])
            self.assertEqual(rule["display_name"], issue["display"]["listSummary"])
        self.assertNotIn("X-1", parts[1]["text"])
        self.assertNotIn("范围说明", parts[0]["text"])

    def test_reading_copy_and_adaptive_widths(self):
        row = dict.fromkeys(public_report.CORE_VALUES, "3")
        row["recorded"] = "钢绞线原始记录" * 6
        widths = public_report.column_widths([row], ["相符"])
        self.assertAlmostEqual(sum(widths), 100, delta=.05)
        self.assertGreater(widths[4], widths[3])
        report = workbench.manifest(synthetic())["report"]
        self.assertIn("收到 1 份文件", report["overview"])
        self.assertNotIn("本卷仍有内容待核实", report["reading"]["notice"])
        item = report["issues"][0]
        self.assertIn("页ID 1.1", item["detail"])
        self.assertEqual(item["detail"], item["display"]["detail"])

    def test_address_is_verified_without_editing_prose(self):
        job = synthetic()
        audit = job.result["professionalReview"]
        audit["dispatchFrame"] = {"文书身份": [{"页ID": "1.1", "文书ID": "DOC-RPT-01"}]}
        raw = job.result["findings"][0]["original"]
        raw["原件位置"] = ["DOC-RPT-01 1.1"]
        raw["问题说明"] = "记录表（页ID 1.1）与记录表（页ID 1.9）不符。按 1.2 kN，条款6.3.5。"
        job.result["findings"][0]["refs"] = []
        row = workbench.manifest(job)["report"]["issues"][0]
        self.assertEqual(row["display"]["detail"], raw["问题说明"])
        self.assertEqual(row["location"]["links"][0]["ref"], "1.1")
        raw["原件位置"] = ["DOC-REC-01 1.1"]
        row = workbench.manifest(job)["report"]["issues"][0]
        self.assertEqual(row["location"]["links"], [])

    def test_conflicting_index(self):
        job = synthetic()
        job.result["findings"][1]["opinionId"] = "X-1"
        data = workbench.manifest(job, require_export=False)
        self.assertTrue(data["readOnly"])
        self.assertEqual(len(set(i["key"] for i in data["report"]["issues"])), 4)
        self.assertEqual(job.result["findings"][1]["opinionId"], "X-1")
        with self.assertRaises(HTTPException):
            workbench.manifest(job)
