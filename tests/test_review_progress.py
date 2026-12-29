"""Only saved group state is projected; no review or model call is started."""
import unittest
from copy import deepcopy
from io import BytesIO

from openpyxl import load_workbook

from backend import print_report, public_excel, public_report, review_summary, v5_contract, v51_coverage, workbench
from backend.c1_frame import PROJECT_DRAWING
from test_c2_display import synthetic


class ProgressTests(unittest.TestCase):
    def test_project_drawings_are_not_counted_as_standards(self):
        summary, _ = review_summary._standards(dict(standardRows=[
            dict(规范编号="GB123-2023", 核查结果="符合"),
            dict(规范编号="", 核查结果=PROJECT_DRAWING),
        ]))
        self.assertEqual((summary["total"], summary["passed"]), (1, 1))
        self.assertIn("图纸", summary["text"])

    def test_explicit_technical_links_are_not_new_findings_or_model_fields(self):
        job = synthetic()
        audit = job.result["professionalReview"]
        audit["回执协议版本"] = v5_contract.REVISION
        card = job.result["findings"][0]
        card.update(section=public_report.SECTIONS[2], sourceBatch=1, scope=["1.1"])
        audit["coreRows"] = [dict(报告组=1, 来源页=["1.1"], 检测项目="试验甲",
                                  关联技术意见=[card["opinionId"], "unknown"], 单项判定="符合")]
        audit["methodCandidates"] = [dict(报告组=1, 标准号=["GB123-2023"])]
        coverage = self.coverage(job)
        audit["coverage"] = v51_coverage.seal(review_summary.new_coverage(coverage, audit))
        before = deepcopy(job.result)
        report = workbench.manifest(job)["report"]
        self.assertEqual(before, job.result)
        self.assertEqual(report["core"][0]["issues"], [card["opinionId"]])
        self.assertNotIn("关联技术意见", report["core"][0]["original"])
        self.assertIn("试验甲", report["reading"]["notice"])
        self.assertIn("仅作检测依据参考", report["reading"]["notice"])
        self.assertEqual(len(report["issues"]), len(job.result["findings"]))

    def coverage(self, job):
        audit = job.result["professionalReview"]
        for stage in audit["sections"]:
            stage.setdefault("count", 0)
        status = v51_coverage.base(audit)
        status.update(execution=job.state, dispatch=dict(
            records=[dict(pages=g["页"]) for g in audit["technicalGroups"]], reports=[], notes=[],
        ))
        return status

    def test_running_and_failed_groups_do_not_count_as_replies(self):
        groups = [dict(组=1, 状态="已返回", 结束=1, 补充批次=4),
                  dict(组=2, 状态="审查中"), dict(组=3, 状态="未完成", 结束=2)]
        self.assertEqual(review_summary.technical_progress(groups, 3), "已返回 1/3 组")
        groups[1].update(状态="已返回", 结束=3)
        self.assertEqual(review_summary.technical_progress(groups, 3), "已返回 2/3 组")

    def test_missing_primary_reply_reaches_each_reading_format(self):
        job = synthetic()
        job.state = "部分完成"
        audit = job.result["professionalReview"]
        audit["technicalGroups"] = [dict(组=1, 状态="未完成", 页=["1.1"])]
        coverage = self.coverage(job)
        coverage["sections"][2].update(state="未完成", gaps=["未取得有效回执"])
        audit["coverage"] = v51_coverage.seal(review_summary.new_coverage(coverage, audit))
        original = deepcopy(job.result)
        data = workbench.manifest(job)
        self.assertEqual(job.result, original)
        report = data["report"]
        notice = report["reading"]["notice"]
        self.assertIn("已返回 0/1 组", notice)
        self.assertIn("文件 1 第 1 页", notice)
        self.assertIn(notice, str(report["reading"]["three_section_analysis"]))
        self.assertIn(notice, print_report.compose(report)[0])
        book = load_workbook(BytesIO(public_excel.workbook(report, data["version"])), read_only=True)
        try:
            self.assertIn(notice, dict(book.active.values)["范围说明"])
        finally:
            book.close()

    def test_pending_standards_do_not_change_completed_job_or_old_publication(self):
        job = synthetic()
        audit = job.result["professionalReview"]
        coverage = self.coverage(job)
        coverage["sections"][1]["gaps"] = ["目录候选不唯一"]
        audit["coverage"] = v51_coverage.seal(review_summary.new_coverage(coverage, audit))
        report = workbench.manifest(job)["report"]
        self.assertEqual(report["state"], "已完成")
        self.assertIn("规范引用尚未核实", report["reading"]["notice"])
        audit["coverage"]["deliveryRevision"] = 263
        self.assertEqual(workbench.manifest(job)["report"]["reading"]["notice"], "")
