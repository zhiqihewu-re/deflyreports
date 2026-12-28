from .delivery import Download, safe_name
"""Prepare tenant-scoped uploads, configured remote sources and isolated fixtures."""

from base64 import b64decode
from hashlib import sha256
from html import escape
from io import BytesIO
from pathlib import Path
from urllib.parse import unquote, urlsplit

from ..print_report import PDF_LOCK, pdf

EXT = [".pdf", ".doc", ".docx", ".txt", ".md", ".xlsx", ".xls", ".html", ".htm"]
MAX = 100 * 1024**2


def convert(raw, ext):
    if ext == ".pdf":
        return raw
    if ext in (".doc", ".docx", ".xls", ".xlsx"):
        from .office import render_office

        return render_office(raw, ext)
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("文本编码无法核验，请提供 UTF-8 原件") from exc
    images = 0
    if ext == ".md":
        try:
            from markdown_it import MarkdownIt
        except ImportError as exc:
            raise ValueError("当前服务未配置 Markdown 转换器，请提交 PDF") from exc

        text = MarkdownIt("commonmark", {"html": False}).enable("table").render(text)
    if ext == ".txt":
        if not text.strip():
            return None
        body = "<pre>" + escape(text.expandtabs(4)) + "</pre>"
    else:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(text, "html.parser")
        for tag in soup.find_all(
            [
                "head",
                "style",
                "script",
                "template",
                "noscript",
                "iframe",
                "object",
                "svg",
                "canvas",
            ]
        ):
            tag.decompose()
        for tag in list(soup.find_all(True)):
            if not tag.name:
                continue
            if (
                tag.has_attr("hidden")
                or "display:none" in tag.get("style", "").replace(" ", "").lower()
            ):
                tag.decompose()
                continue
            if tag.name == "img":
                from PIL import Image

                header, _, value = tag.get("src", "").partition(",")
                if header.lower() not in (
                    "data:image/png;base64",
                    "data:image/jpeg;base64",
                ):
                    raise ValueError("HTML 含外部图像，请提供带图原件")
                try:
                    with Image.open(BytesIO(b64decode(value, validate=True))) as img:
                        if (
                            img.format not in ("PNG", "JPEG")
                            or img.width * img.height > 16000000
                        ):
                            raise ValueError("内嵌图像超限或格式不符")
                        img.verify()
                except (OSError, Image.DecompressionBombError, ValueError) as exc:
                    raise ValueError("内嵌图片无法核验") from exc
                tag.attrs = {"src": tag["src"]}
                images += 1
                continue
            if tag.name not in [
                "h1",
                "h2",
                "h3",
                "h4",
                "h5",
                "h6",
                "p",
                "b",
                "strong",
                "i",
                "em",
                "sub",
                "sup",
                "ul",
                "ol",
                "li",
                "pre",
                "code",
                "blockquote",
                "table",
                "thead",
                "tbody",
                "tfoot",
                "tr",
                "th",
                "td",
                "br",
                "hr",
                "div",
                "span",
            ]:
                tag.unwrap()
                continue
            tag.attrs = {
                k: v
                for k, v in tag.attrs.items()
                if k in ("colspan", "rowspan") and str(v).isdigit() and len(v) <= 2
            }
        if not soup.get_text(strip=True) and not images:
            return None
        body = str(soup)
    with PDF_LOCK:
        out = BytesIO()
        writer = pdf.DocumentWriter(out)
        story = pdf.Story(
            html=body,
            user_css="td,th {border:1px solid #888; padding:4px} th {background:#eee} pre {white-space:pre-wrap}",
        )
        for _ in range(300):
            device = writer.begin_page(pdf.Rect(0, 0, 595, 842))
            more, _ = story.place(pdf.Rect(32, 32, 563, 810))
            story.draw(device)
            writer.end_page()
            if not more:
                writer.close()
                payload = out.getvalue()
                if images:
                    with pdf.open(stream=payload, filetype="pdf") as doc:
                        if sum(len(p.get_image_info()) for p in doc) < images:
                            raise ValueError("转换缺少内嵌图像")
                return payload
        raise ValueError("当前审查链单件 PDF 超过 300 页，未受理")


def allowed(url, host):
    parts = urlsplit(url)
    return (
        parts.scheme in ("http", "https")
        and parts.netloc == host
        and not parts.fragment
    )


