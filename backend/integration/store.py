import hashlib
import json
import sqlite3
import time
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone

from .annotations import annotate, from_manifest
from .artifacts import render
from .projection import PREFIX, project, sandbox

STAGES = {"": 0.0, "parse": 0.25, "understand": 0.5, "audit": 0.75, "explain": 0.9}
END = ("completed", "failed", "timeout")


def stamp():
    return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")


SCHEMA = """
            CREATE TABLE IF NOT EXISTS tasks(
              id TEXT PRIMARY KEY, owner TEXT, tenant TEXT, sandbox INTEGER,
              internal TEXT UNIQUE, status TEXT, stage TEXT, updated TEXT, input TEXT,
              result TEXT, message TEXT, version TEXT);
            CREATE TABLE IF NOT EXISTS events(id TEXT, seq INTEGER, body TEXT, PRIMARY KEY(id,seq));
            CREATE TABLE IF NOT EXISTS assets(id TEXT, name TEXT, digest TEXT, body BLOB, PRIMARY KEY(id,name));
            CREATE TABLE IF NOT EXISTS keys(owner TEXT PRIMARY KEY, digest TEXT UNIQUE);
            CREATE TABLE IF NOT EXISTS calls(owner TEXT, day TEXT, path TEXT, code INTEGER, ms DOUBLE PRECISION, at DOUBLE PRECISION, scope TEXT);
            CREATE TABLE IF NOT EXISTS outbox(id TEXT PRIMARY KEY, body BLOB, attempt INTEGER, due DOUBLE PRECISION);
            CREATE TABLE IF NOT EXISTS holds(id TEXT PRIMARY KEY, reason TEXT, created TEXT);

CREATE INDEX IF NOT EXISTS task_queue_idx ON tasks(status,updated);
CREATE INDEX IF NOT EXISTS calls_tenant_idx ON calls(owner,scope,day);
CREATE INDEX IF NOT EXISTS callbacks_due_idx ON outbox(due);
CREATE TABLE IF NOT EXISTS callback_auth(id TEXT PRIMARY KEY, ciphertext TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit_lines(id TEXT, marker TEXT, PRIMARY KEY(id,marker));
"""


class QueueSQL:
    """Shared parameterized queue statements. Return addressable immutable row data."""
    def __init__(self, cursor):
        self.cursor = cursor

    def execute(self, sql, params=()):
        sql = sql.replace(" BLOB", " BYTEA").replace("?", "%s")
        self.cursor.execute(sql, tuple(params))
        return self

    def fetchone(self):
        return self.cursor.fetchone()

    def fetchall(self):
        return self.cursor.fetchall()

    def __iter__(self):
        return iter(self.cursor)

    @property
    def rowcount(self):
        return self.cursor.rowcount


def duration(row):
    try:
        return round(max(0, time.time() - datetime.fromisoformat(row["updated"]).timestamp()), 3)
    except (TypeError, ValueError):
        return 0


class ReportExportError(RuntimeError):
    """Safe failure category for the company event stream."""


