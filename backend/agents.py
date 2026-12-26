"""Personal provider configuration and service validation."""

import json, ipaddress, socket
from urllib.parse import urlsplit
from pydantic import BaseModel, Field
from .config import env


class Settings(BaseModel):
    runtime: dict = {}
    url: str = Field(default="", max_length=360)
    key: str = Field(default="", max_length=1000)
    model: str = Field(default="", max_length=120)
    inputPrice: float = Field(default=0.7, gt=0, le=10000)
    outputPrice: float = Field(default=2.8, gt=0, le=20000)


def validate_url(url):
    u = urlsplit(url)
    if (u.username is not None or u.password is not None or not u.hostname
            or any(c in url for c in ("?", "#", "\\")) or any(ord(c)<=32 for c in url)):
        raise ValueError("服务地址无效")
    if u.hostname in env("METRA_LOCAL_MODELS", "127.0.0.1:4000,127.0.0.1:11434").split(
        ","
    ):
        raise ValueError("地址需包含端口")
    if u.netloc in env("METRA_LOCAL_MODELS", "127.0.0.1:4000,127.0.0.1:11434").split(
        ","
    ) and u.scheme in ("http", "https"):
        return
    if u.scheme != "https" or any(
        not ipaddress.ip_address(row[4][0]).is_global
        for row in socket.getaddrinfo(u.hostname, u.port or 443)
    ):
        raise ValueError("请使用 HTTPS 公网地址或服务端允许的本地模型")


def chat_endpoint(url: str) -> str:
    """Accept a validated API base or the full chat endpoint without changing its origin."""
    base = url.rstrip("/")
    suffix = "/chat/completions"
    return base if urlsplit(base).path.endswith(suffix) else base + suffix


def bailian(url):
    host = urlsplit(url).hostname or ""
    return host.endswith(".maas.aliyuncs.com") or host in {
        "dashscope.aliyuncs.com", "dashscope-intl.aliyuncs.com", "dashscope-us.aliyuncs.com"
    }


def compact(x):
    return json.dumps(x, ensure_ascii=False, default=str, separators=(",", ":"))
