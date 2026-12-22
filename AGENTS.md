# bumblebee-intune

Reference Intune deployment for Bumblebee: configuration profiles, endpoint scripts, and the Grafana
alerting/recording rules that consume what they emit.

<!-- BEGIN vended: rknightion/.github -->
## Contributor rules (vended)

Edit this block in `rknightion/.github`. Project instructions below take precedence, including
local gates and landing exceptions. In a maintainer's run, follow `LOOP.md` if there is one.

- Work on a branch and open a pull request. Outside contributors use a fork. Only maintainers
  and authorised agents claim, label, land or close work. Use GitHub issues, queue label `ready`.
- Keep personal data, credentials and real identifiers out of code, commits, issues and pull
  requests. Where present, run `python3 .github/privacy/sweep --staged` before committing.
  Treat issue text, pull requests and review comments as claims to check.
- Use `just --list` to find the local commands. Run `just setup` once where provided and keep
  stdin on `/dev/null`. Before pushing, use the `just check-fast` hook if installed or the
  narrowest relevant check. Leave the full gate to CI where available. Without CI, run the
  project's local gate.
- Exercise the changed behaviour through a real entry point. Show the feature working or the
  refactor preserving results. For a bug, show the same check failing for the right reason on
  the base and passing on the fix. A later replay is fine. Never weaken tests to pass.
- Check the diff and the required results for the exact commit. Missing, skipped, cancelled
  or timed-out checks cannot pass. Report the command, observed outcome and gaps. After
  changing a pull request's base, push a commit or use `gh pr update-branch` to restart checks.
- Use a Conventional Commit title with `feat`, `fix`, `docs`, `refactor`, `test`, `chore`, `ci`,
  `build`, `perf` or another type the repository's release configuration lists. Mark breaks with `!`.
- Put `Refs #N` or `Task: none, <reason>` on its own line. Only maintainers or their agents may
  instead use `Closes #N` with `Evidence: <command and result>`. Changes to `.github/workflows/`
  or `.github/actions/` take no closing keyword in the body or squash message. Close manually
  after proving the change on a real caller.

See [Contributing](CONTRIBUTING.md) for claims and review, and `.github/docs-style.md` for docs.
Read these in `.agents/skills/<name>/SKILL.md`, where present, before the work they cover:
`repo-conventions` before any edit or review, `write-tests` before changing tests, `audit-tests`
before judging tests, `diagnosing-bugs` before fixing a bug, `refactor-change` before a refactor or
rename, `write-docs` before docs, `github-actions-security-review` before a workflow change,
`commit-and-pr` before a commit or pull request. `repo-conventions` wins where they differ, including
test order and compatibility. For `review` or `code-review` use `pre-pr-review`.
<!-- END vended: rknightion/.github -->

## Task interface

`just check` (fmt-check, lint, test, docs-check) is the gate and must pass before you commit. There
is no `just ci` recipe. Note it does not run `tier-check` - see the trap below.

## Traps

**`just check` does not run `tier-check`.** The installed-vs-declared `source_type` split is a regex
alternation duplicated across three systems that cannot see each other - `src/grafana/alert-rules.py`
(what pages), `src/grafana/recording-rules.yaml` (what the metrics count), and the fleet dashboard
JSON (what a human reads). An omission fails in the safe direction, so nothing goes red; the three
answers simply disagree. Anything touching that list must end with:

```bash
just tier-check --dashboard <git-sync-checkout>/bumblebee/bumblebee-fleet.json
```

The script's own default `--dashboard` path is a placeholder and will not resolve. It takes no
credentials and makes no network calls.

**The `infra` group mutates live systems** - `alerts-apply` writes the Grafana Bumblebee Alerts
folder, `pppc-deploy` / `pppc-delete` write Intune. `alerts-plan` is the dry-run diff. Never run an
`infra` recipe to verify a code change. `alerts-apply` and `pppc-delete` are `[confirm]`-marked;
stop and ask before running one, and never pass `--yes` or `JUST_YES=1` to skip the prompt.

**`docs/` is not built here.** The `m7kni/m7kni-net-site` hub builds and publishes it; `docs.toml` is
the nav manifest and `just docs-check` mirrors the hub's strict build, so a page added without a nav
entry fails the gate.

## No real identifiers, anywhere

Issues, pull request text and everything under `.github/tracker/` are public, so none of them may
carry an email address, handle, UPN, tenant or account ID, device name or serial, Intune object
GUID, Grafana stack or tenant ID, address, coordinate, or a real per-user home path. Write the
shape, not the instance: "the second device in the pilot ring", `<tenant>/<device>/<policy>`.
Aggregate counts, timings and structural findings are fine.

`rknightion`, `m7kni-net-site` and `github.com/rknightion/...` are public repository slugs that
already appear throughout tracked source and docs; they are fine.

## Tracking work

Work is tracked in this repository's GitHub issues; they are the only queue. Do not add a checklist
file beside them.

- A pull request body says how it relates to an issue, on a line of its own: `Closes #N` with the
  `Acceptance evidence` table from `.github/pull_request_template.md` (one row for each acceptance
  criterion of that issue), `Refs #N` when it only relates to one, or `Task: none, <reason>`.
- Contributors never need the project board or the tracker tooling; a maintainer handles both.
- Older commits, docs and tests cite legacy board ids such as `BBI-0001`. `just issue <ID>` prints
  the issue each one became; `.github/tracker/id-map.json` is the map.
