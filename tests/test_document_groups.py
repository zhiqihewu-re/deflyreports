"""Exercise current receipts through the actual review and transport pipeline."""
from copy import deepcopy
import unittest

from backend import v5_contract as contract, studio, v5_transport, document_groups
from test_ab_flow import Mock, simulate, empty


def grouped():
    frame = empty(contract.EXAMPLES["框架"])
    def ref(key):
        return dict(文书ID=key, 提供内容="测量依据", 使用对象="主项目", 依据页=["2.1"])
    for key, page in zip("ABCR", ("1.1", "1.2", "2.1", "2.2")):
        frame["文书身份"].append(dict(
            文书ID=key, 文书名称="原件"+key, 文书类型="报告" if key=="R" else "记录",
            文书编号="同一编号", 组成页=[dict(页ID=page, 内容范围="")],
            对象标识=[dict(标识名称="编号", 标识原文="x", 来源页=page)]))
        if key != "R":
            frame["记录试验参数"].append(dict(
                文书ID=key, 样品名称="样品", 规格型号="I", 等级="", 材料特征="", 试验项目=[]))
    frame["记录审查组"] = [
        dict(记录组="J", 主审文书=["A","B"], 参考文书=[ref("C")], 组合说明="同一试验"),
        dict(记录组="K", 主审文书=["C"], 参考文书=[], 组合说明="独立试验")]
    frame["报告审查组"] = [dict(报告组="Z", 主审文书=["R"], 参考文书=[ref("C")],
        关联记录=[dict(文书ID=k,用途="支撑记录" if k=="C" else "直接记录",
                       对应范围="对象", 说明="用途", 依据页=[page])
                  for k,page in zip("ABC",["1.1","1.2","2.1"])])]
    frame["报告核心数据"] = [dict(empty(contract.REPORT),报告组="Z")]
    return frame


class Joint(Mock):
    async def call(self, role, data, labels, batch):
        reply, partial = await super().call(role, data, labels, batch)
        if role == "技术":
            sample = reply["核算结果"][0]
            reply["核算结果"] = [dict(sample,来源文书ID=x,记录表原值=x)
                                   for x in ("AB" if batch==1 else "C")]
        return reply, partial


class DocumentGroups(unittest.TestCase):
    def test_dynamic_demands_and_source_references(self):
        class Selection(Joint):
            async def call(self, role, data, labels, batch):
                reply, partial = await super().call(role, data, labels, batch)
                if role == "技术":
                    for row in reply["核算结果"]:
                        row["复算结果"] = row["来源文书ID"] + " 2.500 %"
                if role == "核心":
                    direct = data["技术复算结果"]
                    extra = data["支撑资料"][0]["技术复算结果"]
                    reply["逐项审查"][0]["复算引用"] = [
                        extra[0]["复算引用"], direct[1]["复算引用"]]
                return reply, partial

        frame = grouped()
        demand = [dict(核算项目="任意派生量 α(0.2%)", 对象及条件="甲、乙", 单位="％")]
        frame["记录试验参数"][0]["独立核算需求"] = demand
        c = Selection(frame=frame)
        audit, _ = simulate(c)
        self.assertEqual(c.wire["技术", 1]["记录试验参数"][0]["独立核算需求"], demand)
        self.assertNotIn("独立核算需求", c.wire["技术", 2]["记录试验参数"][0])
        self.assertNotIn("复算结果", audit["sectionOutputs"]["核心-1"]["逐项审查"][0])
        self.assertEqual(audit["coreRows"][0]["复算结果"], "C 2.500 %\nB 2.500 %")
        self.assertEqual(document_groups.resolve_calculations(
            dict(复算引用=["无此行"], 复算结果="99"), {}), "")

    def test_product_evidence_is_shared_without_report_answers(self):
        source = dict(标准号="X", 原文片段=[dict(出处="规范表", 原文="多项规定值")])
        def lookup(items, lane):
            return ([dict(source, 检索依据="报告实测值")] if lane == "B" else []), [], []
        c = Joint(frame=grouped())
        simulate(c, retrieve=lookup)
        for batch in (1, 2):
            self.assertEqual(c.wire["技术", batch]["产品规范"], [source])
            self.assertNotIn("报告实测值", str(c.wire["技术", batch]))

    def test_complete_transfer(self):
        frame = grouped()
        original = deepcopy(frame)
        c = Joint(frame=frame)
        audit, _ = simulate(c)
        self.assertEqual(audit["sectionOutputs"]["框架-1"],original)
        self.assertEqual(audit["modelRouting"]["notes"],[])
        images = {(x["role"],x["batch"]):x["images"] for x in c.requests}
        self.assertEqual(images["技术",1],["1.1","1.2","2.1"])
        self.assertEqual(images["技术",2],["2.1"])
        self.assertEqual(images["核心",1],["2.2","2.1","1.1","1.2"])
        self.assertEqual(images["结论",1],[])
        self.assertEqual([x["文书ID"] for x in c.wire["技术",1]["记录试验参数"]],["A","B"])
        core = c.wire["核心",1]
        self.assertEqual([(x["来源文书ID"],x["来源页"]) for x in core["核算结果"]],
                         [("A",["1.1"]),("B",["1.2"])])
        self.assertEqual(core["支撑资料"][0]["核算结果"][0]["记录表原值"],"C")
        self.assertNotIn("审查资料",c.wire["结论",1])
        for role in ("技术","核心"):
            stage = dict(studio.initial()[role].model_dump(),role=role,supportsThinking=True)
            body,_ = v5_transport.packet(stage,c.wire[role,1],{}, {})
            self.assertIn("审查资料",body["messages"][1]["content"][0]["text"])

    def test_uncertain_and_no_recursive_references(self):
        frame=grouped()
        frame["报告审查组"][0]["关联记录"].pop()
        frame["未确认关联"]=[dict(文书ID="C",可能关联文书=["R"],关系线索="线索",
                                    依据页=["2.1"],未确认原因="待核对")]
        frame["记录试验参数"].pop()
        c=Joint(frame=frame)
        simulate(c)
        packet=c.wire["核心",1]["用途未确定的关联资料"][0]
        self.assertEqual(packet["未确认说明"],frame["未确认关联"])
        self.assertEqual(packet["核算结果"][0]["来源文书ID"],"C")
        self.assertEqual(c.wire["技术",2]["审查资料"]["参考文书"],[])

    def test_authorized_pages_only(self):
        frame=grouped()
        old,groups=document_groups.project_frame(frame,{"1.1","1.2","2.2"})
        self.assertNotIn("2.1",groups)
        self.assertEqual(old["记录试验参数"][-1]["所属页"],[])
        self.assertNotEqual(groups["1.1"],groups["1.2"])
