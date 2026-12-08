"""Tests for check-tier-consistency.py.

Run from the repository root:
    uv run --locked python -m unittest discover -s src/grafana -p 'test_*.py'
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "check-tier-consistency.py"

SAMPLE_ENTRIES = ["npm-lockfile", "pnpm-lockfile", "composer-lock", "go-mod"]


def write_alerts(path: Path, entries: list[str]) -> Path:
    quoted = ", ".join(f'"{e}"' for e in entries)
    path.write_text(
        f'DECLARED_ONLY = "|".join([{quoted}])\n',
        encoding="utf-8",
    )
    return path


def write_recording_rules(path: Path, copy_lists: list[list[str]]) -> Path:
    blocks = []
    for idx, entries in enumerate(copy_lists):
        op = "!~" if idx == 0 else "=~"
        alt = "|".join(entries)
        blocks.append(
            f"  - record: bumblebee:rule_{idx}:count5m\n"
            "    expr: |\n"
            f'      sum by (host) (count_over_time({{source="bumblebee"}} | source_type{op}"{alt}" [5m]))\n'
        )
    path.write_text("name: bumblebee-test\nrules:\n" + "\n".join(blocks), encoding="utf-8")
    return path


def write_docs(path: Path, entries: list[str]) -> Path:
    body = " ".join(entries)
    path.write_text(
        "# Alerting\n\nThe declared-only list:\n\n```\n" + body + "\n```\n",
        encoding="utf-8",
    )
    return path


def write_dashboard(path: Path, entries: list[str]) -> Path:
    alt = "|".join(entries)
    doc = {
        "uid": "bumblebee-fleet",
        "panels": [
            {
                "id": 50,
                "targets": [
                    {
                        "expr": (
                            'sum by (host) (count_over_time({source="bumblebee"} '
                            f'| json source_type="source_type" | source_type!~"{alt}" [12h]))'
                        )
                    }
                ],
            }
        ],
    }
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def run_check(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        check=False,
        capture_output=True,
        text=True,
    )


class TestCheckTierConsistency(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmpdir.name)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def _write_matching_set(
        self,
        *,
        alerts_entries: list[str] | None = None,
        recording_copies: list[list[str]] | None = None,
        docs_entries: list[str] | None = None,
        dashboard_entries: list[str] | None = None,
    ) -> tuple[Path, Path, Path, Path]:
        alerts = write_alerts(
            self.tmp / "alert-rules.py",
            alerts_entries if alerts_entries is not None else SAMPLE_ENTRIES,
        )
        rules = write_recording_rules(
            self.tmp / "recording-rules.yaml",
            recording_copies
            if recording_copies is not None
            else [SAMPLE_ENTRIES, SAMPLE_ENTRIES, SAMPLE_ENTRIES],
        )
        docs = write_docs(
            self.tmp / "alerting.md",
            docs_entries if docs_entries is not None else SAMPLE_ENTRIES,
        )
        dash = write_dashboard(
            self.tmp / "dashboard.json",
            dashboard_entries if dashboard_entries is not None else SAMPLE_ENTRIES,
        )
        return alerts, rules, docs, dash

    def test_repo_files_agree_and_dashboard_reported_unchecked(self) -> None:
        proc = run_check()
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        self.assertIn("UNCHECKED", proc.stdout)
        self.assertIn("dashboard", proc.stdout.lower())
        self.assertIn("recording rules", proc.stdout)
        self.assertIn("docs", proc.stdout)

    def test_all_four_agree_with_dashboard_passes(self) -> None:
        alerts, rules, docs, dash = self._write_matching_set()
        proc = run_check(
            "--alerts",
            str(alerts),
            "--recording-rules",
            str(rules),
            "--docs",
            str(docs),
            "--dashboard",
            str(dash),
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        self.assertNotIn("UNCHECKED", proc.stdout)
        self.assertIn("PASS", proc.stdout)

    def test_removed_entry_in_alerts_exits_nonzero(self) -> None:
        alerts, rules, docs, dash = self._write_matching_set(
            alerts_entries=[e for e in SAMPLE_ENTRIES if e != "composer-lock"],
        )
        proc = run_check(
            "--alerts",
            str(alerts),
            "--recording-rules",
            str(rules),
            "--docs",
            str(docs),
            "--dashboard",
            str(dash),
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("composer-lock", proc.stdout)

    def test_removed_entry_in_recording_rules_exits_nonzero(self) -> None:
        drifted = [e for e in SAMPLE_ENTRIES if e != "composer-lock"]
        alerts, rules, docs, dash = self._write_matching_set(
            recording_copies=[SAMPLE_ENTRIES, drifted, SAMPLE_ENTRIES],
        )
        proc = run_check(
            "--alerts",
            str(alerts),
            "--recording-rules",
            str(rules),
            "--docs",
            str(docs),
            "--dashboard",
            str(dash),
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("composer-lock", proc.stdout)

    def test_removed_first_entry_in_recording_rules_exits_nonzero(self) -> None:
        drifted = [e for e in SAMPLE_ENTRIES if e != "npm-lockfile"]
        alerts, rules, docs, dash = self._write_matching_set(
            recording_copies=[drifted, SAMPLE_ENTRIES, SAMPLE_ENTRIES],
        )
        proc = run_check(
            "--alerts",
            str(alerts),
            "--recording-rules",
            str(rules),
            "--docs",
            str(docs),
            "--dashboard",
            str(dash),
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("npm-lockfile", proc.stdout)

    def test_removed_entry_in_docs_exits_nonzero(self) -> None:
        alerts, rules, docs, dash = self._write_matching_set(
            docs_entries=[e for e in SAMPLE_ENTRIES if e != "composer-lock"],
        )
        proc = run_check(
            "--alerts",
            str(alerts),
            "--recording-rules",
            str(rules),
            "--docs",
            str(docs),
            "--dashboard",
            str(dash),
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("composer-lock", proc.stdout)

    def test_removed_first_entry_in_docs_exits_nonzero(self) -> None:
        alerts, rules, docs, dash = self._write_matching_set(
            docs_entries=[e for e in SAMPLE_ENTRIES if e != "npm-lockfile"],
        )
        proc = run_check(
            "--alerts",
            str(alerts),
            "--recording-rules",
            str(rules),
            "--docs",
            str(docs),
            "--dashboard",
            str(dash),
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("npm-lockfile", proc.stdout)

    def test_removed_entry_in_dashboard_exits_nonzero(self) -> None:
        alerts, rules, docs, dash = self._write_matching_set(
            dashboard_entries=[e for e in SAMPLE_ENTRIES if e != "composer-lock"],
        )
        proc = run_check(
            "--alerts",
            str(alerts),
            "--recording-rules",
            str(rules),
            "--docs",
            str(docs),
            "--dashboard",
            str(dash),
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("composer-lock", proc.stdout)

    def test_missing_explicit_dashboard_path_exits_nonzero(self) -> None:
        alerts, rules, docs, _ = self._write_matching_set()
        proc = run_check(
            "--alerts",
            str(alerts),
            "--recording-rules",
            str(rules),
            "--docs",
            str(docs),
            "--dashboard",
            str(self.tmp / "does-not-exist.json"),
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("dashboard", proc.stdout.lower())

    def test_dashboard_without_alternation_exits_nonzero(self) -> None:
        alerts, rules, docs, _ = self._write_matching_set()
        empty_dash = self.tmp / "empty-dash.json"
        empty_dash.write_text('{"uid": "bumblebee-fleet", "panels": []}', encoding="utf-8")
        proc = run_check(
            "--alerts",
            str(alerts),
            "--recording-rules",
            str(rules),
            "--docs",
            str(docs),
            "--dashboard",
            str(empty_dash),
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("dashboard", proc.stdout.lower())

    def test_dashboard_with_invalid_json_exits_nonzero(self) -> None:
        alerts, rules, docs, _ = self._write_matching_set()
        bad_dash = self.tmp / "bad-dash.json"
        bad_dash.write_text("{not valid json", encoding="utf-8")
        proc = run_check(
            "--alerts",
            str(alerts),
            "--recording-rules",
            str(rules),
            "--docs",
            str(docs),
            "--dashboard",
            str(bad_dash),
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("invalid JSON", proc.stdout)


if __name__ == "__main__":
    unittest.main()
