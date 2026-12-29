"""Regression coverage for the Just test recipe's directory selection."""

import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class TestTestRecipe(unittest.TestCase):
    def test_grafana_only_filter_runs_grafana_tests(self) -> None:
        result = subprocess.run(
            ["just", "test", "check_tier_consistency"],
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        self.assertIn("test_check_tier_consistency.TestCheckTierConsistency", output)
