"""PDF generation for the application's escaped, self-contained print document."""

import os
import signal
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

FONT_CSS = """
html, body, table, th, td, button, input {
    font-family: ReportSans, "DejaVu Sans", sans-serif;
}
@page { font-family: ReportSans, "DejaVu Sans", sans-serif; }
"""
CONFIG = "/opt/print/fonts.conf"


def _render_document(html):
    from weasyprint import HTML
    from weasyprint.urls import URLFetcher

    fetch = URLFetcher(allowed_protocols=("data",), allow_redirects=False, fail_on_errors=True)
    return HTML(string=html, media_type="print", url_fetcher=fetch).write_pdf()

def render(html: str) -> bytes:
    """Run in a fresh process, without inheriting service secrets or the API event loop."""
    if not isinstance(html, str) or not html.strip():
        raise ValueError("打印稿为空")
    with TemporaryDirectory(prefix="report-print-") as work:
        env = {
            "PATH": os.defpath + ":/usr/local/bin",
            "HOME": work,
            "TMPDIR": work,
            "XDG_CONFIG_HOME": work,
            "XDG_CACHE_HOME": work,
            "FONTCONFIG_FILE": CONFIG,
            "LANG": "C.UTF-8",
            "TZ": "UTC",
        }
        with subprocess.Popen(
            [sys.executable, "-I", "-B", str(Path(__file__).resolve())],
            cwd=work,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        ) as proc:
            try:
                pdf, _ = proc.communicate(html.encode("utf8"), timeout=90)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.communicate()
                raise RuntimeError("PDF 打印超时") from None
            if proc.returncode or not pdf.startswith(b"%PDF-"):
                raise RuntimeError("PDF 打印失败")
            return pdf


if __name__ == "__main__":
    sys.stdout.buffer.write(_render_document(sys.stdin.buffer.read().decode("utf8")))
