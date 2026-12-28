import asyncio
from unittest import TestCase

from backend.document_groups import page_addresses
from test_ab_flow import Mock, simulate


class RoutingCompatibility(TestCase):
    def test_only_explicit_addresses_are_resolved(self):
        refs = ["P1.1", "P-1.1", "p 01.01", "Page ID: 1.1", "页ID：１．１",
                "Ｐａｇｅ－１。１", "1.1", "P1.2", "1", "1-1", "1.1~2.2", "P1.1 备注", ""]
        frame = dict(文书身份=[dict(组成页=[dict(页ID=refs[0], 内容范围=refs[0])])],
                     来源页=refs, 依据页=refs, 关联页=refs, 所属页=refs, 文书ID=refs[0],
                     其他重要信息=dict(来源页=refs[0]), 相关参数及条件=dict(页ID=refs[0]))
        result = page_addresses(frame, {"1.1", "2.2"})
        for key in ("来源页", "依据页", "关联页", "所属页"):
            self.assertEqual(result[key], ["1.1"] * 7 + refs[7:])
        self.assertEqual(result["文书身份"][0]["组成页"][0], dict(页ID="1.1", 内容范围="P1.1"))
        for key in ("文书ID", "其他重要信息", "相关参数及条件"):
            self.assertEqual(result[key], frame[key])
        self.assertEqual(frame["文书身份"][0]["组成页"][0]["页ID"], "P1.1")

    def test_ambiguous_and_exact_references_pass_through(self):
        raw = dict(来源页=["P-1.1", "1.1", "01.1", "P7.8"])
        self.assertEqual(page_addresses(raw, {"1.1", "01.1"}), raw)

    def test_dispatch_does_not_edit_receipt(self):
        c = Mock()
        for row in c.frame["文书身份"]:
            row["页ID"] = "P-" + row["页ID"]
        for row in c.frame["记录试验参数"]:
            row["所属页"] = ["P" + p for p in row["所属页"]]
        audit, _ = simulate(c)
        self.assertEqual(audit["sectionOutputs"]["框架-1"]["文书身份"][0]["页ID"], "P-1.1")
        self.assertEqual(len(audit["modelResults"]), 2)
        self.assertIn(("核心", 2), c.wire)

    def test_general_timeout_after_core_does_not_cancel_next_stages(self):
        class Slow(Mock):
            async def call(self, role, data, labels, batch):
                if role == "通用":
                    await asyncio.wait_for(self.core.wait(), 2)
                    self.events.append("超时")
                    raise ValueError("通用请求超时")
                self.events.append(role)
                reply = await super().call(role, data, labels, batch)
                if role == "结论" and batch == 2:
                    self.core.set()
                return reply

        c = Slow(core=asyncio.Event(), events=[])
        audit, _ = simulate(c)
        self.assertLess(c.events.index("核心"), c.events.index("超时"))
        self.assertLess(c.events.index("结论"), c.events.index("超时"))
        self.assertLess(c.events.index("超时"), c.events.index("分级"))
        self.assertFalse(any(x["编号"].startswith("V51-5-") for x in c.wire["分级", 1]["问题"]))
        self.assertEqual(len(audit["conclusions"]), 2)
        self.assertTrue(any(e["stage"] == "通用" for e in audit["errors"]))
