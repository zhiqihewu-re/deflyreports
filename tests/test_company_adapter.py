"""Isolated contract checks. No business models, credentials or live addresses."""
import json
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4
from unittest.mock import patch

from backend.integration.store import Store
from backend.integration.callbacks import drain
from backend.integration.delivery import check, seal, unseal


class CompanyContract(unittest.TestCase):
    def test_delivery_permissions(self):
        profile = dict(files=["files.example"], callbacks=["cb.example"])
        check("https://files.example/document.pdf?token=s",profile,"files")
        for u in ("http://files.example/", "https://files.example.evil/", "https://files.example@evil.example/", "https://127.0.0.1/"):
            with self.assertRaises(ValueError):
                check(u,profile,"files")
        with self.assertRaises(ValueError):
            check("https://files.example/",profile,"callbacks")

    def test_encrypted_recovery(self):
        secret = b"s" * 32
        encoded = seal(secret,"job","example-credential")
        self.assertNotIn("example-credential", encoded)
        self.assertEqual(unseal(secret,"job",encoded),"example-credential")
        with self.assertRaises(ValueError):
            unseal(secret,"different",encoded)

    def test_lifecycle(self):
        from backend.store import db
        if db.dialect.name == "postgresql":
            self.assertTrue(db.url.database.endswith("_test"))
        with tempfile.TemporaryDirectory() as tmp:
            queue = Store(Path(tmp))
            key = str(uuid4())
            secret = b"k"*32
            info = dict(callback="https://cb.example/webhook/7",target="7",needs_token=True)
            queue.enqueue(key, "a", "7", info, False, seal(secret,key,"test-value"))
            queue.advance(key,"parse","inside")
            queue.advance(key,"audit","inside")
            queue.advance(key,"audit","inside")
            queue.fail(key)
            self.assertEqual(queue.get(key)["status"],"failed")
            self.assertNotIn("test-value", queue.get(key)["input"])
            self.assertEqual(len(queue.read("SELECT * FROM callback_auth WHERE id=?",key)),1)
            state, events = queue.snapshot(key)
            self.assertEqual([x["seq"] for x in events], list(range(1,len(events)+1)))
            self.assertTrue(any(x["type"]=="line" for x in events))
            if queue.pg:
                queue=Store(Path(tmp))
            got=[]
            def fake(url,headers,body):
                import hmac
                self.assertEqual(headers["token"], "test-value")
                self.assertEqual(headers["X-Signature"], "sha256="+hmac.digest(secret,body,"sha256").hex())
                got.append(json.loads(body))
                return 200
            drain(queue,secret,fake,{},9999999999)
            self.assertTrue(any(r["task_id"]==key for r in got))
            self.assertFalse(queue.read("SELECT * FROM outbox WHERE id=?",key))
            self.assertFalse(queue.read("SELECT * FROM callback_auth WHERE id=?",key))
            self.assertEqual(len(got),1)

    def test_real_transport_with_synthetic_https_response(self):
        from backend.integration.delivery import Download
        import httpx
        import backend.integration.delivery as channel
        url = "https://company.invalid/record.pdf?token=example"
        from contextlib import contextmanager
        @contextmanager
        def read(method, location, **kwargs):
            self.assertFalse(kwargs["follow_redirects"])
            self.assertFalse(kwargs["trust_env"])
            self.assertEqual(location, url)
            yield httpx.Response(200, content=b"%PDF-1.7", headers={"Content-Type":"application/pdf"})
        with patch.object(channel.httpx, "stream", side_effect=read):
            data, mime = Download({"files":["company.invalid"]})[url]
            self.assertEqual((data,mime),(b"%PDF-1.7","application/pdf"))

    def test_postgres_queue_order_and_restart(self):
        from backend.store import db
        if db.dialect.name != "postgresql":
            self.skipTest("PostgreSQL-only persistence test")
        self.assertTrue(db.url.database.endswith("_test"))
        with tempfile.TemporaryDirectory() as tmp:
            q=Store(Path(tmp))
            key=str(uuid4())
            q.enqueue(key, "fixture", "A", {}, False)
            q.advance(key,"parse","job1")
            q.advance(key,"understand","job1")
            q.advance(key,"audit","job1")
            q.advance(key,"explain","job1")
            q.fail(key,True)
            db.dispose()
            again=Store(Path(tmp))
            task, events=again.snapshot(key)
            self.assertEqual(task,"timeout")
            self.assertEqual([e["stage"] for e in events if e["type"]=="stage_progress"],['parse', 'understand', 'audit', 'explain'])
            self.assertEqual([e["seq"] for e in events],sorted(set(e["seq"] for e in events)))
            self.assertFalse(any(p.suffix==".sqlite" for p in Path(tmp).iterdir()))
