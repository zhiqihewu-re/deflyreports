"""Transport invariants with synthetic pages, independent of document terminology."""
import unittest
from copy import deepcopy

from backend import conclusion_scope, model_dispatch
from backend.v5_receipts import record_result


def page(p, role, key, title):
    return dict(页ID=p, 文书类型=title, 文书名称=title,
                审查归属=[dict(角色=role, 组号=key)])


def relation(ids, target="R", purpose="直接记录", note=""):
    return dict(报告组=target, 用途=purpose, 适用项目=ids, 说明=note, 依据页=["1.1"])


def assemble(*links, name="文书", mixed=False):
    rows = [page("1.2", "记录", "A", name), page("1.1", "记录", "A", name),
            page("2.1", "报告", "R", name), page("2.2", "报告", "S", name)]
    if mixed:
        rows[0]["审查归属"].append(dict(角色="报告", 组号="R"))
    frame = dict(文书身份=rows, 报告核心数据=[], 报告总结论=[],
                 记录试验参数=[dict(记录组="A", 所属页=["1.1", "1.2"], 报告关系=list(links),
                                试验项目=[dict(项目ID="P"), dict(项目ID="Q")])])
    plan = model_dispatch.ledger()
    before = deepcopy(frame)
    pages = dict.fromkeys(["1.1", "1.2", "2.1", "2.2"], "待确认")
    _, docs, _ = model_dispatch.assemble(frame, plan, pages)
    assert frame == before
    sent = plan["records"][0]["pages"]
    results = [dict(组=1, 项目ID=k, 试验项目="参数", 记录表原值="1.00",
                    结果条件=[dict(条件名称="阶段", 原文="初次", 单位="")], 核算说明="说明")
               for k in ("P", "P", "Q", "")]
    audit = dict(modelRouting=plan, modelResults=results, requestStates=[
        dict(role="技术", batch=1, state="已返回", images=sent)])
    return audit, docs


