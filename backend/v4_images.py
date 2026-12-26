"""Render the already authorized page, before any role-specific clipping."""

import base64
from io import BytesIO

from PIL import Image

from .documents import PDF_LOCK, pdfium

PAGE_SIZE = 1800
JPEG_QUALITY = 90


def render(path, page, size=PAGE_SIZE):
    if page < 1:
        raise ValueError("原件页号无效")
    if path.suffix.lower() != ".pdf":
        if page != 1:
            raise ValueError("图像原件页号无效")
        with Image.open(path) as src:
            src.thumbnail((size, size))
            return src.convert("RGB")

    with PDF_LOCK:
        doc = pdfium.PdfDocument(path)
        try:
            p = doc[page - 1]
            scale = min(4 if size > 1800 else 2.5, size / max(p.get_size()))
            return p.render(scale=scale).to_pil().convert("RGB")
        finally:
            doc.close()


def encode_image(img):
    buf = BytesIO()
    img.save(buf, "JPEG", quality=JPEG_QUALITY)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
