"""Synthetic responses only. No service, credentials or database required."""
import asyncio
import json
import json
import unittest
from types import SimpleNamespace

import httpx

from backend import studio, v5_transport as wire
from backend.v4_transport import Client
from test_ab_flow import Mock, simulate


class Edge(Mock):
    async def call(self, role, data, labels, batch):
        answer, partial = await super().call(role, data, labels, batch)
        if role == "通用":
            answer["问题"].extend([
                {},
                dict(问题项="仅标题", 问题说明="", 原件位置=["2.2"]),
                dict(问题项="重复", 问题说明="甲", 原件位置=["2.2"]),
                dict(问题项="重复", 问题说明="甲", 原件位置=["2.2"]),
            ])
        return answer, partial


class Flow(unittest.TestCase):
    def test_general_baseline(self):
        from hashlib import sha256
        from backend import v4_images, v5_contract

        prompt = v5_contract.PROMPTS["通用"]
        self.assertEqual(sha256(prompt.encode()).hexdigest(),
                         "602f411923f062682e6d136894ef3a5286f890db2f141b2a833cc8fb49efa657")
        self.assertEqual(v4_images.PAGE_SIZE, 1800)
        stage = studio.initial()["通用"].model_dump()
        stage.update(role="通用", supportsThinking=True)
        params = v5_contract.parameters(stage)
        self.assertTrue(params["enable_thinking"])
        self.assertEqual(params["thinking_budget"], 1536)
        self.assertNotIn("top_p", params)

    def test_general_without_report_address_and_multiplicity(self):
        client = Edge()
        audit, cards = simulate(client)
        self.assertEqual(sum(c["section"] == cards[0]["section"] for c in cards), 5)
        first, second = [json.dumps(client.wire["结论", n], ensure_ascii=False) for n in (1, 2)]
        for title in ("仅标题", "重复", "跨卷"):
            self.assertNotIn(title, first + second)
        graded = client.wire["分级", 1]["问题"]
        for title, count in (("仅标题", 1), ("重复", 2), ("跨卷", 1)):
            ids = [c["opinionId"] for c in cards if c["original"].get("问题项") == title]
            self.assertEqual(len(ids), count)
            self.assertEqual(ids, [r["编号"] for r in graded if r.get("问题项") == title])

    def test_general_issue_fields(self):
        from backend import v5_contract
        item = v5_contract.schema(v5_contract.EXAMPLES["通用"])["properties"]["问题"]["items"]
        fields = {"问题项", "问题说明", "原件位置"}
        self.assertEqual(set(item["properties"]), fields)
        self.assertEqual(set(item["required"]), fields)

    def test_conflict_and_partial(self):
        log = {}
        reply, broken = wire.decode(
            '{"问题":[{"相关项目ID":["1.2"],"相关项目ID":["2.2"]}],"问题":[{"问题项":"保留"}]}', log)
        self.assertTrue(broken)
        self.assertIsNone(reply["问题"][0]["相关项目ID"])
        self.assertEqual(reply["问题"][1]["问题项"], "保留")
        self.assertEqual(len(log["duplicateFields"]), 2)
        reply, broken = wire.decode('{"问题":[{"问题项":"完整"},{"问题项":"断')
        self.assertTrue(broken)
        self.assertEqual(reply["问题"][0]["问题项"], "完整")

    def exercise(self, usage=True, fail=False, tiny=False, slow=False, price=False):
        stage = studio.initial()["通用"].model_dump()
        stage.update(role="通用", model="fixture", supportsThinking=True,
                     capacityAdvisory=[], jsonMode="configured", imageJson="configured",
                     thinkingJson="configured", contextWindow=1 if tiny else 128000,
                     maxCompletion=32000, inputPrice=.7, outputPrice=2.8)
        cfg = SimpleNamespace(runtime=dict(engine="V5.1", stages=[stage],
                              limits=dict.fromkeys(studio.RESOURCES, 1e6)),
                              key="", url="https://offline.invalid", model="fixture",
                              inputPrice=.7, outputPrice=2.8)
        plan = dict(engine="V5.1", estimate=dict(stages=[], concurrency=1))
        if tiny:
            stage.update(contextWindow=1, maxCompletion=1, outputLimit=1)
            cfg.runtime["limits"] = dict(requests=1, tokens=1, seconds=2700, cost=.000001)
            plan["estimate"]["stages"] = [dict(role="结论", batches=[
                dict(batch=1, seconds=2808, requests=1, tokens=999999, cost=12)
            ])]
        if price:
            cfg.inputPrice = cfg.outputPrice = None
            stage.update(inputPrice=None, outputPrice=None)
        calls = []

        async def response(req):
            if slow:
                await asyncio.sleep(.03)
            calls.append(req)
            self.assertNotIn("max_tokens", json.loads(req.content))
            choice = dict(message=dict(content='{"问题":["原答"]}'), finish_reason="stop")
            return httpx.Response(200, json=dict(choices=[choice],
                usage=dict(prompt_tokens=100, completion_tokens=12) if usage else {}))

        def write(*args, **kwargs):
            raise OSError()

        def settle(*args):
            if fail:
                raise OSError()

        async def run():
            async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as http:
                c = Client(http, cfg, plan, [], write, lambda *a: "ticket", settle)
                if slow:
                    stage["timeout"] = .01
                result, partial = await c.call("通用", {}, {})
                self.assertEqual(result, {"问题": ["原答"]})
                if fail or not usage:
                    self.assertTrue(c.requests[0]["receiptStorageFailed"])
                    self.assertIn("ticket", c.pending)
                else:
                    if price:
                        self.assertTrue(c.used[0]["priceUnknown"])
                    if tiny:
                        self.assertTrue(c.requests[0]["capacityAlerts"])
                    self.assertFalse(partial)
                    self.assertFalse(c.pending)
                    self.assertEqual((await c.call("通用", {}, {}))[0], result)
                self.assertEqual(len(calls), 1)

        asyncio.run(run())

    def test_failed_storage(self):
        self.exercise(fail=True)
        self.exercise(usage=False)

    def test_cache_and_limit(self):
        self.exercise()
        self.exercise(tiny=True)

    def test_missing_price_keeps_receipt(self):
        self.exercise(price=True)

    def test_active_response_independent_of_wall_budget(self):
        self.exercise(slow=True)

    def test_zero_execution_and_fallback(self):
        from backend import v51_coverage as coverage
        audit = dict(sections=[dict(section="通用", count=0)], generalOnly=True,
                     completed=[], requestStates=[], sectionOutputs={}, errors=[],
                     classificationRequested=False, classificationStatus="")
        estimate = dict(pages=["1.1"])
        pages = [dict(file=0, page=1)]
        self.assertEqual(coverage.execution(audit, pages, estimate)["execution"], "失败")
        from unittest.mock import patch
        with patch.object(coverage, "execution", side_effect=ValueError):
            self.assertEqual(coverage.deliver(dict(professionalReview=audit, pages=pages), estimate)["execution"], "失败")
