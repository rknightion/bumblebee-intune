"""Offline tests for the alert reconciler command line."""

import io
import os
import runpy
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).with_name("alert-rules.py")


class TestAlertRules(unittest.TestCase):
    def setUp(self) -> None:
        self.workdir = self.enterContext(tempfile.TemporaryDirectory())
        (Path(self.workdir) / "alertrules.v0alpha1.rules.alerting.grafana.app").mkdir()
        self.enterContext(patch("tempfile.mkdtemp", return_value=self.workdir))
        self.enterContext(patch.dict(os.environ, {"BUMBLEBEE_SERVER_DEVICE_IDS": ""}))
        self.gcx = self.enterContext(
            patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, "", ""))
        )

    def run_cli(self, *args: str) -> None:
        with patch.object(sys, "argv", [str(SCRIPT), *args]), redirect_stdout(io.StringIO()):
            runpy.run_path(str(SCRIPT), run_name="__main__")

    def test_context_is_forwarded_to_pull_and_push(self) -> None:
        prefix = ["gcx", "--context", "example context", "resources"]
        pull = [*prefix, "pull", "alertrules", "-p", self.workdir]
        push = [*prefix, "push", "-p", self.workdir]

        self.run_cli("--context", "example context")
        self.assertEqual([call.args[0] for call in self.gcx.call_args_list], [pull])

        self.gcx.reset_mock()
        self.run_cli("--context", "example context", "--apply")
        self.assertEqual([call.args[0] for call in self.gcx.call_args_list], [pull, push])

    def test_missing_or_blank_context_is_rejected_before_gcx(self) -> None:
        for args in ((), ("--context", ""), ("--context", "  ")):
            with self.subTest(args=args), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    self.run_cli(*args)
                self.assertEqual(error.exception.code, 2)
                self.gcx.assert_not_called()
