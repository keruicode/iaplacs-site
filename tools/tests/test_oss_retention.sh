#!/usr/bin/env bash
# No credentials, live endpoints or real bucket operations.
set -Eeuo pipefail

case "${0##*/}" in
  curl)
    [[ "$LIVE" != offline ]] || exit 22
    cat "$LIVE"
    [[ "${CURL_FAIL:-0}" == 0 ]] || exit 18
    exit
    ;;
  ossutil)
    case "$1" in
      ls)
        for stamp in 20261230_18 20261231_00 20261231_06; do
          printf '2027-01-01 00:00 +0800 CST 15 Standard abc %sworknx_summary_%s/map.png\n' "$2" "$stamp"
        done
        ;;
      rm) echo "$2" >> "$DELETIONS" ;;
      *) exit 1 ;;
    esac
    exit
    ;;
esac

script="$(dirname "$0")/../prune_iaplacs_oss.sh"
temp="$(mktemp -d)"
trap 'rm -rf -- "$temp"' EXIT
for cmd in curl ossutil; do
  cp "$0" "$temp/$cmd"
  chmod +x "$temp/$cmd"
done
export PATH="$temp:$PATH"
export IAPLACS_OSS_ENV_FILE=/dev/null IAPLACS_OSS_BUCKET=fixture IAPLACS_OSS_ENDPOINT=unused
export IAPLACS_OSSUTIL_BIN="$temp/ossutil" IAPLACS_OSS_RETAIN_RUNS=1 IAPLACS_OSS_PREFIX=""
export IAPLACS_FORECAST_CATALOG="$temp/local" LIVE="$temp/web" DELETIONS="$temp/deletions"
printf 'worknx_summary_20261230_18\nworkxj_summary_20261231_06\nairport_yunnan_20261231_06\n' > "$IAPLACS_FORECAST_CATALOG"
printf 'worknx_summary_20261231_00\n' > "$LIVE"
bash "$script" --apply 2>&1 | grep 'retention deferred'
LIVE=offline bash "$script" --apply 2>&1 | grep 'retention deferred'
if IAPLACS_FORECAST_CATALOG="$LIVE" bash "$script" --apply; then exit 1; fi
if IAPLACS_FORECAST_CATALOG="$temp/missing" bash "$script" --apply; then exit 1; fi
cp "$IAPLACS_FORECAST_CATALOG" "$LIVE"
CURL_FAIL=1 bash "$script" --apply 2>&1 | grep 'retention deferred'
bash "$script" --dry-run | grep 'candidate_runs=1 .*protected_runs=1'
test ! -e "$DELETIONS"
bash "$script" --apply | grep 'deleted_runs=1 .*protected_runs=1'
test "$(cat "$DELETIONS")" = "oss://fixture/data/current/maps/worknx_summary_20261231_00/"
echo "OSS retention tests passed"
