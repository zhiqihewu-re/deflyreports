"""Network-free B protocol and multi-document fault regression tests."""
import asyncio
import re
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from backend import v5_review as rev, v5_contract as contract, v5_transport as wire
from backend import studio
from backend.page_image_cache import SourceChanged


def empty(shape):
    if isinstance(shape, list):
        return []
    if isinstance(shape, dict):
        return {k: empty(v) for k,v in shape.items()}
    return ""


def blank(role):
    return empty(contract.LEGACY_FRAME if role=="框架" else contract.EXAMPLES[role])


def item(role, field):
    return empty((contract.LEGACY_FRAME if role=="框架" else contract.EXAMPLES[role])[field][0])


def fixture():
    frame = blank("框架")
    for i in (1,2):
        a, b, t, r = f"{i}.1", f"{i}.2", f"T{i}", f"R{i}"
        for page, kind in [(a, "试验记录表"), (b, "检测报告")]:
            frame["文书身份"].append(dict(item("框架","文书身份"), 页ID=page,
                文书类型=kind, 审查归属=[dict(角色="记录",组号=t) if page==a else dict(角色="报告",组号=r)]))
        frame["报告核心数据"].append(dict(item("框架","报告核心数据"), 报告组=r, 样品名称="试样"))
        frame["记录试验参数"].append(dict(item("框架","记录试验参数"), 记录组=t, 所属页=[a],
            试验项目=[dict(项目ID="P",项目名称="水分",填写证据="含水率3%",试验方法="",规范引用ID=[],相关参数及条件={})],
            报告关系=[dict(报告组=r,用途="直接记录",说明="",依据页=[a,b])]))
    return frame


class Mock:
    pending = {}
    def __init__(self, **kw):
        self.requests, self.wire = [], {}
        self.frame = fixture()
        self.c = SimpleNamespace(runtime=dict(generalOnly=False))
        self.plan = dict(estimate=dict(imageScopes={"通用":["1.1","1.2","2.1","2.2"]}))
        self.__dict__.update(kw)

    def trim_forecast(self,*args):
        pass

    async def call(self, role, data, labels, batch):
        key = role, batch
        assert key not in self.wire
        self.requests.append(dict(role=role, batch=batch, images=list(labels), sentAt=1, state="已返回"))
        self.wire[key]=data
        await asyncio.sleep(0)
        if key in getattr(self,"fail", ()):
            raise getattr(self,"exc",RuntimeError)("synthetic")
        ans = blank(role)
        if role=="框架":
            ans=self.frame
        if role=="通用":
            ans["问题"]=[dict(问题项="日期",问题说明="日期倒置。",原件位置=["1.2"]),
                         dict(问题项="跨卷",问题说明="两份编号相同。",原件位置=["1.2","2.2"])]
        if role=="技术":
            ans["过程审查"]["问题"]=[dict(项目ID="",问题描述="原值2与3均值应为2.5，填3。",
                依据="依据专业推理",原件位置=list(labels))]
            ans["核算结果"]=[dict(item(role,"核算结果"),项目ID="P",试验项目="水分",记录表原值="3%",复算结果="2.5%",原件位置=next(iter(labels)))]
        if role=="核心":
            ans["报告总结论"] = [dict(item(role, "报告总结论"), 样品名称="试样",
                报告编号=f"BG-{batch}", 原件位置=next(iter(labels)), 报告总结论原文="全部合格")]
            ans["问题"]=[dict(检测项目="强度",子项名称="",问题描述="实测4低于5却判合格。",依据="依据专业推理",原件位置=list(labels))]
            ans["逐项审查"]=[dict(item(role,"逐项审查"),检测项目="水分",报告实测值="3%",明确不符合事实=[
                dict(样品="试样",批次="",条件="",值="3",单位="%",值来源="报告原值",位置=next(iter(labels)),
                     适用要求="≤2%",依据来源="报告自身",原单项判定="不合格")])]
        if role=="结论":
            ans={"存在问题":True,"问题类别":"不规范","审查意见":"水分3.0%判不合格与全部合格冲突。核实结论。"}
        if role=="分级":
            ans["分级结果"]=[dict(编号=x["编号"],类别="不规范") for x in data["问题"][:-1]]
            ans["分级结果"]+=ans["分级结果"][:1]
        return ans,False


