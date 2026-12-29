"""Exercise the LaunchDaemon wrapper with a scanner that records its arguments."""

import json
import os
import plistlib
import shutil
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
            "/usr/bin/curl",
            "/bin/hostname",
        ):
            script = script.replace(path, f".{path}")
        (self.work / "run.sh").write_text(script)
        self.db = self.work / "var/db/bumblebee"
        self.db.mkdir(parents=True, mode=0o700)
        (self.db / "env").write_text("LOKI_URL=https://fixture.invalid/push\n")
        self.token_file = self.db / "loki-token"
        self.token_file.write_text("test-only-value\n")
        self.token_file.chmod(0o600)
        lib = self.work / "usr/local/libexec/bumblebee"
        (lib / "bin").mkdir(parents=True)
        (lib / "catalog-select.py").write_text(
            'import os, sys\nos.mkdir(sys.argv[2])\nprint("{}")\n'
        )
        # Run the real shipper with synthetic ownership and a network boundary stub.
        shipper = Path(__file__).with_name("loki-push.py").resolve()
        (lib / "loki-push.py").write_text(
            f"""import gzip, io, json, os, runpy, sys, urllib.error, urllib.request
from http import HTTPStatus
from contextlib import nullcontext
from types import SimpleNamespace

def send(req, timeout):
    payload = json.loads(gzip.decompress(req.data))
    with open("requests", "a") as capture:
        print(json.dumps({{"url": req.full_url, "argv": sys.argv[1:],
                           "authenticated": req.get_header("Authorization") == "Bearer test-only-value",
                           "forwarded_auth": "Authorization" in req.headers,
                           "payload": payload}}), file=capture)
    if payload["streams"][0]["stream"]["record_type"] == "catalog_health":
        raise urllib.error.HTTPError(req.full_url, 400, "test error", None, io.BytesIO(b"test-only-value"))
    return nullcontext(SimpleNamespace(status=HTTPStatus.NO_CONTENT))

urllib.request.urlopen = send
shipper = runpy.run_path({str(shipper)!r})
shipper["load_token"].__globals__["ROOT_UID"] = os.getuid()
sys.exit(shipper["main"]())
"""
        )
        self.scanner = lib / "bin/bumblebee"
        self.scanner.write_text(
            "#!/bin/sh\nprintf '%s\\n' \"$@\" > args\n"
            'while [ "$#" -gt 1 ] && [ "$1" != --output-file ]; do shift; done\n'
            'if [ -f fixture.ndjson ] && [ "${2:-/dev/null}" != /dev/null ]; then\n'
            '  cat fixture.ndjson > "$2"\n'
            "fi\n"
        )
        self.scanner.chmod(0o755)
        (self.work / "bin").mkdir()
        hostname = self.work / "bin/hostname"
        hostname.write_text("#!/bin/sh\necho test\n")
        hostname.chmod(0o755)

    def run_wrapper(self, *args, check=True):
        return subprocess.run(
            ["/bin/sh", "run.sh", *args],
            cwd=self.work,
            env={"TMPDIR": str(self.work)},
            timeout=10,
            check=check,
            capture_output=True,
            text=True,
        )

    def scan(self, *args):
        self.run_wrapper(*args)
        return (self.work / "args").read_text().splitlines()

    def test_ships_scan_and_health_records_from_protected_token_file(self):
        log = self.work / "var/log/bumblebee/run-findings-project.err"
        fixture = self.work / "fixture.ndjson"
        for has_output in (True, False):
            with self.subTest(has_output=has_output):
                if has_output:
                    fixture.write_text(
                        '{"record_type":"finding"}\n{"record_type":"scan_summary","status":"complete"}\n'
                    )
                else:
                    fixture.unlink()
                result = self.run_wrapper("findings", "project", "15m")
                sent = self.work / "requests"
                records = {}
                for line in sent.read_text().splitlines():
                    request = json.loads(line)
                    self.assertTrue(request["authenticated"])
                    self.assertFalse(request["forwarded_auth"])
                    self.assertEqual(request["url"], "https://fixture.invalid/push")
                    self.assertNotIn("test-only-value", " ".join(request["argv"]))
                    stream = request["payload"]["streams"][0]
                    records[stream["stream"]["record_type"]] = json.loads(stream["values"][0][1])
                sent.unlink()
                expected = {"finding", "scan_summary"} if has_output else {"agent_health"}
                self.assertEqual(set(records), expected | {"catalog_health"})
                if has_output:
                    summary = json.loads((self.db / "summary/findings_project.json").read_text())
                    self.assertEqual(summary["status"], "complete")
                    self.assertEqual(records["scan_summary"]["status"], "complete")
                else:
                    self.assertEqual(records["agent_health"]["status"], "scan_no_output")
                self.assertIn("status=400", log.read_text())
                self.assertNotIn("test-only-value", log.read_text() + result.stderr + result.stdout)

    def test_rejects_unsafe_token_before_scan_or_ship(self):
        for state in ("empty", "multiline", "unprotected-directory", "fifo"):
            with self.subTest(state=state):
                if state == "empty":
                    self.token_file.write_text("")
                elif state == "multiline":
                    self.token_file.write_text("test-only-value\nsecond-line\n")
                elif state == "unprotected-directory":
                    self.token_file.write_text("test-only-value\n")
                    self.db.chmod(0o750)
                else:
                    self.db.chmod(0o700)
                    self.token_file.unlink()
                    os.mkfifo(self.token_file, 0o600)
                result = self.run_wrapper("findings", "project", "15m", check=False)
                self.assertEqual(result.returncode, 1)
                self.assertFalse((self.work / "args").exists())
                self.assertFalse((self.work / "requests").exists())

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
                "RUN": "./run.sh",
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

    def test_catalog_refresh_rejects_unusable_json_and_keeps_cached(self):
        shutil.copyfile(
            Path(__file__).with_name("catalog-select.py"),
            self.work / "usr/local/libexec/bumblebee/catalog-select.py",
        )
        osv_dir = self.db / "osv"
        osv_dir.mkdir(parents=True)
        cached_catalog = json.dumps(
            {
                "schema_version": "0.1.0",
                "entries": [{"id": "MAL-good", "ecosystem": "npm", "name": "p", "versions": ["1"]}],
            }
        )
        cached_meta = json.dumps({"generated_at": "2026-12-26T00:00:00Z"})
        (osv_dir / "osv-malicious.json").write_text(cached_catalog)
        (osv_dir / "catalog-meta.json").write_text(cached_meta)
        (self.db / "env").write_text(
            "LOKI_URL=https://fixture.invalid/push\n"
            "CATALOG_BASE_URL=https://fixture.invalid/catalogs\n"
            "CATALOG_ASSETS='osv-malicious.json'\n"
            "CATALOG_METAS='catalog-meta.json'\n"
        )
        (self.work / "fixture.ndjson").write_text(
            '{"record_type":"scan_summary","status":"complete"}\n'
        )

        serve_dir = self.work / "remote"
        serve_dir.mkdir()
        curl_dir = self.work / "usr/bin"
        curl_dir.mkdir(parents=True)
        curl = curl_dir / "curl"
        curl.write_text(
            "#!/bin/sh\n"
            'out=""\n'
            'url=""\n'
            'while [ "$#" -gt 0 ]; do\n'
            '  case "$1" in\n'
            '    -o) out="$2"; shift 2 ;;\n'
            "    -*) shift ;;\n"
            '    *) url="$1"; shift ;;\n'
            "  esac\n"
            "done\n"
            'cp "./remote/${url##*/}" "$out"\n'
        )
        curl.chmod(0o755)

        unusable_catalogs = [
            '{"error": "rate limit"}',
            '{"schema_version": "0.1.0", "entries": []}',
            '{"schema_version": "9.9.9", "entries": [{"id": "MAL-1"}]}',
            "[1, 2, 3]",
        ]
        log = self.work / "var/log/bumblebee/run-findings-project.err"
        for body in unusable_catalogs:
            with self.subTest(body=body):
                (serve_dir / "osv-malicious.json").write_text(body)
                (serve_dir / "catalog-meta.json").write_text('["not-an-object"]')
                self.run_wrapper("findings", "project", "15m")
                self.assertEqual((osv_dir / "osv-malicious.json").read_text(), cached_catalog)
                self.assertEqual((osv_dir / "catalog-meta.json").read_text(), cached_meta)
                self.assertIn("WARN:", log.read_text())

        valid_catalog = json.dumps(
            {
                "schema_version": "0.1.0",
                "entries": [{"id": "MAL-new", "ecosystem": "npm", "name": "q", "versions": ["2"]}],
            }
        )
        valid_meta = json.dumps({"generated_at": "2026-12-26T12:00:00Z"})
        (serve_dir / "osv-malicious.json").write_text(valid_catalog)
        (serve_dir / "catalog-meta.json").write_text(valid_meta)
        self.run_wrapper("findings", "project", "15m")
        self.assertEqual((osv_dir / "osv-malicious.json").read_text(), valid_catalog)
        self.assertEqual((osv_dir / "catalog-meta.json").read_text(), valid_meta)
