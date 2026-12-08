#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///

"""Assert the declared-only source_type list is identical everywhere it appears.

Run from the repository root (exits 1 on drift):
    python3 src/grafana/check-tier-consistency.py
    uv run --locked python src/grafana/check-tier-consistency.py --dashboard /path/to/dash.json

WHY THIS EXISTS
---------------
The installed-vs-declared split is the single most load-bearing judgement in the
deployment, and it is expressed as a list duplicated across four places that
cannot see each other:

    src/grafana/alert-rules.py          what pages (DECLARED_ONLY)
    src/grafana/recording-rules.yaml    what the metrics count (3 rules)
    docs/alerting.md                    what the runbook documents
    the external fleet dashboard JSON   what a human reads (--dashboard)

`composer-lock` was added to the first two on 2026-08-11 and missed in the
dashboard. For a fortnight the dashboard classified a composer.lock entry as
INSTALLED while the alerts classified it as declared-only -- the same finding in
two different tiers depending on where you looked, with 14 live packagist
packages behind it. Nothing failed; the two answers simply disagreed.

An omission fails in the safe direction (a false critical, not silence), which
is deliberate -- see the DECLARED_ONLY comment in src/grafana/alert-rules.py --
but "safe" is not "correct", and a disagreement between the dashboard, rules,
docs, and pager is its own bug.

When --dashboard is omitted, all in-repo copies are checked and the external
fleet dashboard JSON is explicitly reported as unchecked rather than skipped
silently. It takes no credentials and makes no network calls.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from collections.abc import Callable
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
DEFAULT_ALERTS = HERE / "alert-rules.py"
DEFAULT_RECORDING_RULES = HERE / "recording-rules.yaml"
DEFAULT_DOCS = REPO_ROOT / "docs" / "alerting.md"

# Match LogQL source_type regex filters (even if the first entry is removed or
# an empty branch like `||` is introduced) as well as bare alternations
# anchored on npm-lockfile for dashboard panels outside a source_type filter.
SOURCE_TYPE_OR_ALT = re.compile(
    r'source_type\s*[!=]~\s*(?:"([a-z0-9_|-]+)"|`([a-z0-9_|-]+)`)|(npm-lockfile[|a-z0-9_-]*)'
)
DOC_LIST_BLOCK = re.compile(
    r"The declared-only list:\s*\r?\n+```[^\n]*\r?\n(.*?)```",
    re.DOTALL,
)


def from_alerts(path: Path = DEFAULT_ALERTS) -> set[str]:
    spec = importlib.util.spec_from_file_location("bumblebee_alert_rules", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"no Python loader for {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    raw = getattr(mod, "DECLARED_ONLY", None)
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"DECLARED_ONLY missing or empty in {path}")
    items = raw.split("|")
    if any(not item for item in items):
        raise ValueError(f"DECLARED_ONLY contains an empty entry in {path}")
    return set(items)


def alternations(text: str) -> list[set[str]]:
    results: list[set[str]] = []
    for g1, g2, g3 in SOURCE_TYPE_OR_ALT.findall(text):
        raw = g1 or g2 or g3
        results.append(set(raw.split("|")))
    return results


def strip_yaml_comments(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


def from_recording_rules(text: str) -> list[set[str]]:
    return alternations(strip_yaml_comments(text))


def from_docs(text: str) -> list[set[str]]:
    results: list[set[str]] = []
    for block in DOC_LIST_BLOCK.findall(text):
        tokens = [tok for tok in re.split(r"[\s|]+", block.strip()) if tok]
        if tokens:
            results.append(set(tokens))
    return results


def iter_json_strings(obj: object) -> list[str]:
    strings: list[str] = []
    stack: list[object] = [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, str):
            strings.append(cur)
        elif isinstance(cur, list):
            stack.extend(cur)
        elif isinstance(cur, dict):
            stack.extend(cur.values())
    return strings


def from_dashboard_json(text: str) -> list[set[str]]:
    data = json.loads(text)
    found: list[set[str]] = []
    for s in iter_json_strings(data):
        found.extend(alternations(s))
    return found


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--alerts",
        type=Path,
        default=DEFAULT_ALERTS,
        help="path to alert-rules.py",
    )
    ap.add_argument(
        "--recording-rules",
        type=Path,
        default=DEFAULT_RECORDING_RULES,
        help="path to recording-rules.yaml",
    )
    ap.add_argument(
        "--docs",
        type=Path,
        default=DEFAULT_DOCS,
        help="path to docs/alerting.md",
    )
    ap.add_argument(
        "--dashboard",
        type=Path,
        default=None,
        help=(
            "path to the external fleet dashboard JSON (Git-Sync working copy); "
            "if omitted, only in-repo copies are checked and it is reported as unchecked"
        ),
    )
    args = ap.parse_args()

    if not args.alerts.is_file():
        print(f"FAIL  alert rules: {args.alerts} not found")
        return 1
    try:
        expected = from_alerts(args.alerts)
    except (ImportError, ValueError, SyntaxError) as exc:
        print(f"FAIL  alert rules: {exc}")
        return 1

    print(f"declared-only list ({len(expected)}): {'|'.join(sorted(expected))}\n")

    problems: list[str] = []

    sources: list[tuple[str, Path, Callable[[str], list[set[str]]]]] = [
        ("recording rules", args.recording_rules, from_recording_rules),
        ("docs", args.docs, from_docs),
    ]
    if args.dashboard is not None:
        sources.append(("dashboard", args.dashboard, from_dashboard_json))

    for label, path, extractor in sources:
        if not path.is_file():
            print(f"SKIP  {label}: {path} not found")
            problems.append(f"{label}: could not be checked ({path} missing)")
            continue
        try:
            found = extractor(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            print(f"FAIL  {label}: invalid JSON in {path} ({exc})")
            problems.append(f"{label}: invalid JSON ({exc})")
            continue
        if not found:
            print(f"SKIP  {label}: no declared-only list found in {path.name}")
            problems.append(f"{label}: no declared-only list found")
            continue
        bad = [s for s in found if s != expected]
        if bad:
            for s in bad:
                missing = sorted(expected - s)
                extra = sorted(s - expected)
                print(f"DRIFT {label}: missing={missing} extra={extra}")
            problems.append(f"{label}: {len(bad)}/{len(found)} occurrences differ")
        else:
            print(f"OK    {label}: {len(found)} occurrence(s) match")

    if args.dashboard is None:
        print(
            "UNCHECKED dashboard: --dashboard not supplied "
            "(external fleet dashboard JSON was not checked)"
        )

    if problems:
        print("\nFAIL")
        for p in problems:
            print(f"  - {p}")
        return 1
    if args.dashboard is None:
        print("\nPASS (partial): in-repo declared-only lists agree; external dashboard unchecked")
    else:
        print("\nPASS: every declared-only list agrees")
    return 0


if __name__ == "__main__":
    sys.exit(main())
