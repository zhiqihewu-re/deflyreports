"""Company wire contract: missing audit evidence does not prove a zero."""
import json
import unittest
from backend.integration.bridge import sandbox_manifest
from backend.integration.projection import project, sandbox
from backend.integration.statistics import counts


class CounterContract(unittest.TestCase):
    def result(self, **fields):
        fixture = sandbox_manifest("test", "2026-01-01T08:00:00+08:00", [])
        fixture["display"] = {"overviewStatus": {"pending": ["needs verification"]}}
        fixture["report"].update(fields)
        return json.loads(json.dumps(project("test", "2026-01-01T08:00:00+08:00", fixture, [])))

    def test_detection_rows_keep_duplicates_empty_values_units_and_full_decisions(self):
        narrative = "  报告原判定：合格；按正确要求应判：不合格。\n见另表。  "
        core = [
            dict(item="试验", reported=value, reportedRequirement="",
                 decision="报告原判定 合格 · " + label,
                 original={"单项判定": label, "记录原值": value, "明确不符合事实": [{"值": value}]})
            for value, label in [
                ("2", "合格"), ("2", "合格"), ("", "不合格"), ("kN", "无要求"),
                ("1/2", "不适用"), ("/", narrative),
            ]
        ]
        core.append(dict(item="旧版", reported="3", reportedRequirement="", decision="不通过"))
        result = self.result(core=core)
        rows = result["detection_items"]
        self.assertEqual(result["meta"]["detectionItemCount"], len(core))
        self.assertEqual([r["original"] for r in rows], [r.get("original", {}) for r in core])
        self.assertEqual([r["conclusion_label"] for r in rows],
                         ["合格", "合格", "不合格", "无要求", "不适用", narrative, "不通过"])
        self.assertEqual([r["conclusion"] for r in rows],
                         ["pass", "pass", "fail", "", "not_applicable", "", "fail"])

    def test_standard_issues_do_not_renumber_formal_opinions(self):
        alerts = [dict(number="S1", detail="核查记录", location={"text": "报告第 1 页"}, basis="规范")]
        issue = dict(key="orig", section=3, grade="未分类", summary="**原文**",
                     initialDetail="第一次答复", dimension="过程审查", basis="原始依据", location={"text": "页1"})
        core = [dict(item="强度", reported="2", reportedRequirement="", decision="无要求", issues=["orig"])]
        result = self.result(issues=[issue], core=core, reading={"standardIssues": alerts})
        self.assertEqual(result["standard_issues"], alerts)
        self.assertEqual(result["meta"]["standardIssueCount"], 1)
        self.assertEqual(result["issue_count"]["unclassified"], 1)
        self.assertEqual(result["issue_count"]["total"], 1)
        rule, = result["rule_summary"]
        self.assertEqual(rule["original"]["initialDetail"], issue["initialDetail"])
        self.assertEqual(rule["original"]["dimension"], issue["dimension"])
        self.assertEqual(result["detection_items"][0]["issue_numbers"], [rule["number"]])
        self.assertIn("**原文**；依据：原始依据", result["three_section_analysis"][1]["text"])

    def test_missing_ledger_preserves_null_despite_pending_and_summary(self):
        data = self.result(core=[], sections=[{}] * 5, warnings=["warning"])
        self.assertEqual(data["gap_count"], None)
        self.assertEqual(counts({}), dict.fromkeys(['checkpointTotal', 'undeterminedCount', 'ruleLedgerRowCount', 'gapCount']))
        for k in ['checkpointTotal', 'undeterminedCount', 'ruleLedgerRowCount', 'gapCount']:
            self.assertIsNone(data["meta"][k])
            self.assertIsNone(sandbox("test", "2026-01-01T08:00:00+08:00")["meta"][k])

    def test_outcomes_and_rules_are_independent(self):
        data = self.result(
            checkpoints=[dict(check_point="a", outcome="conclusion"), dict(check_point="b", outcome="gap"),
                         dict(check_point="c", outcome="not_applicable")],
            ruleLedger=[dict(status="insufficient"), dict(status="insufficient"),
                        dict(status="pass"), dict(status="fail")],
        )
        self.assertEqual([data["meta"][k] for k in ['checkpointTotal', 'undeterminedCount', 'ruleLedgerRowCount', 'gapCount']], [3, 2, 4, 2])
        self.assertEqual(data["gap_count"], data["meta"]['gapCount'])

    def test_only_positive_evidence_permits_a_zero(self):
        self.assertEqual(list(counts(dict(
            checkpoints=[dict(check_point="a", outcome="conclusion")],
            ruleLedger=[dict(status="pass")],
        )).values()), [1, 0, 1, 0])
        self.assertEqual(list(counts(dict(ruleLedger=[], checkpoints=[])).values()), [None]*4)
        a = dict(check_point="same", outcome="gap")
        self.assertEqual(list(counts(dict(checkpoints=[a,a],ruleLedger=[{}])).values()), [None]*4)
        self.assertEqual(list(counts(dict(
            checkpoints=[dict(check_point="one", decision="pass")], ruleLedger=[dict(name="x")],
        )).values()), [1, None, 1, None])
        self.assertEqual(list(counts(dict(
            checkpoints=[dict(check_point="z", outcome="unmapped")], ruleLedger=[None],
        )).values()), [1, None, None, None])
