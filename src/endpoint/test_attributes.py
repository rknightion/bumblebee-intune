"""Exercise Intune custom attribute scripts against synthetic host state."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCAN_SUMMARY_SCRIPT = ROOT / "src/intune/attribute-scan-summary.sh"
EXPOSURE_SCRIPT = ROOT / "src/intune/attribute-exposure.sh"


class AttributeScripts(unittest.TestCase):
    def run_attribute(self, script_path: Path, work: Path) -> str:
        script = script_path.read_text()
        script = script.replace("/var/db/bumblebee", "./db")
        runner = work / "attr.sh"
        runner.write_text(script)
        result = subprocess.run(
            ["/bin/sh", str(runner)],
            cwd=work,
            timeout=10,
            check=True,
            capture_output=True,
            text=True,
        )
        return result.stdout.strip()

    def test_scan_summary_includes_installed_version_in_every_branch(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            db = work / "db"
            summary = db / "summary"

            # 1. Not installed: no summary dir, no install.version.
            self.assertEqual(self.run_attribute(SCAN_SUMMARY_SCRIPT, work), "status=not_installed")

            # 2. Installed, empty summary dir.
            db.mkdir()
            (db / "install.version").write_text("2026-12-26-v1\n")
            out_empty = self.run_attribute(SCAN_SUMMARY_SCRIPT, work)
            self.assertIn("status=pending_scan", out_empty)
            self.assertIn("version=2026-12-26-v1", out_empty)

            # 3. Installed, non-JSON file in summary dir.
            summary.mkdir()
            (summary / "notes.txt").write_text("not a summary\n")
            out_non_json = self.run_attribute(SCAN_SUMMARY_SCRIPT, work)
            self.assertIn("status=pending_scan", out_non_json)
            self.assertIn("version=2026-12-26-v1", out_non_json)

            # 4. Installed, JSON scan summaries present (upgrade / skew check).
            (summary / "notes.txt").unlink()
            (summary / "findings_baseline.json").write_text(
                json.dumps(
                    {
                        "status": "complete",
                        "timed_out": False,
                        "findings_emitted": 0,
                        "scanner_version": "0.2.1",
                        "scan_time": "2026-12-26T12:00:00Z",
                        "endpoint": {"hostname": "test-host"},
                    }
                )
            )
            (db / "install.version").write_text("2026-12-26-v2\n")
            out_json = self.run_attribute(SCAN_SUMMARY_SCRIPT, work)
            self.assertIn("status=complete", out_json)
            self.assertIn("scanner=0.2.1", out_json)
            self.assertIn("version=2026-12-26-v2", out_json)

            # 5. JSON summaries present, install.version missing.
            (db / "install.version").unlink()
            out_missing_marker = self.run_attribute(SCAN_SUMMARY_SCRIPT, work)
            self.assertIn("status=complete", out_missing_marker)
            self.assertIn("version=?", out_missing_marker)

    def test_scan_summary_degraded_status(self):
        complete = {"status": "complete", "catalog_effective": 1, "findings_emitted": 0}
        no_catalog = {**complete, "catalog_effective": 0}
        error = {**no_catalog, "status": "error"}
        cases = (
            ("all unreadable", ("{",), "parse_error", "parse_error", 1),
            ("mixed", ("{", complete), "degraded", "clean_partial", 1),
            ("non-object only", ([],), "parse_error", "parse_error", 1),
            ("non-object and clean", ([], complete), "degraded", "clean_partial", 1),
            ("no catalog", (no_catalog, complete), "degraded", "clean_partial", 0),
            ("upstream error", (error, "{", {"findings_emitted": 0}), "error", "clean_partial", 1),
        )
        for label, summaries, status, exposure, unreadable in cases:
            with self.subTest(case=label), tempfile.TemporaryDirectory() as temp:
                work = Path(temp)
                summary = work / "db" / "summary"
                summary.mkdir(parents=True)
                for index, record in enumerate(summaries):
                    text = record if isinstance(record, str) else json.dumps(record)
                    (summary / f"findings_fixture{index}.json").write_text(text)

                self.assertEqual(self.run_attribute(EXPOSURE_SCRIPT, work), exposure)
                out = self.run_attribute(SCAN_SUMMARY_SCRIPT, work)
                fields = dict(part.split("=", 1) for part in out.split())
                self.assertEqual(fields["status"], status)
                self.assertEqual(fields["unreadable"], str(unreadable))
                self.assertEqual(fields["profiles"], str(len(summaries)))

    def test_exposure_keeps_existing_token_vocabulary(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            db = work / "db"
            summary = db / "summary"

            self.assertEqual(self.run_attribute(EXPOSURE_SCRIPT, work), "not_installed")
            db.mkdir()
            (db / "install.version").write_text("2026-12-26-v1\n")
            self.assertEqual(self.run_attribute(EXPOSURE_SCRIPT, work), "pending_scan")

            summary.mkdir()
            (summary / "findings_baseline.json").write_text(
                json.dumps(
                    {
                        "status": "complete",
                        "timed_out": False,
                        "findings_emitted": 0,
                        "catalog_effective": 1,
                    }
                )
            )
            self.assertEqual(self.run_attribute(EXPOSURE_SCRIPT, work), "clean")
