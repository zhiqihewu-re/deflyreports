"""Local preflight, binding the estimate to exact documents and personal settings."""

import hashlib
from collections import OrderedDict
from threading import Lock
from time import perf_counter
from contextlib import contextmanager
from pathlib import Path

from fastapi import HTTPException

from . import capacity
from .agents import compact
from .v5_intake import manifest
from .store import resolve, storage, uid

MAGIC = {
    "pdf": b"%PDF",
    "docx": b"PK",
    "xlsx": b"PK",
    "png": b"\x89PNG",
    "jpeg": b"\xff\xd8",
    "jpg": b"\xff\xd8",
}


def digest(data):
    return hashlib.sha256(compact(data).encode()).hexdigest()


_previews = OrderedDict()
_lock = Lock()


def timings(ticket, estimate_id, *, save=False):
    current = dict(ticket.get("timing", {}))
    with _lock:
        if save:
            _previews[estimate_id] = current
            if len(_previews) > 256:
                _previews.popitem(last=False)
        return {"estimate": _previews.get(estimate_id), "submit": current}


@contextmanager
def uploaded(files, opt):
    folder = uid()
    root = storage(folder)
    root.mkdir(parents=True)
    paths = []
    names = []
    hashes = []
    size = 0
    ticket = {"keep": False}
    try:
        if opt.documentRoles and len(opt.documentRoles) != len(files):
            raise HTTPException(422, "文书用途与文件数量不符")
        for i, f in enumerate(files):
            name = Path(f.filename or "").name
            ext = Path(name).suffix[1:].lower()
            if ext not in MAGIC:
                raise HTTPException(422, "仅支持 PDF、DOCX、XLSX、JPG、PNG")
            path = resolve(folder, i, name)
            paths.append(path)
            names.append(name)
            h = hashlib.sha256()
            with path.open("xb") as dest:
                while chunk := f.file.read(1024 * 1024):
                    size += len(chunk)
                    if size > 250 * 1024 * 1024:
                        raise HTTPException(413, "单卷超过250 MB")
                    dest.write(chunk)
                    h.update(chunk)
            with path.open("rb") as src:
                if not src.read(10).startswith(MAGIC[ext]):
                    raise HTTPException(422, "文件类型与扩展名不符")
            hashes.append(h.hexdigest())
        start = perf_counter()
        try:
            pages = manifest(paths, opt.documentRoles)
        except ValueError:
            raise HTTPException(422, "文书用途、格式或大小错误") from None
        ticket["timing"] = dict(parseSeconds=round(perf_counter()-start, 6), ocrSeconds=0, ocrCalls=0)
        ticket.update(folder=folder, names=names, hashes=hashes, pages=pages)
        yield ticket
    finally:
        if not ticket["keep"]:
            for p in paths:
                p.unlink(missing_ok=True)
            root.rmdir()


def preview(c, opt, ticket, who):
    pages = ticket["pages"]
    selected = [
        p
        for p in pages
        if not opt.scope
        or p.get("declaredRole") != "记录"
        or f"{p['file'] + 1}.{p['page']}" in opt.scope
    ]
    if opt.scope and not set(opt.scope).issubset(
        {f"{p['file'] + 1}.{p['page']}" for p in pages if p.get("declaredRole") == "记录"}
    ):
        raise HTTPException(422, "所选记录页已变化，请重新预估")
    info = {"labels": {f"{p['file'] + 1}.{p['page']}": p.get("declaredRole") or "待确认" for p in selected}}
    image_pages = [
        f"{p['file'] + 1}.{p['page']}"
        for p in selected
        if p["imageSize"]
    ]
    info["imageSizes"] = {
        f"{p['file'] + 1}.{p['page']}": p.get("imageSize") for p in selected
    }
    data = capacity.fit(c, info, image_pages)
    data["dimensions"] = info["imageSizes"]
    data["profileName"] = c.runtime.get("profileName", "个人方案")
    data["unreadable"] = [
        f"{p['file'] + 1}.{p['page']} {p['source']}"
        for p in selected
        if not p["imageSize"]
    ]
    data["estimateId"] = digest(
        [
            who["tenant"],
            who["id"],
            ticket["names"],
            ticket["hashes"],
            c.model_dump(),
            data,
            digest(pages),
        ]
    )
    return data
