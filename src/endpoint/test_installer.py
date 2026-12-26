"""Exercise the installer build without running it against a managed Mac."""

import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = Path("src/intune/installer.sh")
PAYLOADS = {
    b"CAT_SELECT_PY": "catalog-select.py",
    b"RUN": "bumblebee-run.sh",
    b"LOKI_PY": "loki-push.py",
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

        for target, filename in PAYLOADS.items():
            with self.subTest(filename=filename):
                writer = re.search(
                    rb"(?m)^/bin/cat > \"\$" + target + rb"\" <<'(?P<end>\w+)'\n"
                    rb"(?P<payload>[\s\S]*?)^(?P=end)$",
                    installer,
                )
                if writer is None:
                    self.fail(f"No here-document writes {filename} in the installer")
                self.assertEqual(writer["payload"], (ROOT / "src/endpoint" / filename).read_bytes())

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
