#!/usr/bin/env bash

source "$(dirname "${BASH_SOURCE[0]}")/runtime_paths.sh"

# Publish an early, consistent snapshot of the previous UTC 06 run at 06 BJT.
# Normal publication must replace this snapshot after the WRF run completes.
set -Eeuo pipefail

SCRIPT_DIR="$(iaplacs_runtime_root "$IAPLACS_SCRIPT_DIR")"
WORK_XJ_ROOT="${WORK_XJ_ROOT:-/data1/elpt_2022_00083/zhoubj/WORK_xj}"
SNAPSHOT_ROOT="${SNAPSHOT_ROOT:-$SCRIPT_DIR/.partial_snapshots}"
STATE_DIR="${STATE_DIR:-$SCRIPT_DIR/state/bjt06_partial}"
LOG_DIR="${LOG_DIR:-$SCRIPT_DIR/logs}"
NCDUMP_BIN="${NCDUMP_BIN:-/public/software/apps/conda/latest/bin/ncdump}"
PYTHON_BIN="${PYTHON_BIN:-/public/software/apps/conda/latest/bin/python3}"
MIN_TIME_COUNT="${MIN_TIME_COUNT:-14}"
SNAPSHOT_KEEP_RUNS="${SNAPSHOT_KEEP_RUNS:-2}"

DRY_RUN=0
if [[ "${1:-}" == "--dry-run" ]]; then
  DRY_RUN=1
elif [[ -n "${1:-}" ]]; then
  echo "Usage: $(basename "$0") [--dry-run]" >&2
  exit 64
fi

for value in "$MIN_TIME_COUNT" "$SNAPSHOT_KEEP_RUNS"; do
  [[ "$value" =~ ^[1-9][0-9]*$ ]] || {
    echo "ERROR: numeric settings must be positive integers" >&2
    exit 64
  }
done

for pair in NCDUMP_BIN:ncdump PYTHON_BIN:python3; do
  variable="${pair%%:*}"
  command_name="${pair#*:}"
  candidate="${!variable}"
  if [[ ! -x "$candidate" ]]; then
    candidate="$(command -v "$command_name" || true)"
    printf -v "$variable" '%s' "$candidate"
  fi
  [[ -n "$candidate" && -x "$candidate" ]] || {
    echo "ERROR: required command not found: $command_name" >&2
    exit 127
  }
done

if [[ -z "${TARGET_RUN:-}" ]]; then
  target_date="$(TZ=Asia/Shanghai date -d yesterday +%Y%m%d)"
  TARGET_RUN="${target_date}06"
fi
[[ "$TARGET_RUN" =~ ^[0-9]{8}06$ ]] || {
  echo "ERROR: TARGET_RUN must use YYYYMMDD06: $TARGET_RUN" >&2
  exit 64
}

mkdir -p "$SNAPSHOT_ROOT" "$STATE_DIR" "$LOG_DIR"
exec 8>"$LOG_DIR/bjt06-partial.lock"
if ! flock -n 8; then
  echo "$(date '+%F %T') BJT 06 early publication is already running; skip"
  exit 0
fi

log() {
  printf '%s %s\n' "$(date '+%F %T')" "$*"
}

wrf_time_count() {
  "$NCDUMP_BIN" -h "$1" 2>/dev/null | awk '/Time = UNLIMITED/ && !seen { gsub(/[^0-9]/, "", $0); print; seen=1 }'
}

wrf_completed_successfully() {
  local rsl_file
  rsl_file="$(dirname "$1")/rsl.error.0000"
  [[ -f "$rsl_file" ]] && tail -n 200 "$rsl_file" | grep 'SUCCESS COMPLETE WRF' >/dev/null
}

expected_hourly_count() {
  local time_count="$1" expected
  expected=$((time_count - 13))
  (( expected > 36 )) && expected=36
  printf '%s\n' "$expected"
}

rendered_hourly_count() {
  local directory="$SCRIPT_DIR/workxj_xinjiang_overview/${TARGET_RUN:0:8}_${TARGET_RUN:8:2}/captioned_t13_t48"
  if [[ ! -d "$directory" ]]; then
    printf '0\n'
    return
  fi
  find "$directory" -maxdepth 1 -type f -name '*_rain_hour_*_BJT.png' -printf '.\n' | wc -l
}

state_value() {
  local file="$1" key="$2"
  [[ -f "$file" ]] || return 0
  sed -n "s/^${key}=//p" "$file" | tail -n 1
}

