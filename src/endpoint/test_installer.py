"""Exercise the installer build without running it against a managed Mac."""

import os
import plistlib
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = Path("src/intune/installer.sh")
UNINSTALL = ROOT / "src/intune/uninstall.sh"
LABELS = (
    "com.bumblebee.findings-baseline",
    "com.bumblebee.findings-project",
    "com.bumblebee.inventory-baseline",
    "com.bumblebee.inventory-project",
)
LEGACY_LABELS = (
    "com.bumblebee.baseline",
    "com.bumblebee.project",
)
PAYLOADS = {
    b'stage_helper "$CAT_SELECT_PY" /bin/cat': "catalog-select.py",
    b'stage_helper "$RUN" /bin/cat': "bumblebee-run.sh",
    b"/bin/cat": "loki-push.py",
}


def build_installer(root):
    return subprocess.run(
        ["just", "build-installer"],
        cwd=root,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
        timeout=30,
    )


class InstallerBuild(unittest.TestCase):
    def test_builds_uploadable_installer(self):
        result = build_installer(ROOT)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        installer = result.stdout
        self.assertNotIn(b"@@EMBED", installer)
        subprocess.run(["sh", "-n"], input=installer, check=True, timeout=10)

        for command, filename in PAYLOADS.items():
            with self.subTest(filename=filename):
                writer = re.search(
                    rb"(?m)^\s*" + re.escape(command) + rb" <<'(?P<end>\w+)'\n"
                    rb"(?P<payload>[\s\S]*?)^(?P=end)$",
                    installer,
                )
                if writer is None:
                    self.fail(f"No here-document writes {filename} in the installer")
                self.assertEqual(writer["payload"], (ROOT / "src/endpoint" / filename).read_bytes())

    def test_failure_diagnostic_for_token_preflight(self):
        built = build_installer(ROOT)
        self.assertEqual(built.returncode, 0, built.stderr.decode())
        for state, category in (
            ("missing", "missing token file"),
            ("group-readable", "unsafe token file"),
            ("symlink", "unsafe token path"),
            ("invalid", "invalid token file contents"),
        ):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as temp:
                work = Path(temp)
                db = work / "db"
                db.mkdir(mode=0o700)
                token_file = db / "loki-token"
                fixture = db / "fixture"
                fixture.write_text("test-only-value\n")
                fixture.chmod(0o600)
                if state == "group-readable":
                    fixture.rename(token_file)
                    token_file.chmod(0o640)
                elif state == "symlink":
                    token_file.symlink_to(fixture)
                elif state == "invalid":
                    fixture.write_text("test-only-value with spaces\n")
                    fixture.rename(token_file)

                download = work / "download"
                download.write_text("#!/bin/sh\ntouch download-attempted\nexit 1\n")
                download.chmod(0o700)
                installer = built.stdout.decode()
                for source, replacement in {
                    "/var/db/bumblebee": "./db",
                    "/usr/local/libexec/bumblebee": "./stage",
                    "/usr/local/bin/bumblebee-run": "./run",
                    "/var/log/bumblebee": "./logs",
                    "/Library/LaunchDaemons": "./daemons",
                    "/Library/Managed Preferences": "./preferences",
                    "$(id -u)": "0",
                    "$(/usr/bin/uname -m)": "arm64",
                    "ROOT_UID = 0": f"ROOT_UID = {os.getuid()}",
                    "/usr/bin/command": "command",
                    "/usr/sbin/chown": ":",
                    "/bin/launchctl": "false",
                    "/usr/bin/curl": "./download",
                }.items():
                    installer = installer.replace(source, replacement)
                result = subprocess.run(
                    ["/bin/sh"],
                    cwd=work,
                    input=installer,
                    text=True,
                    capture_output=True,
                    check=False,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertFalse((work / "download-attempted").exists())
                self.assertIn(category, result.stderr)
                self.assertIn("./db/loki-token", result.stderr)
                self.assertNotIn("test-only-value", result.stderr + result.stdout)

    def test_build_rejects_missing_inputs(self):
        source = Path("src/endpoint/catalog-select.py")
        for missing in ("marker", "source"):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                for path in (
                    Path("justfile"),
                    Path(".python-version"),
                    Path("pyproject.toml"),
                    Path("uv.lock"),
                    TEMPLATE,
                    *(Path("src/endpoint") / filename for filename in PAYLOADS.values()),
                ):
                    (root / path).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(ROOT / path, root / path)
                if missing == "marker":
                    installer = root / TEMPLATE
                    marker = b"@@EMBED:catalog-select.py@@\n"
                    template = installer.read_bytes()
                    self.assertIn(marker, template)
                    installer.write_bytes(template.replace(marker, b""))
                else:
                    (root / source).unlink()
                result = build_installer(root)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"catalog-select.py", result.stderr)
                self.assertEqual(result.stdout, b"")


