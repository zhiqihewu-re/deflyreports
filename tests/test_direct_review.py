"""Offline submission and publication checks, using synthetic materials only."""
from io import BytesIO
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from fastapi import HTTPException, UploadFile
from backend import intake, issues, main
from test_c2_display import synthetic


class DirectReviewTests(TestCase):
    def test_absent_actions(self):
        paths = {route.path for route in main.app.routes if hasattr(route, "path")}
        self.assertNotIn("/api/review/estimate", paths)
        self.assertNotIn("/api/jobs/{id}/decisions/{idx}", paths)
        self.assertNotIn("/api/handling/{key}/{idx}", paths)

    def test_folder_association_and_ambiguity(self):
        files = [UploadFile(filename=x, file=BytesIO(b"fixture"))
                 for x in ("报告A.pdf", "报告B.pdf", "记录.pdf", "委托.pdf")]
        with patch("backend.upload_groups.batch_preview", return_value=[]):
            self.assertEqual(intake.batches(files, '["a","b","b","a"]'), [[0,3],[1,2]])
            self.assertEqual(files[0].file.tell(), 0)
            with self.assertRaises(HTTPException):
                intake.batches(files, "[]")

    def test_reading_sequence_survives_filtering(self):
        job = synthetic()
        row = dict(job=job.id, readOnly=False, opinionId="X-4", kind="未分类", title="", actual="", basis="")
        rows = list(issues.reading_rows(SimpleNamespace(get=lambda *args:job), [row]))
        self.assertEqual(rows[0]["number"], 4)
        self.assertIn("01‐A-02‑B", rows[0]["actual"])

    def test_unclassified_is_delivered(self):
        from backend.integration.projection import project
        from backend.workbench import manifest
        m = manifest(synthetic(), require_export=False)
        result = project("test", 1, m, [])
        counts = result["issue_count"]
        self.assertEqual(counts["total"], 4)
        self.assertEqual(counts["unclassified"], 4)
        self.assertEqual(counts["by_category"]["未分类"], 4)
        self.assertEqual(counts["qt"], 0)
        self.assertEqual(result["rule_summary"][3]["original"]["detail"], m["report"]["issues"][3]["detail"])
        self.assertEqual(result["three_section_analysis"], m["report"]["reading"]["three_section_analysis"])
