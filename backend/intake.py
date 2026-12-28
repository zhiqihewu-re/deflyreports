"""Receive original materials and prepare the authorized execution scope."""

import hashlib
from time import perf_counter
from contextlib import contextmanager
from pathlib import Path

from fastapi import HTTPException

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


def legacy_receipt(c, opt, ticket, who):
    data = execution_scope(c, opt, ticket)
    data.update(exceeds=[], budgetPolicy="advisory-v1", url=c.url)
    data["estimateId"] = digest([who["tenant"], who["id"], ticket["names"], ticket["hashes"],
                                 c.model_dump(), data, digest(ticket["pages"])])
    return data


def execution_scope(c, opt, ticket):
    """Authorize the concrete input pages without forecasting requests or prices."""
    from . import studio, v4_meter, v5_contract

    pages = ticket["pages"]
    wanted = set(opt.scope)
    records = {f"{p['file']+1}.{p['page']}" for p in pages if p.get("declaredRole") == "记录"}
    if not wanted <= records:
        raise HTTPException(422, "所选记录页已变化，请核对材料")
    images, unreadable, dimensions = [], [], {}
    for p in pages:
        key = f"{p['file']+1}.{p['page']}"
        if wanted and key in records and key not in wanted:
            continue
        if p["imageSize"]:
            images.append(key)
            dimensions[key] = p["imageSize"]
        else:
            unreadable.append(f"{key} {p['source']}")
    if not images:
        raise HTTPException(422, "没有可读取的原图，请检查文件或转成 PDF")
    rt = c.runtime
    if rt["generalOnly"]:
        stage = next(s for s in rt["stages"] if s["role"] == "通用")
        if any(studio.capability_errors(stage, True)) or not studio.can_image(rt, "通用"):
            raise HTTPException(409, "请管理员核对通用审查的模型读图及结构化输出能力")
    roles = ("通用", "分级") if rt["generalOnly"] else v5_contract.EXAMPLES
    scopes = {role: [] if role in ("结论", "分级") else images for role in roles}
    return dict(engine="V5.1", pages=images, imageScopes=scopes, dimensions=dimensions,
                unreadable=unreadable, stages=[], concurrency=v5_contract.concurrency(),
                measurementOnly=v4_meter.measuring(c), execution="parallel", preset=rt["preset"])


def batches(files, folders):
    """Partition once on the server. Never guess between competing report owners."""
    from .upload_groups import group_upload
    if not files:
        raise HTTPException(422, "请选择材料")
    if len(files) == 1:
        return [[0]]
    rows = group_upload(files, folders)
    for file in files:
        file.file.seek(0)
    heads = {r["index"]: [r["index"]] for r in rows if r["role"] == "报告"}
    if len(heads) <= 1:
        return [list(range(len(files)))]
    for row in rows:
        if row["index"] not in heads:
            if row["group"] not in heads:
                raise HTTPException(422, f"无法确定「{row['file']}」属于哪份报告，请每份报告及附件放在同一独立文件夹，或分别上传")
            heads[row["group"]].append(row["index"])
    return [sorted(indices) for indices in heads.values()]
