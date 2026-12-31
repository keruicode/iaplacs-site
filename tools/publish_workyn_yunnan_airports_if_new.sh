#!/usr/bin/env bash

source "$(dirname "${BASH_SOURCE[0]}")/runtime_paths.sh"

# Cron-safe wrapper for the Yunnan airport WORK_yn product. It publishes only
# completed WRF runs and records their source signatures for cheap frequent checks.
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

SCRIPT_DIR="$(iaplacs_runtime_root "$SCRIPT_DIR")"
WORK_YN_ROOT="${WORK_YN_ROOT:-/data1/elpt_2022_00083/zhoubj/WORK_yn}"
PUBLISHER="${PUBLISHER:-$IAPLACS_SCRIPT_DIR/publish_worknx_yunnan_airports_to_github.sh}"
STATE_DIR="${STATE_DIR:-$SCRIPT_DIR/state}"
LAST_PREFIX_FILE="${LAST_PREFIX_FILE:-$STATE_DIR/yunnan_airport_last_published.txt}"
# Grid sizes vary; completeness comes from WRF success and readable Time records.
MIN_WRFOUT_BYTES="${MIN_WRFOUT_BYTES:-1}"
MIN_TIME_COUNT="${MIN_TIME_COUNT:-14}"
NCDUMP_BIN="${NCDUMP_BIN:-/public/software/apps/conda/latest/bin/ncdump}"

dry_run=0
force=0
for arg in "$@"; do
  case "$arg" in
    --dry-run) dry_run=1 ;;
    --force) force=1 ;;
    *)
      echo "Usage: $(basename "$0") [--dry-run] [--force]" >&2
      exit 64
      ;;
  esac
done

if [[ ! -d "$WORK_YN_ROOT" ]]; then
  echo "ERROR: WORK_YN_ROOT not found: $WORK_YN_ROOT" >&2
  exit 1
fi
if [[ ! -x "$PUBLISHER" ]]; then
  echo "ERROR: publisher is not executable: $PUBLISHER" >&2
  exit 1
fi
if [[ ! -x "$NCDUMP_BIN" ]]; then
  NCDUMP_BIN="$(command -v ncdump || true)"
fi
if [[ -z "$NCDUMP_BIN" || ! -x "$NCDUMP_BIN" ]]; then
  echo "ERROR: ncdump is required to inspect WORK_yn Time count" >&2
  exit 127
fi
if [[ ! "$MIN_TIME_COUNT" =~ ^[1-9][0-9]*$ ]]; then
  echo "ERROR: MIN_TIME_COUNT must be a positive integer" >&2
  exit 64
fi
if [[ ! "$MIN_WRFOUT_BYTES" =~ ^[1-9][0-9]*$ ]]; then
  echo "ERROR: MIN_WRFOUT_BYTES must be a positive integer" >&2
  exit 64
fi

mkdir -p "$STATE_DIR"
exec 6>"$STATE_DIR/yunnan_airport_check.lock"
if ! flock -n 6; then
  echo "$(date '+%F %T') Yunnan airport check already running; skip"
  exit 0
fi

latest_source=""
latest_prefix=""
latest_size=""
latest_epoch=""
latest_time_count=""
latest_complete=0
latest_regional_domain=""
latest_regional_size=""
latest_regional_epoch=""
latest_regional_time_count=""

wrf_time_count() {
  "$NCDUMP_BIN" -h "$1" 2>/dev/null | awk '/Time = UNLIMITED/ && !seen { gsub(/[^0-9]/, "", $0); print; seen=1 }'
}

wrf_completed_successfully() {
  local rsl_file
  rsl_file="$(dirname "$1")/rsl.error.0000"
  [[ -f "$rsl_file" ]] && tail -n 200 "$rsl_file" | grep 'SUCCESS COMPLETE WRF' >/dev/null
}

# Only inspect canonical outputs in dated runs. A renamed backup can be larger
# or newer than the live file and must not trigger publication.
while IFS= read -r source_path; do
  wrf_completed_successfully "$source_path" || continue
  run_dir="${source_path%/gfs/wrf/*}"
  stamp="${run_dir##*/}"
  read -r source_epoch source_size < <(stat -c '%Y %s' "$source_path") || continue
  (( source_size >= MIN_WRFOUT_BYTES )) || continue
  time_count="$(wrf_time_count "$source_path")" || continue
  [[ "$time_count" =~ ^[0-9]+$ ]] && (( time_count >= MIN_TIME_COUNT )) || continue
  latest_prefix="${stamp:0:8}_${stamp:8:2}"
  latest_source="$source_path"
  latest_size="$source_size"
  latest_epoch="$source_epoch"
  latest_time_count="$time_count"
  latest_complete=1
  latest_regional_domain="d01"
  latest_regional_size="$source_size"
  latest_regional_epoch="$source_epoch"
  latest_regional_time_count="$time_count"
  nested_source="${source_path/wrfout_d01_/wrfout_d02_}"
  if [[ -f "$nested_source" ]]; then
    nested_time_count="$(wrf_time_count "$nested_source")"
    if [[ "$nested_time_count" =~ ^[0-9]+$ ]] && (( nested_time_count >= MIN_TIME_COUNT )); then
      latest_regional_domain="d02"
      read -r latest_regional_epoch latest_regional_size < <(stat -c '%Y %s' "$nested_source")
      latest_regional_time_count="$nested_time_count"
    fi
  fi
  break
done < <(iaplacs_wrf_candidates "$WORK_YN_ROOT")

if [[ -z "$latest_prefix" ]]; then
  echo "No completed WORK_yn wrfout found."
  exit 0
fi

latest_signature="${latest_prefix}|${latest_size}|${latest_epoch}|${latest_time_count}|${latest_complete}|${latest_regional_domain}|${latest_regional_size}|${latest_regional_epoch}|${latest_regional_time_count}"
last_signature=""
if [[ -f "$LAST_PREFIX_FILE" ]]; then
  last_signature="$(tr -d '\r\n' < "$LAST_PREFIX_FILE")"
fi

if [[ "$force" != "1" && "$latest_signature" == "$last_signature" ]]; then
  echo "Yunnan airport source unchanged; run=$latest_prefix Time=$latest_time_count complete=$latest_complete source=$latest_source"
  exit 0
fi

if [[ "$dry_run" == "1" ]]; then
  echo "Would publish Yunnan airport run $latest_prefix; Time=$latest_time_count complete=$latest_complete source=$latest_source; previous=${last_signature:-none}"
  exit 0
fi

# Publish the exact completed source selected above.  The output root can still
# contain an older incomplete directory from before this guard was introduced;
# --latest would sort by output mtime and could republish that stale product.
"$PUBLISHER" --run "$latest_prefix"
printf '%s\n' "$latest_signature" > "$LAST_PREFIX_FILE.tmp.$$"
mv "$LAST_PREFIX_FILE.tmp.$$" "$LAST_PREFIX_FILE"
if [[ -n "${AUDIT_CYCLE_DIR:-}" ]]; then
  : > "$AUDIT_CYCLE_DIR/yunnan.defer"
fi
echo "Recorded Yunnan airport source signature: $latest_signature"
