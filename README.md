# bumblebee-intune - macOS Bumblebee deployment for Microsoft Intune

[![Docs](https://img.shields.io/badge/docs-m7kni.io-003f40)](https://m7kni.io/bumblebee-intune/)
[![CI](https://github.com/rknightion/bumblebee-intune/actions/workflows/ci.yml/badge.svg)](https://github.com/rknightion/bumblebee-intune/actions/workflows/ci.yml)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/rknightion/bumblebee-intune/badge)](https://scorecard.dev/viewer/?uri=github.com/rknightion/bumblebee-intune)
[![Licence](https://img.shields.io/github/license/rknightion/bumblebee-intune)](LICENSE)

A working reference for deploying [Bumblebee](https://github.com/perplexityai/bumblebee), a
read-only software supply-chain scanner, to managed macOS endpoints with Microsoft Intune -
including PPPC Full Disk Access automation, four-daemon scheduling, custom attributes, and Grafana
Loki alerting.

Pointing the scanner at a laptop is easy. Running it across a managed fleet so that a clean result
actually means something is not, because almost every way this breaks produces a result that looks
like good news:

- A scan that hits its deadline stops early and still reports `status: "complete"`.
- A scan with no usable exposure catalog reports zero findings, exactly like a clean host.
- A scan without Full Disk Access silently skips `~/Documents`, `~/Desktop` and every browser
  extension, and reports success over the smaller tree.
- A host running an old copy of your install script keeps reporting healthy scans while quietly
  falling out of the alerts meant to watch it.

None of those produce an error. This repository is the deployment shape that catches them.

Follow the [getting-started guide](https://m7kni.io/bumblebee-intune/getting-started/)
for deployment order and checks that confirm scanning and telemetry work. The
installer fetches [Bumblebee exposure catalogs](https://github.com/rknightion/bumblebee-catalog/releases/latest)
so scans can match packages against published malware advisories.

## Deployment architecture

```mermaid
flowchart LR
    subgraph intune["Microsoft Intune"]
        pppc["PPPC profile (deploy-pppc.py)"]
        install["Daily root shell script (installer.sh)"]
        attrs["Custom attributes (exposure + scan summary)"]
    end

    subgraph macos["Managed macOS endpoint"]
        bin["Pinned Bumblebee binary (SHA256 verified)"]
        wrapper["bumblebee-run wrapper (catalog + FDA probe)"]
        d1["LaunchDaemons: findings baseline + project (4h)"]
        d2["LaunchDaemons: inventory baseline + project (daily)"]
        summary["Per-daemon JSON summaries"]
        shipper["NDJSON + catalog_health (loki-push.py)"]
    end

    subgraph grafana["Grafana Loki and alerting"]
        loki["Grafana Loki"]
        rules["Recording rules + 7 alert rules"]
    end

    pppc -->|"grants Full Disk Access"| bin
    install -->|"stages binary + loads daemons"| bin
    install --> d1
    install --> d2
    d1 --> wrapper
    d2 --> wrapper
    wrapper --> bin
    wrapper --> summary
    wrapper --> shipper
    summary -->|"worst-case host state"| attrs
    shipper --> loki
    loki --> rules
```

Two independent reporting paths run side by side: Intune custom attributes report device-level state
in the MDM console with no external dependency, while Grafana Loki provides fleet-wide history,
three-tier finding classification, and silent-failure alerting.

## Quick start

Copy the repository, read the script comments, and set the Loki URL, scan roots and thresholds
before deploying.

```sh
git clone https://github.com/rknightion/bumblebee-intune.git
cd bumblebee-intune
just setup
just test
```

Deployment order matters - the PPPC Full Disk Access profile must be in place before the binary it
authorises:

1. Build the installer into a private temporary directory:

   ```sh
   installer_dir=$(mktemp -d) && just build-installer > "$installer_dir/installer.sh"
   ```

   If the build succeeds, replace the placeholders in the generated `"$installer_dir/installer.sh"`
   (`LOKI_URL`, `PROJECT_ROOTS`, and the exposure catalog source). Do not commit this file.
2. Deploy the PPPC Full Disk Access profile derived from the pinned scanner version:
   `just pppc-deploy`
3. Before running the installer, provision the [root-only Loki token file](https://m7kni.io/bumblebee-intune/telemetry/#the-credential-problem).
   Upload the generated `"$installer_dir/installer.sh"`, not the source template. Upload
   `src/intune/attribute-exposure.sh` and `src/intune/attribute-scan-summary.sh` too, and assign all
   three scripts to managed Macs (keep `src/intune/uninstall.sh` unassigned).
4. Dry-run and apply the Grafana recording and alert rules (`just alerts-plan <your-gcx-context>`).

## What is here

```text
docs/     the published guide
src/
  endpoint/   the wrapper, catalog selection and log shipper that run on the Mac
  intune/     installer, custom attributes, PPPC profile deployment, uninstaller
  grafana/    recording rules, alert rules, and a drift check for the tier model
```

`src/` is the deployment, not an illustration of it. It uses placeholders for the endpoint URL,
scan roots and organisation names. POSIX `sh` and stdlib Python 3 on the endpoint; no third-party
runtime dependencies.

## Start here

| Guide | Covers |
| --- | --- |
| [Silent failure modes](https://m7kni.io/bumblebee-intune/silent-failures/) | Every way this breaks without erroring, and the control that catches each |
| [Getting started](https://m7kni.io/bumblebee-intune/getting-started/) | Prerequisites, deployment order, and how to prove it works |
| [Full Disk Access](https://m7kni.io/bumblebee-intune/full-disk-access/) | The PPPC profile, the cdhash trap, and why you cannot test it over SSH |
| [Scan architecture](https://m7kni.io/bumblebee-intune/architecture/) | Why one scan schedule cannot serve both detection and inventory |
| [Alerting](https://m7kni.io/bumblebee-intune/alerting/) | Installed vs lockfile tiers and seven rules that also watch the monitoring |

## Scope

macOS endpoints managed by Microsoft Intune, scanning as root via LaunchDaemons, shipping NDJSON to
Grafana Loki. The Grafana half is straightforward to swap for another backend; the endpoint and Intune
halves are not backend-specific.

Measured against **bumblebee v0.1.2**. Behaviour a later release may change is flagged where it
matters.

## Layout notes

The published site is built centrally by the [m7kni.io hub](https://github.com/m7kni/m7kni-net-site).
This repo owns `docs/**/*.md` and `docs.toml` and nothing else about the site - `zensical.toml`, the
brand stylesheet, the SEO template, the fonts and the social card are injected at build time and are
gitignored here. A tracked copy of any of them is drift.

## Licence

Apache-2.0. See [LICENSE](LICENSE).