write_state() {
  local marker="$1" family="$2" source="$3" snapshot="$4" time_count="$5" complete="$6"
  local temporary="${marker}.tmp.$$"
  {
    printf 'family=%s\n' "$family"
    printf 'target_run=%s\n' "$TARGET_RUN"
    if [[ "$complete" == "1" ]]; then printf 'status=complete\n'; else printf 'status=partial\n'; fi
    printf 'source=%s\n' "$source"
    printf 'source_size=%s\n' "$(stat -c '%s' "$source")"
    printf 'source_mtime=%s\n' "$(stat -c '%Y' "$source")"
    printf 'source_time_count=%s\n' "$time_count"
    printf 'source_complete=%s\n' "$complete"
    printf 'snapshot=%s\n' "$snapshot"
    printf 'published_at=%s\n' "$(date '+%F %T %Z')"
  } > "$temporary"
  mv -f "$temporary" "$marker"
}

prune_snapshots() {
  local family_root="$1"
  mapfile -t old_runs < <(
    find "$family_root" -mindepth 1 -maxdepth 1 -type d -name '20????????' -printf '%p\n' \
      | sort -r | tail -n "+$((SNAPSHOT_KEEP_RUNS + 1))"
  )
  if (( ${#old_runs[@]} )); then
    rm -rf -- "${old_runs[@]}"
  fi
}

# Copy a stable, common d01/d02 time window. The renderer reads aviation
# profiles only at T13 and later, and only from the regional domain.
write_snapshot() {
  "$PYTHON_BIN" - "$1" "$2" "$3" "$4" <<'PY'
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from netCDF4 import Dataset, chartostring

parent, nested, output, count = sys.argv[1:]
count = int(count)
sources = [Path(parent)]
if nested:
    sources.append(Path(nested))
stamp = parent.split("wrfout_d01_")[-1]
hour_format = "%Y-%m-%d_%H:%M:%S"
start = datetime.strptime(stamp, hour_format)
expected = [(start + timedelta(hours=t)).strftime(hour_format) for t in range(count)]
output = Path(output)
rain = ("Times", "XLAT", "XLONG", "RAINNC", "RAINC")
profiles = ("U", "V", "PH", "PHB")
with TemporaryDirectory(dir=str(output)) as scratch:
    for path in sources:
        if path.resolve().parent == output.resolve():
            raise ValueError("Snapshot output cannot be the model directory")
        with Dataset(str(path)) as src, Dataset(str(Path(scratch) / path.name), "w") as dst:
            if chartostring(src["Times"][:count]).tolist() != expected:
                raise ValueError(f"Missing or inconsistent WRF hours: {path}")
            fields = rain + tuple(k for k in ("SNOWNC", "GRAUPELNC", "HAILNC") if k in src.variables)
            if path == sources[-1]:
                fields += ("T2", "U10", "V10", "HGT") + profiles
                fields += tuple(k for k in ("COSALPHA", "SINALPHA") if k in src.variables)
            dst.setncatts({k: src.getncattr(k) for k in src.ncattrs()})
            for name in fields:
                var = src[name]
                if var.dimensions[0] != "Time":
                    raise ValueError(f"Unexpected {name} dimensions: {var.dimensions}")
                for dim in var.dimensions:
                    if dim not in dst.dimensions:
                        dst.createDimension(dim, None if dim == "Time" else len(src.dimensions[dim]))
                target = dst.createVariable(name, var.dtype, var.dimensions,
                                            fill_value=getattr(var, "_FillValue", None))
                target.setncatts({k: var.getncattr(k) for k in var.ncattrs() if k != "_FillValue"})
                var.set_auto_maskandscale(False)
                target.set_auto_maskandscale(False)
                for t in range(13 if name in profiles else 0, count):
                    target[t] = var[t]
        with Dataset(str(Path(scratch) / path.name)) as check:
            if chartostring(check["Times"][:]).tolist() != expected:
                raise ValueError(f"Incomplete snapshot: {path}")
    # Expose the parent last; a failed copy must never start the publisher.
    for path in reversed(sources):
        os.replace(Path(scratch) / path.name, output / path.name)
PY
}

# Sets PREP_* globals. Return 2 when no publication is needed yet.
prepare_snapshot() {
  local family="$1" model_root="$2" stamp source time_count complete marker marker_complete
  local family_root run_dir snapshot nested nested_count expected_count rendered_count candidate modified cutoff newest=0 parent_count
  stamp="${TARGET_RUN:0:4}-${TARGET_RUN:4:2}-${TARGET_RUN:6:2}_${TARGET_RUN:8:2}:00:00"
  source="$model_root/$TARGET_RUN/gfs/wrf/wrfout_d01_$stamp"
  marker="$STATE_DIR/${family}-${TARGET_RUN}.state"
  if [[ ! -f "$source" ]]; then
    log "$family: source not available yet: $source"
    return 2
  fi
  time_count="$(wrf_time_count "$source")" || return 75
  if [[ ! "$time_count" =~ ^[0-9]+$ ]] || (( time_count < MIN_TIME_COUNT )); then
    log "$family: T13 is not available yet; Time=${time_count:-unreadable}"
    return 2
  fi
  complete=0
  wrf_completed_successfully "$source" && complete=1
  marker_complete="$(state_value "$marker" source_complete)"
  if [[ "$marker_complete" == "1" ]]; then
    log "$family: completed early publication already recorded for $TARGET_RUN"
    return 2
  fi
  if [[ -f "$marker" && "$complete" != "1" ]]; then
    log "$family: partial publication already recorded; wait for WRF completion"
    return 2
  fi
  parent_count=$time_count
  nested="${source/wrfout_d01_/wrfout_d02_}"
  if [[ -f "$nested" ]]; then
    nested_count="$(wrf_time_count "$nested")" || return 75
    if [[ ! "$nested_count" =~ ^[0-9]+$ ]] || (( nested_count < MIN_TIME_COUNT )); then
      log "$family: waiting for a readable T13 in d02"
      return 2
    fi
    (( nested_count >= time_count )) || time_count="$nested_count"
  else
    nested=""
  fi
  if [[ "$complete" == "1" ]]; then
    expected_count="$(expected_hourly_count "$time_count")"
    rendered_count="$(rendered_hourly_count)" || return 75
    if [[ "$rendered_count" == "$expected_count" && ! -s "$marker" ]]; then
      log "$family: completed local render already has $rendered_count/$expected_count panels; no early redraw needed"
      if (( ! DRY_RUN )); then
        write_state "$marker" "$family" "$source" existing-complete-output "$time_count" 1 || return 1
      fi
      return 2
    fi
    # A completed model belongs to the regular full-product audit, not a snapshot.
    log "$family: completed $TARGET_RUN requires normal full render; defer to audit"
    return 2
  fi

  # A growing file can announce its last time record before all fields are written.
  cutoff=$(( $(date +%s) - 120 ))
  for candidate in "$source" "$nested"; do
    [[ -n "$candidate" ]] || continue
    # An extra record in the longer domain is already outside the common window.
    if [[ "$candidate" == "$source" ]]; then
      (( parent_count == time_count )) || continue
    else
      (( nested_count == time_count )) || continue
    fi
    modified="$(stat -Lc '%Y' "$candidate")" || return 75
    (( modified <= cutoff )) || newest=1
  done
  time_count=$((time_count - newest))
  if (( time_count < MIN_TIME_COUNT )); then
    log "$family: waiting for a stable T13"
    return 2
  fi

  family_root="$SNAPSHOT_ROOT/$family"
  run_dir="$family_root/$TARGET_RUN/gfs/wrf"
  snapshot="$run_dir/wrfout_d01_$stamp"
  log "$family: prepare snapshot; Time=$time_count complete=$complete source=$source"
  PREP_FAMILY_ROOT="$family_root"
  PREP_SOURCE="$source"
  PREP_SNAPSHOT="$snapshot"
  PREP_TIME_COUNT="$time_count"
  PREP_COMPLETE="$complete"
  PREP_MARKER="$marker"
  (( DRY_RUN )) && return 0

  mkdir -p "$run_dir" || return 1
  if [[ -z "$nested" && -e "$run_dir/wrfout_d02_$stamp" ]]; then
    log "$family: source d02 missing but an earlier snapshot has d02; defer"
    return 75
  fi
  if ! write_snapshot "$source" "$nested" "$run_dir" "$time_count"; then
    log "$family: snapshot failed; leave existing publication intact and retry next cycle"
    return 1
  fi
  if wrf_completed_successfully "$source"; then
    log "$family: WRF finished during snapshot; defer to full-product audit"
    return 2
  fi
  prune_snapshots "$family_root"
}

publish_direct() {
  env WORK_XJ_ROOT="$PREP_FAMILY_ROOT" MIN_WRFOUT_BYTES=1 MIN_FILE_AGE_SECONDS=0 \
    "$IAPLACS_SCRIPT_DIR/publish_workxj_xinjiang_to_github.sh" --run "${TARGET_RUN:0:8}_${TARGET_RUN:8:2}"
}

# Only Xinjiang uses provisional forecasts. Ningxia and Yunnan wait for SUCCESS.
log "BJT 06 early publication started; target UTC run=$TARGET_RUN dry_run=$DRY_RUN"
if prepare_snapshot xinjiang "$WORK_XJ_ROOT"; then
  if (( DRY_RUN )); then
    log "xinjiang: would render and publish $PREP_SNAPSHOT"
  else
    publish_direct
    write_state "$PREP_MARKER" xinjiang "$PREP_SOURCE" "$PREP_SNAPSHOT" "$PREP_TIME_COUNT" "$PREP_COMPLETE"
    log "xinjiang: early publication recorded; Time=$PREP_TIME_COUNT complete=$PREP_COMPLETE"
  fi
else
  status=$?
  (( status == 2 )) || exit "$status"
fi
log "BJT 06 early publication finished; target UTC run=$TARGET_RUN"
