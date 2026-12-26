"""Explicitly injected r26 interfaces. No import of runtime, main or store.db."""

import hashlib
import json
from contextlib import ExitStack

from fastapi import UploadFile

from .projection import sandbox


def sandbox_manifest(key, now, sources):
    model = sandbox(key, now)
    report = {
        "name": "沙箱模拟",
        "profiles": [
            {
                "样品名称": model["material_type"],
                "等级": model["grade"],
                "报告编号": model["facts"]["report_no"],
            }
        ],
        "documents": sources,
        "materials": [],
        "completed": now,
        "overview": model["summary"],
        "bounds": "仅用于联调",
        "standards": [],
        "issues": [],
        "empty": "无问题项。",
        "sections": [],
        "generalOnly": False,
        "actions": [],
        "core": [],
        "state": "已完成",
        "pageCount": 0,
    }
    version = hashlib.sha256(json.dumps([key, report]).encode()).hexdigest()
    return {"jobId": key, "version": version, "report": report}


def verify_sources(store, key, info):
    for i, source in enumerate(info["sources"]):
        for suffix in ("raw", "pdf"):
            with (store.root / key / f"{i}.{suffix}").open("rb") as handle:
                if (
                    hashlib.file_digest(handle, "sha256").hexdigest()
                    != source[f"{suffix}_sha256"]
                ):
                    raise ValueError("集成受理文件已变化")


def accept(store, key, api, who, options, recover, *, measurement_only=False):
    """recover(who, intent) is workbench.recover bound to the isolated session."""
    row = store.get(key)
    if row["sandbox"] or row["tenant"] != who["tenant"] or row["owner"] != who["id"]:
        raise ValueError("受理身份不一致")
    if row["internal"]:
        return row["internal"]
    info = json.loads(row["input"])
    if "estimateId" in info:
        from types import SimpleNamespace

        job = recover(who, SimpleNamespace(nonce=key, estimateId=info["estimateId"]))
        if not job["found"]:
            raise ValueError("未确认原受理结果，禁止自动重派")
    else:
        verify_sources(store, key, info)
        with ExitStack() as stack:

            def files():
                return [
                    UploadFile(
                        file=stack.enter_context(
                            (store.root / key / f"{i}.pdf").open("rb")
                        ),
                        filename=s["name"] if s["original"] else s["name"] + ".pdf",
                    )
                    for i, s in enumerate(info["sources"])
                ]

            estimate = api.estimate(files(), options=options, who=who, fileList=False)
            if measurement_only and estimate.get("measurementOnly") is not True:
                raise ValueError("隔离任务缺少模拟传输，拒绝受理")
            if estimate["exceeds"] or estimate["budgetPolicy"] != "advisory-v1":
                raise ValueError("受理方案不匹配")
            info["estimateId"] = estimate["estimateId"]
            with store.tx() as c:
                changed = c.execute(
                    """UPDATE tasks SET input=? WHERE id=? AND input=?
                                    AND status='submitted'""",
                    (json.dumps(info), key, row["input"]),
                )
                if changed.rowcount != 1:
                    raise ValueError("已有受理记录，需查账")
            verify_sources(store, key, info)
            job = api.submit(
                files(),
                options=options,
                who=who,
                name=info["description"],
                budgetPolicy=estimate["budgetPolicy"],
                estimateId=estimate["estimateId"],
                nonce=key,
            )
    store.advance(key, "parse", job["id"])
    return job["id"]


def owns(row, job):
    scope = json.loads(row["input"]).get("scope", {})
    owner = job.integration_binding_id if scope else job.owner_user_id
    return (job.id, job.tenant, owner) == (
        row["internal"], scope.get("organization", row["tenant"]), scope.get("id", row["owner"]),
    )


def publish_saved(store, key, job, manifest, receipts, anchors=()):
    if not owns(store.get(key), job):
        raise ValueError("交付身份不一致")
    # v4_ledger.journal(session, job)["usage"] contains one row per settled call.
    calls = [
        {
            "reported_usage": {
                "input_tokens": r.get("input"),
                "output_tokens": r.get("output"),
            }
        }
        for r in receipts
    ]
    if getattr(job, "pending", None) or not calls:
        calls.append({})
    store.publish(key, manifest(job), calls, anchors)


def sync_saved(store, key, job, manifest, receipts, anchors=()):
    """One poll of an already accepted job. Do not start, cancel or settle work."""
    row = store.get(key)
    if not owns(row, job):
        raise ValueError("任务归属不匹配")
    if job.state in ("失败", "已取消", "超时"):
        store.fail(key, job.state == "超时")
        return
    review = job.result.get("professionalReview") or {}
    roles = {
        r.get("role") for r in review.get("requestStates", []) if isinstance(r, dict)
    }
    if "框架" in roles:
        store.advance(key, "understand", job.id)
    if roles.intersection({"技术", "核心", "通用", "结论", "规范号"}):
        store.advance(key, "audit", job.id)
    if job.state in ("已完成", "部分完成"):
        store.advance(key, "explain", job.id)
        publish_saved(store, key, job, manifest, receipts, anchors)