class Store:
    def __init__(self, root, archive=None, *, engine=None):
        self.archive = archive or {}
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        if engine is None:
            from ..store import db as engine
        db = self.engine = engine
        self.pg = db.dialect.name == "postgresql"
        if not self.pg and db.dialect.name != "sqlite":
            raise RuntimeError("Unsupported integration database")
        if not self.pg:
            # Private test stores only. Never open the old on-disk queue.
            self.memory = sqlite3.connect(":memory:", check_same_thread=False)
            self.memory.row_factory = sqlite3.Row
            from threading import RLock
            self.guard = RLock()
        with self.tx() as c:
            for statement in SCHEMA.split(";"):
                if statement.strip():
                    c.execute(statement)
        self._ready = True

    @contextmanager
    def tx(self, write=True):
        if not self.pg:
            with self.guard, self.memory:
                self.memory.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield self.memory
            return
        from psycopg2.extras import DictCursor
        from contextlib import closing
        with closing(self.engine.raw_connection()) as raw:
            with raw.cursor(cursor_factory=DictCursor) as cursor:
                try:
                    if write:
                        cursor.execute("SELECT pg_advisory_xact_lock(53411067)")
                        if not getattr(self, "_ready", False):
                            cursor.execute("SELECT to_regnamespace('company_review')")
                            if cursor.fetchone()[0] is None:
                                cursor.execute("CREATE SCHEMA company_review")
                    cursor.execute("SET LOCAL search_path TO company_review, pg_catalog")
                    yield QueueSQL(cursor)
                    raw.commit()
                except BaseException:
                    raw.rollback()
                    raise

    def read(self, sql, *args):
        with self.tx(False) as c:
            return c.execute(sql, args).fetchall()

    def get(self, key):
        rows = self.read("SELECT * FROM tasks WHERE id=?", key)
        return dict(rows[0]) if rows else None

    def enqueue(self, key, user, tenant, info, mock, credential=None):
        with self.tx() as c:
            queued = c.execute(
                "SELECT count(*) FROM tasks WHERE status='submitted'"
            ).fetchone()[0]
            if not mock:
                if queued >= 20:
                    raise OverflowError(f"任务队列已满（{queued}/20），请稍后重试")
                if (
                    c.execute(
                        "SELECT count(*) FROM calls WHERE owner=? AND path='/submit' AND at>?",
                        (user, time.time() - 60),
                    ).fetchone()[0]
                    >= 10
                ):
                    raise OverflowError("提交过于频繁，每分钟最多 10 次")
            info["created"] = stamp()
            c.execute(
                "INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?,?,NULL,'','')",
                (
                    key,
                    user,
                    tenant,
                    int(mock),
                    None,
                    "submitted",
                    "",
                    stamp(),
                    json.dumps(info),
                ),
            )
            if credential:
                c.execute("INSERT INTO callback_auth VALUES (?,?)", (key, credential))
            self.emit(c, key, "status", "", {"status": "submitted"})
            self.emit(c, key, "line", "", {"text": "任务已入队，等待审查", "level": "info"})
        return 0 if mock else queued + 1

    @staticmethod
    def emit(c, key, kind, stage, data):
        seq = c.execute(
            "SELECT coalesce(max(seq),0)+1 FROM events WHERE id=?", (key,)
        ).fetchone()[0]
        body = {
            "seq": seq,
            "type": kind,
            "stage": stage,
            "data": data,
            "ts": time.time(),
        }
        c.execute("INSERT INTO events VALUES(?,?,?)", (key, seq, json.dumps(body)))

    def public_log(self, key, marker, text):
        with self.tx() as c:
            row = c.execute("SELECT stage,status FROM tasks WHERE id=?", (key,)).fetchone()
            if not row or row["status"] in END:
                return
            changed = c.execute(
                "INSERT INTO audit_lines VALUES(?,?) ON CONFLICT DO NOTHING",
                (key, marker),
            )
            if changed.rowcount:
                self.emit(c, key, "line", row["stage"], {"text": text, "level": "info"})

    def advance(self, key, stage, internal):
        with self.tx() as c:
            row = c.execute("SELECT * FROM tasks WHERE id=?", (key,)).fetchone()
            if not internal or row["internal"] not in (None, internal):
                raise ValueError("受理编号冲突")
            if row["status"] in END or STAGES[stage] <= STAGES[row["stage"]]:
                return
            status = "processing" if stage == "parse" else "running"
            c.execute(
                "UPDATE tasks SET internal=?,stage=?,status=?,updated=? WHERE id=?",
                (internal, stage, status, stamp(), key),
            )
            if row["stage"]:
                self.emit(c, key, "stage_done", row["stage"], {"stage": row["stage"], "duration_s": duration(row)})
                self.emit(c, key, "line", row["stage"], {"level": "done", "text": "当前阶段完成"})
            self.emit(c, key, "status", stage, {"status": status})
            label = {'parse': '材料接收', 'understand': '文书识别', 'audit': '专业核查', 'explain': '汇总结果'}.get(stage, stage)
            self.emit(c, key, "line", stage, {"text": label + "阶段开始", "level": "info"})
            self.emit(
                c, key, "stage_progress", stage, {"stage": stage, "progress": 0.0}
            )

    def publish(self, key, manifest, calls, anchors=()):
        row = self.get(key)
        if row["status"] in END:
            return
        if not row["sandbox"] and (
            not row["internal"] or manifest["jobId"] != row["internal"]
        ):
            raise ValueError("任务归属不匹配")
        now = stamp()
        result = (
            sandbox(key, now) if row["sandbox"] else project(key, now, manifest, calls)
        )
        if not row["sandbox"]:
            self.public_log(key, "delivery/review", f"主审结果已保存，正式意见 {len(manifest['report']['issues'])} 条，开始生成详细报告")
        try:
            assets = render(manifest)
        except (ValueError, RuntimeError, OSError) as exc:
            raise ReportExportError("详细报告导出失败") from exc
        info = json.loads(row["input"])
        if not row["sandbox"]:
            self.public_log(key, "delivery/report", "详细报告已生成并校验")
            try:
                assets.update(
                    annotate(
                        key,
                        self.root / key,
                        info["sources"],
                        anchors or from_manifest(manifest),
                        result,
                        converted=info.get("annotate_converted", False),
                    )
                )
            except (ValueError, RuntimeError, OSError) as exc:
                raise ReportExportError("标注 PDF 导出失败") from exc
            self.public_log(key, "delivery/attachments", f"标注文件 {len(result['annotated_pdf_urls'])} 份")
        self.finish(key, "completed", "", result, assets, manifest["version"], now)

    def fail(self, key, timeout=False, *, reason="审查执行失败"):
        self.finish(
            key,
            "timeout" if timeout else "failed",
            "任务执行超时" if timeout else reason,
            None,
            {},
            "",
            stamp(),
        )

    def finish(self, key, status, message, result, assets, version, now):
        with self.tx() as c:
            row = c.execute("SELECT * FROM tasks WHERE id=?", (key,)).fetchone()
            if row["status"] in END:
                return
            for name, body in assets.items():
                digest = hashlib.sha256(body).hexdigest()
                c.execute(
                    "INSERT INTO assets VALUES(?,?,?,?)", (key, name, digest, body)
                )
            c.execute(
                "UPDATE tasks SET status=?,updated=?,result=?,message=?,version=? WHERE id=?",
                (status, now, json.dumps(result), message, version, key),
            )
            data = (
                {
                    "overall_status": result["overall_status"],
                    "summary": result["summary"],
                }
                if result
                else {"error": message}
            )
            if result and row["stage"]:
                self.emit(c, key, "stage_done", row["stage"], {"stage": row["stage"], "duration_s": duration(row)})
                self.emit(c, key, "line", row["stage"], {"level": "done", "text": "当前阶段完成"})
            self.emit(c, key, "line", row["stage"], {"level": "done" if result else "error", "text": "审查结果已生成" if result else message})
            self.emit(c, key, "final" if result else "status", row["stage"], data if result else dict(status=status, msg=message))
            if json.loads(row["input"]).get("callback"):
                data["result_url"] = f"{PREFIX}/result/{key}"
                body = {
                    "event": "task." + status,
                    "task_id": key,
                    "timestamp": now,
                    "data": data,
                }
                c.execute(
                    "INSERT INTO outbox VALUES(?,?,0,0)",
                    (key, json.dumps(body, ensure_ascii=False).encode()),
                )

    def snapshot(self, key):
        with self.tx(False) as c:
            row = c.execute("SELECT * FROM tasks WHERE id=?", (key,)).fetchone()
            events = [
                json.loads(r[0])
                for r in c.execute(
                    "SELECT body FROM events WHERE id=? ORDER BY seq", (key,)
                )
            ]
        if not row:
            return self.archive[key]["status"], []
        return row["status"], events
