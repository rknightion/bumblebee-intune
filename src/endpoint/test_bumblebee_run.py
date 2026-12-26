"""Exercise the LaunchDaemon wrapper with a scanner that records its arguments."""

import plistlib
import subprocess
import tempfile
import unittest
from pathlib import Path


class ScanArguments(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        # Redirect installed paths, housekeeping and Mac probes into the sandbox.
        script = Path(__file__).with_name("bumblebee-run.sh").read_text()
        for path in (
            "/var/",
            "/Users/",
            "/usr/local/",
            "/usr/sbin/ioreg",
            "/usr/bin/stat",
            "/bin/hostname",
        ):
            script = script.replace(path, f".{path}")
        (self.work / "run.sh").write_text(script)
        db = self.work / "var/db/bumblebee"
        db.mkdir(parents=True)
        (db / "env").write_text("LOKI_URL=unused\nLOKI_TOKEN=unused\n")
        lib = self.work / "usr/local/libexec/bumblebee"
        (lib / "bin").mkdir(parents=True)
        (lib / "catalog-select.py").write_text(
            'import os, sys\nos.mkdir(sys.argv[2])\nprint("{}")\n'
        )
        scanner = lib / "bin/bumblebee"
        scanner.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\" > args\n")
        scanner.chmod(0o755)
        (self.work / "bin").mkdir()
        hostname = self.work / "bin/hostname"
        hostname.write_text("#!/bin/sh\necho test\n")
        hostname.chmod(0o755)

    def scan(self, *args):
        subprocess.run(
            ["/bin/sh", "run.sh", *args],
            cwd=self.work,
            env={"TMPDIR": str(self.work)},
            timeout=10,
            check=True,
        )
        return (self.work / "args").read_text().splitlines()

    def test_project_plists_defer_each_pattern_until_scan_time(self):
        (self.work / "one/repos").mkdir(parents=True)
        (self.work / "one/src").mkdir()
        installer = (Path(__file__).parents[1] / "intune/installer.sh").read_text()
        # Run only the plist writer and its calls, without changing ownership.
        start = installer.index("# --- emit the four LaunchDaemons")
        end = installer.index("# --- clean up legacy daemons", start)
        writer = installer[start:end].replace("/usr/sbin/chown", ":")
        subprocess.run(
            ["/bin/sh", "-eu", "-c", writer],
            cwd=self.work,
            env={
                "LOG_DIR": ".",
                "DAEMON_DIR": ".",
                "FINDINGS_INTERVAL": "60",
                "PROJECT_ROOTS": "*/repos */src",
            },
            check=True,
            timeout=10,
        )
        (self.work / "two words/repos").mkdir(parents=True)
        for mode in ("findings", "inventory"):
            with self.subTest(mode=mode):
                plist = self.work / f"com.bumblebee.{mode}-project.plist"
                argv = plistlib.loads(plist.read_bytes())["ProgramArguments"]
                self.assertEqual(argv[4:], ["*/repos", "*/src"])
                args = self.scan(*argv[1:])
                self.assertEqual(
                    args[3:9],
                    ["--root", "one/repos", "--root", "two words/repos", "--root", "one/src"],
                )

    def test_each_matching_directory_gets_a_root_before_later_flags(self):
        for name in ("one", "two words"):
            (self.work / name / "repos").mkdir(parents=True)
        args = self.scan(
            "findings", "project", "15m", "*/repos", "missing/*", "--", "--exclude", "pkg/mod"
        )
        self.assertEqual(
            args,
            [
                "scan",
                "--profile",
                "project",
                "--root",
                "one/repos",
                "--root",
                "two words/repos",
                "--exclude",
                "pkg/mod",
                "--exposure-catalog",
                "./var/db/bumblebee/catalog/findings_project",
                "--findings-only",
                "--max-duration",
                "15m",
                "--output",
                "file",
                "--output-file",
                args[-3],
                "--device-id-env",
                "INTUNE_DEVICE_ID",
            ],
        )

    def test_no_roots_uses_all_users_and_preserves_excludes(self):
        args = self.scan("findings", "baseline", "15m", "--", "--exclude", "*/cache dir")
        self.assertEqual(args[3:6], ["--all-users", "--exclude", "*/cache dir"])