class JointSourceTransfer(unittest.TestCase):
    """All three documents share one record call, sample, project and serial."""

    def setUp(self):
        declarations = {
            "A": [("R", "直接记录")],
            "B": [("R", "直接记录"), ("S", "支撑记录")],
            "C": [("S", "直接记录")],
        }
        identities = [page("1.1", "报告", "R", ""), page("1.2", "报告", "S", ""),
                      page("1.3", "报告", "T", ""), page("3.1", "其他", "", "参考")]
        records, results = [], []
        for n, (doc, links) in enumerate(declarations.items(), 1):
            p = f"2.{n}"
            identities.append(page(p, "记录", "J", "重复表名"))
            records.append(dict(
                记录组="J", 文书ID=doc, 所属页=[p], 文书编号="重复编号", 样品名称="试样",
                规格型号="规格" + doc, 等级="等级" + doc, 材料特征="材料" + doc,
                对象标识=[dict(标识名称="试件", 标识原文=str(n), 来源页=p)],
                试验项目=[dict(项目ID="X")],
                报告关系=[dict(报告组=k, 来源文书ID=doc, 用途=u, 说明="用途", 依据页=[p])
                      for k, u in links],
            ))
            results.append(dict(组=1, 来源文书ID=doc, 项目ID="X", 记录表原值="1.0",
                                原件位置=p + " 原文", 来源页=["2.1", "2.2", "2.3", "3.1"]))
        plan = model_dispatch.ledger()
        _, self.docs, _ = model_dispatch.assemble(
            dict(文书身份=identities, 报告核心数据=[], 记录试验参数=records),
            plan, {r["页ID"]: "" for r in identities})
        rec, = plan["records"]
        rec["referencePages"] = ["3.1"]
        self.audit = dict(modelRouting=plan, modelResults=results, requestStates=[
            dict(role="技术", batch=1, state="已返回", images=rec["pages"] + rec["referencePages"])])

    def test_joint_read_keeps_each_origin_and_its_own_targets(self):
        before = deepcopy(self.audit)
        params = self.audit["modelRouting"]["records"][0]["params"]
        self.assertEqual([x["文书ID"] for x in params], ["A", "B", "C"])
        first, second, other = self.docs
        data, links = model_dispatch.payload(self.audit, first)
        self.assertEqual(links, dict(direct=[1], support=[], uncertain=[]))
        self.assertEqual([(x["来源文书ID"], x["来源页"], x["原件位置"]) for x in data["核算结果"]],
                         [("A", ["2.1"], "2.1 原文"), ("B", ["2.2"], "2.2 原文")])
        for n, link in enumerate(data["关联说明"]):
            info, = link["记录信息"]
            self.assertEqual(info["文书编号"], "重复编号")
            self.assertEqual(info["文书ID"], link["来源文书ID"])
            self.assertEqual(info["对象标识"], params[n]["对象标识"])
            self.assertEqual(info["规格型号"], "规格" + info["文书ID"])
            self.assertEqual(info["等级"], "等级" + info["文书ID"])
            self.assertEqual(info["材料特征"], "材料" + info["文书ID"])
        data, links = model_dispatch.payload(self.audit, second)
        self.assertEqual(links, dict(direct=[1], support=[1], uncertain=[]))
        self.assertEqual([x["来源文书ID"] for x in data["核算结果"]], ["C"])
        support, = data["支撑资料"]
        self.assertEqual(support["来源页"], ["2.2"])
        self.assertEqual([x["来源文书ID"] for x in support["核算结果"]], ["B"])
        self.assertEqual(model_dispatch.payload(self.audit, other)[0], {"核算结果": []})
        self.assertEqual(self.audit, before)

    def test_unresolved_rows_keep_original_data_without_assigning_an_origin(self):
        rows = [dict(组=1, 来源文书ID=k, 记录表原值="相同", 原件位置="原文") for k in ("", "?", "?")]
        self.audit["modelResults"] = rows
        for doc in self.docs[:2]:
            data, links = model_dispatch.payload(self.audit, doc)
            self.assertEqual(links, dict(direct=[], support=[], uncertain=[1]))
            packet, = data["用途未确定的关联资料"]
            self.assertEqual(packet["来源页"], ["2.1", "2.2", "2.3"])
            self.assertEqual([r["来源文书ID"] for r in packet["核算结果"]], ["", "?", "?"])
            self.assertTrue(all(r["原件位置"] == "原文" for r in packet["核算结果"]))
        self.assertEqual(model_dispatch.payload(self.audit, self.docs[2])[0], {"核算结果": []})

    def test_known_but_unaddressed_document_not_lost_in_joint_group(self):
        plan = self.audit["modelRouting"]
        rec, = plan["records"]
        # One source with no destination, alongside explicitly addressed documents.
        rec["params"].append(dict(文书ID="X", 所属页=["2.1"], 试验项目=[]))
        self.audit["modelResults"].append(dict(组=1, 来源文书ID="X", 记录表原值="0"))
        for doc in self.docs:
            data, _ = model_dispatch.payload(self.audit, doc)
            packet, = data["用途未确定的关联资料"]
            self.assertEqual(packet["来源页"], ["2.1"])
            self.assertEqual(packet["来源文书ID"], "X")
            self.assertEqual(packet["核算结果"][0]["记录表原值"], "0")
            self.assertEqual(packet["报告关系"], [])

    def test_reference_alone_cannot_become_a_primary_source(self):
        self.audit["requestStates"][0]["images"] = ["3.1"]
        data, links = model_dispatch.payload(self.audit, self.docs[0])
        self.assertEqual(data["核算结果"], [])
        self.assertEqual(links, dict(direct=[], support=[], uncertain=[]))