def prepare(folder, files, urls, fixtures, sandbox):
    items, skipped, sources = [], [], []
    for source, values in (("files", files), ("file_urls", urls)):
        for v in values:
            name = v.filename if source == "files" else v
            if unquote(urlsplit(name).path).lower().endswith(".vue"):
                skipped.append(
                    {
                        "item": safe_name(name) if source == "file_urls" else name,
                        "source": source,
                        "reason": "前端页面文件（.vue）不是报告内容，已剔除且不占用提交额度",
                    }
                )
            else:
                items.append((source, name, v))
    if not items:
        if skipped:
            raise ValueError(
                f"提交的 {len(skipped)} 项均为前端页面文件（.vue），没有可审查的报告内容；请改传报告原件（PDF/Word/Excel/HTML 等）或直接上传文件"
            )
        raise ValueError(
            "请至少提供一种文件来源：files（multipart 上传）或 file_urls（文件 URL）"
        )
    if len(items) > 10:
        extra = (
            f"（另有 {len(skipped)} 个 .vue 前端页面文件已剔除，不占用额度）"
            if skipped
            else ""
        )
        raise ValueError(
            f"文件数量超限: 最多 10 个可审查文件，当前 {len(items)} 个" + extra
        )
    review_bytes = 0
    for source, name, v in items:
        if source == "file_urls":
            if not isinstance(fixtures, Download) and not allowed(v, "files.invalid"):
                raise ValueError("URL 无效: 隔离测试仅接受 files.invalid")
            name = unquote(urlsplit(v).path.split("/")[-1]) or "download"
            if any(ch in name for ch in ("/", chr(92), chr(0))) or len(name)>240:
                raise ValueError("下载文件名无效")

            if not sandbox:
                if v not in fixtures:
                    continue
                raw, mime = fixtures[v]
                if not Path(name).suffix:
                    name += {
                        "text/html": ".html",
                        "application/xhtml+xml": ".html",
                        "application/pdf": ".pdf",
                        "application/msword": ".doc",
                        "application/vnd.ms-excel": ".xls",
                        "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
                        "text/markdown": ".md",
                        "text/plain": ".txt",
                    }.get(mime.split(";")[0].strip().lower(), "")
        elif not sandbox:
            raw = v.file.read(MAX + 1)
        name = Path(name).name
        if sandbox:
            sources.append({"name": name})
            continue
        ext = Path(name).suffix.lower()
        if ext not in EXT:
            raise ValueError(f"文件格式不支持: {ext}，仅支持 {', '.join(EXT)}")
        if len(raw) > MAX:
            raise ValueError(
                f"文件 {name} 大小 {len(raw) / 1024**2:.1f}MB 超过限制 100MB"
            )
        payload = convert(raw, ext)
        with PDF_LOCK:
            if payload is None:
                if source == "file_urls":
                    skipped.append(
                        {"item": safe_name(v), "source": source, "reason": "前端页面无可审查正文"}
                    )
                    continue
                raise ValueError("未取得报告正文")
            with pdf.open(stream=payload, filetype="pdf") as doc:
                if doc.needs_pass or not 1 <= len(doc) <= 999:
                    raise ValueError("文件加密或页数超限")
                pages = len(doc)
                page_map = [
                    {
                        "review_page": p.number + 1,
                        "source_page": p.number + 1 if ext == ".pdf" else None,
                        "width": p.rect.width,
                        "height": p.rect.height,
                        "rotation": p.rotation,
                    }
                    for p in doc
                ]
                if ext != ".pdf" and not any(
                    p.get_text().strip() or p.get_images() for p in doc
                ):
                    raise ValueError("转换件无可核验内容")
        if pages > 300:
            raise ValueError("当前审查链单件 PDF 超过 300 页，未受理")
        review_bytes += len(payload)
        if review_bytes > 250 * 1024**2:
            raise ValueError("当前审查链单卷超过 250 MB，未受理")
        index = len(sources)
        (folder / f"{index}.raw").write_bytes(raw)
        (folder / f"{index}.pdf").write_bytes(payload)
        sources.append(
            {
                "name": name,
                "pages": pages,
                "page_map": page_map,
                "format": ext,
                "doc": index,
                "original": ext == ".pdf",
                "source": source,
                "raw_sha256": sha256(raw).hexdigest(),
                "pdf_sha256": sha256(payload).hexdigest(),
            }
        )
    if not sources:
        raise ValueError(
            f"文件获取失败: 共 {len(urls)} 个 URL 均未产出可审查文件；请改传服务端直出的文件地址（HTML/PDF/Word 等）或直接上传文件"
        )
    return sources, skipped
