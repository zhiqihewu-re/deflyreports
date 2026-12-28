"""Read-only publication and recovery endpoints. Never create, queue or settle jobs."""

import hashlib
import json
import os
import re
from tempfile import NamedTemporaryFile
from threading import Lock

from fastapi import HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from . import delivery, intake, display, public_report, public_excel
from .config import DATA
from .store import Event, Job
from .v5_export import workbook


def digest(value):
    return hashlib.sha256(
        json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            default=str,
        ).encode()
    ).hexdigest()


def _coverage_gaps(status):
    return [label + " · " + item for key, label in (
        ("pending", "未判定或待核"), ("excluded", "本次未纳入"), ("warnings", "系统告警")
    ) for item in status[key]]


def exportable(job):
    return (
        job.state in ("已完成", "部分完成")
        and not job.plan.get("inactiveRevision")
        and not job.plan.get("supersededBy")
    )


def manifest(job, *, require_export=True):
    if require_export and not exportable(job):
        raise HTTPException(409, "仅可导出已交付的当前版本")

    result = delivery.report_view(job)
    a = result.get("professionalReview") or {}
    if not a and not require_export and job.plan.get("engine") == "V5.1":
        a = {"engine": "V5.1", "generalOnly": job.plan.get("mode") == "仅通用"}
    if a.get("engine") != "V5.1":
        raise HTTPException(409, "该任务没有 V5.1 交付结果")
    allowed = [
        "engine",
        "version",
        "publicationVersion",
        "合同版本",
        "回执协议版本",
        "sections",
        "coverage",
        "errors",
        "sources",
        "requestStates",
        "standardRows",
        "applicableStandards",
        "modelCitations",
        "unassignedIssues",
        "technicalGroups",
        "modelResults",
        "coreRows",
        "conclusions",
        "summary",
        "conclusion",
        "未取到页",
        "generalOnly",
        "settlementStatus",
        "页角色",
        "关联范围",
        "classificationStatus",
        "reportSummaries",
    ]
    audit = display.publication_audit({k: a[k] for k in allowed if k in a})
    frame = (a.get("sectionOutputs") or {}).get("框架-1")
    summaries = frame.get("报告总结论") if isinstance(frame, dict) else None
    originals = summaries if isinstance(summaries, list) and summaries else display.rows(a.get("reportSummaries"))
    audit["reportSummaries"] = [
        {
            k: v
            for k, v in row.items()
            if k
            in (
                "报告编号",
                "样品名称",
                "报告总结论原文",
                "结论附注及限定条件",
                "原件位置",
            )
            and isinstance(v, str)
        }
        for row in originals
        if isinstance(row, dict)
    ]
    cards = result["findings"]
    ids = [c.get("opinionId") for c in cards]
    conflict = any(not isinstance(x, str) or not x.strip() for x in ids) or len(set(ids)) != len(ids)
    if conflict:
        if require_export:
            raise HTTPException(409, "交付编号缺失或重复，请先核对本卷")
        # A transient key is for navigation only. Never bind handling to this view.
        cards = [dict(c, opinionId=f"read-only-{i}") for i, c in enumerate(cards, 1)]
    pages = [
        f"{p['file'] + 1}.{p['page']}"
        for p in result.get("pages", [])
        if "file" in p and "page" in p
    ]
    estimate = job.plan.get("estimate") or {}
    scope = estimate.get("pages") if isinstance(estimate.get("pages"), list) else pages
    coverage = a.get("coverage")
    if coverage:
        gaps = _coverage_gaps(coverage)
    else:
        gaps = []
        if job.state != "已完成":
            gaps.append(job.state)
        if a.get("generalOnly"):
            gaps.append("仅通用审查，未执行专业审查")
        if "选页" in job.plan.get("mode", "") or (set(pages) - set(scope)):
            gaps.append("仅覆盖所选范围")
        if not scope:
            gaps.append("未取得审查页范围")
        for x in a.get("errors") or []:
            gaps.append(
                str(x.get("stage", "阶段") if isinstance(x, dict) else "阶段")
                + "未完整执行"
            )
        for x in a.get("未取到页") or []:
            gaps.append("缺少原件页 " + str(x))
        for x in estimate.get("unreadable") or []:
            gaps.append("原图不可读 " + str(x))
        for x in a.get("sections") or []:
            if not isinstance(x, dict):
                continue
            for gap in x.get("gaps") or []:
                if isinstance(gap, str):
                    gaps.append(gap)
    scope = [str(p) for p in scope]
    public = {"findings": cards, "professionalReview": audit}
    data = {
        "jobId": job.id,
        "name": job.name,
        "generation": job.generation,
        "scope": scope,
        "gaps": gaps if coverage and coverage.get("schema") == 2 else list(dict.fromkeys(gaps)),
        "state": job.state,
        "reportNumber": "、".join(
            str(r["报告编号"]) for r in audit["reportSummaries"] if r.get("报告编号")
        )
        or "未提供",
        "result": public,
        "counts": delivery.classification_counts(cards),
        "settlement": "待结算" if job.pending else a.get("settlementStatus", "未返回"),
    }
    if coverage and coverage.get("schema") == 2:
        data["coverageVersion"] = coverage["version"]
        data["coverageSummary"] = display.coverage_summary(coverage)
    routed = "modelRouting" in a or "dispatch" in (coverage or {})
    if routed or "deliveryEvidence" in a:
        profile = display.project(job, data)
        data["profileVersion"] = digest(["profile-26" if routed else "profile-24", {k: profile.get(k) for k in (
            "reports", "reportSources", "referenceNotes", "documentRoles",
            "dates", "evidenceNotes", "documents", "groups"
        )}])
        data["reportNumber"] = "、".join(str(r["报告编号"]) for r in profile["reports"]
                                       if r.get("报告编号")) or "未提供"
    view = profile if "profileVersion" in data else display.project(job, data)
    data["report"] = public_report.project(job, view)
    versions = (data["report"].get("reading") or {}).get("versionReview")
    if versions:
        # The trace keeps the original receipt, with a separate presentation summary.
        groups = [dict(code=g["code"], rows=[dict(
            来源页=[link["ref"] for link in r["location"]["links"]],
            同组试验日期=r["period"], 核查结果=r["result"], 实施日期=r["effective"], 替代日期=r["replaced"],
            日期依据=r["dateSources"]["text"], 范围=r["field"],
            检索适用规范号=g["code"] if r["versionResult"] == "符合" else "",
        ) for r in g["references"]]) for g in versions["groups"]]
        view = dict(view, standardSummary=dict(view.get("standardSummary") or {}, text=versions["summary"], groups=groups))
    if conflict:
        data["readOnly"] = True
        data["report"]["bounds"] += "交付编号异常，当前为只读副本，临时序号不用于人工处理。"
    data["version"] = digest(
        ["public-review-2", data, job.plan.get("budget", {}).get("hashes", []), job.names]
    )
    data["display"] = dict(view, version=data["version"])
    status = view.get("overviewStatus") or view.get("reviewStatus")
    data["display"]["overviewGaps"] = _coverage_gaps(status) if status else data["gaps"]
    return data


