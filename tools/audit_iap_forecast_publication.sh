#!/usr/bin/env bash

source "$(dirname "${BASH_SOURCE[0]}")/runtime_paths.sh"

# Frequent publication auditor for IAP. It validates the public GitHub Pages
# catalog from server02, then repairs only incomplete already-rendered runs.
# Model directories under zhoubj are read-only inputs.
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

SCRIPT_DIR="$(iaplacs_runtime_root "$SCRIPT_DIR")"
LOG_DIR="${LOG_DIR:-$SCRIPT_DIR/logs}"
GITHUB_HOST="${GITHUB_HOST:-server02}"
PUBLIC_CATALOG_URL="${PUBLIC_CATALOG_URL:-https://iaplacs.xyz/data/current/forecast-runs.json}"
OUTPUT_AUDIT_RUNS="${OUTPUT_AUDIT_RUNS:-5}"
MODEL_AUDIT_RUNS="${MODEL_AUDIT_RUNS:-8}"
PYTHON_BIN="${PYTHON_BIN:-/public/software/apps/conda/latest/bin/python3}"
NCDUMP_BIN="${NCDUMP_BIN:-/public/software/apps/conda/latest/bin/ncdump}"
# A frequent audit must never queue behind a long renderer. Skip a busy service
# and let the next scheduled audit retry it instead.
export PUBLISH_LOCK_WAIT_SECONDS="${PUBLISH_LOCK_WAIT_SECONDS:-0}"
DRY_RUN=0
SERVICE=all
AUDIT_PHASE="${AUDIT_PHASE:-all}"
case "$AUDIT_PHASE" in models|latest|history|all) ;; *) exit 64 ;; esac
ACTION_BUSY=0
MISSING_RENDER_REPAIRS=0
ACTION_FAILURES=0
ACTION_SUCCEEDED=0
PRIORITY_VISIBILITY_RUN=""
PUBLISH_RETRY_ATTEMPTS="${PUBLISH_RETRY_ATTEMPTS:-3}"
PUBLISH_RETRY_DELAY_SECONDS="${PUBLISH_RETRY_DELAY_SECONDS:-15}"
[[ "$PUBLISH_RETRY_ATTEMPTS" =~ ^[1-5]$ && "$PUBLISH_RETRY_DELAY_SECONDS" =~ ^[0-9]{1,3}$ ]] || {
  echo "ERROR: invalid publication retry configuration" >&2
  exit 64
}

usage() {
  cat <<'EOF'
Usage: audit_iap_forecast_publication.sh [--dry-run] [--service ningxia|xinjiang|yunnan]

Checks the latest rendered IAP products against the public catalog. A missing
regional or nationwide hourly sequence is republished from its existing output
directory. Completed model runs that have not yet been rendered are submitted
to the normal Slurm pipeline.
EOF
}

while (( $# )); do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    --service)
      SERVICE="${2:-}"
      case "$SERVICE" in ningxia|xinjiang|yunnan) ;; *) usage >&2; exit 64 ;; esac
      shift 2 ;;
    *) usage >&2; exit 64 ;;
  esac
done

# Services run sequentially inside one allocation; failures still allow the next.
dispatch_services() {
  local service failed=0
  local -a arguments=()
  for service in ningxia xinjiang yunnan; do
    arguments=(--service "$service")
    (( DRY_RUN )) && arguments+=(--dry-run)
    if bash "$IAPLACS_SCRIPT_DIR/audit_iap_forecast_publication.sh" \
      "${arguments[@]}" </dev/null; then :; else failed=1; fi
  done
  return "$failed"
}

if [[ "$SERVICE" == all ]]; then
  dispatch_services
  exit $?
fi

[[ "$OUTPUT_AUDIT_RUNS" =~ ^[1-9][0-9]*$ ]] || {
  echo "ERROR: OUTPUT_AUDIT_RUNS must be a positive integer" >&2
  exit 64
}
[[ "$MODEL_AUDIT_RUNS" =~ ^[1-9][0-9]*$ ]] || {
  echo "ERROR: MODEL_AUDIT_RUNS must be a positive integer" >&2
  exit 64
}

