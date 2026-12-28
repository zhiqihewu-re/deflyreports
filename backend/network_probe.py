"""Task-local, best effort transport metadata for the existing terminal event."""

import re
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from time import perf_counter

import httpx

_active = ContextVar("request_network_probe", default=None)
_stages = {
    "connect_tcp": "connect",
    "start_tls": "tls",
    "send_request_headers": "sendHeaders",
    "send_request_body": "sendBody",
    "receive_response_headers": "waitHeaders",
    "receive_response_body": "readBody",
}
_id = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}")


class _Probe:
    def __init__(self):
        self.start = perf_counter()
        self.times = {}
        self.data = {}
        self.current = None
        self.failed = None

    def mark(self, name):
        protocol, op, event = name.split(".")
        stage = _stages.get(op)
        if not stage or protocol not in ("connection", "http11", "http2"):
            return
        now = perf_counter()
        if event == "started":
            self.current = (stage, now)
        elif (
            event in ("complete", "failed")
            and self.current
            and self.current[0] == stage
        ):
            self.times[stage] = milliseconds(now - self.current[1])
            self.current = None
            if event == "failed":
                self.failed = stage

    def headers(self, response):
        self.data["httpStatus"] = int(response.status_code)
        # Only inspect these response fields. Never copy request, error or body text.
        for field in ("x-request-id", "x-dashscope-request-id"):
            value = response.headers.get(field, "")
            if _id.fullmatch(value) and not value.lower().startswith(("sk-", "bearer")):
                self.data["providerRequestId"] = value
                break

    def finish(self, exc):
        now = perf_counter()
        self.data["totalMs"] = milliseconds(now - self.start)
        if self.current:
            stage, start = self.current
            self.times[stage] = milliseconds(now - start)
        self.data["phasesMs"] = self.times.copy()
        if exc is None:
            if not 200 <= self.data.get("httpStatus", 200) < 300:
                self.data["failureStage"] = "http"
            return
        phase = self.current[0] if self.current else self.failed
        if not phase:
            if isinstance(exc, httpx.PoolTimeout):
                phase = "pool"
            elif isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout)):
                phase = "connection"
            elif isinstance(exc, (httpx.WriteError, httpx.WriteTimeout)):
                phase = "send"
            elif "httpStatus" in self.data:
                phase = "readBody"
            elif isinstance(exc, (httpx.ReadError, httpx.ReadTimeout)):
                phase = "receive"
        self.data["failureStage"] = phase or "unknown"
        self.data["errorKind"] = next(
            (
                label
                for kind, label in (
                    ((TimeoutError, httpx.TimeoutException), "timeout"),
                    (httpx.ProtocolError, "protocol"),
                    (httpx.NetworkError, "network"),
                    (httpx.DecodingError, "decode"),
                )
                if isinstance(exc, kind)
            ),
            "other",
        )


def milliseconds(seconds):
    return round(max(0, seconds) * 1000, 2)


@contextmanager
def scope():
    # Keep the settlement callback contract unchanged even with concurrent sends.
    token = _active.set(None)
    try:
        yield
    finally:
        _active.reset(token)


async def _trace(name, info):
    with suppress(Exception):
        # HTTP core supplies arbitrary headers, stream and exception objects in
        # info. The event name alone identifies the phase.
        probe = _active.get()
        if probe is not None:
            probe.mark(name)


async def response_headers(response):
    with suppress(Exception):
        probe = _active.get()
        if probe is not None:
            probe.headers(response)


def extensions():
    with suppress(Exception):
        _active.set(_Probe())
        return {"trace": _trace}
    return {}


def provider_error(response, error, *, model, role, batch, estimated_input, dimensions, revision):
    """Only persist bounded identifiers and recognized diagnostic facts, never echoed text."""
    with suppress(Exception):
        probe = _active.get()
        if probe is None:
            return
        probe.headers(response)
        info = dict(model=model, role=role, batch=batch, revision=revision,
                    estimatedInput=estimated_input, imageSizes=dimensions,
                    requestBytes=len(response.request.content))
        probe.data["providerError"] = info
        if not isinstance(error, dict):
            return
        for field in ("code", "type", "param"):
            value = error.get(field)
            if isinstance(value, (str, int)) and re.fullmatch(r"[a-zA-Z0-9_.\[\]-]{1,96}", str(value)):
                if not str(value).lower().startswith(("sk-", "bearer", "key-", "token-")):
                    info[field] = value
        message = str(error.get("message", "")).lower()
        # Third-party errors may echo any part of an uploaded report or credentials.
        info["indicators"] = [word for word in (
            "context length", "input length", "max_tokens", "response_format",
            "json_schema", "invalid parameter", "invalid image", "image size",
            "content inspection", "data inspection", "inappropriate content",
            "sensitive content", "content filter", "unsupported", "quota", "rate limit",
        ) if word in message]


def finish(exc=None):
    with suppress(Exception):
        probe = _active.get()
        if probe is not None:
            probe.finish(exc)
        return
    _active.set(None)


def metadata():
    with suppress(Exception):
        probe = _active.get()
        if probe is not None and "totalMs" in probe.data:
            return {"networkTrace": probe.data}
    return {}
