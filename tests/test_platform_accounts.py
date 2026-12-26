"""Account administration and cross-organization policy on an isolated database."""

import unittest
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend import accounts, main, store
from backend.migrate import upgrade


PASSWORD = "fixture-only-password"
BASE = "/api/platform/accounts"


class PlatformAccounts(unittest.TestCase):
    def test_platform_account_lifecycle_and_organization_boundary(self):
        self.assertEqual(store.db.url.get_backend_name(), "postgresql")
        self.assertEqual((store.db.url.host, store.db.url.database), ("pg", "defly_platform_test"))
        with store.db.begin() as connection:
            config = Config()
            config.set_main_option("script_location", str(Path(accounts.__file__).with_name("migrations")))
            config.attributes["connection"] = connection
            command.upgrade(config, "0006_recipes")
            connection.execute(text("INSERT INTO metra_organizations VALUES ('local','本地机构','邀请',true)"))
            for name, role in (("platform-test", "platform"), ("local-platform", "platform"),
                               ("local-admin", "admin"), ("company_service", "admin")):
                connection.execute(text("""
                    INSERT INTO metra_accounts (id,name,password,enabled,created)
                    VALUES (:name,:name,:password,true,1)
                """), {"name": name, "password": accounts.password(PASSWORD)})
                connection.execute(text('INSERT INTO metra_members ("user",tenant,role) VALUES (:name,\'local\',:role)'),
                                   {"name": name, "role": role})
            service_session = "fixture-session-before-retirement"
            connection.execute(text('INSERT INTO metra_sessions (token,"user",expires) VALUES (:token,\'company_service\',4102444800)'),
                               {"token": accounts.hash_token(service_session)})
            connection.execute(text("""
                INSERT INTO metra_audit (id,tenant,actor,action,target,stamp) VALUES
                ('old-service-audit','local','company_service','login','company_service',1),
                ('old-platform-audit','local','local-platform','login','local-platform',2),
                ('old-admin-audit','local','local-platform','create','local-admin',3)
            """))
        upgrade(store.db)
        with Session(store.db) as s, s.begin():
            accounts.setup(s)
            s.add(accounts.Org(id="alpha", name="甲机构"))
            s.add(accounts.Org(id="beta", name="乙机构"))
            accounts.register(s, "alpha-admin", PASSWORD, "alpha", "admin")
            accounts.register(s, "alpha-reviewer", PASSWORD, "alpha", "reviewer")
            accounts.register(s, "beta-admin", PASSWORD, "beta", "admin")
            protected_ids = ("company_service", "local-platform")
            local_admin_id = "local-admin"
        with Session(store.db) as s:
            self.assertIsNone(s.get(accounts.Login, accounts.hash_token(service_session)))
            self.assertFalse(s.get(accounts.User, protected_ids[0]).enabled)
            self.assertIsNone(s.get(accounts.Member, "platform-test"))
            self.assertIsNotNone(s.get(accounts.PlatformAdmin, "platform-test"))

        def client(user=None):
            web = TestClient(main.app, headers={"X-Metra": "1"})
            if user:
                response = web.post("/api/auth/login", json={"name": user, "password": PASSWORD})
                self.assertEqual(response.status_code, 200, response.text)
            return web

        platform, admin, reviewer = map(client, ("platform-test", "alpha-admin", "alpha-reviewer"))
        local = client("local-admin")
        self.assertEqual(client().post("/api/auth/login", json={
            "name": "company_service", "password": PASSWORD,
        }).status_code, 401)
        directory = local.get("/api/admin").json()
        self.assertEqual({row["id"] for row in directory["orgs"]}, {"local"})
        self.assertEqual([row["name"] for row in directory["users"]], ["local-admin"])
        self.assertEqual(local.get("/api/settings").json()["assignees"], [
            {"id": local_admin_id, "name": "local-admin"},
        ])
        self.assertIn("平台或系统", {entry["user"] for entry in directory["audit"]})
        for hidden in (*protected_ids, "platform-test", "beta-admin"):
            self.assertNotIn(hidden, str(directory))
        for target in protected_ids:
            self.assertEqual(local.post("/api/admin/reset", json={"id": target}).status_code, 403)
        self.assertEqual(local.get("/api/admin/integration/clients").status_code, 403)
        self.assertEqual(platform.get("/api/admin/integration/clients").status_code, 200)
        self.assertEqual(client().get(BASE).status_code, 401)
        for web in (admin, reviewer):
            self.assertEqual(web.get(BASE).status_code, 403)
            self.assertEqual(web.get(f"{BASE}/organizations/beta/users").status_code, 403)
            self.assertEqual(web.post(f"{BASE}/organizations", json={"name": "越权机构"}).status_code, 403)
        old = admin.get("/api/admin").json()
        self.assertEqual({row["id"] for row in old["orgs"]}, {"alpha"})
        self.assertEqual({row["name"] for row in old["users"]}, {"alpha-admin", "alpha-reviewer"})
        beta_users = platform.get(f"{BASE}/organizations/beta/users").json()["items"]
        self.assertEqual(admin.post("/api/admin/reset", json={"id": beta_users[0]["id"]}).status_code, 403)
        self.assertEqual(admin.post("/api/admin/create", json={
            "tenant": "beta", "name": "foreign-reviewer", "role": "reviewer", "password": PASSWORD,
        }).status_code, 403)

        summary = platform.get(BASE)
        self.assertEqual(summary.status_code, 200, summary.text)
        self.assertEqual(summary.json()["organizationCount"], 3)
        self.assertEqual(summary.json()["userCount"], 4)
        self.assertEqual({row["name"] for row in summary.json()["platformAccounts"]}, {"platform-test", "local-platform"})
        local_users = platform.get(f"{BASE}/organizations/local/users").json()["items"]
        self.assertEqual({row["name"] for row in local_users}, {"local-admin"})
        r = platform.post(f"{BASE}/organizations", json={"name": "新机构"})
        self.assertEqual(r.status_code, 201, r.text)
        tenant = r.json()["tenant"]
        resource = f"{BASE}/organizations/{tenant}"
        self.assertEqual(platform.put(f"{resource}/name", json={"name": "新机构改名"}).status_code, 200)
        self.assertEqual(platform.post(f"{resource}/users", json={
            "name": "new-org-admin", "role": "admin", "password": PASSWORD,
        }).status_code, 201)
        report = platform.get(f"{resource}/users", params={"q": "org-admin"}).json()
        self.assertEqual(report["total"], 1)
        row = report["items"][0]
        self.assertEqual(row["role"], "admin")
        self.assertTrue(row["effectiveEnabled"])
        self.assertNotIn("password", row)
        account = f"{resource}/users/{row['id']}"
        new_admin = client("new-org-admin")
        self.assertEqual(platform.put(f"{account}/role", json={"role": "reviewer"}).status_code, 409)
        self.assertEqual(platform.post(f"{resource}/users", json={
            "name": "replacement-admin", "role": "admin", "password": PASSWORD,
        }).status_code, 201)
        self.assertEqual(platform.put(f"{account}/role", json={"role": "reviewer"}).status_code, 200)
        self.assertEqual(new_admin.get("/api/settings").status_code, 401)
        self.assertEqual(platform.put(f"{account}/role", json={"role": "admin"}).status_code, 200)
        self.assertEqual(platform.put(f"{account}/role", json={"role": "platform"}).status_code, 422)
        self.assertEqual(platform.put(f"{account}/state", json={"enabled": False}).status_code, 200)
        self.assertEqual(platform.put(f"{account}/state", json={"enabled": False}).status_code, 200)
        self.assertFalse(platform.get(f"{resource}/users").json()["items"][0]["enabled"])
        self.assertEqual(platform.put(f"{account}/state", json={"enabled": True}).status_code, 200)
        self.assertEqual(platform.put(f"{resource}/state", json={"enabled": False}).status_code, 200)
        row = platform.get(f"{resource}/users").json()["items"][0]
        self.assertTrue(row["enabled"])
        self.assertFalse(row["effectiveEnabled"])
        self.assertEqual(platform.put(f"{resource}/state", json={"enabled": True}).status_code, 200)
        self.assertEqual(platform.get(BASE).json()["userCount"], 6)


if __name__ == "__main__":
    unittest.main()
