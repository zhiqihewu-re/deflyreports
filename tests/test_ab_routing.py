"""Offline routing tests. No database, PDF renderer or HTTP client needed."""
import json
import unittest

from backend import model_dispatch as routing
from backend.v5_transport import packet


def page(p, role, r="", t="", title=""):
    return dict(页ID=p, 文书类型=role, 文书名称=title, 报告组=r, 记录组=t)


def relation(*ids, report="R", purpose="直接记录", note="直接对应"):
    return dict(报告组=report, 用途=purpose, 说明=note, 相关项目ID=list(ids), 依据页=["2.1"])


def record(*relations, group="T", pages=None):
    return dict(
        记录组=group, 所属页=pages or ["2.1"], 样品名称="试样", 记录文书="同名",
        试验项目=[dict(项目ID=k) for k in ("a", "b")],
        报告关系=list(relations), 未确认说明="仅用于追溯",
    )


def frame(*relations):
    return dict(
        文书身份=[page("1.1", "检测报告", "R"), page("1.2", "报告续页", "R"),
              page("2.1", "试验检测记录表", t="T"), page("3.1", "检验报告", "S")],
        报告核心数据=[], 报告总结论=[], 记录试验参数=[record(*relations)],
        规范信息=dict(试验日期=[], 规范号=[]),
    )


def route(f, declared=None):
    plan = routing.ledger()
    pages = {x["页ID"]: "待确认" for x in f["文书身份"]}
    pages.update(declared or {})
    roles, docs, batches = routing.assemble(f, plan, pages)
    json.dumps(plan)
    return plan, docs, batches


def result(k, pos="2.1", group=1):
    return dict(组=group, 项目ID=k, 试验项目="强度", 子项名称="抗折", 试件="甲",
                原件位置=pos, 记录表原值=None, 原值状态="原件空白", 测次="1", 龄期="3 d",
                条件="干燥", 复算结果="6 MPa", 核算说明="按原文转交")


def audit(plan, *results):
    return dict(modelRouting=plan, modelResults=list(results), requestStates=[
        dict(role="框架", batch=1, images=["1.1", "1.2", "2.1", "3.1"]),
        dict(role="技术", batch=1, state="已返回", images=["2.1"]),
    ])


