#!/usr/bin/env bash

source "$(dirname "${BASH_SOURCE[0]}")/runtime_paths.sh"

# Upload one run's airport aviation diagnostics to OSS and rebuild the catalog.
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

SCRIPT_DIR="$(iaplacs_runtime_root "$SCRIPT_DIR")"
GITHUB_HOST="${GITHUB_HOST:-server02}"
GIT_URL="${GIT_URL:-git@github.com:keruicode/iaplacs-site.git}"
REMOTE_SITE_REPO="${REMOTE_SITE_REPO:-}"
GITHUB_KEY="${GITHUB_KEY:-$HOME/.iaplacs/ssh-state/id_ed25519_iaplacs_github}"
GIT_USER_NAME="${GIT_USER_NAME:-IAP-LACS Publisher}"
GIT_USER_EMAIL="${GIT_USER_EMAIL:-publisher@iaplacs.xyz}"
PYTHON_BIN="${PYTHON_BIN:-/public/software/apps/conda/latest/bin/python3}"

family=""
run_prefix=""
aviation_dir=""
asset_subdir="aviation"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --family) family="${2:-}"; shift 2 ;;
    --run-prefix) run_prefix="${2:-}"; shift 2 ;;
    --aviation-dir) aviation_dir="${2:-}"; shift 2 ;;
    --visibility-dir) aviation_dir="${2:-}"; asset_subdir="visibility"; shift 2 ;;
    --radar-dir) aviation_dir="${2:-}"; asset_subdir="radar"; shift 2 ;;
    --supercooled-dir) aviation_dir="${2:-}"; asset_subdir="supercooled"; shift 2 ;;
    *) echo "ERROR: unsupported argument: $1" >&2; exit 64 ;;
  esac
done

case "$family:$asset_subdir" in
  workxj_summary:aviation|airport_yunnan:aviation) ;;
  worknx_summary:*|airport_yunnan:*|workxj_summary:*)
    [[ "$asset_subdir" != aviation ]] || exit 64 ;;
  *) echo "ERROR: unsupported diagnostic family: $family" >&2; exit 64 ;;
esac
[[ "$run_prefix" =~ ^[0-9]{8}_[0-9]{2}$ ]] || {
  echo "ERROR: run prefix must use YYYYMMDD_HH" >&2
  exit 64
}
[[ -d "$aviation_dir" ]] || {
  echo "ERROR: aviation directory not found: $aviation_dir" >&2
  exit 1
}
[[ -f "$aviation_dir/production_manifest.json" ]] || {
  echo "ERROR: aviation production manifest not found: $aviation_dir/production_manifest.json" >&2
  exit 1
}
[[ -x "$PYTHON_BIN" ]] || {
  echo "ERROR: Python is required for aviation WebP conversion: $PYTHON_BIN" >&2
  exit 127
}

# For airport hourly maps the original PNG is typically smaller than WebP.
# Keep every timestep, including the unmodified downloadable original.
rsync_filters=(--exclude='.*')
png_only=0
if [[ "$asset_subdir" == aviation && "${IAPLACS_AIRPORT_HOURLY_PNG_ONLY:-1}" == 1 ]]; then
  png_only=1
  rsync_filters+=(--exclude='/hourly_*/*.webp')
