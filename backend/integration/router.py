import os
from .delivery import Download, policy, seal
"""Isolated integration routes, with explicit user and storage injection."""

import hashlib
import hmac
import json
import re
import psycopg2
import time
from datetime import date, timedelta
from typing import Annotated
from urllib.parse import quote, unquote, urlsplit
from uuid import uuid4
from zipfile import BadZipFile

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from . import registry
from .access import Access, packet
from .bridge import sandbox_manifest
from .callbacks import routing
from .events import stream
from .projection import PREFIX, aggregate
from .store import END, STAGES, Store, stamp
from .submission import prepare


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


def error(http, code, msg):
    return JSONResponse(packet(None, msg, code), status_code=http)


def missing(retry=False):
    return error(404, 40400, "任务不存在或已过期" + ("，请重新提交" if retry else ""))


def create_lab(
    root,
    users,
    secret,
    fixtures=None,
    ips=("testclient", "127.0.0.1"),
    archive=None,
    *,
    annotate_converted=False,
    directory=None,
):
    app = FastAPI()
    store = app.state.store = Store(root, archive)
    access = app.state.access = Access(store, users, secret, ips)
    access.directory = directory
    tokens = app.state.tokens = {}

    def owned(req, user, key):
        row = store.get(key)
        if directory:
            if not row or row["owner"] != user:
                return None
            try:
                scope = directory.scope(user, registry.selector(req.headers), binding=row["tenant"])
            except PermissionError:
                return None
            req.state.integration_scope = scope["id"]
            return row
        if not directory and not row and key in store.archive:
            # Already projected V4 responses supplied by the original issuer.
            old = store.archive[key]
            if (
                old.get("status") == "completed"
                and old.get("result", {}).get("task_id") == key
                and old.get("owner") == user
                and old.get("tenant") == users[user][1]
            ):
                row = dict(
                    old, stage=old.get("stage", ""), result=json.dumps(old["result"])
                )
        if row and row["owner"] == user and row["tenant"] == users[user][1]:
            return row

    @app.middleware("http")
    async def log(req, call_next):
        start = time.monotonic()
        response = await call_next(req)
        if user := getattr(req.state, "user", None):
            with store.tx() as c:
                c.execute(
                    "INSERT INTO calls(owner,day,path,code,ms,at,scope) VALUES(?,?,?,?,?,?,?)",
                    (
                        user,
                        stamp()[:10],
                        req.url.path[len(PREFIX) :],
                        response.status_code,
                        (time.monotonic() - start) * 1000,
                        time.time(),
                        getattr(req.state, "integration_scope", None),
                    ),
                )
        return response

    @app.get(PREFIX + "/health")
    def health():
        return packet(
            {
                "status": "ok",
                "service": "Defly 集成接口",
                "timestamp": stamp(),
            }
        )

    @app.post(PREFIX + "/auth/login")
    def login(req: Request, body: Login):
        if req.client.host not in ips:
            return error(403, 40300, f"IP 不在白名单中: {req.client.host}")
        if directory:
            user = directory.login(req, body.username, body.password)
            if not user:
                return error(401, 40100, "用户名或密码错误")
            req.state.user = user
            return access.issue(user, body.username)
        elif body.username not in users or not hmac.compare_digest(
            users[body.username][0].encode(), body.password.encode()
        ):
            return error(401, 40100, "用户名或密码错误")
        req.state.user = body.username
        return access.issue(body.username)

    @app.post(PREFIX + "/api-key/generate")
    def generate(req: Request):
        if directory:
            return error(403, 40300, "请由平台管理员签发接入密钥")
        return access.key(access.require(req))

    @app.post(PREFIX + "/api-key/revoke")
    def revoke(req: Request):
        if directory:
            return error(403, 40300, "请由平台管理员轮换或停用接入密钥")
        return access.key(access.require(req), True)

    @app.post(PREFIX + "/submit")
    @app.post(PREFIX + "/sandbox/submit")
    def submit(
        req: Request,
        files: Annotated[list[UploadFile] | None, File()] = None,
        file_urls: Annotated[list[str] | None, Form()] = None,
        report_source: str = Form("external"),
        description: str = Form(""),
        tenant_id: Annotated[list[str] | None, Form()] = None,
        callback_url: str = Form(""),
        token: str = Form(""),
    ):
        user = access.require(req)
        try:
            external = registry.selector(req.headers, tenant_id or ())
            if not external and callback_url:
                suffix = re.search(r"/webhook/([a-zA-Z0-9_.-]{1,128})/?$", urlsplit(callback_url).path, re.IGNORECASE)
                if suffix:
                    external = suffix[1]
            scope = directory.scope(user, external) if directory else None
            if scope and not scope["review"] and not req.url.path.endswith("/sandbox/submit"):
                raise PermissionError("请启用本机构的自动送审授权")
            if scope:
                external = scope["external"]
            if scope and callback_url:
                match = re.search(r"/webhook/([^/]+)/?$", urlsplit(callback_url).path, re.IGNORECASE)
                if match and match[1] != "{tenantId}" and unquote(match[1]) != external:
                    raise PermissionError
        except (PermissionError, ValueError):
            return error(403, 40300, "租户不匹配或未授权")
        tenant = scope["id"] if scope else users[user][1]
        if scope:
            req.state.integration_scope = tenant
        mock = req.url.path.endswith("/sandbox/submit")
        key = str(uuid4())
        folder = root / key
        accepted = False
        urls = file_urls or []
        profile = policy(external, user, tenant, company=scope.get("company")) if directory and fixtures is None else None
        if profile is not None and callback_url and len(os.getenv("JWT_SECRET", "").strip().encode()) < 16:
            return error(503, 50000, "回调签名未配置")
        folder.mkdir(mode=0o700)
        try:
            callback, target, auth = (
                ("", "", "")
                if mock
                else routing(
                    {
                        "tenant_id": external,
                        "callback_url": callback_url,
                        "token": token,
                    },
                    req.headers,
                    urls,
                    external if scope else tenant,
                    profile=profile,
                )
            )
            sources, skipped = prepare(folder, files or [], urls, Download(profile) if profile is not None else fixtures or {}, mock)
            info = {
                "sources": sources,
                "annotate_converted": annotate_converted,
                "callback": callback,
                "target": target,
                "needs_token": bool(auth),
                "tenant_id": external,
                "report_source": report_source,
                "description": description,
            }
            if scope:
                info["scope"] = scope
            queued = store.enqueue(key, user, tenant, info, mock, seal(secret, key, auth) if auth else None)
            accepted = True
        except PermissionError:
            return error(403, 40300, "租户不匹配")
        except OverflowError as exc:
            return error(429, 42900, str(exc))
        except ValueError as exc:
            return error(400, 40001, str(exc))
        except (RuntimeError, BadZipFile, KeyError):
            return error(400, 40001, "文件获取失败: 文件无法解析")
        except (OSError, psycopg2.Error):
            return error(500, 50000, "文件保存或受理失败")
        finally:
            if not accepted:
                for item in folder.iterdir():
                    item.unlink()
                folder.rmdir()
        if auth and not directory:
            tokens[key] = auth
        data = {
            "task_id": key,
            "status": "submitted",
            "queued_count": queued,
            "payload_files": len(sources),
            "skipped_items": skipped,
        }
        if mock:
            try:
                store.publish(key, sandbox_manifest(key, stamp(), sources), [])
            except (ValueError, RuntimeError, OSError, psycopg2.Error):
                store.fail(key)
                return error(503, 50000, "服务器暂时无法生成 PDF，请稍后重试")
            data.update(
                sandbox=True,
                note="沙箱模式：结果已直接生成，可通过 /result/{task_id} 查看",
            )
        return packet(data)

    @app.get(PREFIX + "/status/{task_id}")
    def status(req: Request, task_id: str):
        row = owned(req, access.require(req), task_id)
        if not row:
            return missing(True)
        return packet(
            {
                "task_id": task_id,
                "status": row["status"],
                "stage": row["stage"],
                "updated_at": row["updated"],
                "progress": 1.0 if row["status"] in END else STAGES[row["stage"]],
            }
        )

    @app.get(PREFIX + "/result/{task_id}")
    def result(req: Request, task_id: str):
        row = owned(req, access.require(req), task_id)
        if not row:
            return missing(True)
        state = row["status"]
        if state not in END:
            return error(202, 0, f"任务仍在处理中，当前状态: {state}")
        if state == "timeout":
            return error(200, 42900, "任务执行超时，请重新提交")
        if state == "failed":
            return error(200, 50000, "任务执行失败: " + row["message"])
        return packet(json.loads(row["result"]))

    @app.get(PREFIX + "/stream/{task_id}")
    def events(req: Request, task_id: str, since: int = 0, token: str = ""):
        key = req.headers.get("X-API-Key", "").strip()
        value = (
            key or token or req.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        )
        if not value:
            return error(401, 40100, "未提供认证令牌")
        user = access.verify(value, bool(key))
        if not user:
            return error(401, 40100, "Token 或 API Key 无效")
        if req.client.host not in ips:
            return error(403, 40300, "IP 不在白名单中")
        if not owned(req, user, task_id):
            return missing()
        req.state.user = user

        def authorized():
            return access.verify(value, bool(key)) == user and bool(owned(req, user, task_id))

        return StreamingResponse(
            stream(store, task_id, since, authorized=authorized), media_type="text/event-stream"
        )

    def download(req, key, kind, doc=-1):
        row = owned(req, access.require(req), key)
        if not row:
            return missing()
        ann = kind == "annotation"
        if ann:
            urls = (json.loads(row["result"] or "null") or {}).get(
                "annotated_pdf_urls", []
            )
            kind = urls[0]["url"].split("=")[-1] if urls and doc < 0 else str(doc)
        rows = store.read(
            "SELECT digest,body FROM assets WHERE id=? AND name=?", key, kind
        )
        if "assets" in row and kind in row["assets"]:
            rows = [row["assets"][kind]]
        if not rows:
            return error(
                404,
                40400,
                "标注 PDF 不存在或已过期" if ann else "详细报告不存在或已过期",
            )
        digest, body = rows[0]
        body = bytes(body)
        if hashlib.sha256(body).hexdigest() != digest:
            return error(
                503,
                50000,
                "服务器暂时无法生成 PDF，请稍后重试"
                if kind == "pdf"
                else "附件校验失败",
            )
        if kind == "html":
            return Response(body, media_type="text/html")
        name = f"标注_{key}_{kind}.pdf" if ann else f"检测报告审核意见_{key}.pdf"
        return Response(
            body,
            media_type="application/pdf",
            headers={
                "Content-Disposition": "attachment; filename*=utf-8''" + quote(name),
                "Cache-Control": "no-cache, no-store, must-revalidate"
                if ann
                else "private, no-store",
            },
        )

    @app.get(PREFIX + "/annotated-pdf/{task_id}")
    def annotated(req: Request, task_id: str, doc: int = -1):
        return download(req, task_id, "annotation", doc)

    @app.get(PREFIX + "/detailed-report/{task_id}")
    def html(req: Request, task_id: str, format: str = ""):
        return download(req, task_id, "pdf" if format == "pdf" else "html")

    @app.get(PREFIX + "/detailed-report/{task_id}/pdf")
    def pdf(req: Request, task_id: str):
        return download(req, task_id, "pdf")

    @app.get(PREFIX + "/usage")
    def usage(req: Request, start_date: str = "", end_date: str = ""):
        user = access.require(req)
        clause = ""
        scope_args = ()
        if directory:
            try:
                scope = directory.scope(user, registry.selector(req.headers))
            except PermissionError:
                return error(403, 40300, "请选择已授权租户")
            req.state.integration_scope = scope["id"]
            scope_args = (scope["id"],)
            clause = " AND scope=?"
        try:
            end = date.fromisoformat(end_date or stamp()[:10])
            start = (
                date.fromisoformat(start_date)
                if start_date
                else end - timedelta(days=6)
            )
            if (
                start > end
                or start_date
                and str(start) != start_date
                or end_date
                and str(end) != end_date
            ):
                raise ValueError
        except (ValueError, OverflowError):
            return error(400, 40001, "请输入有效的起止日期（YYYY-MM-DD）")
        args = user, str(start), str(end)
        rows = store.read(
            "SELECT * FROM calls WHERE owner=? AND day BETWEEN ? AND ?" + clause, *args, *scope_args
        )
        submitted = [r["code"] for r in rows if r["path"].endswith("/submit")]
        date_expr = "input::json->>'created'" if store.pg else "json_extract(input,'$.created')"
        results = store.read(
            f"""SELECT result FROM tasks WHERE owner=? AND substr({date_expr},1,10)
                               BETWEEN ? AND ? AND status='completed' AND sandbox=0"""
            + (" AND tenant=?" if directory else ""),
            *args, *scope_args,
        )
        return packet(
            {
                "period": {"start": str(start), "end": str(end)},
                "total_api_calls": len(rows),
                "submit_tasks": len(submitted),
                "success_count": submitted.count(200),
                "failed_count": len(submitted) - submitted.count(200),
                "avg_duration_ms": round(
                    sum(r["ms"] for r in rows) / max(len(rows), 1), 1
                ),
                "token_usage": aggregate(
                    [json.loads(r[0])["token_usage"] for r in results]
                ),
            }
        )

    return app
