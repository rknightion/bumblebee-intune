"""Exercise the installer build without running it against a managed Mac."""

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = Path("src/intune/installer.sh")
PAYLOADS = {
    b'/bin/cat > "$CAT_SELECT_PY"': "catalog-select.py",
    b'/bin/cat > "$RUN"': "bumblebee-run.sh",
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

    def test_installer_requires_protected_token_file_before_acquiring_release(self):
        built = build_installer(ROOT)
        self.assertEqual(built.returncode, 0, built.stderr.decode())
        for state in ("missing", "group-readable", "symlink"):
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
                self.assertIn("missing or unsafe token file", result.stderr)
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