def rewrite_paths(script: str, replacements: dict[str, str]) -> str:
    for source, replacement in replacements.items():
        script = script.replace(source, replacement)
    return script


def setup_launchctl_mock(work: Path) -> Path:
    (work / "loaded").mkdir(exist_ok=True)
    (work / "fail_bootout").mkdir(exist_ok=True)
    (work / "fail_bootstrap").mkdir(exist_ok=True)
    (work / "already_exited").mkdir(exist_ok=True)
    (work / "async_bootout").mkdir(exist_ok=True)
    mock = work / "launchctl"
    mock.write_text(
        "#!/usr/bin/env python3\n"
        "import os, sys\n"
        "from pathlib import Path\n"
        "cmd = sys.argv[1]\n"
        "target = sys.argv[2]\n"
        'with open("launchctl.log", "a", encoding="utf-8") as log:\n'
        '    log.write(" ".join(sys.argv[1:]) + "\\n")\n'
        'if cmd == "print":\n'
        '    label = target.removeprefix("system/")\n'
        '    async_file = Path("async_bootout") / label\n'
        "    if async_file.exists():\n"
        "        left = int(async_file.read_text().strip())\n"
        "        if left > 0:\n"
        "            async_file.write_text(str(left - 1))\n"
        "            sys.exit(0)\n"
        "        async_file.unlink()\n"
        '        (Path("loaded") / label).unlink(missing_ok=True)\n'
        "        sys.exit(113)\n"
        '    sys.exit(0 if (Path("loaded") / label).exists() else 113)\n'
        'if cmd == "bootout":\n'
        '    label = target.removeprefix("system/")\n'
        '    if (Path("fail_bootout") / label).exists():\n'
        '        sys.stderr.write("Boot-out failed: 5: Input/output error\\n")\n'
        "        sys.exit(5)\n"
        '    if (Path("already_exited") / label).exists():\n'
        '        (Path("loaded") / label).unlink(missing_ok=True)\n'
        "        sys.exit(36)\n"
        '    if (Path("async_bootout") / label).exists():\n'
        "        sys.exit(0)\n"
        '    (Path("loaded") / label).unlink(missing_ok=True)\n'
        "    sys.exit(0)\n"
        'if cmd == "bootstrap":\n'
        '    label = Path(sys.argv[3]).name.removesuffix(".plist")\n'
        '    if (Path("fail_bootstrap") / label).exists():\n'
        '        sys.stderr.write("Bootstrap failed: 5: Input/output error\\n")\n'
        "        sys.exit(5)\n"
        '    (Path("loaded") / label).touch()\n'
        "    sys.exit(0)\n"
        "sys.exit(1)\n"
    )
    mock.chmod(0o755)
    return mock


