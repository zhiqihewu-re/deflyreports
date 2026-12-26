"""Durable single-review queue. Interrupted provider calls are never replayed."""

import asyncio
import time
import traceback

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import issues, model_usage, v4_ledger, v51_coverage, network_probe
from .config import env
from .delivery import classification_counts
from .v5_contract import concurrency
from .store import Event, Job, db, locked, resolve, uid, unseal
from .studio import FLOW
from .v4_transport import run_review
from .page_image_cache import Originals, SourceChanged


class Stopped(Exception):
    pass


def integration_allowed(job):
    claim = job.plan.get("integration")
    if job.source != "integration":
        return job.source == "workbench"
    if not claim or claim.get("binding") != job.integration_binding_id:
        return False
    from .integration.registry import Directory

    try:
        scope = Directory.scope(claim["client"], claim["externalTenant"], binding=claim["binding"])
    except PermissionError:
        return False
    return scope["review"] and scope["organization"] == job.tenant


def summarize(result):
    stats = classification_counts(result.get("findings", []))
    audit = result.get("professionalReview", {})
    return dict(
        **stats,
        pages=len(result.get("pages", [])),
        count=stats["total"],
        historicalCount=len(result.get("historicalOpinions", [])),
        summary=audit.get("summary", ""),
        version=audit.get("version", 1),
    )


def execute(id):
    with locked(id) as (s, j):
        if (
            not j
            or j.plan.get("architecture") != FLOW
            or j.plan.get("engine") != "V5.1"
            or j.plan.get("parent")
            or j.state != "排队中"
            or j.pending
        ):
            return
        if not integration_allowed(j):
            j.state = "已取消"
            j.ended = time.time()
            s.add(Event(job=id, stage="停止", message="集成审查授权已停用"))
            return
        j.started = j.heartbeat = time.time()
        j.state = "审查中"
        generation = j.generation
        plan = {**j.plan, "_journal": v4_ledger.journal(s, j)}
        start = time.monotonic()
        plan["_journal"]["start"] = start
        prior = plan["_journal"]["elapsed"]
        result = j.result
        cfg = unseal(j.config)
        paths = [resolve(j.folder, i, n) for i, n in enumerate(j.names)]

    def check(j):
        if j.state != "审查中" or j.generation != generation:
            raise Stopped()

    def elapsed(j):
        used = prior + time.monotonic() - start
        j.plan = {**j.plan, "budget": {**j.plan["budget"], "elapsed": used}}

    unresolved=set()

    def write(stage, message, **more):
        with locked(id) as (s, j):
            check(j)
            elapsed(j)
            j.heartbeat = time.time()
            if more.get("unsettled") and more.get("requestId") in active:
                unresolved.add(more["requestId"])
                more.update(network_probe.metadata())
                model_usage.record(s, j, more["requestId"])
            s.add(Event(job=id, stage=stage, message=message, more=more))

    def save(value):
        with locked(id) as (s, j):
            check(j)
            elapsed(j)
            j.result = value
            j.summary = summarize(value)
            j.heartbeat = time.time()

    active = {}

    def reserve(need, role, snapshot):
        with locked(id) as (s, j):
            check(j)
            if not integration_allowed(j):
                raise ValueError("集成审查授权已停用")
            originals.check()
            if j.pending and not (
                cfg.runtime.get("engine") == "V5.1"
                and len(set(active)-unresolved) < concurrency()
                and set(j.pending) == set(active)
            ):
                raise Stopped()
            elapsed(j)
            from .v4_meter import select as select_meter
            select_meter(cfg, plan["estimate"])
            advisory = plan["estimate"].get("budgetPolicy") == "advisory-v1"
            limits = cfg.runtime["limits"]
            for field, spent in (
                ("tokens", j.tokens),
                ("cost", j.money),
                ("requests", len(plan["_journal"]["usage"]) + settled_count[0]),
            ):
                if not advisory and (
                    spent + sum(x[field] for x in j.pending.values()) + need[field]
                    > limits[field] + 1e-10
                ):
                    raise ValueError("整卷授权不足")
            ticket = uid()
            snapshot["requestId"] = ticket
            j.pending = {**j.pending, ticket: need}
            active[ticket] = role
            j.heartbeat = time.time()
            s.add(
                Event(
                    job=id,
                    stage=role,
                    message="已预留，开始请求",
                    more={"reserved": need, "requestId": ticket, "snapshot": snapshot},
                )
            )
            return ticket

    settled_count = [0]

    def settle(ticket, receipt, raw, signature):
        with locked(id) as (s, j):
            if ticket in unresolved or ticket not in j.pending or active.get(ticket) != receipt["role"]:
                return
            j.pending = {k: v for k, v in j.pending.items() if k != ticket}
            del active[ticket]
            if not model_usage.record(s, j, ticket, receipt):
                return
            settled_count[0] += 1
            elapsed(j)
            j.heartbeat = time.time()
            s.add(
                Event(
                    job=id,
                    stage=receipt["role"],
                    message="获得用量回执",
                    more={
                        "usage": receipt,
                        "requestId": ticket,
                        "signature": signature,
                        "reviewResponse": raw,
                        **network_probe.metadata(),
                    },
                )
            )

    try:
        originals = Originals(paths, plan["budget"]["hashes"])
        audit = asyncio.run(
            run_review(result, cfg, plan, paths, save, write, reserve, settle, originals)
        )
        coverage = v51_coverage.deliver(result, plan["estimate"])
        audit["coverage"] = coverage
        detail = (
            f"系统告警 {len(coverage['warnings'])} 项"
            if coverage["status"] == "ok" else "覆盖核对未完成"
        )
        from .review_summary import result_notice
        notice = result_notice(audit, len(result["findings"]))
        audit["summary"] = f"执行{coverage['execution']}。{notice['text']}{detail}"
        with locked(id) as (s, j):
            check(j)
            elapsed(j)
            j.result = result
            j.summary = summarize(result)
            j.state = audit["coverage"]["execution"]
            j.ended = j.heartbeat = time.time()
            issues.rebuild(s, j)
            s.add(Event(job=id, stage="交付", message=j.state))
    except Stopped:
        return
    except Exception as exc:
        with locked(id) as (s, j):
            if j.state != "审查中" or j.generation != generation:
                return
            elapsed(j)
            j.ended = j.heartbeat = time.time()
            j.state = "部分完成" if j.result.get("professionalReview") else "失败"
            if j.result.get("professionalReview", {}).get("version"):
                issues.rebuild(s, j)
            s.add(
                Event(
                    job=id,
                    stage="运行故障",
                    message=("原件发生变化，停止本卷派发" if isinstance(exc,SourceChanged) else type(exc).__name__) + "，保留已存结果，不自动重发",
                )
            )