mkdir -p "$LOG_DIR"
[[ -x "$PYTHON_BIN" ]] || PYTHON_BIN="$(command -v python3 || command -v python)"
[[ -x "$NCDUMP_BIN" ]] || NCDUMP_BIN="$(command -v ncdump || true)"
if [[ -z "$NCDUMP_BIN" || ! -x "$NCDUMP_BIN" ]]; then
  echo "ERROR: ncdump is required for completed-run Time checks" >&2
  exit 127
fi
AUDIT_CATALOG="$(mktemp "${TMPDIR:-/tmp}/iaplacs-public-catalog.XXXXXX")"
AUDIT_STARTED=$SECONDS
cleanup() {
  local status=$?
  rm -f -- "$AUDIT_CATALOG"
  printf '%s service=%s audit exit=%s elapsed_seconds=%s\n' \
    "$(date '+%F %T')" "$SERVICE" "$status" "$((SECONDS - AUDIT_STARTED))"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

log() {
  printf '%s service=%s %s\n' "$(date '+%F %T')" "$SERVICE" "$*"
}

run_action() {
  local status attempt attempts=1 argument started
  ACTION_SUCCEEDED=0
  (( ${ACTION_BUSY:-0} == 0 )) || return 0
  if (( DRY_RUN )); then
    log "DRY-RUN: $*"
    return 0
  fi
  # Retry transmission of existing output, never repeat an expensive renderer
  # immediately. A failed render is revisited by a subsequent scheduled audit.
  for argument in "$@"; do
    [[ "$argument" == "--output-run" ]] && attempts="${PUBLISH_RETRY_ATTEMPTS:-3}"
  done
  for ((attempt=1; attempt<=attempts; attempt++)); do
    log "RUN ($attempt/$attempts): $*"
    started=$SECONDS
    # SSH/renderers must not consume the parent loop's remaining run IDs.
    if "$@" </dev/null; then
      log "ACTION finished exit=0 elapsed_seconds=$((SECONDS - started)): $*"
      ACTION_SUCCEEDED=1
      return 0
    else
      status=$?
    fi
    log "ACTION finished exit=$status elapsed_seconds=$((SECONDS - started)): $*"
    if (( status == 75 )); then
      ACTION_BUSY=1
      log "BUSY: publisher unavailable; defer remaining ${SERVICE:-service} actions"
      return 0
    fi
    if (( attempt < attempts )); then
      log "RETRY: exit=$status; retry existing output after $((PUBLISH_RETRY_DELAY_SECONDS * attempt)) seconds"
      sleep "$((PUBLISH_RETRY_DELAY_SECONDS * attempt))"
    fi
  done
  # Keep a failed service from starving all later services in this audit.
  # Preserve a failing overall exit status after the remaining checks finish.
  ((ACTION_FAILURES += 1))
  log "ERROR: publication action exited $status; continue other services: $*"
  return 0
}

# Hold the same lock as the main publisher during standalone diagnostic checks.
# Never take it around --run/--output-run: those publishers acquire it themselves.
publisher_available() {
  [[ ! -d "$OUTPUT_ROOT" ]] || flock -n 8 8>>"$OUTPUT_ROOT/.publish.lock"
}

run_diagnostic() {
  (( ACTION_BUSY == 0 )) || return 0
  if [[ ! -d "$OUTPUT_ROOT" ]] || (( DRY_RUN )); then
    run_action "$@"
    return
  fi
  {
    if flock -n 8; then
      run_action "$@"
    else
      log "BUSY: primary publisher active; defer remaining actions"
      ACTION_SUCCEEDED=0
      ACTION_BUSY=1
    fi
  } 8>>"$OUTPUT_ROOT/.publish.lock"
}

panel_windows() {
  local directory="$1" prefix="$2"
  [[ -d "$directory" ]] || return 0
  find "$directory" -maxdepth 1 -type f -name "${prefix}*rain_hour_*_BJT.png" -print \
    | sed -nE 's/^.*_rain_hour_([0-9]{10}-[0-9]{10})_BJT\.png$/\1/p' \
    | LC_ALL=C sort -u | paste -sd, -
}

window_count() {
  local windows="$1"
  [[ -n "$windows" ]] || { printf '0\n'; return; }
  local commas="${windows//[^,]/}"
  printf '%d\n' "$((${#commas} + 1))"
}

wrf_time_count() {
  "$NCDUMP_BIN" -h "$1" 2>/dev/null | awk '/Time = UNLIMITED/ && !seen { gsub(/[^0-9]/, "", $0); print; seen=1 }'
}

expected_hourly_count() {
  local time_count="$1" expected
  [[ "$time_count" =~ ^[0-9]+$ ]] || { printf '0\n'; return; }
  expected=$((time_count - 13))
  (( expected < 0 )) && expected=0
  (( expected > 36 )) && expected=36
  printf '%s\n' "$expected"
}

expected_first_start() {
  local run_time_basis="$1" run="$2"
  "$PYTHON_BIN" - "$run_time_basis" "$run" <<'PY'
from __future__ import print_function
import sys
from datetime import datetime, timedelta
basis, run = sys.argv[1:]
initial = datetime.strptime(run, "%Y%m%d_%H")
if basis == "utc":
    initial += timedelta(hours=8)
print((initial + timedelta(hours=12)).strftime("%Y%m%d%H"))
PY
}

sequence_is_valid() {
  local windows="$1" expected_first="$2"
  "$PYTHON_BIN" - "$windows" "$expected_first" <<'PY'
from __future__ import print_function
import sys
from datetime import datetime, timedelta
raw, expected = sys.argv[1:]
items = []
for value in filter(None, raw.split(",")):
    start, end = value.split("-")
    items.append((datetime.strptime(start, "%Y%m%d%H"), datetime.strptime(end, "%Y%m%d%H")))
if not items or items[0][0] != datetime.strptime(expected, "%Y%m%d%H"):
    raise SystemExit(1)
for index, (start, end) in enumerate(items):
    if end - start != timedelta(hours=1):
        raise SystemExit(1)
    if index and start != items[index - 1][1]:
        raise SystemExit(1)
PY
}

list_output_runs() {
  local root="$1"
  [[ -d "$root" ]] || return 0
  find "$root" -mindepth 1 -maxdepth 1 -type d -printf '%f\n' \
    | awk '/^[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]_[0-9][0-9]$/ { print }' \
    | sort -nr \
    | sed -n "1,${OUTPUT_AUDIT_RUNS}p"
}

# IAP itself has no public DNS. Fetch the browser-facing catalog once through
# server02; parsing it locally avoids many slow SSH logins in a single audit.
index_catalog() {
  # Index all three services once. Never evaluate catalog text as shell input.
  "$PYTHON_BIN" -c '
import json, re, sys
services = json.load(sys.stdin)["services"]
pattern = re.compile(r"_rain_hour_(\d{10}-\d{10})_BJT\.webp(?:\?|$)")
def emit(*fields):
    if any(not isinstance(f, str) or any(c in f for c in "\t\r\n") for f in fields):
        raise ValueError("invalid catalog key")
    print("\t".join(fields))

for key in ("ningxia", "xinjiang", "airport"):
    service = services.get(key, {})
    for run in service.get("runs", []):
        run_id = run["id"]
        if run_id == service.get("latest_run"):
            emit("latest", key, run_id)
        for product in run.get("products", []):
            frames = product.get("frames") or []
            if frames:
                emit("product", key, run_id, product["id"])
            for frame in frames:
                windows = set()
                for item in frame.get("individual_frames") or []:
                    match = pattern.search(item.get("file", ""))
                    if match:
                        windows.add(match.group(1))
                if windows:
                    emit("frame", key, run_id, frame["id"], ",".join(sorted(windows)))
'
}

fetch_public_catalog() {
  local url cache="" started=$SECONDS
  local -a request=(ssh -o BatchMode=yes -o ConnectTimeout=30)
  if [[ -n "${AUDIT_CYCLE_DIR:-}" ]]; then
    cache="$AUDIT_CYCLE_DIR/catalog.tsv"
    if [[ -s "$cache" ]] && (( $(date +%s) - $(stat -c %Y "$cache") < 90 )); then
      cp "$cache" "$AUDIT_CATALOG"
      return
    fi
  fi
  url="${PUBLIC_CATALOG_URL}?audit=$(date +%s)-$$"
  if command -v timeout >/dev/null 2>&1; then request=(timeout 70 "${request[@]}"); fi
  "${request[@]}" "$GITHUB_HOST" "curl -fsS --max-time 45 '$url'" \
    | index_catalog > "$AUDIT_CATALOG" || return 1
  [[ -s "$AUDIT_CATALOG" ]] || return 1
  if [[ -n "$cache" ]]; then
    cp "$AUDIT_CATALOG" "$cache.tmp" && mv "$cache.tmp" "$cache" || return 1
  fi
  log "stage=catalog_fetch elapsed_seconds=$((SECONDS - started))"
}

prioritize_latest_visibility() {
  local run
  run="$(awk -F '\t' -v s="$PUBLIC_SERVICE" '$1 == "latest" && $2 == s {print $3}' "$AUDIT_CATALOG")" || return 1
  run="${run#"$PUBLIC_PREFIX"}"
  [[ "$run" =~ ^[0-9]{8}_[0-9]{2}$ ]] || return 0
  # A slow Pages deploy must not send the old run ahead of a new local run.
  [[ -z "$LATEST_OUTPUT" || "$run" == "$LATEST_OUTPUT" ]] || return 0
  local arguments=(--profile "$SERVICE" --run "$run")
  public_product_exists "$PUBLIC_SERVICE" "$PUBLIC_PREFIX$run" "${PUBLIC_SERVICE}_visibility" || arguments+=(--ensure-public)
  run_diagnostic "$IAPLACS_SCRIPT_DIR/publish_work_visibility.sh" "${arguments[@]}"
  # A failed render is retried next cycle, not twice in this audit.
  PRIORITY_VISIBILITY_RUN="$run"
}

public_windows() {
  awk -F '\t' -v s="$1" -v r="$2" -v f="$3" \
    '$1=="frame" && $2==s && $3==r && $4==f {print $5; exit}' "$AUDIT_CATALOG"
}

public_product_exists() {
  awk -F '\t' -v s="$1" -v r="$2" -v p="$3" \
    '$1=="product" && $2==s && $3==r && $4==p {found=1; exit} END {exit !found}' "$AUDIT_CATALOG"
}

xinjiang_aviation_is_current() {
  local run="$1" output="$2"
  local manifest="$output/aviation/production_manifest.json"
  local source_domain profile end_lead airport_count expected_end run_directory nested nested_count
  [[ -f "$manifest" ]] || return 1
  read -r source_domain profile end_lead airport_count < <(
    "$PYTHON_BIN" - "$manifest" <<'PY'
from __future__ import print_function
import json
import os
import sys

with open(sys.argv[1], "r") as handle:
    payload = json.load(handle)
source = os.path.basename(payload.get("source_wrfout", ""))
domain = "d02" if source.startswith("wrfout_d02_") else "d01"
print(domain, payload.get("profile", ""), payload.get("end_lead", -1), len(payload.get("airports", [])))
PY
  )
  expected_end=$(( $(window_count "$(panel_windows "$output/captioned_t13_t48" '')") + 12 ))
  [[ "$profile" == "xinjiang" && "$airport_count" == "1" && "$end_lead" == "$expected_end" ]] || return 1

  run_directory="${run/_/}"
  nested="$MODEL_ROOT/$run_directory/gfs/wrf/wrfout_d02_${run:0:4}-${run:4:2}-${run:6:2}_${run:9:2}:00:00"
  if [[ -f "$nested" ]]; then
    nested_count="$(wrf_time_count "$nested")"
    if [[ "$nested_count" =~ ^[0-9]+$ ]] && (( nested_count >= 14 )); then
      [[ "$source_domain" == "d02" ]]
      return
    fi
  fi
  [[ "$source_domain" == "d01" ]]
}

local_sequences_are_valid() {
  local basis="$1" run="$2" region="$3" national="$4" expected
  expected="$(expected_first_start "$basis" "$run")"
  [[ -n "$region" && "$region" == "$national" ]] || return 1
  sequence_is_valid "$region" "$expected"
}

audit_supercooled_output() {
  local profile="$1" service="$2" run="$3" public_run="$4"
  # Disabled without a valid start-run file; no extra Python at cron startup.
  [[ -r "$IAPLACS_SCRIPT_DIR/supercooled_settings.sh" ]] || return 0
  source "$IAPLACS_SCRIPT_DIR/supercooled_settings.sh"
  iaplacs_supercooled_enabled "$SCRIPT_DIR" "$run" || return 0
  # A deliberately partial morning forecast cannot supply this product yet.
  local rsl="$MODEL_ROOT/${run/_/}/gfs/wrf/rsl.error.0000"
  [[ -s "$rsl" ]] && tail -n 200 "$rsl" | grep 'SUCCESS COMPLETE WRF' >/dev/null || return 0
  local args=(--profile "$profile" --run "$run")
  if ! public_product_exists "$service" "$public_run" "${service}_supercooled_cloud" ||
     ! public_product_exists "$service" "$public_run" "${service}_supercooled_rain"; then
    args+=(--ensure-public)
  fi
  run_diagnostic bash "$IAPLACS_SCRIPT_DIR/publish_supercooled_water_path.sh" "${args[@]}"
}

repair_exact_run() {
  local run="$1" rsl="$MODEL_ROOT/${1/_/}/gfs/wrf/rsl.error.0000"
  if [[ -f "$rsl" ]] && tail -n 200 "$rsl" | grep 'SUCCESS COMPLETE WRF' >/dev/null; then
    log "$run rerender exact completed run"
    run_action "$IAPLACS_SCRIPT_DIR/$PUBLISHER" --run "$run"
  else
    log "$run no completed model; preserve partial output"
  fi
}

audit_output() {
  local run="$1" output="$OUTPUT_ROOT/$1" public_run="$PUBLIC_PREFIX$1"
  local pushed now
  local region national frozen public_region public_national public_frozen="" counts aviation_public=1
  [[ "$SERVICE" != ningxia || "$run" > 20260912_17 ]] || return 0
  region="$(panel_windows "$output/captioned_t13_t48" '')"
  national="$(panel_windows "$output/national_captioned_t13_t48" '')"
  frozen="$(panel_windows "$output/frozen_captioned_t13_t48" '')"
  counts="region=$(window_count "$region") national=$(window_count "$national") hail=$(window_count "$frozen")"
  if ! local_sequences_are_valid utc "$run" "$region" "$national" ||
     [[ -n "$frozen" && "$frozen" != "$region" ]]; then
    log "$run local sequence invalid: $counts"
    repair_exact_run "$run"
    return
  fi
  if [[ "$SERVICE" == xinjiang && "$run" == "$LATEST_OUTPUT" ]]; then
    if ! xinjiang_aviation_is_current "$run" "$output"; then
      log "$run aviation output missing or stale"
      repair_exact_run "$run"
      return
    fi
    if ! public_product_exists xinjiang "$run" xinjiang_airport_aviation_temperature ||
       ! public_product_exists xinjiang "$run" xinjiang_airport_aviation_wind; then
      aviation_public=0
    fi
  fi
  public_region="$(public_windows "$PUBLIC_SERVICE" "$public_run" "${PUBLIC_SERVICE}_region")"
  public_national="$(public_windows "$PUBLIC_SERVICE" "$public_run" "$WIDE_FRAME")"
  if [[ -n "$frozen" ]]; then
    public_frozen="$(public_windows "$PUBLIC_SERVICE" "$public_run" "${PUBLIC_SERVICE}_hail_warning")"
  fi
  if [[ "$public_region" != "$region" || "$public_national" != "$national" ||
        "$public_frozen" != "$frozen" || "$aviation_public" == 0 ]]; then
    # Pages may still serve the previous catalog after a successful push.
    # Never postpone a failed push or a partially visible run.
    if [[ -z "$public_region$public_national$public_frozen" && -s "$output/.catalog-pushed" ]] &&
       read -r pushed < "$output/.catalog-pushed" && [[ "$pushed" =~ ^[1-9][0-9]{9}$ ]]; then
      now="$(date +%s)"
      if (( now >= pushed && now - pushed < 240 )); then
        log "$run awaiting Pages deployment; pushed $((now - pushed))s ago"
        return 0
      fi
    fi
    log "$run public sequence mismatch; republish $counts first=${region%%,*}"
    run_action "$IAPLACS_SCRIPT_DIR/$PUBLISHER" --output-run "$run"
    return
  fi
  log "$run verified: $counts first=${region%%,*}"
  local args=(--profile "$SERVICE" --run "$run")
  if [[ "$run" > "$VIS_AFTER" && "$run" != "$PRIORITY_VISIBILITY_RUN" ]]; then
    local vis_args=("${args[@]}")
    public_product_exists "$PUBLIC_SERVICE" "$public_run" "${PUBLIC_SERVICE}_visibility" || vis_args+=(--ensure-public)
    run_diagnostic "$IAPLACS_SCRIPT_DIR/publish_work_visibility.sh" "${vis_args[@]}"
  fi
  if [[ "$run" > "$RADAR_AFTER" ]]; then
    public_product_exists "$PUBLIC_SERVICE" "$public_run" "${PUBLIC_SERVICE}_radar" || args+=(--ensure-public)
    run_diagnostic "$IAPLACS_SCRIPT_DIR/publish_yunnan_radar.sh" "${args[@]}"
  fi
  audit_supercooled_output "$SERVICE" "$PUBLIC_SERVICE" "$run" "$public_run"
}

audit_shangrao_output() {
  local run="$1" region national frozen public_region public_national public_frozen region_count national_count frozen_count
  region="$(panel_windows "$SCRIPT_DIR/wrf_hourly_png" "${run}_")"
  national="$(panel_windows "$SCRIPT_DIR/national_hourly_png" "${run}_national_")"
  frozen="$(panel_windows "$SCRIPT_DIR/shangrao_hail_hourly_png" "${run}_")"
  region_count="$(window_count "$region")"
  national_count="$(window_count "$national")"
  frozen_count="$(window_count "$frozen")"
  if ! local_sequences_are_valid bjt "$run" "$region" "$national"; then
    log "SHANGRAO $run local sequence invalid: region=$region_count national=$national_count; submit forced rerender"
    run_action env IAPLACS_FORCE_RENDER=1 "$IAPLACS_SCRIPT_DIR/submit_wrf_pipeline.sh"
    return
  fi
  if [[ -n "$frozen" ]] && ! local_sequences_are_valid bjt "$run" "$region" "$frozen"; then
    log "SHANGRAO $run hail-warning sequence invalid: region=$region_count frozen=$frozen_count; submit forced rerender"
    run_action env IAPLACS_FORCE_RENDER=1 "$IAPLACS_SCRIPT_DIR/submit_wrf_pipeline.sh"
    return
  fi
  public_region="$(public_windows shangrao "$run" shangrao_region 2>/dev/null || true)"
  public_national="$(public_windows shangrao "$run" shangrao_national 2>/dev/null || true)"
  public_frozen=""
  if [[ -n "$frozen" ]]; then
    public_frozen="$(public_windows shangrao "$run" shangrao_hail_warning 2>/dev/null || true)"
  fi
  if [[ "$public_region" == "$region" && "$public_national" == "$national" && "$public_frozen" == "$frozen" ]]; then
    log "SHANGRAO $run verified: region=$region_count national=$national_count hail=$frozen_count first=${region%%,*}"
    return
  fi
  log "SHANGRAO $run public sequence mismatch; republish region=$region_count national=$national_count hail=$frozen_count first=${region%%,*}"
  run_action "$IAPLACS_SCRIPT_DIR/publish_wrf_montages_with_hourly_to_github.sh"
}

list_completed_wrf() {
  local root="$1" run_dir run_id candidate rsl emitted=0
  while IFS= read -r run_dir; do
    if [[ "$root" == "/data1/elpt_2022_00083/zhoubj/WORK" && "$(basename "$run_dir")" < "2026091218" ]]; then
      continue
    fi
    run_id="$(basename "$run_dir")"
    [[ "$run_id" =~ ^[0-9]{10}$ ]] || continue
    # Select the initial output exactly; backups must never shadow live data.
    candidate="$run_dir/gfs/wrf/wrfout_d01_${run_id:0:4}-${run_id:4:2}-${run_id:6:2}_${run_id:8:2}:00:00"
    [[ -f "$candidate" ]] || continue
    rsl="$run_dir/gfs/wrf/rsl.error.0000"
    if [[ -f "$rsl" ]] && tail -n 200 "$rsl" | grep 'SUCCESS COMPLETE WRF' >/dev/null; then
      ((emitted += 1))
      if [[ "${AUDIT_PHASE:-all}" != history || "$emitted" != 1 ]]; then
        printf '%s\n' "$candidate"
      fi
      (( emitted >= MODEL_AUDIT_RUNS )) && return 0
    fi
  done < <(
    find "$root" -mindepth 1 -maxdepth 1 -type d -name '20????????' -printf '%p\n' \
      | sort -r
  )
  return 1
}

utc_wrf_prefix() {
  local source="$1" stamp
  stamp="$(basename "$source" | sed -n -E 's/^wrfout_d01_([0-9]{4})-([0-9]{2})-([0-9]{2})_([0-9]{2}):00:00$/\1\2\3_\4/p')"
  [[ -n "$stamp" ]] && printf '%s\n' "$stamp"
}

bjt_wrf_prefix() {
  local utc_prefix="$1"
  /public/software/apps/conda/latest/bin/python3 - "$utc_prefix" <<'PY'
from __future__ import print_function
import sys
from datetime import datetime, timedelta
print((datetime.strptime(sys.argv[1], "%Y%m%d_%H") + timedelta(hours=8)).strftime("%Y%m%d_%H"))
PY
}

submit_missing_render() {
  local family="$1" model_root="$2" output_root="$3" renderer="$4"
  if [[ "$family" == "ningxia" ]] && [[ "$(TZ=Asia/Shanghai date +%Y%m%d%H%M)" < "202609131130" ]]; then
    return 0
  fi
  local prefix source expected time_count expected_count rendered_windows rendered_count nested nested_count
  while IFS= read -r source; do
    [[ -n "$source" ]] || continue
    if ! prefix="$(utc_wrf_prefix "$source")"; then
      log "WARNING: skip unrecognized model output: $source"
      continue
    fi
    [[ -n "$prefix" ]] || continue
    if [[ "$family" == "ningxia" && "$prefix" < "20260912_18" ]]; then
      continue
    fi
    if ! time_count="$(wrf_time_count "$source")"; then
      log "WARNING: cannot read model Time count; defer output: $source"
      ((ACTION_FAILURES += 1))
      continue
    fi
    # Match the renderer: wide and nested panels share the shorter usable span.
    nested="${source/wrfout_d01_/wrfout_d02_}"
    if [[ "$family" == xinjiang || "$family" == yunnan ]] && [[ -f "$nested" ]]; then
      if ! nested_count="$(wrf_time_count "$nested")"; then
        log "WARNING: cannot read nested Time count; defer output: $nested"
        ((ACTION_FAILURES += 1))
        continue
      fi
      if [[ "$nested_count" =~ ^[0-9]+$ ]] && (( nested_count >= 14 && nested_count < time_count )); then
        time_count="$nested_count"
      fi
    fi
    expected_count="$(expected_hourly_count "$time_count")"
    if (( expected_count < 1 )); then
      log "${family^^} completed model output $prefix has unusable Time count: ${time_count:-unknown}"
      continue
    fi
    expected="$prefix"
    if [[ "$family" == "shangrao" ]]; then
      expected="$(bjt_wrf_prefix "$prefix")"
      rendered_windows="$(panel_windows "$SCRIPT_DIR/wrf_hourly_png" "${expected}_")"
    else
      rendered_windows="$(panel_windows "$output_root/$expected/captioned_t13_t48" '')"
    fi
    rendered_count="$(window_count "$rendered_windows")"
    if (( rendered_count == expected_count )); then
      # SUCCESS can arrive after the last hourly record was already snapshotted.
      [[ "$family" == xinjiang && "$prefix" == *_06 ]] || continue
      grep -Fq "${SNAPSHOT_ROOT:-$SCRIPT_DIR/.partial_snapshots}/xinjiang/" \
        "$output_root/$expected/aviation/production_manifest.json" 2>/dev/null || continue
      log "xinjiang: replacing provisional $prefix from the completed model"
    fi

    log "${family^^} completed model output $prefix needs full render: Time=$time_count expected=$expected_count rendered=${rendered_count:-0}"
    if [[ "$family" == "shangrao" ]]; then
      run_action env IAPLACS_SOURCE_WRF="$source" IAPLACS_FORCE_RENDER=1 "$IAPLACS_SCRIPT_DIR/submit_wrf_pipeline.sh"
    else
      run_action "$renderer" --run "$expected"
    fi
    ((MISSING_RENDER_REPAIRS += 1))
    # Repair at most one historical gap per service in each scheduled audit.
    return 0
  done < <(list_completed_wrf "$model_root")
}

log "publication audit started (dry_run=$DRY_RUN phase=$AUDIT_PHASE)"
PUBLIC_SERVICE="$SERVICE"
PUBLIC_PREFIX=""
VIS_AFTER=20261029_23
RADAR_AFTER=20261105_23
case "$SERVICE" in
  ningxia)
    MODEL_FAMILY=WORK; OUTPUT_FAMILY=worknx_ningxia_overview
    PUBLISHER=publish_worknx_ningxia_to_github.sh
    WIDE_FRAME=worknx_national; VIS_AFTER=20261027_17 ;;
  xinjiang)
    MODEL_FAMILY=WORK_xj; OUTPUT_FAMILY=workxj_xinjiang_overview
    PUBLISHER=publish_workxj_xinjiang_to_github.sh
    WIDE_FRAME=workxj_national ;;
  yunnan)
    MODEL_FAMILY=WORK_yn; OUTPUT_FAMILY=worknx_yunnan_airports_overview
    PUBLISHER=publish_worknx_yunnan_airports_to_github.sh
    PUBLIC_SERVICE=airport; PUBLIC_PREFIX=airport_yunnan_
    WIDE_FRAME=airport_national; RADAR_AFTER=20261028_11 ;;
