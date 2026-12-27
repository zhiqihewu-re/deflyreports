"""Exercise the production packet path using only synthetic HTTP responses."""
import asyncio
import json

import httpx

from backend import studio, v5_contract, v5_transport
from backend.v4_transport import Client


URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
PRIMARY = "qwen3.8-flash"
TEXT = "deepseek-v4.1-flash-1214"


def compile_config(url=URL, only=False, **options):
    personal = studio.Personal(url=url, **options)
    saved = studio.pack(personal, "")
    return studio.compile_plan(saved, studio.Options(limits=personal.limits, generalOnly=only))


def test_saved_single_model_and_stage_estimate():
    cfg = compile_config()
    stages = {x["role"]: x for x in cfg.runtime["stages"]}
    plan = v5_transport.estimate(cfg, {"labels": {"1.1": "报告"}, "imageSizes": {}}, ["1.1"])
    assert len(plan["stages"]) == 6
    for row in plan["stages"]:
        role = row["role"]
        expected = TEXT if role in ("结论", "分级") else PRIMARY
        params = row["parameters"]
        assert row["model"] == stages[role]["model"] == params["model"] == expected
        assert params["enable_thinking"] == (role in ("通用", "技术", "结论"))
        assert params.get("thinking_budget") == {"通用": 1536, "技术": 2048}.get(role)
        assert params["response_format"]["json_schema"]["strict"]
        assert "max_tokens" not in params
        assert row["cost"] == studio.cost(cfg, row["input"], row["output"], stages[role])
    assert cfg.model == PRIMARY


def test_scope_and_non_native_profiles():
    for cfg in (compile_config(provider="generic"), compile_config(model="custom"),
                compile_config(url="https://example.invalid/v1", provider="qwen"),
                compile_config(url="http://127.0.0.1:4000"),
                compile_config(url="https://dashscope-intl.aliyuncs.com/compatible-mode/v1")):
        assert all(s["model"] == cfg.model for s in cfg.runtime["stages"])
    cfg = compile_config(URL + "/chat/completions", only=True)
    plan = studio.estimate(cfg, {"labels": {"1.1": "报告"}, "imageSizes": {}}, ["1.1"])
    assert {s["role"]: s["model"] for s in plan["stages"]} == {"通用": PRIMARY, "分级": TEXT}


def test_actual_packets_snapshots_and_usage():
    cfg = compile_config()
    plan = dict(engine="V5.1", estimate=dict(stages=[], concurrency=1, budgetPolicy="advisory-v1"))
    sent, snapshots, usage = [], [], []

    def respond(request):
        sent.append(json.loads(request.content))
        return httpx.Response(200, json=dict(
            choices=[dict(message=dict(content='{"ok":true}'), finish_reason="stop")],
            usage=dict(prompt_tokens=100, completion_tokens=12),
        ))

    def reserve(need, role, snapshot):
        snapshots.append(snapshot)
        return role

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            client = Client(http, cfg, plan, [], lambda *a, **k: None, reserve,
                            lambda key, receipt, *_: usage.append(receipt))
            for role in ("核心", "结论", "分级"):
                await client.call(role, {}, {})
                await client.call(role, {}, {})

    asyncio.run(run())
    assert len(sent) == len(snapshots) == len(usage) == 3
    for body, snapshot, bill in zip(sent, snapshots, usage):
        role = bill["role"]
        expected = PRIMARY if role == "核心" else TEXT
        assert snapshot["model"] == bill["model"] == body["model"] == expected
        assert body["messages"][0]["content"] == v5_contract.PROMPTS[role]
        if expected == TEXT:
            assert body["enable_thinking"] == (role == "结论")
            assert "thinking_budget" not in body
            assert bill["cost"] == (100 * 2 + 12 * 8) / 1e6