def queue(recover=False):
    with Session(db) as s, s.begin():
        base = select(Job).where(
            Job.source != "legacy",
            Job.plan["architecture"].as_string() == FLOW,
            Job.plan["engine"].as_string() == "V5.1",
        )
        if recover:
            for j in s.scalars(base.where(Job.state == "审查中").with_for_update()):
                if j.plan.get("parent"):
                    continue
                j.state = "部分完成"
                j.ended = time.time()
                j.generation += 1
                if j.result.get("professionalReview", {}).get("version"):
                    review = dict(j.result["professionalReview"])
                    review.update(
                        summary="进程中断，保留已交付问题，未完成范围未重发",
                        settlementStatus="未结算" if j.pending else "已结算",
                    )
                    review["sections"] = [
                        dict(x, state="未完成") if x.get("state") == "执行中" else x
                        for x in review.get("sections", [])
                    ]
                    j.result = dict(j.result, professionalReview=review)
                    j.summary = summarize(j.result)
                    issues.rebuild(s, j)
                s.add(
                    Event(
                        job=j.id,
                        stage="恢复",
                        message="上次进程中断，暂停派发，保留在途额度及已有结果",
                    )
                )
        return [
            j.id
            for j in s.scalars(
                base.where(Job.state == "排队中").order_by(Job.created).limit(100)
            )
            if not j.pending and not j.plan.get("parent")
        ]


async def dispatcher():
    running = {}
    first = True
    limit = max(1, int(env("METRA_WORKERS", "3")))
    while True:
        try:
            for key, task in list(running.items()):
                if task.done():
                    del running[key]
                    task.result()
            jobs = await asyncio.to_thread(queue, first)
            first = False
            for key in jobs:
                if len(running) >= limit:
                    break
                if key not in running:
                    running[key] = asyncio.create_task(asyncio.to_thread(execute, key))
        except Exception:
            traceback.print_exc()
        await asyncio.sleep(0.6)