def index(data):
    return dict(jobId=data["jobId"], version=data["version"], total=len(data["report"]["issues"]))


def can_trace(job, who):
    return (
        bool(who.get("id")) and who["tenant"] == job.tenant
        and who["role"] in ("admin", "reviewer") and who["id"] == job.owner_user_id
    )


def presentation_pages(job, report):
    locations = [
        *(issue["location"] for issue in report["issues"]),
        *(row["location"] for row in report["core"]),
        *(row["location"] for row in report["originals"]),
        *(row["location"] for standard in report["standards"] for row in standard["evidence"]),
    ]
    rows = {link["ref"].split(".c")[0] for loc in locations
            for link in loc["links"] if link["ref"].count(".") >= 2}
    pages = []
    for source in display.rows(job.result.get("pages")):
        if "file" not in source or "page" not in source:
            continue
        page = {k: source[k] for k in ("file", "page")}
        lines = []
        for line in display.rows(source.get("lines")):
            if line.get("id") not in rows:
                continue
            line_view = {k: line[k] for k in ("id", "box", "cellBoxes", "verified") if k in line}
            grid = line.get("fieldGrid") or {}
            if isinstance(grid, dict) and grid:
                line_view["fieldGrid"] = {k: grid[k] for k in ("boxes", "bounds") if k in grid}
            lines.append(line_view)
        if lines:
            page["lines"] = lines
        pages.append(page)
    return pages


