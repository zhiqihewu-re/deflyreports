"""Synthetic requests through the workbench, company API and durable dispatcher."""

import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import fitz
import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend import accounts, jobs, main, model_usage, store, studio, v4_meter
from backend.integration.registry import Tenant
from backend.integration.access import digest
from backend.integration.import_legacy import snapshot, stage_client
from backend.integration.mounted import Integration
from backend.migrate import upgrade
from backend.v4_contract import MODEL


PASSWORD = "synthetic-tenant-test-pass"


def pdf():
    with fitz.open() as doc:
        doc.new_page().insert_text((72, 72), "Defly synthetic inspection report. No customer data.")
        return doc.tobytes()


class TenantDispatch(unittest.TestCase):
    def test_company_authorization_and_organization_inheritance(self):
        is_postgres = store.db.url.get_backend_name() == "postgresql"
        if is_postgres:
            self.assertEqual((store.db.url.host, store.db.url.database), ("pg", "defly_tenant_test"))
        else:
            self.assertEqual(store.db.url.get_backend_name(), "sqlite")
        upgrade(store.db)
        with Session(store.db) as s, s.begin():
            accounts.setup(s)
            for tenant in ("fixture-a", "fixture-b", "fixture-legacy"):
                s.add(accounts.Org(id=tenant, name=tenant))
            accounts.register(s, "platform", PASSWORD, "local", "platform")
            accounts.register(s, "alice", PASSWORD, "fixture-a", "admin")
            accounts.register(s, "bob", PASSWORD, "fixture-a", "reviewer")
            accounts.register(s, "carol", PASSWORD, "fixture-a", "reviewer")
            accounts.register(s, "delta", PASSWORD, "fixture-b", "admin")

        def login(name):
            client = TestClient(main.app, headers={"X-Metra": "1"})
            reply = client.post("/api/auth/login", json={"name": name, "password": PASSWORD})
            self.assertEqual(reply.status_code, 200, reply.text)
            return client

        platform, alice, bob, carol, delta = map(login, ("platform", "alice", "bob", "carol", "delta"))
        samples = []

        def model(request):
            self.assertEqual(request.url.host, "127.0.0.1")
            samples.append(json.loads(request.content)["model"])
            return httpx.Response(200, json={
                "choices": [{"message": {"content": '{"问题":[]}'}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 40, "completion_tokens": 12, "total_tokens": 52},
            })

        v4_meter.transport = httpx.MockTransport(model)
        self.addCleanup(setattr, v4_meter, "transport", None)
        limits = {"requests": 20, "tokens": 400000, "cost": 5, "seconds": 900}
        settings = studio.Personal(
            url="http://127.0.0.1:4000", model=MODEL, profileName="机构模拟模型 A",
            generalOnly=True, limits=limits,
        )
        self.assertEqual(bob.put("/api/review/config", json=settings.model_dump()).status_code, 403)
        self.assertEqual(alice.put("/api/review/config/platform", json=settings.model_dump()).status_code, 403)
        default = settings.model_copy(update={"profileName": "平台模拟默认模型"})
        response = platform.put("/api/review/config/platform", json=default.model_dump())
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(bob.get("/api/review/config").json()["profileName"], default.profileName)
        self.assertEqual(bob.get("/api/settings").json()["config"]["source"], "platform")
        response = alice.put("/api/review/config", json=settings.model_dump())
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(bob.get("/api/review/config").json()["profileName"], "机构模拟模型 A")
        self.assertEqual(bob.get("/api/review/config").json()["url"], "")
        self.assertNotIn("studio", bob.get("/api/settings").json()["workspaces"])

        payload = pdf()
        files = {"files": ("fixture-report.pdf", payload, "application/pdf")}
        params = {"options": json.dumps({"limits": limits})}
        self.assertIn(bob.post("/api/review/estimate", files=files, data=params).status_code, (404,405))
        submission = {**params, "protocol":"direct-v1", "nonce":"bob-1"}
        reply = bob.post("/api/jobs", files=files, data=submission)
        self.assertEqual(reply.status_code, 200, reply.text)
        self.assertTrue(reply.json()["simulated"])
        self.assertNotIn("costRange", reply.json()["plan"]["estimate"])
        recovered = bob.post("/api/review/recover", json={"nonce":"bob-1"})
        self.assertEqual(recovered.json()["id"], reply.json()["id"])
        self.assertTrue(bob.post("/api/jobs", files=files, data=submission).json()["reusedPaymentSubmission"])
        owned = reply.json()["id"]
        version = reply.json()["plan"]["modelVersion"]
        for path in ("", "/file/0", "/status", "/stage-results", "/stream", "/business-stream"):
            self.assertEqual(carol.get(f"/api/jobs/{owned}{path}").status_code, 404, path)
        self.assertNotIn(owned, carol.get("/api/jobs").text)
        self.assertIn(owned, alice.get("/api/jobs").text)
        self.assertEqual(delta.get(f"/api/jobs/{owned}").status_code, 404)

        clients = "/api/admin/integration/clients"
        self.assertEqual(alice.post(clients, json={"name": "no-access"}).status_code, 403)
        created = platform.post(clients, json={"name": "saas-fixture"})
        self.assertEqual(created.status_code, 201, created.text)
        issued = created.json()
        endpoint = f"{clients}/{issued['id']}/tenants"
        for external, organization in (("T-A", "fixture-a"), ("T-B", "fixture-b")):
            response = platform.put(endpoint, json={"external_id": external, "organization": organization, "review": True})
            self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(platform.put(endpoint, json={"external_id": "T-A", "organization": "fixture-b"}).status_code, 409)
        self.assertEqual(platform.put(endpoint, json={"external_id": "T-C", "organization": "fixture-b"}).status_code, 409)

        with TemporaryDirectory() as temp:
            url = "https://files.invalid/record.pdf?token=synthetic"
            scratch = Path(temp)
            integration = Integration(scratch / "intake", ips=("testclient",), fixtures={url: (payload, "application/pdf")})
            saas = TestClient(integration)
            key = {"X-API-Key": issued["api_key"]}
            legacy_key = "fixture-cutover-active-key"
            env_file, verified = scratch / "legacy.env", scratch / "verified.json"
            env_file.write_text(f"INTEGRATION_USERNAME=legacy-fixture\nINTEGRATION_PASSWORD={PASSWORD}\nINTEGRATION_API_KEY=outdated-fixture\n")
            verified.write_text(json.dumps({"username": "legacy-fixture", "api_key_sha256": digest(legacy_key), "password_matches_env": True}))
            with Session(store.db) as s, s.begin():
                staged = stage_client(s, *snapshot(env_file, verified))
            self.assertEqual(saas.get("/api/integration/usage", headers={"X-API-Key": legacy_key}).status_code, 401)
            self.assertEqual(platform.put(f"{clients}/{staged}/tenants", json={"external_id": "T-A", "organization": "fixture-a"}).status_code, 409)
            self.assertEqual(platform.put(f"{clients}/{staged}/tenants", json={"external_id": "T-A", "organization": "fixture-legacy"}).status_code, 200)
            self.assertEqual(platform.put(f"{clients}/{staged}", json={"enabled": True}).status_code, 200)
            self.assertEqual(saas.get("/api/integration/usage", headers={"X-API-Key": legacy_key}).status_code, 200)
            self.assertEqual(saas.post("/api/integration/auth/login", json={"username": "legacy-fixture", "password": PASSWORD}).status_code, 200)
            self.assertEqual(TestClient(main.app).get("/api/settings", headers={"Authorization": "Bearer " + issued["api_key"]}).status_code, 401)
            post = "/api/integration/submit"
            self.assertEqual(saas.post(post, files=files, headers=key).status_code, 403)
            self.assertEqual(saas.post(post, files=files, headers=dict(key, TenantId="T-C")).status_code, 403)
            self.assertEqual(saas.post(post, files=files, data={"tenant_id": "T-B"}, headers=dict(key, TenantId="T-A")).status_code, 403)
            self.assertEqual(saas.post(post, files=files, data={"callback_url": "https://callback.invalid/webhook/T-B"}, headers=dict(key, TenantId="T-A")).status_code, 403)
            ids = {}
            for tenant, body in (("T-A", {"files": files}), ("T-B", {"data": {"file_urls": url}})):
                response = saas.post(post, headers=dict(key, TenantId=tenant), **body)
                self.assertEqual(response.status_code, 200, response.text)
                ids[tenant] = response.json()["data"]["task_id"]
            integration.tick()
            first = integration.store.get(ids["T-A"])["internal"]
            second = integration.store.get(ids["T-B"])["internal"]
            self.assertIn(first, jobs.queue())
            self.assertIn(second, jobs.queue())
            self.assertIn(owned, jobs.queue())
            with Session(store.db) as s:
                self.assertEqual(s.get(store.Job, first).plan["modelSource"], "organization")
                inherited = s.get(store.Job, second)
                self.assertEqual(inherited.plan["modelSource"], "platform")
                platform_version = inherited.plan["modelVersion"]
            integration.tick()
            self.assertEqual(len(jobs.queue()), 3)
            self.assertEqual(alice.get(f"/api/jobs/{first}").status_code, 200)
            self.assertEqual(alice.get(f"/api/jobs/{second}").status_code, 404)
            self.assertEqual(bob.get(f"/api/jobs/{first}").status_code, 404)
            self.assertEqual(delta.get(f"/api/jobs/{second}").status_code, 200)

            self.assertEqual(alice.put("/api/review/config", json=settings.model_copy(update={"profileName": "新版本"}).model_dump()).status_code, 200)
            self.assertEqual(platform.put("/api/review/config/platform", json=default.model_copy(update={"profileName": "平台新版"}).model_dump()).status_code, 200)
            with Session(store.db) as s:
                job = s.get(store.Job, owned)
                self.assertEqual(store.unseal(job.config).runtime["modelVersion"], version)
                self.assertNotEqual(store.effective_model(s, "fixture-a")[1], version)
                self.assertNotEqual(store.effective_model(s, "fixture-b")[1], platform_version)
                self.assertEqual(s.get(store.Job, second).plan["modelVersion"], platform_version)
            self.assertEqual(alice.get("/api/review/config").json()["profileName"], "新版本")

            targets = (owned, first, second)

            async def dispatch():
                worker = asyncio.create_task(jobs.dispatcher())
                try:
                    async with asyncio.timeout(15):
                        while True:
                            with Session(store.db) as s:
                                if all(s.get(store.Job, key).state not in ("排队中", "审查中") for key in targets):
                                    return
                            await asyncio.sleep(0.1)
                finally:
                    worker.cancel()
                    await asyncio.gather(worker, return_exceptions=True)

            asyncio.run(dispatch())
            for job_id in targets:
                with Session(store.db) as s:
                    job = s.get(store.Job, job_id)
                    details = list(s.scalars(select(store.Event.message).where(store.Event.job == job_id)))
                    self.assertEqual(job.state, "已完成", (job.state, details, job.summary))
                    self.assertTrue(job.plan["estimate"]["measurementOnly"])
                    self.assertEqual(job.tokens, 52)
                    self.assertAlmostEqual(job.money, (40 * 0.7 + 12 * 2.8) / 1_000_000)
                    self.assertEqual(job.pending, {})
            self.assertEqual(len(samples), 3)
            with store.locked(owned) as (s, job):
                call = s.scalar(select(store.ModelUsage).where(store.ModelUsage.job_id == owned))
                self.assertEqual((call.input_tokens, call.output_tokens, call.status), (40, 12, "confirmed"))
                self.assertTrue(call.simulated)
                before = (job.tokens, job.money)
                self.assertFalse(model_usage.record(s, job, call.request_id, {"input": 40, "output": 12, "cost": call.cost}))
                self.assertEqual((job.tokens, job.money), before)
            if is_postgres:
                with self.assertRaises(IntegrityError), Session(store.db) as s, s.begin():
                    foreign = s.scalar(select(accounts.Member.user).where(accounts.Member.tenant == "fixture-b"))
                    s.add(accounts.Grant(job=owned, user=foreign, tenant="fixture-a"))
                with self.assertRaises(IntegrityError), Session(store.db) as s, s.begin():
                    s.get(store.Job, owned).tenant = "fixture-b"
                with self.assertRaises(IntegrityError), Session(store.db) as s, s.begin():
                    root = s.scalar(select(accounts.PlatformAdmin.user))
                    s.add(accounts.Member(user=root, tenant="fixture-a", role="admin"))
                with self.assertRaises(IntegrityError), Session(store.db) as s, s.begin():
                    s.add(Tenant(client=staged, external_id="duplicate-bind", organization="fixture-a"))
            if os.getenv("DEFLY_TEST_REDIS_HOST") == "cache-fixture":
                import redis

                with redis.Redis(host="cache-fixture") as cache:
                    cache.set("defly-test", "ephemeral")
                    self.assertTrue(cache.flushdb())
                    self.assertEqual(cache.dbsize(), 0)
            fresh = login("bob")
            result = fresh.get(f"/api/jobs/{owned}")
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(result.json()["tokens"], 52)
            self.assertTrue(result.json()["report"])
            self.assertEqual(fresh.get(f"/api/jobs/{owned}/file/0").content, payload)
            self.assertEqual(delta.get(f"/api/jobs/{owned}").status_code, 404)
            self.assertEqual(platform.get(f"/api/jobs/{owned}").status_code, 404)
            integration.tick()
            for tenant, task_id in ids.items():
                response = saas.get(f"/api/integration/result/{task_id}", headers=key)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["code"], 0, response.text)
                response = saas.get(f"/api/integration/detailed-report/{task_id}/pdf", headers=dict(key, TenantId=tenant))
                self.assertEqual(response.status_code, 200, response.text if not response.is_success else "")
                self.assertTrue(response.content.startswith(b"%PDF-"))
                wrong = "T-B" if tenant == "T-A" else "T-A"
                for endpoint_name in ("status", "result", "stream", "detailed-report"):
                    self.assertEqual(saas.get(f"/api/integration/{endpoint_name}/{task_id}", headers=dict(key, TenantId=wrong)).status_code, 404)
            self.assertEqual(saas.get("/api/integration/usage", headers=key).status_code, 403)
            self.assertEqual(saas.get("/api/integration/usage", headers=dict(key, TenantId="T-A")).json()["data"]["token_usage"]["task_count"], 1)

            response = saas.post(post, files=files, headers=dict(key, TenantId="T-A"))
            self.assertEqual(response.status_code, 200, response.text)
            task = response.json()["data"]["task_id"]
            integration.tick()
            cancelled = integration.store.get(task)["internal"]
            self.assertIn(cancelled, jobs.queue())
            self.assertEqual(platform.put(endpoint, json={"external_id": "T-A", "organization": "fixture-a", "enabled": False}).status_code, 200)
            jobs.execute(cancelled)
            with Session(store.db) as s:
                self.assertEqual(s.get(store.Job, cancelled).state, "已取消")
            self.assertEqual(len(samples), 3)
            self.assertEqual(saas.get(f"/api/integration/result/{ids['T-A']}", headers=key).status_code, 404)
            self.assertEqual(saas.get(f"/api/integration/result/{ids['T-B']}", headers=key).status_code, 200)
        self.assertEqual(alice.delete("/api/review/config").status_code, 200)
        self.assertEqual(bob.get("/api/review/config").json()["profileName"], "平台新版")


        batch = [("files", (title, payload, "application/pdf")) for title in ("报告A.pdf", "报告B.pdf")]
        multi = bob.post("/api/jobs", files=batch, data={**submission,"nonce":"two-reports"})
        self.assertEqual(multi.status_code,200,multi.text)
        self.assertEqual(len(multi.json()["ids"]),2)
        status = bob.get("/api/jobs/" + multi.json()["ids"][0] + "/status")
        self.assertEqual(status.status_code, 200, status.text)
        self.assertEqual(len(status.json()["stages"]), 5)
        self.assertEqual(bob.post("/api/review/recover",json={"nonce":"two-reports"}).json()["ids"],multi.json()["ids"])
        self.assertEqual(bob.post("/api/jobs",files=files,data={**submission,"nonce":"two-reports"}).status_code,409)


if __name__ == "__main__":
    unittest.main()
