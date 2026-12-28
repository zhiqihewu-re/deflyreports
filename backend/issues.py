"""Permission-scoped index of the single deliverable issue list."""

from typing import Literal
from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import Text, select, func, or_, delete, Index, case
from sqlalchemy.orm import load_only, Session, Mapped, mapped_column as col
from .store import Job, db, Base
from .accounts import visible
from .rectify import primary
from .delivery import KINDS, legacy_index
from tempfile import SpooledTemporaryFile

router = APIRouter(prefix="/api")
STATES = ("未处理", "已确认", "已驳回", "已转整改", "已回复")


class Entry(Base):
    __tablename__ = "metra_issues"
    job: Mapped[str] = col(primary_key=True)
    idx: Mapped[int] = col(primary_key=True)
    opinionId: Mapped[str]
    classification: Mapped[str]
    reason: Mapped[str] = col(Text)
    version: Mapped[int]
    kind: Mapped[str]
    topic: Mapped[str]
    title: Mapped[str] = col(Text)
    actual: Mapped[str] = col(Text)
    expected: Mapped[str] = col(Text)
    impact: Mapped[str] = col(Text)
    action: Mapped[str] = col(Text)
    basis: Mapped[str] = col(Text)
    position: Mapped[str]
    state: Mapped[str]
    assignee: Mapped[str]
    responsible: Mapped[str]
    note: Mapped[str] = col(Text)
    response: Mapped[str] = col(Text)
    __table_args__ = (
        Index("ix_metra_issues_assignment", "assignee", "state"),
        Index("ix_metra_issues_category", "kind", "topic"),
    )


def projection(job, idx, card, decisions, version):
    v = decisions.get(card["opinionId"], {})
    state = v.get("state")
    if state not in STATES:
        state = "未处理"
    if state == "已转整改" and v.get("response"):
        state = "已回复"
    return dict(
        job=job,
        idx=idx,
        opinionId=card["opinionId"],
        version=version,
        reason=card.get("reason") or "",
        classification="llm"
        if card.get("classification") == "llm" and card.get("kind") in KINDS
        else "classification_unavailable",
        kind=card["kind"]
        if card.get("classification") == "llm" and card.get("kind") in KINDS
        else "未分类",
        topic=card["section"],
        title=card["title"],
        actual=card.get("actual",card.get("detail")) or "",
        expected=card.get("expected") or "",
        impact=card.get("impact") or "",
        action=card.get("action") or "",
        basis=card.get("basis") or card.get("status") or "",
        position=card.get("location") or "、".join(card.get("refs", [])),
        state=state,
        **{k: v.get(k) or "" for k in ("assignee", "responsible", "note", "response")},
    )


def rebuild(s, j):
    if j.plan.get("architecture") != "single-review" or j.plan.get("inactiveRevision"):
        return
    s.execute(delete(Entry).where(Entry.job == j.id))
    version = j.result["professionalReview"]["version"]
    rows = [projection(j.id, i, f, j.decisions, version) for i, f in primary(s, j)]
    if rows:
        s.execute(Entry.__table__.insert(), rows)


def update(s, j, idx):
    key = primary(s, j)[idx][1]["opinionId"]
    entry = s.scalar(select(Entry).where(Entry.job == j.id, Entry.opinionId == key))
    if not entry:
        return
    info = j.decisions[entry.opinionId]
    for k in ("assignee", "responsible", "note", "response", "state"):
        setattr(entry, k, info.get(k) or "")
    entry.state = (
        "已回复"
        if entry.response and entry.state == "已转整改"
        else "未处理"
        if entry.state == "待复核"
        else entry.state
    )


# Older projections used 其他 for missing labels. Normalize on read only.
display_kind = case(
    ((Entry.classification == "llm") & Entry.kind.in_(KINDS), Entry.kind),
    else_="未分类",
)


def query(
    who,
    q="",
    kind="",
    topic="",
    state="",
    mine=False,
    owner="",
    current=False,
    *,
    legacy=None, job="", since=0,
):
    stmt = (
        select(Entry, Job.name, Job.created, Job.plan["engine"].as_string())
        .join(Job, Job.id == Entry.job)
        .where(visible(who), Job.state.in_(["部分完成", "已完成"]))
    )
    if since:
        stmt = stmt.where(Job.created >= since)
    if legacy is None:
        with Session(db) as session:
            legacy = legacy_index(session, visible(who))
    for key, (rows, _) in legacy.items():
        stmt = stmt.where(
            or_(Entry.job != key, Entry.opinionId.in_([x["opinionId"] for x in rows]))
        )
    if job:
        stmt = stmt.where(Entry.job == job)
    if current:
        stmt = stmt.where(Job.plan["inactiveRevision"].as_boolean().is_not(True), Job.plan["supersededBy"].as_string().is_(None))
    if mine:
        stmt = stmt.where(Entry.assignee == who["id"])
    if owner:
        stmt = stmt.where(Entry.responsible == owner)
    if q.strip():
        stmt = stmt.where(
            or_(
                *(
                    c.icontains(q.strip(), autoescape=True)
                    for c in (
                        Job.name,
                        Entry.title,
                        Entry.actual,
                        Entry.expected,
                        Entry.impact,
                        Entry.basis,
                        Entry.action,
                        Entry.position,
                    )
                )
            )
        )
    for field, value in [
        (display_kind, kind),
        (Entry.topic, topic),
        (Entry.state, state),
    ]:
        if value:
            stmt = stmt.where(field == value)
    return stmt


