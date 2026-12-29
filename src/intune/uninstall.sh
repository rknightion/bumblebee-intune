#!/bin/sh
# bumblebee Intune UNINSTALL (macOS, deviceShellScript). Runs as root.
#
# Unassigning the installer does NOT remove anything: the four LaunchDaemons
# keep running, and the staged binary and state directory stay in place.
# Intune has no uninstall semantics for a deviceShellScript, so removal has
# to be its own assigned script.
#
# HOW TO USE: assign this to the devices you want bumblebee removed from, and
# make sure the "Bumblebee installer" script is NOT also assigned to them --
# it runs daily and would reinstall. Exclude them from the installer with an
# assignment filter first, then assign this.
#
# Idempotent and safe to leave assigned: once everything is gone it exits 0
# without doing anything. It removes only paths this deployment created.
set -eu

LABELS="com.bumblebee.findings-baseline com.bumblebee.findings-project com.bumblebee.inventory-baseline com.bumblebee.inventory-project com.bumblebee.baseline com.bumblebee.project"
DAEMON_DIR=/Library/LaunchDaemons
STAGE_DIR=/usr/local/libexec/bumblebee
DB_DIR=/var/db/bumblebee
LOG_DIR=/var/log/bumblebee
OLD_RUN=/usr/local/bin/bumblebee-run

log() { /bin/echo "$(date -u +%FT%TZ) bumblebee-uninstall: $*" >&2; }

if [ "$(id -u)" -ne 0 ]; then
  log "ERROR: must run as root (got uid=$(id -u))"; exit 1
fi

# Unload a LaunchDaemon if present. Returns 0 when unloaded, 2 when not loaded,
# and 1 if still loaded after bootout (allowing for async unload or an
# already-exited job).
bootout_if_loaded() {
  _label="$1"
  /bin/launchctl print "system/$_label" >/dev/null 2>&1 || return 2
  if /bin/launchctl bootout "system/$_label" 2>/dev/null; then
    _tries=0
    while /bin/launchctl print "system/$_label" >/dev/null 2>&1; do
      [ "$_tries" -ge 5 ] && return 1
      _tries=$((_tries + 1))
      sleep 1
    done
    return 0
  fi
  /bin/launchctl print "system/$_label" >/dev/null 2>&1 || return 0
  return 1
}

# 1. Stop and unload the daemons first, so nothing is mid-scan while we delete
#    the binary underneath it.
failed_labels=""
for l in $LABELS; do
  rc=0
  bootout_if_loaded "$l" || rc=$?
  case "$rc" in
    0)
      log "booted out $l"
      /bin/rm -f "$DAEMON_DIR/$l.plist"
      ;;
    2)
      /bin/rm -f "$DAEMON_DIR/$l.plist"
      ;;
    *)
      log "ERROR: $l is still loaded after bootout"
      failed_labels="$failed_labels $l"
      ;;
  esac
done

if [ -n "$failed_labels" ]; then
  log "ERROR: failed to boot out LaunchDaemon(s):$failed_labels; aborting uninstall"
  exit 1
fi

# 2. Give any in-flight scan a moment to notice, then stop it.
scan_pattern="^$STAGE_DIR/bin/bumblebee( |$)"
if /usr/bin/pgrep -U 0 -f "$scan_pattern" >/dev/null 2>&1; then
  /usr/bin/pkill -U 0 -f "$scan_pattern" 2>/dev/null || true
  sleep 2
  /usr/bin/pkill -9 -U 0 -f "$scan_pattern" 2>/dev/null || true
  if remaining=$(/usr/bin/pgrep -U 0 -f "$scan_pattern" 2>/dev/null) && [ -n "$remaining" ]; then
    log "ERROR: scan process still running after SIGKILL (pids: $(printf '%s' "$remaining" | /usr/bin/tr '\n' ' '))"
    exit 1
  fi
  log "terminated running scans"
fi

# 3. Remove the staged wrapper with its helpers, then the legacy copy.
/bin/rm -rf "$STAGE_DIR"
if [ ! -L "${OLD_RUN%/*}" ]; then /bin/rm -f "$OLD_RUN"; fi

# 4. Remove state. The env file holds the endpoint URL and catalog settings.
#    Retain the existing env cleanup, then remove the whole state directory,
#    including the separately provisioned loki-token file.
if [ -f "$DB_DIR/env" ]; then
  /usr/bin/perl -e 'open(F,">","/var/db/bumblebee/env") or exit 0; print F "\0" x 4096; close F;' 2>/dev/null || true
fi
/bin/rm -rf "$DB_DIR"

# 5. Logs last, so the steps above are still recorded if someone is watching.
/bin/rm -rf "$LOG_DIR"

log "uninstall complete; removed daemons, staged binary, state and logs"
exit 0