def setup_installer_sandbox(work: Path, installer_text: str) -> tuple[str, str, str]:
    install_ver_match = re.search(r'^INSTALL_VERSION="([^"]+)"', installer_text, re.MULTILINE)
    bumblebee_ver_match = re.search(r'^BUMBLEBEE_VERSION="([^"]+)"', installer_text, re.MULTILINE)
    assert install_ver_match and bumblebee_ver_match
    install_ver = install_ver_match.group(1)
    bumblebee_ver = bumblebee_ver_match.group(1)

    db = work / "db"
    db.mkdir(mode=0o700)
    token = db / "loki-token"
    token.write_text("test-only-value\n")
    token.chmod(0o600)
    (db / "install.version").write_text(f"{install_ver}\n")

    stage = work / "local/libexec/bumblebee"
    for directory in (work / "local", work / "local/libexec", stage, stage / "bin"):
        directory.mkdir(mode=0o755)
    binary = stage / "bin/bumblebee"
    binary.write_text("#!/bin/sh\nexit 0\n")
    binary.chmod(0o755)
    (stage / ".bumblebee.version").write_text(f"{bumblebee_ver}\n")

    for helper in (stage / "catalog-select.py", stage / "loki-push.py", stage / "bumblebee-run"):
        helper.write_text("#!/bin/sh\nexit 0\n")
        helper.chmod(0o755)

    daemons = work / "daemons"
    daemons.mkdir()
    for label in LABELS:
        interval = 14400 if "findings-" in label else 86400
        (daemons / f"{label}.plist").write_bytes(
            plistlib.dumps(
                {
                    "Label": label,
                    "StartInterval": interval,
                    "ProgramArguments": ["./local/libexec/bumblebee/bumblebee-run"],
                }
            )
        )
        (work / "loaded").mkdir(exist_ok=True)
        (work / "loaded" / label).touch()

    setup_launchctl_mock(work)
    defaults = work / "defaults"
    defaults.write_text(
        "#!/usr/bin/env python3\n"
        "import plistlib, sys\n"
        'with open(sys.argv[2] + ".plist", "rb") as fh:\n'
        "    doc = plistlib.load(fh)\n"
        "if sys.argv[3] in doc:\n"
        "    print(doc[sys.argv[3]])\n"
        "else:\n"
        "    sys.exit(1)\n"
    )
    defaults.chmod(0o755)
    download = work / "download"
    download.write_text("#!/bin/sh\nexit 1\n")
    download.chmod(0o755)

    rewritten = rewrite_paths(
        installer_text,
        {
            "/var/db/bumblebee": "./db",
            "/usr/local/bin/bumblebee-run": "./run",
            "/usr/local": "./local",
            "STAGE_UID = 0": f"STAGE_UID = {os.getuid()}",
            "/var/log/bumblebee": "./logs",
            "/Library/LaunchDaemons": "./daemons",
            "/Library/Managed Preferences": "./preferences",
            "$(id -u)": "0",
            "$(/usr/bin/uname -m)": "arm64",
            "ROOT_UID = 0": f"ROOT_UID = {os.getuid()}",
            "/usr/bin/command": "command",
            "/usr/sbin/chown": ":",
            "-uid 0": f"-uid {os.getuid()}",
            "/bin/launchctl": "./launchctl",
            "/usr/bin/defaults": "./defaults",
            "/usr/bin/curl": "./download",
        },
    )
    return rewritten, install_ver, bumblebee_ver


def run_sh(work: Path, script: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["/bin/sh"],
        cwd=work,
        input=script,
        text=True,
        capture_output=True,
        check=False,
        timeout=15,
    )


