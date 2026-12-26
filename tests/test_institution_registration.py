"""Invitation onboarding through the public entry points on a disposable database."""

import unittest

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend import accounts, main, store
from backend.migrate import upgrade


PASSWORD = "synthetic-registration-only"
BASE = "/api/platform/accounts/organizations"


class InstitutionRegistration(unittest.TestCase):
    def test_join_and_accounts_stay_within_the_issuing_organization(self):
        self.assertEqual(store.db.url.get_backend_name(), "sqlite")
        upgrade(store.db)
        with Session(store.db) as s, s.begin():
            accounts.setup(s)
            accounts.register(s, "platform-test", PASSWORD, "local", "platform")

        def web(name=None):
            client = TestClient(main.app, headers={"X-Metra": "1"})
            if name:
                response = client.post("/api/auth/login", json={"name": name, "password": PASSWORD})
                self.assertEqual(response.status_code, 200, response.text)
            return client

        platform, visitor = web("platform-test"), web()
        self.assertEqual(visitor.post("/api/auth/register", json={"name": "public-test", "password": PASSWORD}).status_code, 422)
        self.assertEqual(platform.post("/api/admin/policy", json={"tenant": "local", "policy": "开放"}).status_code, 422)
        alpha = platform.post(BASE, json={"name": "甲测试机构"}).json()["tenant"]
        beta = platform.post(BASE, json={"name": "乙测试机构"}).json()["tenant"]
        admin_account = platform.post(f"{BASE}/{alpha}/users", json={
            "name": "alpha-admin", "password": PASSWORD, "role": "admin",
        })
        self.assertEqual(admin_account.status_code, 201, admin_account.text)
        admin = web("alpha-admin")
        self.assertEqual(admin.post("/api/admin/invite", json={"tenant": beta, "role": "reviewer"}).status_code, 403)
        self.assertEqual(admin.get("/api/admin/integration/clients").status_code, 403)
        invite = admin.post("/api/admin/invite", json={"role": "reviewer"}).json()["token"]
        preview = visitor.post("/api/auth/invitation", json={"token": invite})
        self.assertEqual(preview.json(), {"organization": "甲测试机构", "role": "审核员"})
        result = visitor.post("/api/auth/register", json={
            "name": "self-reviewer", "password": PASSWORD, "token": invite, "tenant": beta, "role": "admin",
        })
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual((result.json()["tenant"], result.json()["role"]), (alpha, "reviewer"))
        self.assertEqual(web().post("/api/auth/invitation", json={"token": invite}).status_code, 400)
        self.assertEqual(web().post("/api/auth/register", json={"name": "reused-ticket", "password": PASSWORD, "token": invite}).status_code, 400)

        revoked = admin.post("/api/admin/invite", json={"role": "reviewer"}).json()["token"]
        self.assertEqual(admin.post("/api/admin/policy", json={"policy": "管理员创建"}).status_code, 200)
        self.assertEqual(web().post("/api/auth/invitation", json={"token": revoked}).status_code, 400)
        self.assertEqual(admin.post("/api/admin/invite", json={"role": "reviewer"}).status_code, 403)
        self.assertEqual(admin.post("/api/admin/create", json={"name": "created-reviewer", "password": PASSWORD, "role": "reviewer"}).status_code, 200)
        self.assertEqual(web("created-reviewer").get("/api/settings").json()["tenant"], alpha)

        only = platform.get(f"{BASE}/{alpha}/users", params={"q": "alpha-admin"}).json()["items"][0]["id"]
        self.assertEqual(platform.put(f"{BASE}/{alpha}/users/{only}/state", json={"enabled": False}).status_code, 409)
        self.assertEqual(platform.put(f"{BASE}/{alpha}/users/{only}/role", json={"role": "reviewer"}).status_code, 409)
        self.assertEqual(platform.get(f"{BASE}/{beta}/users").json()["total"], 0)


if __name__ == "__main__":
    unittest.main()
