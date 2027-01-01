import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts import report_coverage


def measurement():
    # A single true call executes all statements but never jumps from 2 to 4.
    summary = dict(covered_lines=5, num_statements=5, covered_branches=1,
                   num_branches=2, percent_covered=85.71)
    return {
        "meta": {"version": "7.18.0", "branch_coverage": True},
        "totals": summary,
        "files": {"src/conditional.py": {
            "summary": summary, "missing_lines": [], "missing_branches": [[2, 4]],
            "functions": {"private_details": {}},
        }},
    }


class ReportCoverageTests(unittest.TestCase):
    def run_report(self, baseline=None):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            current, base, out = (root / name for name in ("current", "base", "report"))
            current.write_text(json.dumps(measurement()))
            if baseline:
                base.write_text(json.dumps(baseline))
            result = subprocess.run(
                [sys.executable, report_coverage.__file__, str(current), "--baseline", str(base),
                 "--tested-sha", "merge", "--head-sha", "head", "--base-sha", "base",
                 "--output", str(out)], capture_output=True, text=True, check=True,
            )
            self.assertNotIn(tmp, result.stdout + out.read_text())
            return result.stdout, json.loads(out.read_text())

    def test_full_statements_can_hide_a_missed_branch(self):
        summary, report = self.run_report()
        self.assertIn("5/5 (100.00%)", summary)
        self.assertIn("1/2 (50.00%)", summary)
        self.assertIn("2→4", summary)
        self.assertNotIn("85.71", summary)
        self.assertIsNone(report["baseline"])
        self.assertIn("Baseline unavailable", summary)
        self.assertEqual(report["modules"]["src/conditional.py"], {
            "statements": [5, 5], "branches": [1, 2],
            "missing_lines": [], "missing_branches": [[2, 4]],
        })

    def test_compare_rates_with_different_denominators(self):
        base = measurement()
        base["totals"].update(covered_lines=3, num_statements=4,
                              covered_branches=3, num_branches=4)
        summary, report = self.run_report(base)
        self.assertIn("+25.00 pp", summary)
        self.assertIn("-25.00 pp", summary)
        self.assertEqual(report["baseline"]["branches"], [3, 4])
        self.assertEqual(report["head_sha"], "head")
        self.assertEqual(report["tested_sha"], "merge")

    def test_no_opportunities_or_incompatible_measurement(self):
        base = measurement()
        base["totals"].update(covered_branches=0, num_branches=0)
        summary, _ = self.run_report(base)
        self.assertIn("0/0 (n/a)", summary)
        base["meta"]["version"] = "older"
        self.assertIsNone(report_coverage.build_report(measurement(), base)["baseline"])
        base["meta"]["branch_coverage"] = False
        with self.assertRaisesRegex(ValueError, "--branch"):
            report_coverage.build_report(base)

    def test_reject_paths_outside_source(self):
        for name in ("/home/user/src/file.py", "src/../file.py", "main.py"):
            with self.subTest(name=name):
                data = measurement()
                data["files"][name] = data["files"].pop("src/conditional.py")
                with self.assertRaisesRegex(ValueError, "repository-relative"):
                    report_coverage.build_report(data)
