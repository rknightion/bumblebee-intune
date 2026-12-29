set shell := ["bash", "-euo", "pipefail", "-c"]

# show the task surface
default:
    @just --list

# install the locked Python development tools and check the shell toolchain
setup:
    @command -v uv >/dev/null || (echo "uv not found - install uv" && exit 1)
    @command -v shellcheck >/dev/null || (echo "shellcheck not found - brew install shellcheck (macOS) or apt install shellcheck (Linux CI)" && exit 1)
    uv sync --locked

# write the uploadable Intune installer to stdout
[script('uv', 'run', '--locked', 'python')]
build-installer:
    import subprocess
    import sys
    from pathlib import Path

    installer = Path("src/intune/installer.sh").read_bytes()
    for name in ("catalog-select.py", "bumblebee-run.sh", "loki-push.py"):
        slot = f"\n@@EMBED:{name}@@\n".encode("ascii")
        if installer.count(slot) != 1:
            sys.exit(f"Expected exactly one embed marker for {name}")
        before, after = installer.split(slot)
        delimiter = after.split(b"\n", 1)[0]
        if not delimiter or not before.endswith(b" <<'" + delimiter + b"'"):
            sys.exit(f"Expected a quoted here-document for {name}")

        source = Path("src/endpoint") / name
        try:
            payload = source.read_bytes()
        except OSError as error:
            sys.exit(f"{source}: {error.strerror}")
        if payload and not payload.endswith(b"\n"):
            sys.exit(f"{source}: missing final newline")
        if delimiter in payload.split(b"\n"):
            sys.exit(f"{source}: contains its here-document delimiter")
        installer = before + b"\n" + payload + after

    if b"@@EMBED" in installer:
        sys.exit("Unreplaced embed marker in installer")
    if subprocess.run(["sh", "-n"], input=installer, check=False, timeout=10).returncode:
        sys.exit("Built installer failed sh -n")
    sys.stdout.buffer.write(installer)

# format the justfile and project Python in place
[group('check')]
fmt:
    just --fmt
    uv run --locked ruff format src

# verify formatting -- never mutates
[group('check')]
fmt-check:
    just --fmt --check
    uv run --locked ruff format --check src

# lint Python and every shipped shell script (payloads + LaunchDaemon wrapper)
[group('check')]
[no-exit-message]
lint:
    uv run --locked ruff check src
    shellcheck src/endpoint/*.sh src/intune/*.sh

# type-check the project Python, including the endpoint tests
[group('check')]
[no-exit-message]
typecheck:
    uv run --locked ty check src

# run the endpoint and Grafana unit tests; filter narrows to test_<filter>*.py
[group('check')]
[no-exit-message]
[positional-arguments]
[script('uv', 'run', '--locked', 'python')]
test filter="":
    import sys
    import unittest

    pattern = f"test_{sys.argv[1]}*.py"
    suite = unittest.TestSuite(
        unittest.TestLoader().discover(directory, pattern=pattern)
        for directory in ("src/endpoint", "src/grafana")
    )
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        sys.exit(1)
    if not result.testsRun and not result.skipped:
        sys.exit(5)

# validate docs.toml nav matches docs/*.md -- mirrors the hub's strict build
[group('check')]
[script('uv', 'run', '--locked', 'python')]
docs-check:
    import pathlib
    import sys
    import tomllib

    manifest = pathlib.Path("docs.toml")
    docs = pathlib.Path("docs")
    errors = []

    with manifest.open("rb") as fh:
        cfg = tomllib.load(fh)

    def targets(value):
        if isinstance(value, str):
            yield value
        elif isinstance(value, list):
            for item in value:
                yield from targets(item)
        elif isinstance(value, dict):
            for item in value.values():
                yield from targets(item)

    seen = set()
    for entry in cfg.get("site", {}).get("nav", []):
        for target in targets(entry):
            seen.add(target)
            if not (docs / target).is_file():
                errors.append(f"nav points at docs/{target}, which does not exist")

    for page in sorted(docs.rglob("*.md")):
        rel = page.relative_to(docs).as_posix()
        if rel.startswith(("includes/", "superpowers/")) or rel == "404.md":
            continue
        if rel not in seen:
            errors.append(f"docs/{rel} exists but is not in the nav")

    for key in ("name", "description", "author"):
        if not cfg.get("site", {}).get(key):
            errors.append(f"[site].{key} is missing or empty")

    if errors:
        print("\n".join(f"  - {e}" for e in errors))
        sys.exit(1)
    print(f"docs.toml OK - {len(seen)} pages in nav")

# the full gate -- exactly what CI enforces
[group('check')]
check: tier-check fmt-check lint typecheck test docs-check

# compare the in-repo declared-only source_type lists; pass --dashboard <path> to include the fleet dashboard
[group('check')]
tier-check *args:
    uv run --locked python src/grafana/check-tier-consistency.py {{ args }}

# preview Grafana alert rules without pushing them (gcx auth required)
[group('infra')]
alerts-plan context:
    uv run --locked python src/grafana/alert-rules.py --context {{ quote(context) }}

# apply Grafana alert rule changes -- mutates the Bumblebee Alerts folder (gcx auth required)
[confirm('apply Grafana alert rule changes now?')]
[group('infra')]
alerts-apply context:
    uv run --locked python src/grafana/alert-rules.py --context {{ quote(context) }} --apply

# show current Full Disk Access PPPC profile status via Microsoft Graph (creds required)
[group('infra')]
pppc-status:
    uv run --locked python src/intune/deploy-pppc.py --status

# create/update the Full Disk Access PPPC profile and assign it (Graph creds required)
[group('infra')]
pppc-deploy:
    uv run --locked python src/intune/deploy-pppc.py

# delete the Full Disk Access PPPC profile from Intune (Graph creds required)
[confirm('delete the PPPC profile from Intune now?')]
[group('infra')]
pppc-delete:
    uv run --locked python src/intune/deploy-pppc.py --delete

# GitHub issues and the rknightion Project; maintainers only (needs the tracker tools and credentials)
[group('tracker')]
[positional-arguments]
tracker *args:
    #!/usr/bin/env bash
    set -euo pipefail
    export TRACKER_REPO=rknightion/bumblebee-intune TRACKER_PROJECT_OWNER=rknightion TRACKER_PROJECT=7
    export TRACKER_ISSUE_IDENTITY=app TRACKER_PROJECT_IDENTITY=user
    exec tracker-with-token "$@"

# print the issue a legacy board id (BBI-0001) became
[group('tracker')]
issue id:
    TRACKER_REPO=rknightion/bumblebee-intune tracker legacy {{ quote(id) }}
