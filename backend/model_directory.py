"""Bounded, account-scoped OpenAI-compatible model discovery. No inference."""

import asyncio
import ipaddress
import re
import socket
from urllib.parse import urlsplit

import httpx
from pydantic import Field

from . import agents, studio


class Probe(studio.Strict):
    url: str = Field(min_length=1, max_length=360)
    key: str = Field("", max_length=1000)
    hasKey: bool = False
    preview: bool = False


def credential(d, old):
    if d.key:
        if not re.fullmatch(r"[!-~]+", d.key):
            raise ValueError("密钥格式错误")
        return d.key
    if (
        d.hasKey
        and old.key
        and old.url
        and agents.chat_endpoint(old.url) == agents.chat_endpoint(d.url)
    ):
        return old.key
    return ""


def target(url):
    agents.validate_url(url)
    u = urlsplit(url)
    if u.netloc in agents.env(
        "METRA_LOCAL_MODELS", "127.0.0.1:4000,127.0.0.1:11434"
    ).split(","):
        return None
    addresses = [
        ipaddress.ip_address(x[4][0])
        for x in socket.getaddrinfo(u.hostname, u.port or 443)
    ]
    if not addresses or not all(x.is_global and not x.is_multicast for x in addresses):
        raise ValueError("地址不可用")
    return str(next((x for x in addresses if x.version == 4), addresses[0]))


async def fetch(client, url, address, key):
    parsed = httpx.URL(url)
    headers = {"Accept": "application/json", "Accept-Encoding": "identity"}
    if key:
        headers["Authorization"] = "Bearer " + key
    ext = {}
    if address:
        headers["Host"] = parsed.netloc.decode()
        ext["sni_hostname"] = parsed.host
        parsed = parsed.copy_with(host=address)
    async with client.stream("GET", parsed, headers=headers, extensions=ext) as res:
        if res.status_code in (401, 403):
            return "auth", []
        if res.status_code in (404, 405, 501):
            return "unsupported", []
        if res.status_code == 429:
            return "rate", []
        if res.is_redirect:
            return "redirect", []
        if not res.is_success:
            return "http", []
        buf = bytearray()
        async for chunk in res.aiter_bytes():
            if len(buf) + len(chunk) > 4_000_000:
                return "format", []
            buf.extend(chunk)
    import json

    data = json.loads(buf)
    if not isinstance(data, dict):
        return "format", []
    rows = data.get("data")
    field = "id"
    if rows is None and isinstance(data.get("output"), dict):
        rows, field = data["output"].get("models"), "model"
    if not isinstance(rows, list):
        return "format", []
    ids = set()
    for item in rows:
        value = item.get(field) if isinstance(item, dict) else None
        if (
            isinstance(value, str)
            and re.fullmatch(studio.MODEL_ID, value)
            and (not key or key not in value)
        ):
            ids.add(value)
    if not ids:
        return ("empty" if not rows else "format"), []
    return "ok", sorted(ids)[:1000]


async def discover(d, old, *, transport=None):
    result = dict(status="invalid", models=[])
    try:
        endpoint = agents.chat_endpoint(d.url)
        base = endpoint.removesuffix("/chat/completions")
        async with asyncio.timeout(9):
            address = await asyncio.to_thread(target, d.url)
            key = credential(d, old)
            if key and key in endpoint:
                return result
            result.update(endpoint=endpoint, usesKey=bool(key))
            if d.preview:
                return dict(result, status="preview")
            if d.hasKey and not key:
                return dict(result, status="keyRequired")
            urls = [base + "/models"]
            if agents.bailian(base) and urlsplit(base).path == "/compatible-mode/v1":
                urls.append(base.removesuffix("/compatible-mode/v1") + "/api/v1/models")
            async with httpx.AsyncClient(
                transport=transport, timeout=4, follow_redirects=False, trust_env=False
            ) as client:
                for url in urls:
                    client.cookies.clear()
                    status, models = await fetch(client, url, address, key)
                    result.update(status=status, models=models, directory=url)
                    if status not in ("unsupported", "format", "empty"):
                        break
    except (TimeoutError, httpx.TimeoutException):
        result.update(status="timeout")
    except (httpx.HTTPError, OSError):
        result.update(status="network")
    except (ValueError, UnicodeError, RecursionError):
        if result.get("endpoint"):
            result.update(status="format")
    return result
