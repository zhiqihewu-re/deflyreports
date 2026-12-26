import base64
import hashlib
import hmac
import json
import time
from uuid import uuid4

from fastapi import HTTPException


def packet(data=None, msg="success", code=0):
    return {"code": code, "msg": msg, "data": data}


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def encode(payload):
    return base64.urlsafe_b64encode(payload).rstrip(b"=").decode()


class Access:
    directory = None

    def __init__(self, store, users, secret, ips):
        self.store, self.users, self.secret, self.ips = store, users, secret, ips
        self.sessions = {}

    def issue(self, user, name=None):
        now = int(time.time())
        payload = {
            "sub": user,
            "role": "integration",
            "iat": now,
            "exp": now + 72 * 3600,
        }
        body = ".".join(
            encode(json.dumps(x, separators=(",", ":")).encode())
            for x in ({"alg": "HS256", "typ": "JWT"}, payload)
        )
        token = body + "." + encode(hmac.digest(self.secret, body.encode(), "sha256"))
        # Lab sessions accept only exact tokens issued by this instance.
        self.sessions[digest(token)] = payload
        return packet(
            {
                "access_token": token,
                "token_type": "bearer",
                "username": name or user,
                "role": "integration",
                "expires_in_hours": 72,
            }
        )

    def key(self, user, revoke=False):
        with self.store.tx() as c:
            c.execute("DELETE FROM keys WHERE owner=?", (user,))
            if revoke:
                return packet(msg="API Key 已吊销")
            value = str(uuid4())
            c.execute("INSERT INTO keys VALUES(?,?)", (user, digest(value)))
        return packet(
            {
                "api_key": value,
                "username": user,
                "note": "请妥善保存 API Key，后续无法再次查看完整密钥",
            }
        )

    def verify(self, token, key_only=False):
        user = self._verify(token, key_only)
        if user and self.directory and not self.directory.principal(user):
            return None
        return user

    def _verify(self, token, key_only=False):
        hashed = digest(token)
        session = self.sessions.get(hashed)
        if not key_only and session and session["exp"] > time.time():
            return session["sub"]
        if self.directory:
            return self.directory.key(hashed)
        rows = self.store.read("SELECT owner FROM keys WHERE digest=?", hashed)
        if rows and rows[0][0] in self.users:
            return rows[0][0]

    def require(self, request):
        if request.client.host not in self.ips:
            raise HTTPException(
                403, packet(None, f"IP 不在白名单中: {request.client.host}", 40300)
            )
        key = request.headers.get("X-API-Key", "").strip()
        auth = request.headers.get("Authorization", "")
        user = (
            self.verify(key, True)
            if key
            else self.verify(auth[7:].strip())
            if auth.startswith("Bearer ")
            else None
        )
        if not user:
            raise HTTPException(
                401, packet(None, "Token 无效或已过期，请重新登录", 40100)
            )
        request.state.user = user
        return user