esac
MODEL_ROOT="${AUDIT_MODEL_ROOT:-/data1/elpt_2022_00083/zhoubj/$MODEL_FAMILY}"
OUTPUT_ROOT="$SCRIPT_DIR/$OUTPUT_FAMILY"

defer_service() {
  if [[ -n "${AUDIT_CYCLE_DIR:-}" ]]; then
    : > "$AUDIT_CYCLE_DIR/$SERVICE.defer"
  fi
  (( ACTION_FAILURES == 0 )) || exit 1
  exit 0
}

exec 9>"$LOG_DIR/publication-audit-$SERVICE.lock"
if ! flock -n 9 || ! publisher_available; then
  log "publisher or audit already running; skip this service until next cycle"
  defer_service
fi

# No network or diagnostic imports before discovery of completed model output.
if [[ "$AUDIT_PHASE" != latest ]]; then
  if [[ "$SERVICE" == yunnan && "$AUDIT_PHASE" == models ]]; then
    run_action bash "$IAPLACS_SCRIPT_DIR/publish_workyn_yunnan_airports_if_new.sh"
    (( ! ACTION_BUSY && ! ACTION_FAILURES )) || defer_service
    [[ -z "${AUDIT_CYCLE_DIR:-}" || ! -f "$AUDIT_CYCLE_DIR/yunnan.defer" ]] || defer_service
  fi
  submit_missing_render "$SERVICE" "$MODEL_ROOT" "$OUTPUT_ROOT" "$IAPLACS_SCRIPT_DIR/$PUBLISHER"
  if (( ! DRY_RUN && MISSING_RENDER_REPAIRS > 0 )); then
    log "attempted exact missing-render repair; defer public comparison to next cycle"
    defer_service
  fi
  if [[ "$AUDIT_PHASE" == models ]]; then
    (( ACTION_FAILURES == 0 )) || exit 1
    exit 0
  fi
fi

if ! fetch_public_catalog; then
  log "public catalog fetch through $GITHUB_HOST failed; retry on next scheduled check"
  exit 75
fi
output_runs=()
while IFS= read -r run; do output_runs+=("$run"); done < <(list_output_runs "$OUTPUT_ROOT")
LATEST_OUTPUT="${output_runs[0]:-}"
if [[ "$AUDIT_PHASE" != history && "$SERVICE" != ningxia ]]; then
  prioritize_latest_visibility || { log "ERROR: latest visibility check failed"; ((ACTION_FAILURES += 1)); }
fi
for run in "${output_runs[@]:-}"; do
  [[ -n "$run" ]] || continue
  (( ! ACTION_BUSY )) || defer_service
  [[ "$AUDIT_PHASE" != history || "$run" != "$LATEST_OUTPUT" ]] || continue
  audit_output "$run"
done
(( ! ACTION_BUSY )) || defer_service
log "publication audit finished; action failures=$ACTION_FAILURES"
(( ACTION_FAILURES == 0 ))