def record(r):
    e, n, t, engine = r
    return {
        **{k: getattr(e, k) for k in Entry.__table__.columns.keys() if k != "assignee"},
        "kind": e.kind if e.classification == "llm" and e.kind in KINDS else "未分类",
        "classificationLabel": "已分类"
        if e.classification == "llm" and e.kind in KINDS
        else "未分类",
        "readOnly": engine!="V5.1",
        "name": n,
        "created": t,
    }


def reading_rows(session, rows):
    """Use the report's own public sequence, also for a subset of one report."""
    from .workbench import manifest
    last, lookup = None, {}
    for row in rows:
        key = row["job"]
        if last != key:
            last, lookup = key, {}
            if not row["readOnly"]:
                job = session.get(Job, key)
                if job and (job.result or {}).get("professionalReview", {}).get("engine") == "V5.1":
                    report = manifest(job, require_export=False)["report"]
                    lookup = {f["key"]: (i, f) for i, f in enumerate(report["issues"], 1)}
        matched = lookup.get(row["opinionId"])
        if matched:
            number, raw = matched
            f = {**raw, **raw.get("display", {})}
            row.update(number=number, gradeLabel=f.get("gradeLabel", row["kind"]),
                       title=f.get("title") or f.get("summary") or f.get("detail") or row["title"],
                       actual=f.get("detail") or row["actual"], basis=f.get("basis") or row["basis"],
                       position=f["location"]["text"], section=f["section"],
                       project=" · ".join(filter(None, (f.get("project"), f.get("subproject")))))
        yield row


def spreadsheet(stmt, alerts=None):
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    from .public_report import GRADE_LABELS

    book = Workbook(write_only=True)
    sheet = book.create_sheet("规范核查提醒" if alerts is not None else "问题清单")
    sheet.freeze_panes = "C2"
    widths = [34, 24, 28, 36, 32, 18, 18, 48] if alerts is not None else [34, 9, 16, 22, 40, 30, 66, 44, 36, 20]
    for i, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(i)].width = width

    def write(values, header=False):
        # Excel cells have a fixed capacity. Continue long text on subsequent rows.
        parts = [[str(v or "")[i:i + 16000] for i in range(0, len(str(v or "")), 16000)] for v in values]
        for n in range(max(map(len, parts))):
            cells = []
            for i, chunks in enumerate(parts):
                text = chunks[n] if n < len(chunks) else ""
                if alerts is None and n and i in (1, 9) and chunks:
                    text = chunks[0]
                cell = WriteOnlyCell(sheet, value=text)
                cell.data_type = "s"
                if header:
                    cell.font = Font(bold=True, color="17273F")
                    cell.fill = PatternFill("solid", fgColor="EDF4FF")
                cells.append(cell)
            sheet.append(cells)
    if alerts is not None:
        write(["报告", "规范编号", "核查结果", "原件位置", "试验日期", "实施日期", "替代日期", "日期依据", "序号"], True)
        for r in alerts:
            write([r[k] for k in ("name", "title", "actual", "position", "period", "effective", "replaced", "basis", "number")])
        with SpooledTemporaryFile(max_size=2**20) as buffer:
            book.save(buffer)
            buffer.seek(0)
            while chunk := buffer.read(65536):
                yield chunk
        return
    write(["报告", "序号", "等级", "板块", "问题项", "检测项目", "问题说明", "核查依据", "原件位置", "追溯编号"], True)
    with Session(db) as session, SpooledTemporaryFile(max_size=2**20) as buffer:
        entries = (record(r) for r in session.execute(stmt.execution_options(yield_per=100)))
        for x in reading_rows(session, entries):
            write([x["name"], x.get("number"), x.get("gradeLabel") or GRADE_LABELS.get(x["kind"], x["kind"]),
                   x["topic"], x["title"], x.get("project"), x["actual"], x["basis"], x["position"], x["opinionId"]])
        book.save(buffer)
        buffer.seek(0)
        while chunk := buffer.read(65536):
            yield chunk


