import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from backend import print_report
from backend.integration import annotations, progress, artifacts


class ExportContract(unittest.TestCase):
    def test_multi_page_identity(self):
        version = "e" * 64
        with print_report.pdf.open() as doc:
            doc.new_page()
            doc.new_page()
            doc.set_metadata({"subject":version, "producer":print_report.PAGED_TEMPLATE})
            payload = doc.tobytes()
            artifacts.verify_pdf_version(payload, version)
            with self.assertRaises(ValueError):
                artifacts.verify_pdf_version(payload, "0" * 64)
            with self.assertRaises(ValueError):
                artifacts.verify_pdf_version(payload[:-12], version)
            doc.set_metadata({"subject":version, "producer":print_report.TEMPLATE})
            with self.assertRaises(ValueError):
                artifacts.verify_pdf_version(doc.tobytes(), version)

    def test_validated_locations(self):
        card = dict(opinionId="i", refs=["1.1","2.2","3.3"],
                    original={"原件位置":["DOC-01 页ID 1.1 试验温度","页ID 2.2","页ID 1.1","强度 3.3","页ID 4.4"]})
        manifest = dict(result=dict(findings=[card]), scope=["1.1","2.2","3.3","4.4"],
                        report=dict(issues=[dict(key="i")]))
        targets, = annotations.from_manifest(manifest)
        self.assertEqual([(v.index,v.page) for v in targets],[(0,1),(1,2)])
        manifest["scope"] = ["1.1"]
        self.assertEqual(annotations.from_manifest(manifest)[0].index,0)
        card["original"]["原件位置"] = "数值 1.1"
        self.assertEqual(annotations.from_manifest(manifest)[0].index,-1)

    def test_grade_milestone(self):
        queue = Mock()
        item = dict(role="分级", batch=1, state="已返回")
        progress.mirror(queue,"key", SimpleNamespace(result={"professionalReview":{"requestStates":[item]}}))
        queue.public_log.assert_called_once()

    def test_scan_page_notes_and_secondary_files(self):
        from hashlib import sha256
        from pathlib import Path
        from tempfile import TemporaryDirectory
        card = dict(opinionId="i", refs=["1.1","2.2","3.3"],
                    original={"原件位置":["DOC-01 页ID 1.1 试验温度","页ID 2.2","页ID 1.1","强度 3.3","页ID 4.4"]})
        manifest = dict(result=dict(findings=[card]), scope=["1.1","2.2","3.3","4.4"],
                        report=dict(issues=[dict(key="i")]))
        card["original"]["原件位置"] = ["1.1 签名栏", "页ID 2.2 温度栏"]
        result = {"annotation_commands": [], "annotated_pdf_urls": [],
                  "rule_summary": [{"display_name": "签名及温度缺失"}]}
        with TemporaryDirectory() as folder:
            sources = []
            for index in range(2):
                with annotations.pdf.open() as doc:
                    doc.new_page()
                    doc.new_page()
                    body = doc.tobytes()
                Path(folder, f"{index}.pdf").write_bytes(body)
                sources.append(dict(pages=2, original=True, name=f"{index}.pdf",
                                    pdf_sha256=sha256(body).hexdigest()))
            assets = annotations.annotate("case", Path(folder), sources,
                                          annotations.from_manifest(manifest), result)
            self.assertEqual(result["meta"]["annotationCounts"]["verifiedPages"],2)
            self.assertEqual(result["meta"]["annotationCounts"]["resolved"],0)
            self.assertEqual(len(result["annotation_commands"]),1)
            self.assertEqual(len(assets),2)
            for i in range(2):
                with annotations.pdf.open(stream=assets[str(i)],filetype="pdf") as check:
                    self.assertEqual(len(check),3)
                    page = check[i]
                    self.assertIn("签名及温度缺失",next(page.annots()).info["content"])
                    self.assertEqual(list(check[1-i].annots()),[])
