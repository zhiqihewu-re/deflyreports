"""Batch intake and assignment of published issues."""

import json, re, time, tempfile
from pathlib import Path
from fastapi import APIRouter, HTTPException, Request, UploadFile, Form
from sqlalchemy.orm import Session
from .accounts import User, Member, Grant, can_view, institution_roles, note
from .store import db, Event
from .documents import batch_preview
from .delivery import partition_delivery

router = APIRouter(prefix="/api")


def combined(s, j):
    return partition_delivery(j.result)[0]


def primary(s, j):
    return list(enumerate(combined(s, j)))


def assign(s, who, j, assignee):
    if not assignee:
        return ""
    u = s.get(User, assignee)
    m = s.get(Member, assignee)
    if not u or not u.enabled or not m or m.tenant != who["tenant"] or m.role not in institution_roles:
        raise HTTPException(422, "请选择本机构有效账号")
    if not can_view(s, dict(tenant=m.tenant, id=m.user, role=m.role), j):
        if m.role == "reviewer":
            raise HTTPException(422, "审核员只处理本人提交的报告")
        if who["role"] != "admin":
            raise HTTPException(403, "请先由管理员授权此人访问该报告")
        s.add(Grant(job=j.id, user=m.user, tenant=j.tenant))
        note(s, who, "分派授权", j.id + " / " + u.id)
    return u.name


@router.put("/handling/{key}/{idx}")
def handling(key: str, idx: int, data: dict, req: Request):
    from .main import get

    who = req.state.identity
    with Session(db) as s, s.begin():
        j = get(s, who, key, True)
        if j.plan.get("engine")!="V5.1" or j.plan.get("supersededBy") or j.plan.get("inactiveRevision"):
            raise HTTPException(409, "旧版本已失效")
        cards = combined(s, j)
        if not 0 <= idx < len(cards):
            raise HTTPException(404)
        opinion = cards[idx]["opinionId"]
        old = j.decisions.get(opinion, {})
        if old.get("state") != "已转整改" or (
            who["role"] == "member" and old.get("assignee") != who["id"]
        ):
            raise HTTPException(403)
        if not str(data.get("note", "")).strip():
            raise HTTPException(422, "请填写说明")
        item = {
            **old,
            "response": str(data["note"]),
            "handled": who["user"],
            "updated": time.time(),
        }
        j.decisions = {**j.decisions, opinion: item}
        from .issues import update

        update(s, j, idx)
        s.add(
            Event(
                job=j.id,
                stage="处理说明",
                message=f"{opinion} " + who["user"],
                more=item,
            )
        )
        return item


TOKEN = re.compile(
    r"(?<![a-z0-9])(?:[A-Z]{1,8}[-_])?[A-Z0-9]{2,}[-_][A-Z0-9]{2,}[-_]\d{2,}", re.I
)


def group_files(items):
    groups = []

    def tokens(text):
        return {m.upper().replace("_", "-") for m in TOKEN.findall(text)}

    for i, (file, folder, pages) in enumerate(items):
        lines = [
            l["c"]
            for p in pages
            for l in p["lines"]
            if re.search("编号|样品号|委托号|报告号", "".join(l["c"]))
        ]
        ids = tokens(file + " " + folder + " " + " ".join("|".join(c) for c in lines))
        kinds = list(dict.fromkeys(p["role"] for p in pages))
        role = next(
            (k for k in ["报告", "记录", "委托", "任务"] if k in kinds),
            next((k for k in ["记录", "委托", "任务", "报告"] if k in file), "附件"),
        )
        number = next(
            (
                m[0]
                for cells in lines
                if "报告" in "".join(cells)
                for m in TOKEN.finditer("|".join(cells))
            ),
            "",
        )
        suggested = Path(file).stem
        if role == "报告" and re.fullmatch(
            r"[0-9_ -]+|报告|检测报告|扫描件", suggested
        ):
            suggested = number or Path(folder).name or f"检测报告 {i + 1}"
        # Native previews expose physical page roles before any model choice.
        # Keep uncertainty separate from another document's confirmed role.
        spans = []
        if any("roleSource" in p for p in pages):
            for p in pages:
                n = p.get("page")
                if type(n) is not int or n < 1:
                    continue
                role_name = (
                    p.get("role")
                    if p.get("roleIdentified")
                    and not p.get("roleConflict")
                    and p.get("roleSource") != "unconfirmed"
                    else "待确认"
                )
                if not role_name:
                    role_name = "待确认"
                if (
                    spans
                    and spans[-1]["role"] == role_name
                    and spans[-1]["last"] + 1 == n
                ):
                    spans[-1]["last"] = n
                else:
                    spans.append(dict(role=role_name, first=n, last=n))
        groups.append(
            dict(
                suggested=suggested,
                index=i,
                file=file,
                folder=folder,
                pages=len(pages),
                roles=kinds,
                pageRoleSpans=spans,
                role=role,
                tokens=ids,
                group=i,
                reason="独立报告" if role == "报告" else "归属待核对，分卷时建议独立",
            )
        )
    heads = [g for g in groups if g["role"] == "报告"]
    for rec in groups:
        if rec in heads:
            continue
        scores = [
            (
                len(rec["tokens"] & r["tokens"]) * 5
                + int(bool(rec["folder"]) and rec["folder"] == r["folder"]),
                r["index"],
            )
            for r in heads
        ]
        scores.sort(reverse=True)
        if (
            scores
            and scores[0][0]
            and (len(scores) == 1 or scores[0][0] > scores[1][0])
        ):
            rec.update(
                group=scores[0][1],
                reason="业务编号关联" if scores[0][0] >= 5 else "同一文件夹，仅作建议",
            )
    return [{k: v for k, v in r.items() if k != "tokens"} for r in groups]


@router.post("/grouping")
def group_upload(files: list[UploadFile], folders: str = Form("[]")):
    try:
        roots = json.loads(folders)
        if not isinstance(roots, list):
            raise ValueError
    except ValueError:
        raise HTTPException(422, "目录清单格式无效")
    if len(files) > 200:
        raise HTTPException(422, "请分批选择文件")
    items = []
    size = 0
    with tempfile.TemporaryDirectory() as temp:
        for i, f in enumerate(files):
            name = Path(f.filename or "").name
            p = Path(temp) / (str(i) + Path(name).suffix.lower())
            if p.suffix not in (".pdf", ".docx", ".xlsx", ".jpg", ".png", ".jpeg"):
                raise HTTPException(422, "不支持 " + name)
            with p.open("wb") as out:
                while chunk := f.file.read(1024 * 1024):
                    size += len(chunk)
                    if size > 1024**3:
                        raise HTTPException(413, "文件批次过大")
                    out.write(chunk)
            try:
                pages = batch_preview(p, name)
            except Exception:
                pages = []
            items.append((name, str(roots[i]) if i < len(roots) else "", pages))
    return group_files(items)