def standard_alerts(jobs, q):
    from .workbench import manifest
    from .public_report import is_standard_alert
    needle = "".join(q.casefold().split())
    for job in jobs:
        report = manifest(job, require_export=False)["report"]
        review = report.get("reading", {}).get("versionReview", {})
        for group in review.get("groups", []):
            if not group.get("issueNumber"):
                continue
            refs = [r for r in group["references"] if is_standard_alert(r)]
            def joined(field):
                return "、".join(dict.fromkeys(value for value in field if value))
            row = dict(job=job.id, name=job.name, number=group["issueNumber"], title=group["code"],
                       actual=group["issueLabel"], position=joined(r["location"]["text"] for r in refs),
                       period=joined(r["period"] for r in refs), effective=joined(r["effective"] for r in refs),
                       replaced=joined(r["replaced"] for r in refs), basis=joined(r["dateSources"]["text"] for r in refs))
            if not needle or any(needle in "".join(v.casefold().split()) for v in row.values()):
                yield row


@router.get("/issues/standards")
def standards(req: Request, job: str = "", q: str = "", offset: int = 0,
              since: float = 0, fmt: Literal["json", "xlsx"] = "json"):
    from collections import Counter
    audit = Job.result["professionalReview"]
    stmt = select(Job).options(load_only(Job.id, Job.name, Job.names, Job.state, Job.plan,
                                           Job.created, Job.ended, Job.result)).where(visible(req.state.identity), Job.state.in_(["部分完成", "已完成"]),
                             Job.created >= since, audit["engine"].as_string() == "V5.1",
                             audit["standardRows"].as_string().is_not(None))
    if job:
        stmt = stmt.where(Job.id == job)
    stmt = stmt.order_by(Job.created.desc(), Job.id).execution_options(yield_per=5)
    with Session(db) as session:
        rows = list(standard_alerts(session.scalars(stmt), q))
    if fmt == "xlsx":
        return StreamingResponse(spreadsheet(None, rows),
                                 headers={"Content-Disposition": "attachment; filename=standards.xlsx"},
                                 media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    start = max(0, offset)
    return dict(total=len(rows), items=rows[start:start + 30],
                frequency=Counter(r["title"] for r in rows).most_common(5))


@router.get("/issues")
def issues(
    req: Request,
    job: str = "",
    since: float = 0,
    q: str = "",
    kind: str = "",
    topic: str = "",
    state: str = "",
    mine: bool = False,
    owner: str = "",
    current: bool = False,
    offset: int = 0,
    fmt: Literal["json", "xlsx"] = "json",
):
    who = req.state.identity
    with Session(db) as session:
        legacy = legacy_index(session, visible(who))
    stmt = query(
        who, q, kind, topic, state, mine, owner, current, legacy=legacy, job=job, since=since
    ).order_by(Job.created.desc(), Entry.job, case({"虚假":0,"不实":1,"不规范":2,"其他":3}, value=display_kind, else_=4), Entry.idx)
    if fmt == "xlsx":
        return StreamingResponse(
            spreadsheet(stmt),
            headers={"Content-Disposition": "attachment; filename=issues.xlsx"},
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    with Session(db) as s:

        def counter(field, **filters):
            scoped = query(who, legacy=legacy, **filters)
            return dict(
                s.execute(
                    scoped.with_only_columns(field, func.count()).group_by(field)
                ).all()
            )

        filters = dict(q=q, since=since, mine=mine, current=current, job=job)
        counts = counter(display_kind, **filters, topic=topic, state=state, owner=owner)
        total = counts.get(kind, 0) if kind else sum(counts.values())
        missing = counts.pop("未分类", 0)
        if missing:
            counts.setdefault("其他", 0)
        owners = counter(Entry.responsible, **filters)
        topics = counter(Entry.topic, **filters)
        rows = [record(r) for r in s.execute(stmt.offset(max(0, offset)).limit(30))]
        for row in rows:
            if row["job"] in legacy:
                row["idx"] = next(
                    i
                    for i, card in enumerate(legacy[row["job"]][0])
                    if card["opinionId"] == row["opinionId"]
                )
        archived = s.scalar(
            select(func.sum(Job.summary["historicalCount"].as_integer())).where(
                visible(who), Job.state.in_(["已完成", "部分完成"])
            )
        )
        return dict(
            historicalCount=(archived or 0)
            + sum(len(held) for _, held in legacy.values()),
            items=list(reading_rows(s, rows)),
            total=total,
            counts=counts,
            classificationMissing=missing,
            topics=sorted(x for x in topics if x),
            topicCounts=topics,
            owners=sorted(x for x in owners if x),
        )
