"""Tenant-bound company intake through the existing review queue."""

import asyncio
import contextlib
import hashlib
import json
import secrets
import socket
import sqlite3
import struct
import time
from pathlib import Path

from fastapi import HTTPException, UploadFile
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from .. import accounts, intake, main, store, studio, v4_ledger, workbench
from .bridge import sandbox_manifest, sync_saved, verify_sources
from .callbacks import drain
from .registry import Directory
from .router import create_lab

NOTICE = "报告已入库，尚未执行审查。本回执不能作为审查结论。"


def clients():
    addresses = {"127.0.0.1"}
    route = Path("/proc/net/route")
    if route.is_file():
        for line in route.read_text().splitlines()[1:]:
            fields = line.split()
            if fields[1] == "00000000" and int(fields[2], 16):
                addresses.add(socket.inet_ntoa(struct.pack("<I", int(fields[2], 16))))
    return tuple(addresses)


def accept(queue, row, info, scope):
    key = row["id"]
    ident = key.replace("-", "")
    claim = dict(task=key, client=row["owner"], binding=scope["id"], externalTenant=scope["external"])
    who = dict(id=scope["id"], tenant=scope["organization"], user=row["owner"], role="integration")
    sources = info["sources"]
    hashes = [source["pdf_sha256"] for source in sources]

    def check(job):
        if (job.tenant != who["tenant"] or job.integration_binding_id != who["id"]
                or job.plan.get("integration") != claim or job.plan.get("budget", {}).get("hashes") != hashes):
            raise ValueError("受理编号冲突")

    with Session(store.db) as session:
        existing = session.get(store.Job, ident)
        if existing:
            check(existing)
            return ident
        cfg, version, model_source = store.effective_model(session, who["tenant"])
    review = info["scope"]["review"]
    if review and (not scope["review"] or not cfg.url or not cfg.model):
        raise PermissionError("集成审查授权或机构模型不可用")
    verify_sources(queue, key, info)
    opt = studio.Options(limits=studio.stored(cfg).limits)
    with contextlib.ExitStack() as stack:
        files = [
            UploadFile(
                file=stack.enter_context((queue.root / key / f"{i}.pdf").open("rb")),
                filename=source["name"] if source["original"] else source["name"] + ".pdf",
            )
            for i, source in enumerate(sources)
        ]
        item = stack.enter_context(intake.uploaded(files, opt))
        if item["hashes"] != hashes or not item["pages"]:
            raise ValueError("原件版本不一致")
        if review:
            cfg = studio.compile_plan(cfg, opt)
            cfg.runtime["modelVersion"] = version
            cfg.runtime["modelSource"] = model_source
            main.require_mock_plan(cfg)
            opt.generalOnly = cfg.runtime["generalOnly"]
            estimate = intake.preview(cfg, opt, item, who)
            if estimate["exceeds"] or any(estimate[field] > getattr(opt.limits, field) for field in studio.RESOURCES):
                raise ValueError("超过机构授权的单卷范围")
            estimate["budgetPolicy"] = "integration-limit-v1"
            job = main.review_job(ident, info["description"], who, opt, cfg, item, estimate, integration=claim)
        else:
            job = store.Job(
                id=ident, tenant=who["tenant"],
                source="integration", integration_binding_id=scope["id"],
                name=(info["description"].strip() or Path(sources[0]["name"]).stem)[:150],
                names=item["names"], folder=item["folder"], state="已入库", ended=time.time(),
                plan=dict(owner=who["id"], architecture=studio.FLOW, engine="V5.1",
                          integration=claim, mode="公司接口入库", budget={"hashes": hashes}),
                config=store.seal(store.Settings()), result={"pages": item["pages"]},
                summary={"summary": NOTICE},
            )
        try:
            with Session(store.db) as session, session.begin():
                session.add(job)
                accounts.note(session, who, "integration.review" if review else "integration.upload", ident)
        except IntegrityError:
            with Session(store.db) as session:
                existing = session.get(store.Job, ident)
                if not existing:
                    raise
                check(existing)
                return ident
        item["keep"] = True
    return ident


