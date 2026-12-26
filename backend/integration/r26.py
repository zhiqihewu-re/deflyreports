"""Poll the isolated intake queue and mirror r26's durable, owner-bound jobs.

The host supplies already isolated modules. Never import runtime, start another
r26 dispatcher or change job state, receipts, pending reservations or balances.
"""

import asyncio
import json
from pathlib import Path

from fastapi import HTTPException

from . import bridge
from .projection import UnclassifiedIssue
from .store import END, stamp


class LabConsumer:
    def __init__(self, store, who, options, *, api, orm, workbench, ledger, meter):
        expected = store.root.parent / "r26" / "work.db"
        if (
            orm.db.url.get_backend_name() != "sqlite"
            or Path(orm.db.url.database).resolve() != expected.resolve()
        ):
            raise ValueError("需要独立 r26 测试库")
        self.store = store
        self.who = dict(who)
        self.options = options
        self.api = api
        self.orm = orm
        self.workbench = workbench
        self.ledger = ledger
        self.meter = meter

    def recover(self, who, intent):
        with self.orm.Session(self.orm.db) as session:
            return self.workbench.recover(session, who, intent)

    def poll(self, key):
        row = self.store.get(key)
        if (
            not row
            or row["sandbox"]
            or (row["owner"], row["tenant"]) != (self.who["id"], self.who["tenant"])
        ):
            raise ValueError("集成受理归属不一致")
        if row["status"] in END:
            return
        job_id = row["internal"] or bridge.accept(
            self.store,
            key,
            self.api,
            self.who,
            self.options,
            self.recover,
            measurement_only=True,
        )
        info = json.loads(self.store.get(key)["input"])
        with self.orm.Session(self.orm.db) as session:
            job = session.get(self.orm.Job, job_id)
            if (
                not job
                or job.tenant != row["tenant"]
                or job.plan.get("owner") != row["owner"]
            ):
                raise ValueError("底层受理归属不一致")
            estimate = job.plan["estimate"]
            if (
                estimate["estimateId"] != info["estimateId"]
                or estimate["measurementOnly"] is not True
                or not self.meter.measuring(self.orm.unseal(job.config))
            ):
                raise ValueError("底层预估或模拟传输不一致")
            if job.plan["budget"]["hashes"] != [
                x["pdf_sha256"] for x in info["sources"]
            ]:
                raise ValueError("受理文件版本不一致")
            receipts = []
            if job.state in ("部分完成", "已完成"):
                if not job.result.get("professionalReview"):
                    # Interruption before the first save. No exportable audit exists.
                    self.store.fail(key)
                    return
                receipts = self.ledger.journal(session, job)["usage"]
                if job.tokens != sum(r["input"] + r["output"] for r in receipts):
                    raise ValueError("任务与回执用量不一致")
                bridge.verify_sources(self.store, key, info)
            bridge.sync_saved(self.store, key, job, self.workbench.manifest, receipts)

    def tick(self):
        rows = self.store.read(
            """SELECT id FROM tasks WHERE sandbox=0 AND owner=? AND tenant=?
                              AND status IN ('submitted','processing','running')
                              AND NOT EXISTS (SELECT 1 FROM holds WHERE holds.id=tasks.id)
                              ORDER BY rowid""",
            self.who["id"],
            self.who["tenant"],
        )
        for row in rows:
            try:
                self.poll(row["id"])
            except (HTTPException, ValueError, OSError, RuntimeError) as exc:
                # A missing binding or an unpublishable result must not block other jobs.
                # Never persist provider exceptions, local paths, or authenticated URLs.
                reason = (
                    "classification"
                    if isinstance(exc, UnclassifiedIssue)
                    else type(exc).__name__
                )
                with self.store.tx() as c:
                    c.execute(
                        "INSERT OR IGNORE INTO holds VALUES(?,?,?)",
                        (row["id"], reason, stamp()),
                    )

    async def run(self, stop, interval=0.2):
        while not stop.is_set():
            await asyncio.to_thread(self.tick)
            try:
                await asyncio.wait_for(stop.wait(), interval)
            except TimeoutError:
                pass