def user_presentation(job, who):
    data = manifest(job, require_export=False)
    report = data["report"]
    issue_keys = set() if data.get("readOnly") else {issue["key"] for issue in report["issues"]}
    decisions = {
        key: {k: value[k] for k in ("state", "responsible", "note", "response", "handled") if k in value}
        for key, value in (job.decisions or {}).items() if key in issue_keys and isinstance(value, dict)
    }
    return dict(
        id=job.id, name=job.name, state=job.state, created=job.created,
        tokens=job.tokens, cost=job.money, simulated=job.simulated, usageSource=job.usage_source,
        report=report, names=list(job.names), pages=presentation_pages(job, report),
        decisions=decisions, canTrace=can_trace(job, who),
        publicationVersion=data["version"] if exportable(job) and not data.get("readOnly") else None,
    )


def trace_presentation(job, who):
    if not can_trace(job, who):
        raise HTTPException(403, "仅任务本人且具备专业权限可查看追溯资料")
    data = manifest(job, require_export=False)
    result = data["result"]
    result["pages"] = job.result.get("pages", [])
    audit = job.result.get("professionalReview") or {}
    for field in ("modelRouting", "sectionOutputs", "deliveryWarnings"):
        if field in audit:
            result["professionalReview"][field] = audit[field]
    return dict(**job.public(), publicationVersion=data["version"] if exportable(job) and not data.get("readOnly") else None,
                display=data["display"], result=result, events=[], canTrace=True)

class Intent(BaseModel):
    nonce: str = Field(min_length=1, max_length=128)
    estimateId: str | None = Field(default=None, min_length=1, max_length=256)


def recover(s, who, form):
    key = intake.digest([who["tenant"], who["id"], form.nonce])[:32]
    j = s.get(Job, key)
    if (
        not j
        or j.tenant != who["tenant"]
        or j.owner_user_id != who["id"]
        or (not form.estimateId and not j.plan.get("submission"))
        or j.plan.get("estimate", {}).get("estimateId") != form.estimateId
    ):
        return {"found": False}
    return {"found": True, "id": key, "ids": j.plan.get("submission", {}).get("ids", [key]), "state": j.state}


def trace_page(session, job, who, offset, limit, include_outputs, request_id=None):
    if (
        not who.get("id")
        or who.get("tenant") != job.tenant
        or who.get("role") not in ("admin", "reviewer")
        or who["id"] != job.owner_user_id
    ):
        raise HTTPException(403, "仅任务本人且具备专业权限可查看追溯资料")
    restriction = Event.job == job.id
    if request_id:
        restriction = restriction & (Event.more["requestId"].as_string()==request_id)
    total, last = session.execute(
        select(func.count(Event.seq), func.max(Event.seq)).where(restriction)
    ).one()
    # Pin the high-water mark while the job is still appending events.
    events = []
    if total and offset < total:
        page = (
            select(Event)
            .where(restriction, Event.seq <= last)
            .order_by(Event.seq)
            .offset(offset)
            .limit(limit)
        )
        events = [e.public() for e in session.scalars(page)]
    result = {
        "id": job.id,
        "canTrace": True,
        "events": events,
        "total": total,
        "offset": offset,
        "limit": limit,
        "hasMore": offset + len(events) < total,
    }
    if include_outputs and offset == 0 and not request_id:
        result["directory"]=[dict(seq=seq,requestId=rid,stage=stage,stamp=stamp,offset=i)
            for i,(seq,rid,stage,stamp) in enumerate(session.execute(
            select(Event.seq,Event.more["requestId"].as_string(),Event.stage,Event.stamp)
            .where(restriction, Event.seq <= (last or 0)).order_by(Event.seq)))]
        audit = (job.result or {}).get("professionalReview") or {}
        result["sectionOutputs"] = audit.get("sectionOutputs") or {}
    return result


