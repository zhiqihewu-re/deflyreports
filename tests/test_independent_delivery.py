import asyncio
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import AsyncMock, patch

import httpx

from backend import document_groups as groups, v5_transport
from backend.v4_transport import Client
from test_ab_flow import Mock, simulate


class Delivery(TestCase):
    def test_report_reference_cannot_add_report_images(self):
        rec = dict(id="T", pages=["1.1"])
        report = dict(id="R", pages=["1.2"], batch=1)
        raw = dict(文书身份=[dict(文书ID=k, 组成页=[dict(页ID=p)]) for k,p in
                       [("record","1.1"),("report","1.2"),("support","2.1")]],
                   记录审查组=[dict(记录组="T", 主审文书=["record"], 参考文书=[
                       dict(文书ID="report"),dict(文书ID="support")])],
                   报告审查组=[dict(报告组="R", 主审文书=["report"], 参考文书=[])])
        groups.attach(raw, dict(records=[rec], reports=[{}]), [report], {"1.1","1.2","2.1"})
        self.assertEqual(groups.images(rec), ["1.1", "2.1"])
        self.assertNotIn("report", str(rec["context"]))

    def test_transfer_keeps_direct_and_computed_sources_distinct(self):
        rows = [dict(来源文书ID="X", 子项名称="力", 记录表原值="5 kN", 核算说明="intermediate"),
                dict(来源文书ID="Y", 子项名称="应力", 记录表原值="未实填", 复算结果="50 MPa")]
        origin = dict(核算结果=rows, 支撑资料=[dict(核算结果=rows)])
        data = groups.comparison_packet(origin)
        for packet in (data, data["支撑资料"][0]):
            self.assertEqual(len(packet["核算结果"]), 2)
            self.assertNotIn("复算结果", packet["核算结果"][1])
            self.assertEqual(packet["技术复算结果"][0]["行号"], 2)
            self.assertEqual(packet["技术复算结果"][0]["复算结果"], "50 MPa")
        self.assertEqual(data["技术核算说明"], [dict(行号=1, 核算说明="intermediate")])
        self.assertIn("intermediate",str(origin))

    def test_empty_table_supplement_once_even_if_empty_again(self):
        class Empty(Mock):
            async def call(self, role, data, labels, batch):
                response, partial = await super().call(role, data, labels, batch)
                if role=="技术" and (batch==1 or (self.always and batch==3)):
                    response.update(原始填写=["test"], 核算结果=[])
                return response, partial
        for always in (False,True):
            c=Empty(always=always)
            audit,_=simulate(c)
            self.assertCountEqual([k for k in c.wire if k[0]=="技术"],[("技术",1),("技术",2),("技术",3)])
            self.assertEqual(audit["sectionOutputs"]["技术-1"]["核算结果"],[])
            self.assertEqual(bool(c.wire["核心",1]["技术复算结果"]),not always)
            self.assertIn(("结论",1),c.wire)

    def test_general_does_not_delay_conclusion_estimate(self):
        rows=[dict(role=k,batches=[dict(seconds=t)]) for k,t in
              [("通用",100),("框架",1),("技术",2),("核心",2),("结论",30),("分级",1)]]
        self.assertEqual(v5_transport.wall_seconds(rows,2),101)


    def test_record_pages_survive_technical_failure(self):
        c = Mock(fail={("技术", 1)})
        audit, _ = simulate(c)
        self.assertFalse(c.wire["核心", 1]["核算结果"])
        self.assertEqual(c.wire["核心", 1]["记录来源"][0]["来源页"], ["1.1"])
        core = next(r for r in c.requests if r["role"] == "核心" and r["batch"] == 1)
        self.assertEqual(core["images"], ["1.2", "1.1"])
        self.assertEqual(audit["modelRouting"]["reports"][0]["pages"], ["1.2"])

    def test_joint_records_never_promote_another_reports_values(self):
        from test_c2_routing import JointSourceTransfer
        fixture = JointSourceTransfer()
        fixture.setUp()
        raw = [dict(来源文书ID=k, 页ID=f"2.{n}", 填写原文=f"{k} 0.2%屈服力 247 kN")
               for n, k in enumerate("ABC", 1)]
        fixture.audit["sectionOutputs"] = {"技术-1": {"原始填写": raw}}
        for report, expected, direct in zip(fixture.docs, ["AB","BC",""], [["2.1","2.2"],["2.3"],[]]):
            sources, pages = groups.comparison_sources(fixture.audit, report, {"2.1","2.2","2.3"})
            self.assertEqual(pages, direct)
            self.assertEqual([v for s in sources for v in s["原始填写"]],
                             [v for v in raw if v["来源文书ID"] in expected])
        sources, pages = groups.comparison_sources(fixture.audit, fixture.docs[0], {"2.1"})
        self.assertEqual(pages, ["2.1"])
        self.assertEqual(len(sources), 1)


