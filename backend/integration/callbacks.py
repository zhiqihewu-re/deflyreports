from cryptography.fernet import InvalidToken
from .delivery import check, unseal


import hmac
import json
import re
from urllib.parse import parse_qs, urlsplit

from .submission import allowed


def routing(form, headers, urls, tenant, profile=None):
    url = form.get("callback_url", "")
    match = re.search(r"/webhook/([A-Za-z0-9_.-]+)/?$", urlsplit(url).path, re.IGNORECASE)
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
    if target in (".", "..") or (not target and "{tenantId}" in url):
        raise PermissionError
    if (target and target != tenant) or (match and match[1] != tenant):
        raise PermissionError
    if not url:
        return "", "", ""
    if profile is not None:
        check(url, profile, "callbacks")
        if urlsplit(url).query:
            raise ValueError("回调地址不接受查询参数")
    elif not allowed(url, "callback.invalid") or urlsplit(url).query:
        raise ValueError("隔离环境只接收本地回调夹具")
    # A company gateway token is independent of the service API key.
    token = form.get("token") or next(
        (headers[k] for k in ("Blade-Auth", "token", "X-Token") if headers.get(k)), ""
    )
    if not token:
        token = next((v for u in urls for v in parse_qs(urlsplit(u).query).get("token", []) if v), "")
    if any(ord(ch) < 32 or ord(ch) > 126 for ch in token) or len(token) > 16384:
        raise ValueError("无效回调凭据")
    return (
        (url.replace("{tenantId}", target) if "{tenantId}" in url
         else url.rstrip("/") + "/" + target
         if target and not url.rstrip("/").endswith("/" + target)
         else url),
        target,
        re.sub(r"(?i)^bearer\s+", "", token),
    )


def drain(store, secret, receiver, tokens, now):
    for r in store.read("SELECT * FROM outbox WHERE due<=? AND attempt<4 ORDER BY due LIMIT 8", now):
        key, body, i = r["id"], r["body"], r["attempt"]
        info = json.loads(store.get(key)["input"])
        body = bytes(body)
        headers = {
            "Content-Type": "application/json",
            "X-Task-Id": key,
            "X-Signature": "sha256=" + hmac.digest(secret, body, "sha256").hex(),
        }
        if info["target"]:
            headers["TenantId"] = info["target"]
        token = tokens.get(key)
        if not token and info.get("needs_token"):
            saved = store.read("SELECT ciphertext FROM callback_auth WHERE id=?", key)
            if saved:
                try:
                    token = unseal(secret, key, saved[0][0])
                except (ValueError, InvalidToken):
                    continue
        if info["needs_token"] and not token:
            continue
        if token:
            headers["token"] = token
        # Lease the outbox entry before I/O. Other API instances skip this attempt.
        with store.tx() as c:
            claimed = c.execute(
                "UPDATE outbox SET due=? WHERE id=? AND attempt=? AND due<=?",
                (now + 60, key, i, now),
            )
            if not claimed.rowcount:
                continue
        try:
            ok = 200 <= receiver(info["callback"], headers, body) < 300
        except (OSError, TimeoutError, ValueError, UnicodeError):
            ok = False
        with store.tx() as c:
            if ok:
                c.execute("DELETE FROM callback_auth WHERE id=?", (key,))
                c.execute("DELETE FROM outbox WHERE id=?", (key,))
            else:
                c.execute(
                    "UPDATE outbox SET attempt=?,due=? WHERE id=?",
                    (i + 1, now + [5, 30, 120, 0][i], key),
                )
            if i == 3 and not ok:
                c.execute("DELETE FROM callback_auth WHERE id=?", (key,))
        if ok or i == 3:
            tokens.pop(key, None)