def checked_issues(session, data):
    """Verify the existing searchable projection without modifying handling records."""
    from .issues import Entry, projection

    result = data["result"]
    cards = result["findings"]
    version = result["professionalReview"]["version"]
    keys = (
        "idx",
        "opinionId",
        "version",
        "topic",
        "title",
        "actual",
        "basis",
        "position",
        "kind",
        "classification",
        "expected",
        "impact",
        "action",
        "reason",
    )
    try:
        entries = (
            session.execute(
                select(*(getattr(Entry, k) for k in keys))
                .where(Entry.job == data["jobId"])
                .order_by(Entry.idx)
            )
            .mappings()
            .all()
        )
    except SQLAlchemyError as exc:
        if data["report"].get("fullText"):
            return dict(index(data), issues=data["report"]["issues"], verified=False,
                        warning="问题库暂时无法核对，只读展示原任务内容")
        raise HTTPException(503, "问题库暂时无法核对") from exc
    conflict = "问题库与交付版本不一致，请核对后再导出问题清单"

    def unmatched():
        if data["report"].get("fullText"):
            return dict(index(data), issues=data["report"]["issues"], verified=False, warning=conflict)
        raise HTTPException(409, conflict)

    if len(entries) != len(cards):
        return unmatched()
    for n, (row, card) in enumerate(zip(entries, cards, strict=True)):
        expected = projection(data["jobId"], n, card, {}, version)
        if any(row[k] != expected[k] for k in keys):
            return unmatched()
    return dict(index(data), issues=data["report"]["issues"], verified=True)

# Bound lock storage independently of the number of jobs. Files are immutable by
# content, and the single published pointer is swapped only after full validation.
_PDF_LOCKS = tuple(Lock() for _ in range(16))


def _publish(path, payload):
    temp = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as f:
            temp = f.name
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        if temp and os.path.exists(temp):
            os.unlink(temp)


def _paged(report):
    return report.get("paginated") and not report.get("reading")


def _verify_pdf_version(payload, version, paginated=False):
    from .print_report import PDF_LOCK, PAGED_TEMPLATE, pdf

    if not payload.startswith(b"%PDF-") or not payload.rstrip().endswith(b"%%EOF"):
        raise ValueError("Incomplete PDF")
    with PDF_LOCK, pdf.open(stream=payload, filetype="pdf") as doc:
        if not len(doc) or (not paginated and len(doc) != 1) or doc.metadata.get("subject") != version:
            raise ValueError("Wrong PDF version")
        if paginated and doc.metadata.get("producer") != PAGED_TEMPLATE:
            raise ValueError("Wrong PDF version")


def _read_pdf(folder, pointer, data):
    meta = json.loads(pointer.read_bytes())
    checksum = meta["sha256"]
    if (
        meta["version"] != data["version"]
        or meta["jobId"] != data["jobId"]
        or not re.fullmatch("[a-f0-9]{64}", checksum)
    ):
        raise ValueError("PDF version mismatch")
    payload = (folder / (checksum + ".pdf")).read_bytes()
    if len(payload) != meta["size"] or hashlib.sha256(payload).hexdigest() != checksum:
        raise ValueError("PDF checksum mismatch")
    _verify_pdf_version(payload, data["version"], _paged(data["report"]))
    return payload


def pdf_bytes(data, refresh):
    from .print_report import build_pdf, ENGINE, TEMPLATE, PAGED_TEMPLATE

    version = data["version"]
    if not re.fullmatch("[a-f0-9]{64}", version):
        raise HTTPException(409, "交付版本无效")
    folder = DATA / "opinion" / version
    template = PAGED_TEMPLATE if _paged(data["report"]) else TEMPLATE
    pointer = folder / f"{template}-{ENGINE}.json"
    with _PDF_LOCKS[int(version[:2], 16) % len(_PDF_LOCKS)]:
        if not refresh and pointer.is_file():
            try:
                return _read_pdf(folder, pointer, data)
            except Exception as exc:
                raise HTTPException(503, "意见文件校验失败，请单独重建") from exc

        try:
            raw = build_pdf(data["report"], version)
            _verify_pdf_version(raw, version, _paged(data["report"]))
            sha = hashlib.sha256(raw).hexdigest()
            folder.mkdir(parents=True, exist_ok=True)
            target = folder / (sha + ".pdf")
            _publish(target, raw)
            if hashlib.sha256(target.read_bytes()).hexdigest() != sha:
                raise ValueError("PDF storage verification failed")
            meta = {
                "sha256": sha,
                "version": version,
                "size": len(raw),
                "engine": ENGINE, "template": template,
                "jobId": data["jobId"],
            }
            _publish(pointer, json.dumps(meta).encode())
            return raw
        except Exception as exc:
            raise HTTPException(503, "意见文件生成失败，请单独重建") from exc


