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


class Store:
    def __init__(self, root, archive=None):
        self.archive = archive or {}
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self.path = root / "integration-lab.sqlite"
        with self.tx() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS tasks(
              id TEXT PRIMARY KEY, owner TEXT, tenant TEXT, sandbox INTEGER,
              internal TEXT UNIQUE, status TEXT, stage TEXT, updated TEXT, input TEXT,
              result TEXT, message TEXT, version TEXT);
            CREATE TABLE IF NOT EXISTS events(id TEXT, seq INTEGER, body TEXT, PRIMARY KEY(id,seq));
            CREATE TABLE IF NOT EXISTS assets(id TEXT, name TEXT, digest TEXT, body BLOB, PRIMARY KEY(id,name));
            CREATE TABLE IF NOT EXISTS keys(owner TEXT PRIMARY KEY, digest TEXT UNIQUE);
            CREATE TABLE IF NOT EXISTS calls(owner TEXT, day TEXT, path TEXT, code INTEGER, ms REAL, at REAL);
            CREATE TABLE IF NOT EXISTS outbox(id TEXT PRIMARY KEY, body BLOB, attempt INTEGER, due REAL);
            CREATE TABLE IF NOT EXISTS holds(id TEXT PRIMARY KEY, reason TEXT, created TEXT);
            """)
            c.execute("BEGIN IMMEDIATE")
            if "scope" not in {row["name"] for row in c.execute("PRAGMA table_info(calls)")}:
                c.execute("ALTER TABLE calls ADD COLUMN scope TEXT")

    @contextmanager
    def tx(self, write=True):
        with closing(sqlite3.connect(self.path, timeout=10)) as c, c:
            c.row_factory = sqlite3.Row
            c.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield c

    def read(self, sql, *args):
        with self.tx(False) as c:
            return c.execute(sql, args).fetchall()

    def get(self, key):
        rows = self.read("SELECT * FROM tasks WHERE id=?", key)
        return dict(rows[0]) if rows else None

    def enqueue(self, key, user, tenant, info, mock):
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
                    mock,
                    None,
                    "submitted",
                    "",
                    stamp(),
                    json.dumps(info),
                ),
            )
            self.emit(c, key, "status", "", {"status": "submitted"})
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
                self.emit(c, key, "stage_done", row["stage"], {"stage": row["stage"]})
            self.emit(c, key, "status", stage, {"status": status})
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
        assets = render(manifest)
        info = json.loads(row["input"])
        if not row["sandbox"]:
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
        self.finish(key, "completed", "", result, assets, manifest["version"], now)

    def fail(self, key, timeout=False):
        self.finish(
            key,
            "timeout" if timeout else "failed",
            "任务执行超时" if timeout else "审查执行失败",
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
                self.emit(c, key, "stage_done", row["stage"], {"stage": row["stage"]})
            self.emit(c, key, "final", row["stage"], data)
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
