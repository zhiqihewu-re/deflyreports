"""Offline tests for source expansion, without a standards catalog or LLM."""
from unittest import TestCase
from unittest.mock import patch

from backend import source_links, v5_sources as sources


def block(title, body):
    return dict(条款=title, 出处=title, 原文=body)


class SourceLinks(TestCase):
    def test_local_links_and_notes_are_unique(self):
        blocks = [
            block("1", "按表 2、公式（3）及见 6.1 的规定。"),
            block("2", "表2 试验结果"),
            block("2", "<table></table>"),
            block("2", "注：湿态另计"),
            block("3", r"$$x=y\tag{3}$$"),
            block("3", "式中：x 为长度"),
            block("6", "6.1 测量要求"),
            block("7", "表20 其他"),
        ]
        self.assertEqual(set(source_links.linked_parts(blocks, [0])), set(range(7)))
        blocks.append(block("附录", "表2 重号"))
        self.assertNotIn(1, source_links.linked_parts(blocks, [0]))

    def test_same_record_only_and_no_mutation(self):
        raw = [dict(文书ID="R", 所属页=["1"], 试验项目=[])]
        row = dict(批次="文书 R", 用途="判定", 来源页=["1"], 规范编号="GB123-2021")
        rows = [row, dict(row, 批次="文书 S", 规范编号="GB124-2021"),
                dict(row, 来源页=["2"], 规范编号="GB125-2021"),
                dict(row, 适用对象原文="另一试样", 规范编号="GB126-2021")]
        result = sources.search_items(raw, "A", rows, ["1"], {})
        self.assertEqual(list(result[0]["_productSources"]), ["GB123-2021"])
        self.assertNotIn("_productSources", raw[0])

    def test_method_supplement_scoped_and_provenanced(self):
        documents = {
            "GB123-2021": [block("1 试验", "试验方法")],
            "GB456-2021": [block("2 修约", "修约应符合 YB/T 123 的规定。"),
                           block("3 等级", "其他指标")],
            "YB/T123-2020": [block("4 修约间隔", "按表 3 修约。"), block("表", "表 3 单位")],
        }
        rows = [dict(原文检索版本="GB123-2021", 关联项目="试验")]
        items = [dict(_productSources={"GB456-2021": ["同文书"]}, 试验项目=[])]
        with patch.object(sources, "published", side_effect=documents.get), patch.object(
            sources, "published_editions", return_value=["YB/T123-2020"]
        ):
            packet, _, _ = sources.prepare(rows, [], "A", 500, items)
            self.assertEqual([x["标准号"] for x in packet], list(documents))
            self.assertEqual(len(packet[1]["原文片段"]), 1)
            self.assertIn("适用期未确认", packet[2]["引用来源"][0])
            self.assertEqual(packet[2]["原文片段"], documents["YB/T123-2020"])
            limited, _, _ = sources.prepare(rows, [], "A", 6, items)
            self.assertEqual([x["标准号"] for x in limited], ["GB123-2021"])
            report, _, _ = sources.prepare(rows, [], "B", 500, items)
            self.assertEqual([x["标准号"] for x in report], ["GB123-2021"])

    def test_ambiguous_edition_and_unrelated_catalog_are_not_followed(self):
        gaps = []
        chosen = {"GB100-2020": {0: block("5 修约", "修约应按 YB/T 123 执行。"),
                                  1: block("前言", "修约按 GB/T 111 执行。")}}
        def catalog(code):
            self.assertEqual(code, "YB/T123")
            return ["YB/T123-2010", "YB/T123-2020"]
        entries = list(source_links.supplements([], {}, chosen, self.fail, catalog, gaps))
        self.assertFalse(entries)
        self.assertEqual(gaps, ["YB/T123 修约引用未取得唯一发布版本"])