def register(app, db, who_dep, get):
    @app.post("/api/review/recover")
    def recover_intent(form: Intent, s=db, who=who_dep):
        return recover(s, who, form)

    @app.get("/api/jobs/{id}/trace")
    def trace(
        id: str,
        offset: int = Query(0, ge=0, le=2147483647),
        limit: int = Query(20, ge=1, le=100),
        includeOutputs: bool = False,
        requestId: str = Query("", max_length=160),
        s=db,
        who=who_dep,
    ):
        return trace_page(s, get(s, who, id), who, offset, limit, includeOutputs, requestId)

    @app.get("/api/jobs/{id}/presentation")
    def presentation(id: str, s=db, who=who_dep):
        return user_presentation(get(s, who, id), who)

    @app.get("/api/jobs/{id}/trace-view")
    def trace_view(id: str, s=db, who=who_dep):
        return trace_presentation(get(s, who, id), who)

    @app.get("/api/jobs/{id}/publication")
    def publication(id: str, s=db, who=who_dep):
        return index(manifest(get(s, who, id)))

    def current(id, s, who, version, *, issues=False):
        with Session(s.get_bind()) as reader:
            data = manifest(get(reader, who, id))
            if version != data["version"]:
                raise HTTPException(409, "结果已变化，请刷新核对后再导出")
            return checked_issues(reader, data) if issues else data

    @app.get("/api/jobs/{id}/publication/{version}/issues")
    def issue_list(id: str, version: str, s=db, who=who_dep):
        data = current(id, s, who, version, issues=True)
        return Response(
            content=json.dumps(data, ensure_ascii=False, allow_nan=False).encode(),
            media_type="application/json",
            headers={"X-Result-Version": version},
        )

    def artifact(id, s, who, version, kind, refresh=False):
        if kind not in ("pdf", "xlsx"):
            raise HTTPException(404)
        data = current(id, s, who, version)
        if kind == "pdf":
            raw = pdf_bytes(data, refresh)
        else:
            try:
                raw = public_excel.workbook(data["report"], version)
            except ValueError as exc:
                raise HTTPException(503, "Excel 文件生成或校验失败") from exc
        # Long renders must not return a superseded result or outlive a revoked grant.
        current(id, s, who, version)
        return Response(
            raw,
            media_type="application/pdf"
            if kind == "pdf"
            else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f'attachment; filename="DeFly-{data["jobId"]}-{version[:12]}.{kind}"',
                "X-Result-Version": version,
                "X-Artifact-SHA256": hashlib.sha256(raw).hexdigest(),
            },
        )

    @app.get("/api/jobs/{id}/review.xlsx")
    def export_review(id: str, s=db, who=who_dep):
        job = get(s, who, id)
        result = delivery.report_view(job)
        if result.get("professionalReview", {}).get("engine") not in ("V5.0", "V5.1"):
            raise HTTPException(409, "该任务没有 V5 审查成果")
        audit = result["professionalReview"]
        if audit["engine"] == "V5.1":
            return artifact(id, s, who, manifest(job)["version"], "xlsx")
        return Response(
            workbook(result),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="review.xlsx"'},
        )

    @app.get("/api/jobs/{id}/publication/{version}/{kind}")
    def download(id: str, version: str, kind: str, s=db, who=who_dep):
        return artifact(id, s, who, version, kind)

    @app.post("/api/jobs/{id}/publication/{version}/rebuild")
    def rebuild(id: str, version: str, s=db, who=who_dep):
        return artifact(id, s, who, version, "pdf", True)


