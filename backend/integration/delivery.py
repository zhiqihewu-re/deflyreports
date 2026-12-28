"""Company HTTP transport. HTTPS destinations are configured per binding."""
import os
import json
import hashlib
import base64
from urllib.parse import urlsplit, urlunsplit

import httpx
from cryptography.fernet import Fernet


def policy(tenant, client, binding, *, company=None):
    if not client or not binding:
        return {}
    try:
        profiles = json.loads(os.getenv("INTEGRATION_ENDPOINTS") or "{}")
    except ValueError:
        return {}
    if not isinstance(profiles, dict):
        return {}
    rule = profiles.get("company:" + company if company else binding, {})
    if not isinstance(rule, dict):
        return {}
    return rule


def check(url, profile, kind):
    if not isinstance(profile.get(kind), list):
        raise ValueError("服务地址未授权")
    u = urlsplit(url)
    if (u.scheme != "https" or not u.hostname or u.username is not None
        or u.password is not None or u.fragment or u.port not in (443, None)
        or u.hostname not in profile.get(kind, []) or u.netloc.lower() not in
        (u.hostname, u.hostname + ":443") or any(ord(c) < 32 for c in url)
        or chr(92) in url):
        raise ValueError("文件或回调地址未登记")
    return u


def safe_name(url):
    u = urlsplit(url)
    return urlunsplit((u.scheme, u.netloc, u.path, "", ""))


class Download:
    def __init__(self, profile):
        self.profile = profile

    def __contains__(self, url):
        check(url, self.profile, "files")
        return True

    def __getitem__(self, url):
        from .submission import MAX
        check(url, self.profile, "files")
        try:
            with httpx.stream("GET", url, follow_redirects=False, trust_env=False,
                              timeout=30.0, headers={"Accept-Encoding":"identity"}) as resp:
                if resp.status_code != 200:
                    raise ValueError("文件服务未成功返回报告")
                data = bytearray()
                for chunk in resp.iter_bytes(65536):
                    if len(data) + len(chunk) > MAX:
                        raise ValueError("单个文件超过限制")
                    data.extend(chunk)
                return bytes(data), resp.headers.get("content-type", "")
        except httpx.HTTPError:
            raise ValueError("文件服务连接异常") from None


def sender(queue, url, headers, body):
    row = queue.get(headers["X-Task-Id"])
    from .registry import Directory
    try:
        current = Directory.scope(row["owner"], json.loads(row["input"])["scope"]["external"], binding=row["tenant"])
    except PermissionError:
        return 403
    if not current["review"] or current["organization"] != json.loads(row["input"])["scope"]["organization"]:
        return 403
    profile = policy(current["external"], row["owner"], row["tenant"], company=current.get("company"))
    check(url, profile, "callbacks")
    try:
        response = httpx.post(url, headers=headers, content=body, follow_redirects=False,
                              timeout=10.0, trust_env=False)
        return response.status_code
    except (httpx.HTTPError, UnicodeError):
        return 503


def cipher(secret):
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"company-callback-v1" + secret).digest()))


def seal(secret, key, token):
    return cipher(secret).encrypt(json.dumps([key,token]).encode()).decode()


def unseal(secret, key, value):
    saved, token = json.loads(cipher(secret).decrypt(value.encode()))
    if saved != key:
        raise ValueError("回调凭据不匹配")
    return token
