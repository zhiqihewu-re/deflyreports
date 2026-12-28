"""Local, synthetic company account. No customer files, external traffic or model usage."""
import json
import os
import secrets
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from backend.integration import registry, callbacks, delivery
from backend.integration.mounted import Integration
from backend.integration.company import provision, configure
from backend.integration.access import digest
from backend.store import db
from backend.migrate import upgrade


class CompanyRouting(unittest.TestCase):
    def test_scope_and_callback(self):
        if db.dialect.name == "postgresql":
            self.assertEqual((db.url.host, db.url.database), ("pg", "defly_tenant_test"))
        else:
            self.assertEqual(db.dialect.name, "sqlite")
        upgrade(db)
        combined = "fixture-company"
        org = "fixture-company-org"
        pin = secrets.token_hex(31)
        only = secrets.token_hex(32)
        with Session(db) as s, s.begin():
            s.add(registry.accounts.Org(id=org, name=org, enabled=True))
            s.add(registry.accounts.Org(id="company-other-org", name="fixture-unrelated", enabled=True))
            s.flush()
            other=registry.Client(name="other-company-test",key_hash=digest(only),enabled=True)
            s.add(other)
            s.flush()
            s.add(registry.Tenant(client=other.id, external_id="registered", organization="company-other-org", enabled=True, review=True))
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ,
                INTEGRATION_API_KEY=pin, INTEGRATION_CLIENT_NAME=combined):
            with patch.dict(os.environ, INTEGRATION_ORG_ID=org, JWT_SECRET=secrets.token_hex(32),
                    INTEGRATION_ENDPOINTS=json.dumps({"company:"+combined:{
                        "files":["files.example"],"callbacks":["callback.example"]}})):
                with patch.dict(os.environ, INTEGRATION_ENDPOINTS="{}"):
                    with self.assertRaises(ValueError):
                        configure(db)
                route=configure(db)
                self.assertEqual(route,configure(db))
            with self.assertRaises(ValueError):
                provision(db,"company-other-org")
            client=registry.Directory.key(digest(pin))
            other_id=registry.Directory.key(digest(only))
            with self.assertRaises(PermissionError):
                registry.Directory.scope(other_id,"new",binding=route)
            with self.assertRaises(PermissionError):
                registry.Directory.scope(other_id,"new")
            self.assertNotEqual(registry.Directory.scope(other_id,"registered")["organization"],org)
            service=Integration(Path(temp), ips=("testclient",), fixtures={})
            api=TestClient(service)
            key={"X-API-Key":pin}
            other_header={"X-API-Key":only,"TenantId":"registered"}
            base="/api/integration"
            endpoint=base+"/sandbox/submit"
            ids=[]
            for tenant in ("000123", "234", "NEW-001", ""):
                extra={"TenantId":tenant} if tenant else {}
                res=api.post(endpoint,files={"files":("sample.pdf",b"sample","application/pdf")},headers={**key,**extra})
                self.assertEqual(res.status_code,200,res.text)
                ident=res.json()["data"]["task_id"]
                ids.append(ident)
                row=service.store.get(ident)
                self.assertEqual(row["tenant"],route)
                self.assertEqual(json.loads(row["input"])["tenant_id"],tenant)
                self.assertEqual(json.loads(row["input"])["scope"]["organization"],org)
                for query in (key, dict(key,TenantId="new-id")):
                    self.assertEqual(api.get(base+"/result/"+ident,headers=query).status_code,200)
                self.assertEqual(api.get(base+"/result/"+ident,headers=other_header).status_code,404)
            self.assertEqual(len(set(ids)),4)
            bad=dict(key,TenantId="T-A")
            self.assertEqual(api.post(endpoint, headers=bad, data={"tenant_id":"T-B"}).status_code,403)
            self.assertEqual(api.post(endpoint, headers=bad, data={"callback_url":"https://cb.invalid/webhook/T-B"}).status_code,403)
            self.assertEqual(api.get(base+"/usage",headers=key).status_code,200)
            self.assertEqual(api.get(base+"/usage",headers=dict(key,TenantId="new-tenant")).status_code,200)
            self.assertEqual(api.get(base+"/status/"+ids[1],headers=dict(key,TenantId="T-z")).status_code,200)
            self.assertEqual(api.get(base+"/status/"+ids[1],headers=other_header).status_code,404)
            self.assertEqual(registry.Directory.scope(client,"999999")["id"],route)
            self.assertEqual(api.post(endpoint,data={"tenant_id":"1"},headers=dict(key,TenantId="2")).status_code,403)
            urls = {"callbacks":["callback.example"],"files":["files.example"]}
            with patch.dict(os.environ, INTEGRATION_ENDPOINTS=json.dumps({"company:"+combined:urls})):
                for tid in ("000123","90123","never-registered"):
                    scope=registry.Directory.scope(client,tid)
                    route_info=delivery.policy(tid,client,scope["id"],company=scope["company"])
                    self.assertEqual(route_info,urls)
                    addr="https://callback.example/webhook/{tenantId}"
                    url,target,_=callbacks.routing({"callback_url":addr,"tenant_id":tid},{},[],tid,profile=route_info)
                    self.assertEqual((target,url),(tid,addr.replace("{tenantId}",tid)))
                    out=secrets.token_hex(16)
                    service.store.enqueue(out,client,route,dict(callback=url,scope=scope,target=target,needs_token=False),False)
                    service.store.fail(out)
                    calls=[]
                    with patch.object(delivery.httpx,"post",side_effect=lambda link,**opts: calls.append((link,opts["headers"]["TenantId"])) or type("Ok",(),{"status_code":200})()):
                        callbacks.drain(service.store,service.secret,lambda *a: delivery.sender(service.store,*a),{},time.time())
                    self.assertEqual(calls,[(url,tid)])
            with Session(db) as s, s.begin():
                self.assertEqual(len(list(s.scalars(registry.select(registry.Tenant).where(registry.Tenant.client==client)))),1)
                s.get(registry.Tenant,route).enabled=False
            with self.assertRaises(PermissionError):
                registry.Directory.scope(client,"4321")
