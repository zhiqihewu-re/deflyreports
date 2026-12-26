"""Build an original-page manifest without interpreting a document's contents."""

from math import ceil

from PIL import Image

from .documents import PDF_LOCK, pdfium
from .v4_images import PAGE_SIZE


def manifest(paths, roles):
    pages = []
    for index, path in enumerate(paths):
        role = roles[index] if roles else ""
        if role not in ("", "报告", "记录", "委托", "任务", "附件", "规范", "待确认"):
            raise ValueError("未知文书用途")

        def add(number, size, state):
            pages.append(
                dict(
                    file=index,
                    page=number,
                    role=role or "待确认",
                    lines=[],
                    declaredRole=role or None,
                    source=state,
                    imageSize=size,
                )
            )

        ext = path.suffix.lower()
        if ext == ".pdf":
            with PDF_LOCK:
                try:
                    document = pdfium.PdfDocument(path)
                except (ValueError, RuntimeError, OSError, pdfium.PdfiumError):
                    add(1, None, "文件或页缺失")
                    continue
                try:
                    if len(document) > 300:
                        raise ValueError("PDF 超过 300 页")
                    for i in range(len(document)):
                        try:
                            width, height = document.get_page_size(i)
                            scale = min(2.5, PAGE_SIZE / max(width, height))
                            add(
                                i + 1,
                                [ceil(width * scale), ceil(height * scale)],
                                "原图",
                            )
                        except (ValueError, RuntimeError, pdfium.PdfiumError):
                            add(i + 1, None, "文件或页缺失")
                    if not len(document):
                        add(1, None, "文件或页缺失")
                finally:
                    document.close()
        elif ext in (".jpg", ".jpeg", ".png"):
            try:
                with Image.open(path) as image:
                    if image.width * image.height > 30_000_000:
                        raise ValueError("图片过大")
                    factor = min(1, PAGE_SIZE / max(image.size))
                    add(1, [max(1, round(x * factor)) for x in image.size], "原图")
            except (OSError, Image.DecompressionBombError):
                add(1, None, "文件或页缺失")
        else:
            add(1, None, "此格式缺少原图，请转为 PDF")
    return pages
