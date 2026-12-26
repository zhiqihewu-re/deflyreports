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


class Transfer(unittest.TestCase):
    def test_relabel_and_mixed(self):
        for name in ("任务", "委托", "证明", "附录", "仪器记录", "报告"):
            audit, docs = assemble(name=name)
            self.assertEqual(audit["modelRouting"]["records"][0]["pages"], ["1.1", "1.2"])
            self.assertEqual([d["pages"] for d in docs], [["2.1"], ["2.2"]])
        audit, docs = assemble(mixed=True)
        self.assertEqual(audit["modelRouting"]["records"][0]["pages"], ["1.1"])
        self.assertEqual(docs[0]["pages"], ["2.1"])
        self.assertTrue(audit["modelRouting"]["notes"])

    def test_unknown_and_multiple_declarations(self):
        audit, docs = assemble(relation(["P"], note="一"), relation(["P"], note="二"),
                               relation(["Q"], purpose="未确认"), relation(["全组"], "S"))
        a, b = docs
        data, links = model_dispatch.payload(audit, a)
        self.assertEqual(links["uncertain"], [1])
        self.assertEqual([r["说明"] for r in data["关联说明"]], ["一", "二", ""])
        self.assertEqual(len(data["核算结果"]), 2)
        self.assertEqual(data["核算结果"][0]["关系序号"], [1, 2])
        self.assertEqual(len(data["用途未确定的关联资料"][0]["核算结果"]), 1)
        self.assertEqual(data["核算结果"][1]["结果条件"][0]["原文"], "初次")
        self.assertEqual(data["核算结果"][1]["核算说明"], "说明")
        self.assertEqual(len(model_dispatch.payload(audit, b)[0]["核算结果"]), 4)
        self.assertFalse(conclusion_scope.includes(a, (1, "")))
        self.assertTrue(conclusion_scope.includes(b, (1, "")))
        self.assertFalse(conclusion_scope.includes(b, (2, "P")))

    def test_no_implicit_whole_and_partial_ids(self):
        for ids in ([], [""], ["[]"], ["未确认"], ["全组", "Q"], ["P", "未确认"]):
            audit, docs = assemble(relation(ids))
            data, _ = model_dispatch.payload(audit, docs[0])
            self.assertFalse(data["核算结果"])
            self.assertEqual(data["关联说明"][0]["适用项目"], ids)
        audit, docs = assemble(relation(["bad", "Q"]))
        data, _ = model_dispatch.payload(audit, docs[0])
        self.assertEqual([r["项目ID"] for r in data["核算结果"]], ["Q"])

    def test_explicit_address_and_no_prose(self):
        _, docs = assemble()
        for pages, expected in [(["全卷"], {1, 2}), (["2.2"], {2}), (["2.1", "2.2"], {1, 2}),
                                (["1.1"], set()), ([], set()), (["全卷", "2.1"], set())]:
            card = dict(关联报告页=pages, 原件位置=["2.1"], 问题说明="2.2")
            self.assertEqual(conclusion_scope.reports(card, docs), expected)
        self.assertEqual(conclusion_scope.reports(dict(原件位置=["2.2"]), docs), set())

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
