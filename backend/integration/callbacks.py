"""Drain manually into an in-process receiver. Never send HTTP."""

import hmac
import json
import re
from urllib.parse import parse_qs, urlsplit

from .submission import allowed


def routing(form, headers, urls, tenant):
    url = form.get("callback_url", "")
    match = re.search(r"/webhook/(\d+)/?$", urlsplit(url).path, re.IGNORECASE)
    target = (
        form.get("tenant_id")
        or next(
            (
                headers[k]
                for k in ("TenantId", "X-Tenant-Id", "Tenant-Id", "tenant_id")
                if headers.get(k)
            ),
            None,
        )
        or (match[1] if match else "")
    )
    if (target and target != tenant) or (match and match[1] != tenant):
        raise PermissionError
    if not url:
        return "", "", ""
    if not allowed(url, "callback.invalid") or urlsplit(url).query:
        raise ValueError("隔离环境只接收本地回调夹具")
    # Integration bearer credentials must never be forwarded to a callback receiver.
    token = form.get("token") or next(
        (headers[k] for k in ("Blade-Auth", "token", "X-Token") if headers.get(k)), ""
    )
    if not token:
        token = next(
            (
                v
                for u in urls
                for v in parse_qs(urlsplit(u).query).get("token", [])
                if v
            ),
            "",
        )
    return (
        url.replace("{tenantId}", target),
        target,
        re.sub(r"(?i)^bearer\s+", "", token),
    )


def drain(store, secret, receiver, tokens, now):
    for r in store.read("SELECT * FROM outbox WHERE due<=? AND attempt<4", now):
        key, body, i = r["id"], r["body"], r["attempt"]
        info = json.loads(store.get(key)["input"])
        headers = {
            "Content-Type": "application/json",
            "X-Task-Id": key,
            "X-Signature": "sha256=" + hmac.digest(secret, body, "sha256").hex(),
        }
        if info["target"]:
            headers["TenantId"] = info["target"]
        token = tokens.get(key)
        if info["needs_token"] and not token:
            continue
        if token:
            headers.update(
                [
                    {"Authorization": "bearer " + token},
                    {"Authorization": token},
                    {"Blade-Auth": "bearer " + token},
                    {"token": token},
                ][i]
            )
        try:
            ok = 200 <= receiver(info["callback"], headers, body) < 300
        except (OSError, TimeoutError):
            ok = False
        with store.tx() as c:
            if ok:
                c.execute("DELETE FROM outbox WHERE id=?", (key,))
            else:
                c.execute(
                    "UPDATE outbox SET attempt=?,due=? WHERE id=?",
                    (i + 1, now + [5, 30, 120, 0][i], key),
                )
        if ok or i == 3:
            tokens.pop(key, None)
