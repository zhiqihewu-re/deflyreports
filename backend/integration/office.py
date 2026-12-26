"""Offline WASM renderer. Accept bytes only, never a supplied path or URL."""

import os
import re
import subprocess
from io import BytesIO
from pathlib import Path
from threading import Lock
from zipfile import ZipFile

from .office_job import bounded

SCRIPT = Path(__file__).with_suffix(".cjs").resolve()
PACKAGE = (
    SCRIPT.parents[4] / "integration-office/node_modules/@matbee/libreoffice-converter"
)
FONT = Path("C:/Windows/Fonts/NotoSansSC-VF.ttf")
LOCK = Lock()
NODE = Path("C:/Program Files/nodejs/node.exe")
GUARD = SCRIPT.with_name("office_guard.cjs")


def validate(raw, ext):
    if ext in (".doc", ".xls"):
        import olefile

        with olefile.OleFileIO(BytesIO(raw)) as ole:
            if not ole.exists("WordDocument" if ext == ".doc" else "Workbook"):
                raise ValueError("旧版 Office 文件类型不匹配")
            if any(
                part.lower() in ("vba", "macros", "objectpool")
                for path in ole.listdir()
                for part in path
            ):
                raise ValueError("隔离转换不处理宏和嵌入对象")
        return
    from lxml import etree

    with ZipFile(BytesIO(raw)) as z:
        if (
            len(z.infolist()) > 5000
            or sum(i.file_size for i in z.infolist()) > 100 * 1024**2
        ):
            raise ValueError("Office 解压超限")
        if (
            "word/document.xml" if ext == ".docx" else "xl/workbook.xml"
        ) not in z.namelist():
            raise ValueError("Office 文件类型不匹配")
        seen = set()
        for entry in z.infolist():
            name = entry.filename
            lower = name.casefold()
            if (
                lower in seen
                or entry.flag_bits & 1
                or "\\" in name
                or ":" in name
                or name.startswith("/")
                or any(part in (".", "..") for part in name.split("/"))
            ):
                raise ValueError("不允许加密、重复或非规范 Office 文件项")
            seen.add(lower)
            if re.search(
                r"vbaproject|/embeddings/|/externallinks/|/connections\.xml|/activex/",
                name,
                re.IGNORECASE,
            ):
                raise ValueError("隔离转换不处理宏、嵌入对象或外部数据")
            if lower.endswith((".rels", ".xml")):
                xml = z.read(entry)
                if b"<!DOCTYPE" in xml or b"\0" in xml:
                    raise ValueError("不允许外部文档定义")
                if lower.endswith(".rels"):
                    tree = etree.fromstring(
                        xml,
                        parser=etree.XMLParser(no_network=True, resolve_entities=False),
                    )
                    if any(
                        r.get("TargetMode", "Internal").strip().lower() != "internal"
                        or re.match(
                            r"^(?:[a-zA-Z][\w+.-]*:|//|\\)", r.get("Target", "").strip()
                        )
                        for r in tree
                    ):
                        raise ValueError("不允许外部文档引用")
                if re.search(
                    rb"\b(WEBSERVICE|DDE|RTD|INCLUDEPICTURE|INCLUDETEXT)\b",
                    xml,
                    re.IGNORECASE,
                ):
                    raise ValueError("隔离转换不处理外部数据字段")


def command(ext, target):
    return [
        str(NODE),
        "--permission",
        "--preserve-symlinks",
        "--preserve-symlinks-main",
        "--allow-worker",
        *[f"--allow-fs-read={x}" for x in (PACKAGE.parent.parent, SCRIPT, GUARD, FONT)],
        "--require",
        str(GUARD),
        str(SCRIPT),
        str(PACKAGE),
        str(FONT),
        ext,
        target,
    ]


def environment():
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ}
    return dict(env, USERPROFILE=str(PACKAGE))


def render_office(raw, ext, target="pdf"):
    if os.name != "nt":
        raise ValueError("当前服务未配置隔离 Office 转换器，请提交 PDF")
    if ext not in (".doc", ".xls", ".docx", ".xlsx") or target not in (
        "pdf",
        "doc",
        "xls",
    ):
        raise ValueError("不支持的 Office 转换")
    try:
        validate(raw, ext)
    except (OSError, SyntaxError) as exc:
        raise ValueError("Office 文件结构不完整") from exc
    if (
        os.name != "nt"
        or not NODE.is_file()
        or not PACKAGE.is_dir()
        or not FONT.is_file()
    ):
        raise ValueError("隔离转换器或中文字体不可用")
    with LOCK:
        try:
            output = bounded(command(ext, target), environment(), PACKAGE, raw)
        except OSError as exc:
            raise ValueError("无法隔离转换进程") from exc
        except subprocess.TimeoutExpired as exc:
            raise ValueError("文件转换超时") from exc
    if not output.startswith(b"%PDF-" if target == "pdf" else b"\xd0\xcf"):
        raise ValueError("文件无法转换为可核验的原图")
    return output
