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