def receipt(ident, info):
    data = sandbox_manifest(ident, info["created"], info["sources"])
    report = data["report"]
    report.update(
        name="公司报告入库回执",
        profiles=[],
        overview=NOTICE,
        bounds=NOTICE,
        empty="尚未审查",
        pageCount=sum(s["pages"] for s in info["sources"]),
        state="已入库",
        actions=["请在工作台核对原件。"],
    )
    data["display"] = {}
    data["version"] = hashlib.sha256(json.dumps(report, sort_keys=True).encode()).hexdigest()
    return data


class Integration:
    def __init__(self, root, ips=None, fixtures=None):
        root.mkdir(mode=0o700, exist_ok=True, parents=True)
        self.secret = secrets.token_bytes(32)
        self.app = create_lab(root, {}, self.secret, fixtures=fixtures, ips=ips or clients(), directory=Directory())
        self.store = self.app.state.store
        self.received = {}

    async def __call__(self, scope, receive, send):
        async def output(message):
            if message["type"] == "http.response.start":
                message.setdefault("headers", []).append((b"x-integration-mode", b"tenant-review"))
            await send(message)

        await self.app(scope, receive, output)

    def receive(self, url, headers, body):
        event = json.loads(body)
        self.received[event["task_id"]] = event["event"]
        if len(self.received) > 128:
            self.received.pop(next(iter(self.received)))
        return 200

    def tick(self):
        rows = self.store.read(
            "SELECT * FROM tasks WHERE sandbox=0 AND status IN ('submitted','processing','running') ORDER BY rowid"
        )
        for row in rows:
            try:
                self.poll(row, json.loads(row["input"]))
            except (ValueError, PermissionError, OSError, RuntimeError, HTTPException) as exc:
                print("integration:", row["id"], type(exc).__name__, flush=True)
                self.store.fail(row["id"])
        drain(self.store, self.secret, self.receive, self.app.state.tokens, time.time())

    def poll(self, row, info):
        saved = info.get("scope")
        if not saved or saved.get("id") != row["tenant"]:
            raise PermissionError("缺少已登记的租户绑定")
        live = Directory.scope(row["owner"], saved["external"], binding=row["tenant"])
        if live["organization"] != saved["organization"]:
            raise PermissionError("集成租户归属变化")
        key = row["id"]
        if not row["internal"]:
            ident = accept(self.store, row, info, live)
            self.store.advance(key, "parse", ident)
        else:
            ident = row["internal"]
        if not saved["review"]:
            self.store.publish(key, receipt(ident, info), [])
            return
        with Session(store.db) as s:
            job = s.get(store.Job, ident)
            if not job or job.tenant != saved["organization"] or job.integration_binding_id != row["tenant"]:
                raise ValueError("集成审查任务归属不一致")
            claim = job.plan.get("integration", {})
            if (claim.get("task"), claim.get("client"), claim.get("binding")) != (key, row["owner"], row["tenant"]):
                raise ValueError("集成审查关联不一致")
            finished = job.state in ("已完成", "部分完成")
            if finished and not job.result.get("professionalReview"):
                self.store.fail(key)
                return
            receipts = v4_ledger.journal(s, job)["usage"] if finished else []
            sync_saved(self.store, key, job, workbench.manifest, receipts)

    async def pump(self):
        while True:
            try:
                await asyncio.to_thread(self.tick)
            except (SQLAlchemyError, sqlite3.Error) as exc:
                print("integration queue unavailable:", type(exc).__name__, flush=True)
            await asyncio.sleep(0.4)

    @contextlib.asynccontextmanager
    async def running(self):
        pump = asyncio.create_task(self.pump())
        try:
            yield
        finally:
            pump.cancel()
            await asyncio.gather(pump, return_exceptions=True)
