"""Permission-scoped index of the single deliverable issue list."""

from typing import Literal
from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import Text, select, func, or_, delete, Index, case
from sqlalchemy.orm import Session, Mapped, mapped_column as col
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
    legacy=None,
):
    stmt = (
        select(Entry, Job.name, Job.created, Job.plan["engine"].as_string())
        .join(Job, Job.id == Entry.job)
        .where(visible(who), Job.state.in_(["部分完成", "已完成"]))
    )
    if legacy is None:
        with Session(db) as session:
            legacy = legacy_index(session, visible(who))
    for key, (rows, _) in legacy.items():
        stmt = stmt.where(
            or_(Entry.job != key, Entry.opinionId.in_([x["opinionId"] for x in rows]))
        )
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
                        Entry.note,
                        Entry.response,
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


def spreadsheet(stmt):
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

    fields = "name version opinionId kind classificationLabel reason topic title actual expected impact action basis position state responsible note response".split()
    names = "报告 版本 编号 分类 分类状态 分类依据 审查板块 问题 原件内容 正确要求 判定影响 整改建议 依据 原页 处理状态 负责人 理由 处理说明".split()
    b = Workbook(write_only=True)
    ws = b.create_sheet("问题与整改")
    ws.freeze_panes = "E2"
    for i in range(1, len(fields) + 1):
        ws.column_dimensions[get_column_letter(i)].width = 45 if 4 <= i <= 9 else 20

    def row(data, header=False, sheet=ws):
        cells = []
        for v in data:
            c = WriteOnlyCell(sheet, ILLEGAL_CHARACTERS_RE.sub("", str(v)))
            c.data_type = "s"
            if header:
                c.font = Font(bold=True, color="FFFFFF")
                c.fill = PatternFill("solid", fgColor="194A81")
            cells.append(c)
        sheet.append(cells)

    with SpooledTemporaryFile(max_size=8 * 1024 * 1024) as buffer:
        with Session(db) as s:
            engine=Job.plan["engine"].as_string()
            historical=s.scalar(stmt.with_only_columns(Job.id).where(or_(engine.is_(None),engine!="V5.1")).limit(1))
            if not historical:
                fields="name version opinionId kind classificationLabel topic title actual basis position state responsible note response".split()
                names="报告 版本 编号 分类 分类状态 审查板块 问题项 问题说明 依据 原件位置 处理状态 负责人 理由 处理说明".split()
            row(names, True)
            exported=set()
            current_sheets={}
            proof=None
            models=None
            missing=None
            pending=None
            for r in s.execute(stmt.execution_options(yield_per=200)):
                item = record(r)
                row([item[k] for k in fields])
                # Only tasks already selected by this user's authorized issue query.
                if item["job"] in exported:
                    continue
                exported.add(item["job"])
                result=s.scalar(select(Job.result).where(Job.id==item["job"])) or {}
                audit=result.get("professionalReview") or {}
                if audit.get("合同版本")=="V5.1" and audit.get("version")==item["version"]:
                    from .v5_export import tables
                    for name,columns,values in tables(audit):
                        if name not in current_sheets:
                            current_sheets[name]=b.create_sheet("V51 "+name)
                            row(["任务",*columns],True,current_sheets[name])
                        for value in values:
                            row([item["job"],*[value.get(k) if value.get(k) is not None else "" for k in columns]],sheet=current_sheets[name])
                    continue
                if audit.get("合同版本") not in ("V4-E5","V4-E5.1","V4-E6","V4-E6.1","V4-E6.2","V4-E6.3","V4-E6.4","V4-D1.6","V5.0") or audit.get("version")!=item["version"]:
                    continue
                direct = audit.get("合同版本") in ("V4-D1.6", "V5.0")
                if direct:
                    fields3 = "项目 单位 龄期 样品 位置 原件状态 记录值 模型核算值 代入式复算值 一致性 关键输入 依据状态 依据 来源".split()
                    if models is None:
                        models=b.create_sheet("③模型核算")
                        models.freeze_panes="E2"
                        for i in range(1,len(fields3)+4):
                            models.column_dimensions[get_column_letter(i)].width=38 if i in (13,14) else 19
                        row("报告 任务 版本 项目 单位 龄期 样品 模型位置 模型识读状态 模型读取记录值 模型核算值 代入式复算值 一致性 关键输入 依据状态 依据 来源".split(),True,models)
                    for result3 in audit.get("modelResults",[]):
                        row([item["name"],item["job"],item["version"],
                             *["" if result3.get(k) is None else result3[k] for k in fields3]],sheet=models)
                for page in audit.get("未取到页",[]):
                    if missing is None:
                        missing=b.create_sheet("未取到页")
                        row(["任务","文书","页","状态","原文","阶段"],True,missing)
                    row([item["job"],page["来源"],page["页"],page["状态"],"",page.get("阶段","")],sheet=missing)
                for gap in audit.get("technicalPending", []):
                    if pending is None:
                        pending=b.create_sheet("③技术待核")
                        row(["任务","组","位置","说明"],True,pending)
                    row([item["job"],gap.get("技术组",""),gap.get("位置",""),gap.get("说明","")],sheet=pending)
                for line in audit.get("coreRows",[]):
                    if not line.get("报告原件"):
                        continue
                    if proof is None:
                        proof=b.create_sheet("逐行核验")
                        proof.freeze_panes="D2"
                        row("报告 任务 版本 行号 项目 报告格 报告原件状态 报告原值 报告格版本 记录格 记录原件状态 记录原值 记录格版本 独立结果来源 独立结果 可用于判定 回执版本 错录核对 指标填报 实测符合性 推理类型 证据状态 专业推理 缺口 规范判定可用 模型读取记录值 模型核算值 模型来源 模型位置 核算依据状态".split(),True,proof)
                        for i in range(26,30):
                            proof.column_dimensions[get_column_letter(i)].width=22
                    a,c=line["报告原件"],line["记录原件"]
                    calc={} if direct else line["独立结果"]
                    note=line.get("专业推理",{})
                    row([item["name"],item["job"],item["version"],line.get("编号",""),line.get("检测项目",""),
                         *[f[k] for f in (a,c) for k in ("格ID","状态","原文","版本")],
                         calc.get("来源",""),calc.get("结果",""),"是" if calc.get("可用于判定") else "否",calc.get("回执版本",""),
                         line.get("错录核对",""),line.get("指标填报状态",""),line.get("实测符合性状态",""),
                         note.get("类型",""),note.get("证据状态",""),note.get("说明",""),"、".join(line.get("审查缺口",[])),"是" if calc.get("规范判定可用") else "否",
                         *[line[k] if direct and line.get(k) is not None else "" for k in ("模型记录值","模型核算值","模型来源","模型位置","核算依据状态")]],sheet=proof)
        b.save(buffer)
        buffer.seek(0)
        while chunk := buffer.read(65536):
            yield chunk


@router.get("/issues")
def issues(
    req: Request,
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
        who, q, kind, topic, state, mine, owner, current, legacy=legacy
    ).order_by(Job.created.desc(), Entry.job, Entry.idx)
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

        filters = dict(q=q, mine=mine, current=current)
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
            items=rows,
            total=total,
            counts=counts,
            classificationMissing=missing,
            topics=sorted(x for x in topics if x),
            owners=sorted(x for x in owners if x),
        )
