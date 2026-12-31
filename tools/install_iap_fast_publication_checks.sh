#!/usr/bin/env bash

source "$(dirname "${BASH_SOURCE[0]}")/runtime_paths.sh"

# Install frequent, overlap-safe publication checks without changing unrelated
# user cron entries.
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

SCRIPT_DIR="$(iaplacs_runtime_root "$SCRIPT_DIR")"
RUNTIME_ROOT="${RUNTIME_ROOT:-$SCRIPT_DIR}"
if [[ ! -x "$(iaplacs_script_root "$RUNTIME_ROOT")/audit_iap_forecast_publication.sh" ]]; then
  RUNTIME_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
fi

ENTRY_ROOT="$(iaplacs_script_root "$RUNTIME_ROOT")"
AUDITOR="$ENTRY_ROOT/audit_iap_forecast_publication.sh"
YUNNAN_CHECK="$ENTRY_ROOT/publish_workyn_yunnan_airports_if_new.sh"
CYCLE="$ENTRY_ROOT/run_website_cycle.sh"
LOG_DIR="$RUNTIME_ROOT/logs"
ARCHIVE_DIR="$RUNTIME_ROOT/crontab_archive"
STAMP="$(date +%Y%m%d_%H%M%S)"
mkdir -p "$LOG_DIR" "$ARCHIVE_DIR"
BACKUP="$(mktemp "$ARCHIVE_DIR/crontab-before-fast-checks-$STAMP.XXXXXXXX")"
CRON_TMP="$(mktemp "$ARCHIVE_DIR/.crontab.XXXXXXXX")"
CRON_ERROR="$(mktemp "$ARCHIVE_DIR/.crontab-error.XXXXXXXX")"

cleanup() {
  rm -f -- "$CRON_TMP" "$CRON_ERROR"
}
trap cleanup EXIT

[[ -x "$AUDITOR" ]] || {
  echo "ERROR: publication auditor is not executable: $AUDITOR" >&2
  exit 1
}
[[ -x "$YUNNAN_CHECK" ]] || {
  echo "ERROR: Yunnan check is not executable: $YUNNAN_CHECK" >&2
  exit 1
}

mkdir -p "$LOG_DIR" "$ARCHIVE_DIR"
if ! LC_ALL=C crontab -l > "$BACKUP" 2> "$CRON_ERROR"; then
  if grep -q '^no crontab for ' "$CRON_ERROR"; then
    : > "$BACKUP"
  else
    cat "$CRON_ERROR" >&2
    echo 'ERROR: cannot read crontab; refusing to overwrite it' >&2
    exit 1
  fi
fi

for dependency in run_website_cycle.sh run_plot_job.sh submit_plot_job.sh plot_scheduler.sh require_plot_compute.sh plot_runtime.py; do
  [[ -s "$ENTRY_ROOT/$dependency" ]] || {
    echo "ERROR: plot scheduler dependency missing: $dependency" >&2
    exit 1
  }
done
# Refuse malformed managed blocks rather than silently removing trailing jobs.
if ! awk '
  /^# IAPLACS fast publication checks begin$/ {
    if (block != "") bad=1; block="fast"; next
  }
  /^# IAPLACS BJT06 early publication begin$/ {
    if (block != "") bad=1; block="early"; next
  }
  /^# IAPLACS fast publication checks end$/ {
    if (block != "fast") bad=1; block=""; next
  }
  /^# IAPLACS BJT06 early publication end$/ {
    if (block != "early") bad=1; block=""; next
  }
  END { if (bad || block != "") exit 1 }
' "$BACKUP"; then
  echo 'ERROR: malformed Website cron block; original crontab left unchanged' >&2
  exit 1
fi
awk -v legacy_publisher="$ENTRY_ROOT/publish_worknx_ningxia_to_github.sh" \
  -v auditor="$AUDITOR" -v yunnan="$YUNNAN_CHECK" \
  -v early="$ENTRY_ROOT/publish_bjt06_partial_forecasts.sh" '
  /^# IAPLACS fast publication checks begin$/ { managed=1; next }
  /^# IAPLACS fast publication checks end$/ { managed=0; next }
  managed { next }
  /^# IAPLACS BJT06 early publication begin$/ { early_block=1; next }
  /^# IAPLACS BJT06 early publication end$/ { early_block=0; next }
  early_block { next }
  $6 == auditor || $6 == yunnan || $6 == early { next }
  $1 == "55" && $2 == "*" && $3 == "*" && $4 == "*" && $5 == "*" && $6 == legacy_publisher { next }
  { print }
' "$BACKUP" > "$CRON_TMP"

cat >> "$CRON_TMP" <<EOF
# IAPLACS fast publication checks begin
*/2 * * * * /bin/bash $CYCLE >> $LOG_DIR/publication-audit-submit.log 2>&1
# IAPLACS fast publication checks end
EOF

crontab "$CRON_TMP"
echo "Archived previous crontab: $BACKUP"
crontab -l
