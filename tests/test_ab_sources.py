"""Pure offline tests. Load real query code without bootstrapping the store or runtime."""
import importlib
import sys
import time
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock, patch


def load_sources():
    package = ModuleType("ab_offline")
    package.__path__ = [str(Path(__file__).resolve().parents[1] / "backend")]
    dependencies = {
        name: Mock() for name in (
            "bs4", "httpx", "sqlalchemy", "psycopg2", "psycopg2.extras",
            "ab_offline.config", "ab_offline.documents", "ab_offline.library",
            "ab_offline.store", "ab_offline.v4_images",
        )
    }
    dependencies["psycopg2"].connect.side_effect = AssertionError("offline only")
    with patch.dict(sys.modules, {package.__name__: package, **dependencies}):
        return importlib.import_module("ab_offline.v5_sources")


sources = load_sources()
catalog = sources.standards
OLD = "GB100-2018"
NEW = "GB100-2026"
TITLE = "合成材料强度试验方法"
BATCHES = {"1.1": "记录组1", "1.2": "记录组1", "2.1": "报告组1"}


def edition(code, since="2018-01-01", title=TITLE, previous=""):
    return dict(std_code=code, std_name=title, implement_date=since, replaced_code=previous)


def citation(code, page="1.1", title=TITLE, **extra):
    return dict(规范编号=code, 来源页=[page], 题名=title, 引用原文=f"《{title}》{code}", **extra)


def day(raw, scope="", page="1.1"):
    return dict(日期原文=raw, 适用范围=scope, 来源页=page)