class Routing(unittest.TestCase):
    def test_only_technical_findings_addressed_to_the_direct_item_reach_its_report(self):
        plan, docs, _ = route(frame(relation("a"), relation("b", purpose="支撑记录")))
        state = audit(plan)

        def finding(number, project, refs, batch=1):
            return dict(opinionId=number, original={"项目ID": project}, refs=refs,
                        sourceBatch=batch, detail="核查试验方法与报告项目是否对应")

        cards = [finding("A", "a", ["2.1"]), finding("B", "b", ["2.1"]),
                 finding("C", "a", ["1.2"]), finding("D", "a", []),
                 finding("E", "a", ["2.1"], 2), finding("F", "", ["2.1"])]
        evidence = routing.direct_issues(state, docs[0], cards)
        self.assertEqual([item["编号"] for item in evidence], ["A"])
        self.assertEqual(routing.direct_issues(state, docs[1], cards), [])
        for ref in ("1.1 试验", "DOC-Z 1.1 表内", "DOC-Z 2.1 测次"):
            with self.subTest(ref=ref):
                cards[3]["original"]["原件位置"] = [ref]
                self.assertEqual(routing.direct_issues(state, docs[0], [cards[3]]), [])
        state["requestStates"][1]["images"] = []
        self.assertEqual(routing.direct_issues(state, docs[0], cards), [])

    def test_document_prefix_requires_explicit_page_and_owner(self):
        issue = dict(原件位置=["REC-X 2.1 核算栏", "REC-X 2.2 续表"])
        self.assertEqual(routing._qualified_refs(issue, "REC-X"), ["2.1", "2.2"])
        self.assertFalse(routing._qualified_refs(issue, "REC"))
        self.assertFalse(routing._qualified_refs(issue, ""))
        issue["原件位置"].append("OTHER 2.1")
        self.assertFalse(routing._qualified_refs(issue, "REC-X"))

    def test_technical_links_require_a_cited_result_from_same_record_group_and_project(self):
        state = dict(modelRouting={"records": [{"id": "G1"}, {"id": "G2"}]})
        cards = [dict(opinionId="K", sourceBatch=1, original={"项目ID": "p"}, refs=[])]
        data = dict(技术复算结果=[
            dict(记录组=group, 项目ID=project, 来源页=pages, 复算引用=ref)
            for ref, group, project, pages in [
                ("C1", "G1", "p", ["2.1"]), ("C2", "G1", "p", ["2.2"]),
                ("C3", "G2", "p", ["2.1"]), ("C4", "G1", "other", ["2.1"]),
            ]
        ])
        links = routing.calculation_issues(state, cards, [{"编号": "K", "来源页": ["2.1"]}], data)
        self.assertEqual({key: value for key, value in links.items() if value}, {"C1": ["K"]})
        self.assertEqual(routing.calculation_issues(state, cards, [], data), {})

    def test_position_prose(self):
        self.assertFalse(routing.outside("页ID 1.2，实测 5.5 MPa", ["1.2"]))
        self.assertTrue(routing.outside("记录1.2 / 2.1：实测", ["1.2"]))
        self.assertTrue(routing.outside("原始记录（页ID：2.1）", ["1.2"]))

    def test_independent_and_invalid_evidence(self):
        f = frame(dict(relation(), 依据页=[]), dict(relation(), 依据页=["4.1"]))
        f["文书身份"].append(page("4.1", "记录", t="U"))
        plan, docs, _ = route(f)
        self.assertEqual(len(docs[0]["routes"]), 2)
        self.assertEqual(plan["records"][0]["pages"], ["2.1"])
        self.assertEqual(docs[0]["pages"], ["1.1", "1.2"])

    def test_duplicate_project_ids_are_not_routed_by_subset(self):
        f = frame(relation("a", "b"))
        f["记录试验参数"][0]["试验项目"].append(dict(项目ID="a"))
        plan, docs, _ = route(f)
        data, _ = routing.payload(audit(plan, result("a"), result("b")), docs[0])
        self.assertEqual([r["项目ID"] for r in data["核算结果"]], ["b"])
        self.assertEqual(docs[0]["issueKeys"], {(1, "b")})

    def test_page_exclusion_survives_parameters(self):
        f = frame()
        f["文书身份"] += [
            page("2.1", "原始记录", "R", "T"),
            page("2.2", "委托单", "R"), page("2.3", "任务单", t="T"),
            page("2.4", "报告和记录混页", "R", "T"), page("2.5", "记录", t="T"),
            page("2.5", "报告", "R"), page("2.6", "附件", t="T", title="仪器打印件"),
            page("2.7", "附件", "R"), page("2.8", "报告", "R"),
            page("2.9", "记录", t="T"), page("2.9", "记录", t="U"),
        ]
        f["记录试验参数"][0]["所属页"] = [f"2.{i}" for i in range(1, 10)] + ["1.1"]
        plan, docs, batches = route(f, {"2.8": "任务", "2.6": "附件"})
        self.assertEqual([d["pages"] for d in docs], [["1.1", "1.2", "2.2", "2.7", "2.8"], ["3.1"]])
        self.assertEqual([r["pages"] for r in plan["records"]], [["2.3", "2.6"]])
        self.assertEqual(batches["2.5"], "页2.5")
        params = plan["records"][0]["params"]
        self.assertEqual(params[0]["所属页"], f["记录试验参数"][0]["所属页"])
        for key in ("报告关系", "未确认说明", "报告组"):
            self.assertNotIn(key, params[0])
        self.assertTrue(plan["notes"])

    def test_same_name_separate_reports_and_reference_filter(self):
        f = frame()
        f["报告核心数据"] = [dict(报告组="R", 报告编号="同名",
                                 检测项目=[dict(来源页=p) for p in ["1.2", "3.1", "2.1"]])]
        f["报告总结论"] = [dict(报告组="R", 原件位置="页ID 3.1 结论"),
                         dict(报告组="S", 原件位置="3.1 结论")]
        f["规范信息"]["规范号"] = [dict(规范编号="X", 题名="甲", 引用原文="原文",
                                       栏位="依据", 用途="检测", 来源页=["1.1", "9.2"])]
        f["规范信息"]["试验日期"] = [dict(适用范围="抗折", 起止日期原文="区间", 来源页="1.1")]
        plan = routing.ledger()
        _, docs, _ = routing.assemble(f, plan, {"1.1", "1.2", "2.1", "3.1"})
        self.assertEqual(docs[0]["core"][0]["检测项目"], f["报告核心数据"][0]["检测项目"])
        # Legacy frame summaries cannot supply the current conclusion request.
        self.assertEqual([d["summary"] for d in docs], [[], []])
        self.assertEqual(f["规范信息"]["规范号"][0]["来源页"], ["1.1", "9.2"])
        self.assertEqual(f["规范信息"]["规范号"][0]["题名"], "甲")
        self.assertEqual(f["规范信息"]["试验日期"][0]["适用范围"], "抗折")

    def test_partial_routing_preserves_identical_specimens(self):
        plan, docs, _ = route(frame(relation("bad", "a"), relation("a"),
                                    relation("b", purpose="支撑记录", note="提供计算参数")))
        a = audit(plan, result("a"), result("a"), result("b"), result("bad"),
                  result("a", "页ID 1.1"), result("a", "3.1 栏位"))
        data, links = routing.payload(a, docs[0])
        self.assertEqual(links, dict(direct=[1], support=[1], uncertain=[1]))
        extra, = data["用途未确定的关联资料"][0]["核算结果"]
        self.assertEqual(extra["项目ID"], "bad")
        self.assertEqual(extra["关系序号"], [])
        self.assertEqual([r["项目ID"] for r in data["核算结果"]], ["a", "a", "a", "a"])
        self.assertEqual(data["关联说明"][2]["说明"], "提供计算参数")
        self.assertEqual(data["支撑资料"][0]["核算结果"][0]["项目ID"], "b")
        self.assertEqual(docs[0]["issueKeys"], {(1, "a"), (1, "b")})
        self.assertFalse(docs[1]["issueKeys"])
        self.assertTrue(any("bad" in n["reason"] for n in plan["notes"]))
        row = data["核算结果"][0]
        self.assertEqual(row["核算说明"], "按原文转交")
        for key in ("试件", "龄期", "测次", "条件", "原件位置", "原值状态"):
            self.assertEqual(row[key], result("a")[key])
        self.assertEqual(row["记录组"], "T")
        self.assertIsNone(row["记录表原值"])

    def test_bad_routes_cannot_promote_to_whole(self):
        f = frame(relation("x"), relation(""), relation("a", report="不存在"),
                  relation("b", purpose="支撑记录", note=""), None,
                  dict(relation(), 相关项目ID=None), dict(relation("p"), 依据页=["3.1"]))
        plan, docs, _ = route(f)
        self.assertEqual(len(plan["records"]), 1)
        self.assertEqual(len(docs), 2)
        self.assertTrue(docs[0]["routes"])
        self.assertEqual(docs[0]["issueKeys"], {(1, "b")})
        self.assertFalse(routing.payload(audit(plan, result("a")), docs[0])[0]["核算结果"])

    def test_whole_only_when_explicit_and_sent(self):
        plan, docs, _ = route(frame(relation()))
        a = audit(plan, result(""), result("b"))
        self.assertEqual(len(routing.payload(a, docs[0])[0]["核算结果"]), 2)
        for sent in ([], ["1.1"], ["2.1", "3.1"]):
            a["requestStates"][1]["images"] = sent
            self.assertFalse(routing.payload(a, docs[0])[0]["核算结果"])

    def test_same_ids_in_other_record_do_not_cross(self):
        f = frame(relation("a"))
        f["文书身份"].append(page("4.1", "原始记录", t="U"))
        f["记录试验参数"].append(record(
            dict(relation("a", report="S"), 依据页=["4.1"]), group="U", pages=["4.1"]
        ))
        plan, docs, _ = route(f)
        a = audit(plan, result("a"), result("a", "4.1", 2))
        a["requestStates"][0]["images"].append("4.1")
        a["requestStates"].append(dict(role="技术", batch=2, sentAt=1, images=["4.1"]))
        for d, record_id in zip(docs, ["T", "U"]):
            data, _ = routing.payload(a, d)
            self.assertEqual([r["记录组"] for r in data["核算结果"]], [record_id])

    def test_packet_boundary(self):
        plan, docs, _ = route(frame(relation("a")))
        data, _ = routing.payload(audit(plan, result("a")), docs[0])
        for role, group, payload in [
            ("技术", plan["records"][0], dict(记录试验参数=plan["records"][0]["params"])),
            ("核心", docs[0], data),
        ]:
            labels = dict.fromkeys(group["pages"], "")
            body, _ = packet(dict(role=role, model="fixture", imagePatch=32),
                             payload, labels, dict.fromkeys(labels, (512, 512)),
                             {p: "fixture-" + p for p in labels})
            parts = body["messages"][1]["content"]
            urls = [p["image_url"]["url"] for p in parts if p["type"] == "image_url"]
            self.assertEqual(urls, ["fixture-2.1"] if role == "技术"
                             else ["fixture-1.1", "fixture-1.2"])
            self.assertNotIn("未确认说明", parts[0]["text"])
            self.assertEqual("核算说明" in parts[0]["text"], role == "核心")