def simulate(c, resolve=None, retrieve=None):
    out={"pages":[dict(file=i,page=j) for i in (0,1) for j in (1,2)]}
    with patch.object(rev.sources, "resolve", side_effect=resolve or ConnectionError()), \
         patch.object(rev.sources,"retrieve", side_effect=retrieve or TimeoutError()), \
         patch.object(rev.sources,"confirmed_applicability", side_effect=ValueError()):
        a=asyncio.run(rev.review(out,c,lambda x:None,lambda *args,**kwargs:None))
    return a,out["findings"]


class TestB(unittest.TestCase):
    def test_wire(self):
        roles=["框架","通用","技术","核心","结论","分级"]
        current=(Path(__file__).resolve().parents[1]/"docs"/"C2-六份提示词.md").read_text()
        blocks=re.findall(r"~~~text\n(.*?)\n~~~",current,re.S)
        self.assertEqual(len(blocks),6)
        stages=studio.initial()
        for role,prompt in zip(roles,blocks):
            stage=dict(stages[role].model_dump(),role=role,supportsThinking=True)
            body=wire.packet(stage,{}, {}, {})[0]
            msg=body["messages"]
            if role=="框架":
                fields=body["response_format"]["json_schema"]["schema"]["properties"]
                rel=fields["报告审查组"]["items"]["properties"]["关联记录"]["items"]["properties"]
                self.assertEqual(rel["用途"]["enum"],["直接记录","支撑记录","未确认"])
                self.assertEqual(set(rel), {"文书ID", "用途", "对应范围", "说明", "依据页"})
            self.assertEqual(msg,[dict(role="system",content=prompt),dict(role="user",content=[])])
            if role in ("结论","分级"):
                with self.assertRaises(ValueError):
                    wire.packet(stage,{}, {"1.1":""},{})
        with self.assertRaises(ValueError):
            wire.packet(dict(role="技术"),{"报告核心数据":[]},{},{})

    def test_source_issues_reach_grading_and_conclusion_once(self):
        class Evidence(Mock):
            async def call(self, role, data, labels, batch):
                ans, cached = await super().call(role, data, labels, batch)
                if role == "技术":
                    issue, = ans["过程审查"].pop("问题")
                    ans["问题"] = [dict(issue, 审查维度="过程审查")]
                    ans["已排除疑点"] = ["正常读数"]
                    ans["核算结果"][0]["对象及测次"] = "试样甲 第1次"
                if role == "核心":
                    ans["指标判定及漏项问题"] = ans.pop("问题")
                    row, = ans["逐项审查"]
                    row.update(子项名称="试样甲", 报告值比较式="3≤5", 记录及复算比较式="4≤5",
                               传递问题=[dict(问题描述="两份原值不同", 依据="原图", 原件位置="1.2")])
                return ans, cached

        client = Evidence()
        audit, cards = simulate(client)
        tech = [c for c in cards if c["opinionId"].startswith("V51-3-")]
        self.assertEqual([c["category"] for c in tech], ["过程审查"] * 2)
        for batch in (1, 2):
            data = client.wire["核心", batch]["核算结果"]
            self.assertEqual(data[0]["对象及测次"], "试样甲 第1次")
            sent = client.wire["结论", batch]
            self.assertEqual([x["问题描述"] for x in sent["已发现问题"]],
                             ["两份原值不同", "实测4低于5却判合格。"])
            self.assertEqual(sent["已发现问题"][0]["子项名称"], "试样甲")
            self.assertNotIn("传递问题", sent["逐项审查"][0])
            self.assertNotIn("检测项目", audit["sectionOutputs"][f"核心-{batch}"]["逐项审查"][0]["传递问题"][0])
        texts = [x["问题结论"] for x in client.wire["分级", 1]["问题"]]
        self.assertEqual(texts.count("两份原值不同"), 2)
        self.assertNotIn("正常读数", texts)

    def test_archived_issue_locations_and_partial_receipts(self):
        old = empty(contract.LEGACY_TECH)
        self.assertEqual(contract.receipt_shape("技术", old), contract.LEGACY_TECH)
        old_report = dict(报告总结论=[], 逐项审查=[], 问题=[], 正确适用规范=[])
        self.assertEqual(set(contract.receipt_shape("核心", old_report)), set(old_report))
        for field in ("传递问题", "指标判定及漏项问题"):
            errors = []
            self.assertEqual(rev.project("原答", [{"问题描述": ""}], errors, "/" + field),
                             [{"问题描述": "原答"}])
            self.assertTrue(errors)

    def test_outage(self):
        c=Mock()
        a,f=simulate(c)
        self.assertEqual({r["role"] for r in c.requests[:2]}, {"通用","框架"})
        self.assertEqual(len(c.requests),9)
        self.assertEqual(c.wire["通用", 1], {})
        self.assertEqual([r["images"] for r in c.requests if r["role"] == "通用"],
                         [["1.1", "1.2", "2.1", "2.2"]])
        self.assertTrue(all(not r["images"] for r in c.requests if r["role"] in ("结论", "分级")))
        general = c.wire["分级", 1]["问题"][0]
        self.assertEqual((general["问题项"], general["问题结论"], general["原件位置"]),
                         ("日期", "日期倒置。", ["1.2"]))
        self.assertEqual(len(f),8)
        self.assertEqual([x["kind"] for x in f].count("未分类"),2)
        self.assertEqual(a["applicableStandards"],[])
        self.assertEqual([x["images"] for x in c.requests if x["role"]=="核心"],[["1.2","1.1"],["2.2","2.1"]])
        for i in (1,2):
            self.assertEqual(len(c.wire["核心",i]["核算结果"]),1)
            last=c.wire["结论",i]
            self.assertEqual(len(last["逐项审查"][0]["明确不符合事实"]),1)
            self.assertEqual(len(last["已发现问题"]),1)
        self.assertEqual([x["编号"] for x in c.wire["分级",1]["问题"]],
                         [x["opinionId"] for x in f if not x["opinionId"].startswith("V51-5")])
        self.assertEqual([x["kind"] for x in f[-2:]], ["不规范", "不规范"])

    def test_summary_from_core_only(self):
        self.assertNotIn("报告总结论", contract.EXAMPLES["框架"])
        self.assertNotIn("报告总结论", contract.PROMPTS["框架"])
        c = Mock()
        audit, _ = simulate(c)
        for i in (1, 2):
            original = c.wire["结论", i]["报告总结论"]
            self.assertEqual(original["报告编号"], f"BG-{i}")
            self.assertEqual(original, audit["reportSummaries"][i-1])
            self.assertEqual(original, audit["sectionOutputs"][f"核心-{i}"]["报告总结论"][0])
        c = Mock(fail={("核心", 1)})
        audit, _ = simulate(c)
        self.assertEqual(len(audit["reportSummaries"]), 1)
        self.assertEqual(c.wire["结论", 1]["报告总结论"]["报告编号"], "BG-2")
        self.assertNotIn(("结论", 2), c.wire)
        self.assertTrue(any("总结论提取未取得" in str(e) for e in audit["errors"]))

    def test_conclusion_fixed_schema_and_scope(self):
        stage = dict(studio.initial()["结论"].model_dump(), role="结论", supportsThinking=True)
        schema = wire.packet(stage, {}, {}, {})[0]["response_format"]["json_schema"]["schema"]
        self.assertEqual(schema["required"], ["存在问题", "审查意见", "问题类别"])
        self.assertEqual(schema["properties"]["问题类别"]["enum"], ["不规范", "其他", ""])
        self.assertEqual(schema["properties"]["存在问题"]["type"], "boolean")
        self.assertEqual(schema["properties"]["审查意见"]["type"], "string")
        self.assertFalse(schema["additionalProperties"])
        c = Mock()
        audit, cards = simulate(c)
        for i in (1, 2):
            body = c.wire["结论", i]
            self.assertEqual(set(body), {"报告总结论", "逐项审查", "已发现问题"})
            row, = body["逐项审查"]
            self.assertEqual(row["明确不符合事实"][0]["位置"], f"{i}.2")
            self.assertEqual(set(row), {"检测项目", "报告实测值", "明确不符合事实"})
            self.assertEqual(body["已发现问题"], [dict(
                编号=f"V51-4-{i:03}", 检测项目="强度", 问题描述="实测4低于5却判合格。")])
        self.assertEqual(sorted(x["sourceBatch"] for x in cards if x["opinionId"].startswith("V51-5-")), [1, 2])

    def test_conclusion_false_and_invalid_are_distinct(self):
        class Trial(Mock):
            async def call(self, role, data, labels, batch):
                reply, partial = await super().call(role, data, labels, batch)
                if role == "结论":
                    reply = self.responses[batch - 1]
                return reply, partial

        good = {"存在问题": False, "问题类别": "", "审查意见": "未发现明显问题。"}
        for bad in ({"存在问题": "false", "审查意见": "原答"}, {"存在问题": True, "审查意见": " "},
                    {"审查意见": "缺字段"}, {"结论说明": "旧格式"}):
            c = Trial(responses=[good, bad])
            audit, cards = simulate(c)
            self.assertEqual(audit["sectionOutputs"]["结论-2"], bad)
            self.assertTrue(any(x["stage"] == "结论" and x["batch"] == 2 for x in audit["errors"]))
            self.assertEqual([x["类型"] for x in audit["conclusions"]], ["结论说明"])
            self.assertFalse(any(x["编号"].startswith("V51-5-") for x in c.wire["分级", 1]["问题"]))

    def test_tail_parallel_and_direct_classification(self):
        class Parallel(Mock):
            async def call(self, role, data, labels, batch):
                if role in self.gates:
                    self.gates[role].set()
                    await asyncio.wait_for(self.gates["结论" if role == "分级" else "分级"].wait(), 1)
                reply, partial = await super().call(role, data, labels, batch)
                if role == "结论":
                    reply["问题类别"] = "其他"
                return reply, partial
        c = Parallel(gates={role: asyncio.Event() for role in ("分级", "结论")})
        audit, cards = simulate(c)
        self.assertEqual([card["kind"] for card in cards[-2:]], ["其他", "其他"])
        self.assertEqual(len(c.wire["分级", 1]["问题"]), 6)
        self.assertEqual(len(audit["conclusions"]), 2)
        stages = [dict(role=r, batches=[dict(seconds=s)]) for r,s in (("核心", 2), ("结论", 5), ("分级", 3))]
        self.assertEqual(wire.wall_seconds(stages, 2), 7)
        self.assertEqual(wire.wall_seconds(stages, 1), 10)

    def test_only_conclusion_and_invalid_grade(self):
        class Solo(Mock):
            async def call(self, role, data, labels, batch):
                reply, partial = await super().call(role, data, labels, batch)
                if role in ("通用", "技术", "核心"):
                    if role == "核心":
                        reply["问题"] = []
                    else:
                        reply = blank(role)
                if role == "结论":
                    reply["问题类别"] = self.kind
                return reply, partial
        for kind in ("其他", "虚假", ""):
            c = Solo(kind=kind)
            audit, cards = simulate(c)
            self.assertNotIn(("分级", 1), c.wire)
            self.assertFalse(audit["classificationRequested"])
            self.assertEqual(audit["classificationFallback"], kind != "其他")
            self.assertEqual([x["kind"] for x in cards], ["其他" if kind=="其他" else "未分类"]*2)

    def test_partial(self):
        c=Mock(fail={("技术",1),("结论",2),("分级",1)})
        a,f=simulate(c)
        self.assertTrue(all(x["kind"]=="未分类" for x in f[:-1]))
        self.assertEqual(f[-1]["kind"], "不规范")
        self.assertEqual(len(f),6)
        self.assertFalse(c.wire["核心",1]["核算结果"])
        self.assertTrue(c.wire["核心",2]["核算结果"])
        self.assertEqual(len(a["conclusions"]),1)

    def test_bad_relation(self):
        c=Mock()
        for r in c.frame["记录试验参数"]:
            r["报告关系"][0]["适用项目"]=["bad"]
        c.frame["记录试验参数"][1]["报告关系"][0]["适用项目"].append("P")
        a,f=simulate(c)
        self.assertFalse(c.wire["核心",1]["核算结果"])
        self.assertTrue(c.wire["核心",2]["核算结果"])
        self.assertEqual(len(f),8)
        self.assertTrue(a["modelRouting"]["notes"] or a["sections"][1]["gaps"])

    def test_assembly_failure(self):
        for target, name in [(rev.sources,"search_items"),(rev.model_dispatch,"payload"),(rev,"record_result")]:
            fn=getattr(target,name)
            n=[0]
            def broken(*args):
                n[0]+=1
                if n[0]==1:
                    raise ValueError()
                return fn(*args)
            with patch.object(target,name,side_effect=broken):
                c=Mock()
                a,f=simulate(c)
                self.assertEqual(len(f),8)
                self.assertTrue(c.wire["核心",2]["核算结果"])

    def test_timeout(self):
        def slow(*args):
            time.sleep(.04)
            return [],[],[]
        with patch.object(rev,"MATERIAL_SECONDS",.005), patch.object(rev,"CATALOG_SECONDS",.005):
            a,f=simulate(Mock(),slow,slow)
            self.assertEqual(len(f),8)
            self.assertTrue(all(x["缺口"] for x in a["sources"]))

    def test_cancel(self):
        for ex in [asyncio.CancelledError,SourceChanged,type("Stopped",(Exception,),{})]:
            with self.assertRaises(ex):
                simulate(Mock(fail={("技术",1)},exc=ex))

    def test_scope(self):
        c=Mock()
        c.c.runtime["generalOnly"]=True
        a,f=simulate(c)
        self.assertEqual(list(c.wire),[("通用",1),("分级",1)])
        for name in ("记录组","报告组"):
            c=Mock()
            c.frame["文书身份"]=[x for x in c.frame["文书身份"] if x["审查归属"][0]["角色"]==name[:-1]]
            if name=="报告组":
                c.frame["记录试验参数"]=[]
            else:
                c.frame["报告核心数据"]=[]
            a,f=simulate(c)
            self.assertIn(("技术" if name=="记录组" else "核心",1),c.wire)
            self.assertNotIn(("技术" if name=="报告组" else "核心",1),c.wire)


    def test_no_issues_no_grade(self):
        class Clean(Mock):
            async def call(self, role, data, labels, batch):
                ans, partial = await super().call(role,data,labels,batch)
                if role=="通用":
                    ans["问题"]=[]
                return ans,partial
        c=Clean()
        c.c.runtime["generalOnly"]=True
        a,f=simulate(c)
        self.assertEqual(list(c.wire),[("通用",1)])
        self.assertEqual(f,[])

    def test_no_conclusion_or_out_of_scope_fact(self):
        class Originals(Mock):
            async def call(self, role, data, labels, batch):
                reply, partial = await super().call(role, data, labels, batch)
                if role == "核心":
                    rows = reply["报告总结论"]
                    if batch == 1:
                        rows[0].update(报告总结论原文="", 结论附注及限定条件="未填写")
                    else:
                        rows.append(dict(rows[0], 报告总结论原文="限于送检样品"))
                return reply, partial
        c = Originals()
        c.frame["报告核心数据"][1]["样品名称"]="其他样品"
        a,f=simulate(c,lambda *_:([],[],[]),lambda *_:([],[],[]))
        self.assertEqual(c.wire["结论",1]["报告总结论"]["报告总结论原文"],"")
        self.assertEqual(c.wire["结论",1]["报告总结论"]["结论附注及限定条件"], "未填写")
        self.assertEqual(c.wire["结论",2]["报告总结论"], a["reportSummaries"][1:])
        self.assertEqual(len(a["reportSummaries"]), 3)
        self.assertEqual(len(c.wire["结论",2]["逐项审查"][0]["明确不符合事实"]),1)

    def test_missing_page(self):
        c=Mock()
        c.plan["estimate"]["unreadable"]=["1.1 转图失败"]
        c.plan["estimate"]["imageScopes"]["通用"].remove("1.1")
        a,f=simulate(c)
        self.assertEqual(a["未取到页"][0]["页"],"1.1")
        self.assertTrue(all("1.1" not in r["images"] for r in c.requests))
        self.assertIn(("核心",1), c.wire)
        self.assertIn(("技术",1), c.wire)

    def test_program_check_never_creates_issue(self):
        c=Mock()
        simulate(c,lambda *_:([],[dict(问题描述="试验时尚未实施",原件位置=["2.2"])],[]))
        for i in (1,2):
            matches=[x for x in c.wire["结论",i]["已发现问题"] if x["问题描述"]=="试验时尚未实施"]
            self.assertEqual(len(matches),0)

    def test_timeout_cannot_change_sent_data(self):
        def partial():
            rev.sources.checkpoint.get()((["已取证"], [], []))
            time.sleep(.08)
            return ["迟到"], [], []
        rows, _, gaps=asyncio.run(rev.lookup(.03,partial))
        self.assertEqual(rows,["已取证"])
        self.assertIn("超时",gaps[0])
