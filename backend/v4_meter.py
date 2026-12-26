"""In-process V4 metering. No request option can install a mock transport."""

import httpx

MOCK_URL = "http://127.0.0.1:4000"
transport: httpx.MockTransport | None = None
mock_only = False


def enable_development_mock():
    global mock_only, transport

    def respond(request):
        if (request.url.scheme, request.url.host, request.url.port) != ("http", "127.0.0.1", 4000):
            raise ValueError("模拟模型拒绝外部服务地址")
        return httpx.Response(200, json={
            "choices": [{"message": {"content": '{"问题":[]}'}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 40, "completion_tokens": 12, "total_tokens": 52},
        })

    transport = httpx.MockTransport(respond)
    mock_only = True


def measuring(config):
    return (
        isinstance(transport, httpx.MockTransport)
        and config.runtime.get("engine") == "V5.1"
        and config.url == MOCK_URL
        and not config.key
    )


def select(config, estimate):
    active = measuring(config)
    if mock_only and not (active and config.runtime.get("generalOnly")):
        raise ValueError("模拟环境拒绝真实模型或非通用审查派发")
    if active != bool(estimate.get("measurementOnly")):
        raise ValueError("模拟传输与预估不一致，拒绝派发")
    return transport if active else None