fi
rsync_filters+=(--include='*/' --include='*.png' --include='*.webp' --include='*.json' --exclude='*')
images=()
originals=0
while IFS= read -r -d '' image; do
  if (( png_only )) && [[ "${image#"$aviation_dir/"}" == hourly_*/*.png ]]; then
    ((originals += 1))
  else
    images+=("$image")
  fi
done < <(find "$aviation_dir" -type f -name '*.png' -print0)
(( ${#images[@]} )) || { echo "ERROR: no $asset_subdir maps" >&2; exit 1; }
if [[ "${AVIATION_SKIP_WEBP_CONVERSION:-0}" != 1 ]]; then
  "$PYTHON_BIN" "$IAPLACS_SCRIPT_DIR/prepare_forecast_webp.py" \
    --cache "${aviation_dir%/*}/.webp-$asset_subdir.json" \
    --renderer "$aviation_dir/production_manifest.json" "${images[@]}"
fi
for image in "${images[@]}"; do
  [[ -s "${image%.png}.webp" ]] || { echo "ERROR: missing WebP for $image" >&2; exit 1; }
done
echo "Prepared $asset_subdir: previews=${#images[@]} png_only_hourly=$originals"
incoming="${asset_subdir}_${family}_${run_prefix}"
if [[ -n "${NX_BATCH_DIR:-}" ]]; then
  temp_dir="$(mktemp -d "${NX_BATCH_DIR%/*}/.$asset_subdir.XXXXXXXX")"
  trap 'rm -rf -- "$temp_dir"' EXIT
  rsync -a "${rsync_filters[@]}" "$aviation_dir/" "$temp_dir/"
  mv -T "$temp_dir" "$NX_BATCH_DIR/$asset_subdir"
  trap - EXIT
  exit 0
fi
transfer_started=$SECONDS
ssh "$GITHUB_HOST" "mkdir -p ~/incoming/$incoming"
rsync -ac --delete-excluded "${rsync_filters[@]}" "$aviation_dir/" "$GITHUB_HOST:~/incoming/$incoming/"
echo "stage=transfer product=$asset_subdir elapsed_seconds=$((SECONDS - transfer_started))"

remote_env_cmd=$(
  printf 'FAMILY=%q RUN_PREFIX=%q INCOMING_NAME=%q GIT_URL=%q REMOTE_SITE_REPO=%q GITHUB_KEY=%q GIT_USER_NAME=%q GIT_USER_EMAIL=%q ASSET_SUBDIR=%q bash -s' \
    "$family" "$run_prefix" "$incoming" "$GIT_URL" "$REMOTE_SITE_REPO" \
    "$GITHUB_KEY" "$GIT_USER_NAME" "$GIT_USER_EMAIL" "$asset_subdir"
)

source "$IAPLACS_SCRIPT_DIR/oss_rasters.sh"
iaplacs_remote_publish "$remote_env_cmd" <<'REMOTE'
set -Eeuo pipefail

unset LD_LIBRARY_PATH LIBRARY_PATH LD_PRELOAD
IAPLACS_OSS_ENV_FILE="${IAPLACS_OSS_ENV_FILE:-$HOME/.iaplacs-oss.env}"
if [[ -r "$IAPLACS_OSS_ENV_FILE" ]]; then
  set -a
  . "$IAPLACS_OSS_ENV_FILE"
  set +a
fi

: "${FAMILY:?missing FAMILY}"
: "${RUN_PREFIX:?missing RUN_PREFIX}"
: "${INCOMING_NAME:?missing INCOMING_NAME}"
: "${GIT_URL:?missing GIT_URL}"
: "${GITHUB_KEY:?missing GITHUB_KEY}"
: "${IAPLACS_OSS_BUCKET:?missing IAPLACS_OSS_BUCKET}"
: "${IAPLACS_OSS_ENDPOINT:?missing IAPLACS_OSS_ENDPOINT}"
: "${IAPLACS_OSS_PUBLIC_BASE_URL:?missing IAPLACS_OSS_PUBLIC_BASE_URL}"
[[ "${IAPLACS_OSS_ENABLED:-0}" == "1" ]] || {
  echo "ERROR: OSS publishing is disabled" >&2
  exit 1
}

SITE_REPO="${REMOTE_SITE_REPO:-$HOME/iaplacs-site}"
INCOMING="$HOME/incoming/$INCOMING_NAME"
DEST="$SITE_REPO/data/current/maps/${FAMILY}_${RUN_PREFIX}"
[[ "$ASSET_SUBDIR" == "aviation" || "$ASSET_SUBDIR" == "visibility" || "$ASSET_SUBDIR" == "radar" || "$ASSET_SUBDIR" == "supercooled" ]] || exit 64
AVIATION_DEST="$DEST/$ASSET_SUBDIR"
OSSUTIL_BIN="${IAPLACS_OSSUTIL_BIN:-$HOME/bin/ossutil}"
PREFIX="${IAPLACS_OSS_PREFIX:-}"
PREFIX="${PREFIX#/}"
PREFIX="${PREFIX%/}"
PUBLIC_ROOT="${IAPLACS_OSS_PUBLIC_BASE_URL%/}"
if [[ -n "$PREFIX" ]]; then
  export IAPLACS_ASSET_BASE_URL="${IAPLACS_ASSET_BASE_URL:-$PUBLIC_ROOT/$PREFIX}"
else
  export IAPLACS_ASSET_BASE_URL="${IAPLACS_ASSET_BASE_URL:-$PUBLIC_ROOT}"
fi

cleanup() {
  rm -rf -- "$INCOMING" "$AVIATION_DEST"
  [[ -z "${GIT_SSH_WRAPPER:-}" ]] || rm -f -- "$GIT_SSH_WRAPPER"
}
iaplacs_upload_rasters "$INCOMING" "${AVIATION_DEST#"$SITE_REPO/"}"

if command -v flock >/dev/null 2>&1; then
  exec 8>"$HOME/.iaplacs-github-publish.lock"
  flock -w 600 8 || { echo "ERROR: timed out waiting for publish lock" >&2; exit 75; }
fi
trap cleanup EXIT
[[ -f "$GITHUB_KEY" ]] || { echo "ERROR: GitHub key not found: $GITHUB_KEY" >&2; exit 1; }
[[ -x "$OSSUTIL_BIN" ]] || { echo "ERROR: ossutil not found: $OSSUTIL_BIN" >&2; exit 1; }

GIT_SSH_WRAPPER="$(mktemp /tmp/iaplacs_git_ssh.XXXXXX)"
cat > "$GIT_SSH_WRAPPER" <<EOF
#!/usr/bin/env bash
unset LD_LIBRARY_PATH LIBRARY_PATH LD_PRELOAD
exec /usr/bin/ssh -i "$GITHUB_KEY" -o IdentitiesOnly=yes -o StrictHostKeyChecking=no \
  -o ConnectTimeout=30 -o ServerAliveInterval=30 -o ServerAliveCountMax=3 "\$@"
EOF
chmod 700 "$GIT_SSH_WRAPPER"
export GIT_SSH="$GIT_SSH_WRAPPER"

if [[ ! -d "$SITE_REPO/.git" ]]; then
  git clone "$GIT_URL" "$SITE_REPO"
fi
cd "$SITE_REPO"
git_started=$SECONDS
python3 tools/publication_checkout.py prepare
echo "stage=git_prepare elapsed_seconds=$((SECONDS - git_started))"
mkdir -p "$DEST"
rsync -ac --delete "$INCOMING/" "$AVIATION_DEST/"

catalog_started=$SECONDS
PYTHON_BIN="$(command -v python3 || command -v python)"
"$PYTHON_BIN" "$SITE_REPO/tools/build_forecast_catalog.py"
if [[ "$ASSET_SUBDIR" == visibility || "$ASSET_SUBDIR" == radar || "$ASSET_SUBDIR" == supercooled ]]; then
  "$PYTHON_BIN" "$SITE_REPO/tools/check_diagnostic_catalog.py" \
    --catalog "$SITE_REPO/data/current/forecast-runs.json" \
    --manifest "$AVIATION_DEST/production_manifest.json" \
    --family "$FAMILY" --run "$RUN_PREFIX"
fi
git add data/current/forecast-runs.json
if git diff --cached --quiet; then
  echo "No aviation catalog changes for $FAMILY $RUN_PREFIX"
  python3 tools/publication_checkout.py finish
echo "stage=catalog_push elapsed_seconds=$((SECONDS - catalog_started))"
  exit 0
fi
git -c user.name="$GIT_USER_NAME" -c user.email="$GIT_USER_EMAIL" \
  commit -m "Update ${FAMILY} ${ASSET_SUBDIR} ${RUN_PREFIX}"
python3 tools/publication_checkout.py finish
echo "stage=catalog_push elapsed_seconds=$((SECONDS - catalog_started))"
REMOTE

echo "Published airport aviation products for $family $run_prefix"