class TestVersions(unittest.TestCase):
    def setUp(self):
        self.history = {"GB100": [edition(OLD), edition(NEW, "2026-06-01", previous=OLD)]}
        self.history["GB900"] = [edition("GB900-2026", "2026-06-01", "无关产品")]
        self.query = patch.object(catalog, "histories", return_value=self.history).start()
        self.lookup = patch.object(catalog, "title_candidates", return_value=([OLD, NEW], self.history)).start()
        self.addCleanup(patch.stopall)

    def check(self, ref, period="2026-05-20"):
        rows, issues, gaps = sources.resolve(dict(规范号=[ref], 试验日期=[day(period)]), BATCHES)
        return rows[0], issues, gaps

    def test_boundaries_and_original_quote(self):
        row, issues, _ = self.check(citation(NEW))
        self.assertEqual(row["检索适用规范号"], OLD)
        self.assertIn("2026-06-01", issues[0]["问题描述"])
        self.assertIn("2026-05-20", issues[0]["问题描述"])
        self.assertTrue(issues[0]["问题描述"].endswith("。"))
        row, issues, _ = self.check(citation(OLD), "2026-06-01")
        self.assertEqual(row["检索适用规范号"], NEW)
        self.assertIn("已被替代", issues[0]["问题描述"])
        self.assertFalse(self.check(dict(citation(NEW), 引用原文="无法识别"))[1])
        self.assertFalse(self.check(citation(NEW), "2026-05-31至2026-06-01")[0]["检索适用规范号"])

    def test_missing_year_and_unknown_edition(self):
        for code in ("GB100", "GB100-2001"):
            row, issues, _ = self.check(citation(code))
            self.assertFalse(issues)
            self.assertEqual(row["检索适用规范号"], OLD)
        self.lookup.assert_not_called()

    def test_successor_prefix_changed(self):
        self.history["JGJ777"] = [
            edition(OLD), edition("JGJ777-2026", "2026-06-01", previous=OLD)
        ]
        row, issues, _ = self.check(citation("JGJ777-2026"))
        self.assertEqual(row["检索适用规范号"], OLD)
        self.assertEqual(row["候选来源"], "明确替代关系")
        self.assertTrue(issues)

    def test_title_conflict_with_real_code_and_quote_verification(self):
        row, issues, _ = self.check(citation("GB900-2026"))
        self.assertFalse(issues)
        self.assertEqual(row["检索适用规范号"], OLD)
        self.assertEqual(row["目录题名"], "无关产品")
        self.assertEqual(row["候选来源"], "完整题名与试验日期")
        original = [{"所属页": ["1.1"], "试验项目": [{"引用规范": ["GB900-2026"]}]}]
        copy = sources.search_items(original, "A", [row], ["1.1"], BATCHES)
        self.assertEqual(copy[0]["试验项目"][0]["引用规范"], [OLD])
        self.assertEqual(original[0]["试验项目"][0]["引用规范"], ["GB900-2026"])
        quote = "本方法适用于合成材料强度"
        reply = dict(规范编号=OLD, 适用范围="强度", 出处="条文1", 原文引文=quote)
        texts = [dict(标准号=OLD, 原文片段=[dict(出处="条文1", 原文=quote)])]
        with patch.object(sources, "structured", return_value=([], [])), patch.object(
            sources, "prepare", return_value=(texts, [], [])
        ):
            materials, _, _ = sources.retrieve(copy, "A")
        self.assertEqual(materials[0]["检索依据"][0]["原引"], "GB900-2026")
        verify = sources.confirmed_applicability
        self.assertEqual(verify([reply], materials, [row], ["1.1"]), [reply])
        self.assertFalse(verify([reply], materials, [row], ["2.1"]))
        for invalid in (dict(reply, 出处="条文2"), dict(reply, 原文引文="仅标题"),
                        dict(reply, 原文引文=quote + "杜撰")):
            self.assertFalse(verify([invalid], materials, [row], ["1.1"]))

    def test_same_name_ambiguous_and_overflow(self):
        self.history["GB200"] = [edition("GB200-2017")]
        for codes in ([OLD, "GB200-2017"], [OLD, NEW, "GB200-2017", "GB300-2018"]):
            self.lookup.return_value = (codes, self.history)
            row, issues, gaps = self.check(citation("GB900-2026"))
            self.assertFalse(row["检索适用规范号"])
            self.assertFalse(issues)
            self.assertTrue(gaps)
            report = [dict(判定依据=["GB900-2026"])]
            self.assertFalse(sources.search_items(report, "B", [row], ["1.1"], BATCHES)[0]["判定依据"])

    def test_dates_do_not_leak(self):
        samples = [day("2026-04-01", page="1.2"), day("2026-04-01", "全组", "2.1")]
        info = dict(规范号=[citation(NEW)], 试验日期=samples)
        self.assertFalse(sources.resolve(info, BATCHES)[0][0]["日期依据"])
        samples[0]["适用范围"] = "全组"
        self.assertEqual(sources.resolve(info, BATCHES)[0][0]["检索适用规范号"], OLD)
        samples[0]["起止日期原文"] = "2026-04-01至2026-06-12"
        self.assertFalse(sources.resolve(info, BATCHES)[0][0]["检索适用规范号"])

    def test_projects_and_purposes(self):
        trials = [dict(项目名称=x, 引用规范=["GB100"]) for x in ("强度", "含水率")]
        records = [dict(所属页=["1.1"], 试验项目=trials)]
        info = dict(试验日期=[day("2026-05-01", "强度"), day("2026-06-01", "含水率")],
                    规范号=[citation("GB100", 用途="方法")], 记录试验参数=records)
        rows, _, _ = sources.resolve(info, BATCHES)
        queries = sources.search_items(records, "A", rows, ["1.1"], BATCHES)
        self.assertEqual([t["引用规范"] for t in queries[0]["试验项目"]], [[OLD], [NEW]])
        quote = "完整条文支持不同的项目"
        reply = dict(规范编号=OLD, 适用范围="含水率", 出处="第一条", 原文引文=quote)
        materials = [dict(标准号=OLD, 原文片段=[dict(出处="第一条", 原文=quote)])]
        self.assertFalse(sources.confirmed_applicability([reply], materials, rows, ["1.1"]))
        report = [dict(判定依据=["GB100"])]
        self.assertFalse(sources.search_items(report, "B", rows, ["1.1"], BATCHES)[0]["判定依据"])

    def test_quota_and_failure(self):
        refs = [citation(f"GB{n}-2008") for n in range(210, 217)]
        info = dict(规范号=[refs[0], *refs], 试验日期=[day("2026-06-30")])
        rows, _, _ = sources.resolve(info, BATCHES)
        self.assertEqual(len(rows), 7)
        self.assertEqual(self.lookup.call_count, 5)
        self.assertFalse(rows[-1]["检索适用规范号"])
        self.lookup.reset_mock()
        self.query.side_effect = RuntimeError()
        rows, issues, _ = sources.resolve(info, BATCHES)
        self.lookup.assert_not_called()
        self.assertFalse(issues)
        self.assertTrue(all(r["核查结果"] == "查库失败" for r in rows))

    def test_wait_guard_discards_late_result(self):
        def slow(*args):
            time.sleep(0.1)
            return [OLD], self.history
        self.lookup.side_effect = slow
        titles = sources._Titles()
        titles.remaining = 0.02
        self.assertIn("超时", titles.find("GB900-2026", TITLE)[2])
        self.assertFalse(titles.cache)
        self.assertFalse(titles.find("GB901-2026", TITLE)[0])
        self.lookup.assert_called_once()


if __name__ == "__main__":
    unittest.main()