class Transfer(unittest.TestCase):
    def test_empty_assignment_keeps_page_only_for_lookup(self):
        row = dict(页ID="3.1", 文书类型="附页", 审查归属=[])
        owners = model_dispatch.ownership([row], ["3.1"], self.fail)
        self.assertEqual(owners, {"3.1": ("页", "3.1")})
        frame = dict(文书身份=[row], 报告核心数据=[], 记录试验参数=[])
        plan = model_dispatch.ledger()
        roles, docs, _ = model_dispatch.assemble(frame, plan, ["3.1"])
        self.assertEqual(roles[0]["状态"], "框架原答")
        self.assertEqual((docs, plan["records"]), ([], []))

    def test_relabel_and_mixed(self):
        for name in ("任务", "委托", "证明", "附录", "仪器记录", "报告"):
            audit, docs = assemble(name=name)
            self.assertEqual(audit["modelRouting"]["records"][0]["pages"], ["1.1", "1.2"])
            self.assertEqual([d["pages"] for d in docs], [["2.1"], ["2.2"]])
        audit, docs = assemble(mixed=True)
        self.assertEqual(audit["modelRouting"]["records"][0]["pages"], ["1.1", "1.2"])
        self.assertEqual(docs[0]["pages"], ["1.2", "2.1"])
        self.assertEqual(docs[1]["pages"], ["2.2"])

    def test_shared_page_is_sent_once_to_each_explicit_address(self):
        rows = [page("1.2", "记录", "T", "附页"), page("1.2", "报告", "R", "附页"),
                page("1.2", "报告", "R", "附页"), page("1.3", "报告", "R", "未选")]
        plan = model_dispatch.ledger()
        _, docs, batches = model_dispatch.assemble(
            dict(文书身份=rows, 报告核心数据=[], 记录试验参数=[]), plan, {"1.2": ""})
        self.assertEqual(plan["records"][0]["pages"], ["1.2"])
        self.assertEqual(docs[0]["pages"], ["1.2"])
        self.assertEqual(batches, {"1.2": "页1.2"})

    def test_unknown_and_multiple_declarations(self):
        audit, docs = assemble(relation(["P"], note="一"), relation(["P"], note="二"),
                               relation(["Q"], purpose="未确认"), relation(["全组"], "S"))
        a, b = docs
        data, links = model_dispatch.payload(audit, a)
        self.assertEqual(links["uncertain"], [1])
        self.assertEqual([r["说明"] for r in data["关联说明"]], ["一", "二", ""])
        self.assertEqual(len(data["核算结果"]), 2)
        self.assertEqual(data["核算结果"][0]["关系序号"], [1, 2])
        unknown = data["用途未确定的关联资料"][0]["核算结果"]
        self.assertEqual([(r["项目ID"], r["关系序号"]) for r in unknown], [("Q", [3]), ("", [])])
        self.assertEqual(data["核算结果"][1]["结果条件"][0]["原文"], "初次")
        self.assertEqual(data["核算结果"][1]["核算说明"], "说明")
        self.assertEqual(len(model_dispatch.payload(audit, b)[0]["核算结果"]), 4)
        self.assertFalse(conclusion_scope.includes(a, (1, "")))
        self.assertTrue(conclusion_scope.includes(b, (1, "")))
        self.assertFalse(conclusion_scope.includes(b, (2, "P")))

    def test_undetermined_support_is_transmitted_without_claiming_direct_evidence(self):
        for links in ([], [relation(["未确认"], purpose="支撑记录", note="原材料参数")],
                      [relation(["missing"])], [relation(["P"], target="unknown")]):
            audit, docs = assemble(*links)
            raw = deepcopy(audit["modelResults"])
            data, evidence = model_dispatch.payload(audit, docs[0])
            self.assertEqual(data["核算结果"], [])
            self.assertNotIn("支撑资料", data)
            packet, = data["用途未确定的关联资料"]
            self.assertEqual(packet["报告关系"], links)
            self.assertEqual(evidence["uncertain"], [1])
            self.assertEqual([r["项目ID"] for r in packet["核算结果"]], ["P", "P", "Q", ""])
            self.assertEqual(audit["modelResults"], raw)
            if links and links[0]["报告组"] == "R":
                self.assertNotIn("用途未确定的关联资料", model_dispatch.payload(audit, docs[1])[0])

    def test_record_address_is_independent_of_project_ids(self):
        rel = dict(报告组="R", 用途="支撑记录", 说明="仅用于原料复核", 依据页=["1.1"])
        audit, docs = assemble(rel)
        audit["modelResults"][-1]["项目ID"] = "新发现"
        one, links = model_dispatch.payload(audit, docs[0])
        self.assertEqual(one["核算结果"], [])
        self.assertEqual(links["support"], [1])
        rows = one["支撑资料"][0]["核算结果"]
        self.assertEqual([x["项目ID"] for x in rows], ["P", "P", "Q", "新发现"])
        self.assertEqual(one["关联说明"][0]["说明"], "仅用于原料复核")
        self.assertEqual(model_dispatch.payload(audit, docs[1])[0], {"核算结果": []})

    def test_no_implicit_whole_and_partial_ids(self):
        for ids in ([], [""], ["[]"], ["未确认"], ["全组", "Q"], ["P", "未确认"]):
            audit, docs = assemble(relation(ids))
            data, _ = model_dispatch.payload(audit, docs[0])
            self.assertFalse(data["核算结果"])
            self.assertEqual(data["关联说明"][0]["适用项目"], ids)
        audit, docs = assemble(relation(["bad", "Q"]))
        data, _ = model_dispatch.payload(audit, docs[0])
        self.assertEqual([r["项目ID"] for r in data["核算结果"]], ["Q"])

    def test_facts_and_original_values_are_not_validated(self):
        for raw in ("", "原件空白", "未取得", "不可辨认", "—", " 0.000 "):
            row = dict(记录表原值=raw)
            self.assertEqual(record_result(row), row)
        fact = dict(值来源="报告原值", 值="≥x")
        row = dict(报告实测值="y", 明确不符合事实=[fact, fact])
        facts = list(conclusion_scope.facts({"id": "R"}, [row], [], self.fail))
        self.assertEqual(len(facts), 2)
        self.assertEqual(facts[0]["值"], "≥x")
        self.assertEqual(facts[0]["对应审查行"]["报告实测值"], "y")