class InstallerIdempotencyAndBootout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        built = build_installer(ROOT)
        assert built.returncode == 0, built.stderr.decode()
        cls.built_installer = built.stdout.decode()

    def test_install_fallback_requires_usable_staged_binary(self):
        for failure in ("download failed", "/usr/bin/python3 not found"):
            for state in ("missing", "broken", "working"):
                with (
                    self.subTest(failure=failure, state=state),
                    tempfile.TemporaryDirectory() as temp,
                ):
                    work = Path(temp)
                    script, _, _ = setup_installer_sandbox(work, self.built_installer)
                    stage = work / "local/libexec/bumblebee"
                    binary = stage / "bin/bumblebee"
                    marker = stage / ".bumblebee.version"
                    marker.write_text("previous\n")
                    if state == "missing":
                        shutil.rmtree(stage)
                        (work / "db/install.version").unlink()
                    elif state == "broken":
                        binary.write_text("#!/bin/sh\nexit 1\n")

                    if failure == "/usr/bin/python3 not found":
                        script = script.replace("command -v /usr/bin/python3", "false")
                    result = run_sh(work, script)
                    self.assertEqual(
                        result.returncode, 0 if state == "working" else 1, result.stderr
                    )
                    self.assertIn(failure, result.stderr)
                    self.assertIn(
                        "keeping the existing staged binary"
                        if state == "working"
                        else "no usable staged binary",
                        result.stderr,
                    )
                    if state == "working":
                        self.assertEqual(binary.read_text(), "#!/bin/sh\nexit 0\n")
                        self.assertEqual(marker.read_text(), "previous\n")
                    self.assertFalse((work / "launchctl.log").exists())

    def test_missing_python_does_not_run_binary_from_unmanaged_stage(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            script, _, _ = setup_installer_sandbox(work, self.built_installer)
            script = script.replace("command -v /usr/bin/python3", "false")
            parent = work / "local/libexec"
            (parent / "bumblebee/bin/bumblebee").write_text("#!/bin/sh\ntouch ran-binary\n")
            parent.rename(work / "elsewhere")
            parent.symlink_to(work / "elsewhere", target_is_directory=True)

            result = run_sh(work, script)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertFalse((work / "ran-binary").exists())

    def test_stage_requires_managed_directories(self):
        for state in ("owner", "link", "group", "world"):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as temp:
                work = Path(temp)
                script, _, _ = setup_installer_sandbox(work, self.built_installer)
                parent = work / "local/libexec"
                if state == "owner":
                    script = script.replace(f"STAGE_UID = {os.getuid()}", "STAGE_UID = -1")
                elif state == "link":
                    parent.rename(work / "other")
                    parent.symlink_to(work / "other", target_is_directory=True)
                else:
                    (parent / "bumblebee").chmod(0o775 if state == "group" else 0o757)
                result = run_sh(work, script)
                self.assertNotEqual(result.returncode, 0, result.stderr)
                self.assertIn("local", result.stderr)
                self.assertFalse((work / "db/env").exists())
                self.assertFalse((work / "launchctl.log").exists())

    def test_upgrade_publishes_helpers_and_switches_all_jobs(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            script, _, _ = setup_installer_sandbox(work, self.built_installer)
            stage = work / "local/libexec/bumblebee"
            (stage / "bumblebee-run").rename(work / "run")
            (work / "db/install.version").write_text("previous\n")
            for label in LABELS:
                plist = work / "daemons" / f"{label}.plist"
                doc = plistlib.loads(plist.read_bytes())
                doc["ProgramArguments"] = ["./run"]
                plist.write_bytes(plistlib.dumps(doc))
            target = work / "original"
            target.write_text("original")
            target.chmod(0o755)
            for name in ("catalog-select.py", "loki-push.py", "bumblebee-run"):
                (stage / name).unlink(missing_ok=True)
                (stage / name).symlink_to(target)
            result = run_sh(work, script)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(target.read_text(), "original")
            self.assertFalse((work / "run").exists())
            for name in ("catalog-select.py", "loki-push.py", "bumblebee-run"):
                self.assertFalse((stage / name).is_symlink())
                self.assertTrue(os.access(stage / name, os.X_OK))
            for label in LABELS:
                doc = plistlib.loads((work / "daemons" / f"{label}.plist").read_bytes())
                self.assertEqual(
                    doc["ProgramArguments"][0], "./local/libexec/bumblebee/bumblebee-run"
                )
            self.assertIn("bootstrap system", (work / "launchctl.log").read_text())

    def test_idempotency_gate_repairs_missing_helpers_and_interval_drift(self):
        # 1. Missing helper script must not short-circuit.
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            script, _, _ = setup_installer_sandbox(work, self.built_installer)
            wrapper = work / "local/libexec/bumblebee/bumblebee-run"
            wrapper.unlink()
            res = run_sh(work, script)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue(wrapper.is_file())
            self.assertTrue(os.access(wrapper, os.X_OK))
            self.assertIn("bootstrap system", (work / "launchctl.log").read_text())

        # 2. Managed preference StartInterval drift must update findings plists.
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            script, _, _ = setup_installer_sandbox(work, self.built_installer)
            prefs = work / "preferences"
            prefs.mkdir()
            (prefs / "com.example.servermode.plist").write_bytes(
                plistlib.dumps({"BumblebeeFindingsIntervalSeconds": 86400})
            )
            res = run_sh(work, script)
            self.assertEqual(res.returncode, 0, res.stderr)
            for label in ("com.bumblebee.findings-baseline", "com.bumblebee.findings-project"):
                doc = plistlib.loads((work / "daemons" / f"{label}.plist").read_bytes())
                self.assertEqual(doc["StartInterval"], 86400)
            self.assertIn("bootstrap system", (work / "launchctl.log").read_text())

            # 3. Subsequent intact run with matching 86400 interval short-circuits.
            (work / "launchctl.log").unlink()
            res2 = run_sh(work, script)
            self.assertEqual(res2.returncode, 0, res2.stderr)
            self.assertNotIn("bootstrap", (work / "launchctl.log").read_text())

    def test_failure_diagnostic_names_daemon_when_bootstrap_fails(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            script, _, _ = setup_installer_sandbox(work, self.built_installer)
            marker = work / "db/install.version"
            marker.write_text("previous\n")
            label = LABELS[0]
            (work / "fail_bootstrap" / label).touch()

            result = run_sh(work, script)
            self.assertEqual(result.returncode, 5, result.stderr)
            self.assertIn(f"bootstrap failed for {label}", result.stderr)
            self.assertFalse(marker.exists())

    def test_failed_interval_drift_repair_invalidates_completion_marker(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            script, install_ver, _ = setup_installer_sandbox(work, self.built_installer)
            prefs = work / "preferences"
            prefs.mkdir()
            (prefs / "com.example.servermode.plist").write_bytes(
                plistlib.dumps({"BumblebeeFindingsIntervalSeconds": 86400})
            )
            (work / "fail_bootout/com.bumblebee.findings-project").touch()

            # Run 1: plist is updated on disk, bootout fails -> exit non-zero and clear marker.
            res1 = run_sh(work, script)
            self.assertNotEqual(res1.returncode, 0, res1.stderr)
            self.assertIn("com.bumblebee.findings-project", res1.stderr)
            doc = plistlib.loads(
                (work / "daemons/com.bumblebee.findings-project.plist").read_bytes()
            )
            self.assertEqual(doc["StartInterval"], 86400)
            self.assertFalse((work / "db/install.version").exists())

            # Run 2: once bootout can succeed, installer must NOT short-circuit; it retries reload.
            (work / "fail_bootout/com.bumblebee.findings-project").unlink()
            (work / "launchctl.log").unlink()
            res2 = run_sh(work, script)
            self.assertEqual(res2.returncode, 0, res2.stderr)
            log2 = (work / "launchctl.log").read_text()
            self.assertIn("bootout system/com.bumblebee.findings-project", log2)
            self.assertIn("bootstrap system ./daemons/com.bumblebee.findings-project.plist", log2)
            self.assertEqual((work / "db/install.version").read_text().strip(), install_ver)

            # Run 3: after marker is restored and all reloads succeeded, next run short-circuits.
            (work / "launchctl.log").unlink()
            res3 = run_sh(work, script)
            self.assertEqual(res3.returncode, 0, res3.stderr)
            self.assertNotIn("bootstrap", (work / "launchctl.log").read_text())

    def uninstall_script(self, process_tool: str = "false") -> str:
        uninstall_raw = UNINSTALL.read_text()
        replacements = {
            "/var/db/bumblebee": "./db",
            "/usr/local/libexec/bumblebee": "./stage",
            "/usr/local/bin/bumblebee-run": "./run",
            "/var/log/bumblebee": "./logs",
            "/Library/LaunchDaemons": "./daemons",
            "$(id -u)": "0",
            "/bin/launchctl": "./launchctl",
            "/usr/bin/pgrep": f"{process_tool} pgrep",
            "/usr/bin/pkill": f"{process_tool} pkill",
            "sleep 2": ":",
        }
        return rewrite_paths(uninstall_raw, replacements)

    def test_uninstall_stops_only_managed_scans(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            setup_launchctl_mock(work)
            (work / "stage/bin").mkdir(parents=True)
            (work / "stage/bin/bumblebee").touch()
            tool = work / "process"
            tool.write_text(
                """#!/usr/bin/env python3
import re, sys
from pathlib import Path

cmd, *args, pattern = sys.argv[1:]
uid = args[args.index('-U') + 1] if '-U' in args else None
scan = './stage/bin/bumblebee scan'
matched = False
for name, owner, command in [('scan', '0', scan), ('user', '501', scan), ('other', '0', 'echo ' + scan)]:
    if uid not in (None, owner) or not re.search(pattern, command):
        continue
    if name == 'scan' and Path('stopped').exists():
        continue
    matched = True
    with open('selected', 'a') as log:
        print(cmd, name, file=log)
    if cmd == 'pgrep':
        print(name)
    elif name == 'scan' and '-9' in args:
        Path('stopped').touch()
sys.exit(0 if matched else 1)
"""
            )
            tool.chmod(0o755)
            result = run_sh(work, self.uninstall_script("./process"))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((work / "stopped").exists())
            self.assertEqual(
                (work / "selected").read_text().splitlines(),
                ["pgrep scan", "pkill scan", "pkill scan"],
            )
            self.assertFalse((work / "stage").exists())

    def test_uninstall_bootout_verification(self):
        uninstall_script = self.uninstall_script()

        def seed_uninstall(work: Path) -> None:
            setup_launchctl_mock(work)
            (work / "stage/bin").mkdir(parents=True)
            (work / "stage/bin/bumblebee").write_text("bin\n")
            (work / "run").write_text("run\n")
            (work / "stage/bumblebee-run").write_text("run\n")
            (work / "db").mkdir()
            (work / "db/install.version").write_text("v1\n")
            (work / "db/env").write_text("LOKI_URL=https://fixture.invalid/push\n")
            (work / "logs").mkdir()
            (work / "daemons").mkdir()
            for label in (*LABELS, *LEGACY_LABELS):
                (work / "daemons" / f"{label}.plist").write_text("plist\n")
                (work / "loaded" / label).touch()

        # 1. bootout fails (exit 5) and daemon remains loaded -> non-zero exit naming label, state preserved.
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            seed_uninstall(work)
            (work / "fail_bootout/com.bumblebee.findings-baseline").touch()
            res = run_sh(work, uninstall_script)
            self.assertNotEqual(res.returncode, 0, res.stderr)
            self.assertIn("com.bumblebee.findings-baseline", res.stderr)
            self.assertTrue((work / "daemons/com.bumblebee.findings-baseline.plist").exists())
            self.assertTrue((work / "db/install.version").exists())
            self.assertTrue((work / "stage/bin/bumblebee").exists())

        # 2. Job already exited before bootout -> bootout exits 36, print fails -> clean uninstall.
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            seed_uninstall(work)
            (work / "already_exited/com.bumblebee.findings-baseline").touch()
            res = run_sh(work, uninstall_script)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertFalse((work / "db").exists())
            self.assertFalse((work / "stage").exists())
            self.assertFalse((work / "run").exists())

        # 3. Asynchronous bootout -> print succeeds once then fails -> clean uninstall.
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            seed_uninstall(work)
            (work / "async_bootout/com.bumblebee.findings-baseline").write_text("1")
            res = run_sh(work, uninstall_script)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertFalse((work / "db").exists())

    def test_installer_legacy_bootout_verification(self):
        # 1. Legacy bootout fails -> installer exits non-zero naming legacy label, preserves plist and omits marker.
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            script, install_ver, _ = setup_installer_sandbox(work, self.built_installer)
            (work / "db/install.version").unlink()
            (work / "daemons/com.bumblebee.baseline.plist").write_text("legacy\n")
            (work / "loaded/com.bumblebee.baseline").touch()
            (work / "fail_bootout/com.bumblebee.baseline").touch()
            res = run_sh(work, script)
            self.assertNotEqual(res.returncode, 0, res.stderr)
            self.assertIn("com.bumblebee.baseline", res.stderr)
            self.assertTrue((work / "daemons/com.bumblebee.baseline.plist").exists())
            self.assertFalse((work / "db/install.version").exists())

        # 2. Legacy job already exited -> bootout exits 36, print fails -> install succeeds.
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            script, install_ver, _ = setup_installer_sandbox(work, self.built_installer)
            (work / "db/install.version").unlink()
            (work / "daemons/com.bumblebee.baseline.plist").write_text("legacy\n")
            (work / "loaded/com.bumblebee.baseline").touch()
            (work / "already_exited/com.bumblebee.baseline").touch()
            res = run_sh(work, script)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertFalse((work / "daemons/com.bumblebee.baseline.plist").exists())
            self.assertEqual((work / "db/install.version").read_text().strip(), install_ver)
