import re

from .. import print_report
from ..print_report import PDF_LOCK, build_pdf, compose, pdf


def verify_pdf_version(payload, version):
    if hasattr(print_report, "verify_pdf_version"):
        return print_report.verify_pdf_version(payload, version)
    # delivery-phase2 embeds the subject but does not export a verifier.
    if not payload.startswith(b"%PDF-") or not payload.rstrip().endswith(b"%%EOF"):
        raise ValueError("PDF 不完整")
    with PDF_LOCK, pdf.open(stream=payload, filetype="pdf") as doc:
        if not len(doc) or doc.metadata.get("subject") != version:
            raise ValueError("PDF 版本不一致")
        if len(doc) > 1 and doc.metadata.get("producer") != print_report.PAGED_TEMPLATE:
            raise ValueError("PDF 分页模板不一致")


def render(manifest):
    version = manifest["version"]
    if not re.fullmatch("[0-9a-f]{64}", version):
        raise ValueError("交付版本无效")
    html, _ = compose(manifest["report"])
    payload = build_pdf(manifest["report"], version)
    verify_pdf_version(payload, version)
    return {"html": html.encode(), "pdf": payload}