class Recovery(TestCase):
    def test_http_400_trace_excludes_free_text_and_credentials(self):
        from backend import studio
        events, requests = [], []

        def respond(req):
            requests.append(req)
            return httpx.Response(400, headers={"x-request-id": "fixture-id"},
                                  json={"error": dict(code="InvalidParameter", param="sk-secret",
                                                      message="json_schema secret")})

        async def run():
            stage = studio.initial()["技术"].model_dump()
            stage.update(role="技术", model="fixture", supportsThinking=True,
                         capacityAdvisory=[], jsonMode="configured", imageJson="configured",
                         thinkingJson="configured", contextWindow=128000, maxCompletion=32000,
                         inputPrice=.7, outputPrice=2.8)
            cfg = SimpleNamespace(runtime=dict(engine="V5.1", stages=[stage]),
                                  key="sk-secret", url="https://offline.invalid",
                                  model="fixture", inputPrice=.7, outputPrice=2.8)
            plan = dict(engine="V5.1", estimate=dict(stages=[], concurrency=1))
            async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
                client = Client(http, cfg, plan, [], lambda *args, **kw: events.append(kw),
                                lambda *args: "ticket", self.fail)
                with self.assertRaisesRegex(ValueError, "HTTP 400"):
                    await client.call("技术", {"记录试验参数": ["secret"]}, {})
                self.assertEqual(client.requests[0]["settlement"], "用量未知")

        asyncio.run(run())
        self.assertEqual(len(requests), 1)
        trace = next(e["networkTrace"] for e in events if e.get("networkTrace"))
        self.assertEqual(trace["providerRequestId"], "fixture-id")
        self.assertEqual(trace["providerError"]["indicators"], ["json_schema"])
        self.assertEqual(trace["providerError"]["code"], "InvalidParameter")
        self.assertEqual(trace["providerError"]["requestBytes"], len(requests[0].content))
        self.assertNotIn("secret", str(trace))

    def test_one_retry_only_for_connection_or_explicit_refusal(self):
        ok=httpx.Response(200,json={"choices":[{}]})
        denied=httpx.Response(429,json={"error":"busy"},headers={"Retry-After":"0"})
        unknown=httpx.Response(503,json={"error":"busy","usage":{"total_tokens":22}})
        async def scenario(role, first, expected):
            http=SimpleNamespace(post=AsyncMock(side_effect=[first,ok]))
            c=SimpleNamespace(http=http,c=SimpleNamespace(url="https://offline.invalid",key=""),originals=None)
            state={}
            with patch("asyncio.sleep",new=AsyncMock()):
                try:
                    result=await Client._post(c,role,{},20,state,lambda *a,**kw:None,"ticket")
                    self.assertIs(result,ok if expected==2 else first)
                except httpx.ReadTimeout:
                    self.assertIsInstance(first,httpx.ReadTimeout)
            self.assertEqual(http.post.await_count,expected)
        for role,first,expected in [("通用",httpx.ConnectTimeout("connect"),2),
                ("通用",httpx.ReadTimeout("read"),1),("通用",denied,2),
                ("技术",denied,1),("通用",unknown,1)]:
            asyncio.run(scenario(role,first,expected))


class SupplementTests(TestCase):
    def test_partial_prose_delivery_preserves_raw_even_if_supplement_fails(self):
        class Partial(Mock):
            async def call(self, role, data, labels, batch):
                answer,partial=await super().call(role,data,labels,batch)
                if role=="技术" and batch==1:
                    answer["问题"]=[dict(审查维度="参数审查", 项目ID="a", 问题描述="长度栏",
                                           依据="记录表", 原件位置=["1.1"])]
                if role=="技术" and batch==3:
                    if self.timeout:
                        raise TimeoutError
                    return {"补充说明":{"Q1":"长度栏未记录。"}},False
                return answer,partial
        for failure in (True,False):
            c=Partial(timeout=failure)
            audit,cards=simulate(c)
            self.assertEqual(audit["sectionOutputs"]["技术-1"]["问题"][0]["问题描述"],"长度栏")
            self.assertEqual(c.wire["技术",3]["补充任务"]["待补问题"]["Q1"]["问题描述"],"长度栏")
            self.assertIn("长度栏" if failure else "长度栏未记录。",[x["detail"] for x in cards])
            self.assertTrue(c.wire["核心",1]["技术复算结果"])
            self.assertIn(("结论",1),c.wire)
            self.assertIn(("分级",1),c.wire)

    def test_recovery_packet_has_only_requested_addresses(self):
        from backend import studio
        stage=dict(studio.initial()["技术"].model_dump(), role="技术",supportsThinking=True)
        data=dict(补充任务=dict(补核算表=False,待补问题={"Q2":{},"Q4":{}}))
        packet,_=v5_transport.packet(stage,data,{},{})
        schema=packet["response_format"]["json_schema"]["schema"]
        self.assertEqual(schema["required"],["补充说明"])
        self.assertEqual(schema["properties"]["补充说明"]["required"],["Q2","Q4"])

    def test_independent_records_without_report_targets(self):
        c = Mock()
        audit, _ = simulate(c)
        self.assertEqual(len(audit["modelResults"]), 2)
        self.assertNotIn("待核量", c.wire["技术", 1])
        self.assertIn(("结论", 2), c.wire)

    def test_supplement_inherits_original_image_scope(self):
        from backend.v51_coverage import execution
        class Supplement(Mock):
            async def call(self, role, data, labels, batch):
                reply,partial=await super().call(role,data,labels,batch)
                if role=="技术" and batch==1:
                    reply.update(原始填写=["原始量"],核算结果=[])
                return reply,partial
        c=Supplement()
        audit,_=simulate(c)
        coverage=execution(audit,[dict(file=i,page=j) for i in (0,1) for j in (1,2)],c.plan["estimate"])
        self.assertTrue(any("补充批次 3" in line for line in coverage["reviewed"]))
        self.assertFalse(any("派发范围不符" in line for line in coverage["pending"]))
