#!/usr/bin/env bash
# Offline Linux fixture. The fake endpoints reject unexpected buckets and URLs.
set -Eeuo pipefail
case "${0##*/}" in
  ossutil)
    case "$1" in
      ls)
        [[ "$2" == oss://test/images/* && "${FAIL_LIST:-0}" == 0 ]] || exit 4
        dir="$HOME/objects/${2#oss://test/images/}"
        [[ -d "$dir" ]] || exit 0
        while read -r digest file; do
          printf '2026-01-01 06:23:15 +0800 CST %s Standard %s oss://test/images/%s\n' \
            "$(stat -c %s "$file")" "${digest^^}${SUFFIX:-}" "${file#"$HOME/objects/"}"
        done < <(find "$dir" -type f -exec md5sum {} +)
        ;;
      cp)
        [[ "$3" == oss://test/images/* && "$2" == "$HOME/"* ]] || exit 5
        [[ "${FAIL_UPLOAD:-0}" == 0 ]] || exit 6
        root="${2%/}"
        target="$HOME/objects/${3#oss://test/images/}"
        pattern=
        while (( $# )); do
          if [[ "$1" == --include ]]; then pattern="$2"; fi
          shift
        done
        [[ "$pattern" == '*.png' || "$pattern" == '*.webp' ]]
        while IFS= read -r file; do
          name="${file#"$root/"}"
          dest="$target$name"
          mkdir -p "${dest%/*}"
          cp "$file" "$dest"
          echo "$name" >> "$HOME/transfers"
        done < <(find "$root" -type f -name "$pattern")
        ;;
      *) exit 99 ;;
    esac
    exit 0 ;;
  curl)
    url="${!#}"
    [[ "$url" == https://test.invalid/images/* ]] || exit 7
    file="$HOME/objects/${url#https://test.invalid/images/}"
    [[ -s "$file" && "${FAIL_PUBLIC:-0}" == 0 ]] || exit 22
    if [[ "$1" == *I* ]]; then
      digest="$(md5sum "$file")"
      printf 'ETag: "%s"\r\nContent-Type: image/%s\r\n' "${digest%% *}" "${MIME:-${file##*.}}"
    fi
    exit 0 ;;
  ssh)
    [[ "$1" == local-fixture && "$#" == 2 ]] || exit 90
    exec bash -c "$2" ;;
esac
root="$(cd "$(dirname "$0")/.." && pwd)"
source "$root/oss_rasters.sh"
HOME=$(mktemp -d)
export HOME GITHUB_HOST=local-fixture PATH="$HOME/bin:$PATH"
trap 'rm -rf -- "$HOME"' EXIT
mkdir -p "$HOME/bin" "$HOME/incoming" "$HOME/assets/sub"
for bin in ossutil curl ssh; do cp "$0" "$HOME/bin/$bin"; chmod +x "$HOME/bin/$bin"; done
export IAPLACS_OSS_BUCKET=test IAPLACS_OSS_ENDPOINT=test.invalid IAPLACS_OSS_PREFIX=images
export IAPLACS_ASSET_BASE_URL=https://test.invalid/images
unset IAPLACS_OSSUTIL_BIN
echo a > "$HOME/assets/a.png"
echo b > "$HOME/assets/sub/b.webp"
echo '{}' > "$HOME/assets/production_manifest.json"
publish() {
  iaplacs_remote_publish 'bash -s' <<'REMOTE'
set -Eeuo pipefail
iaplacs_upload_rasters "$HOME/assets" data/current/maps/fixture_20260101_00
REMOTE
}
verify() {
  : > "$HOME/transfers"
  local expected="$1"
  publish
  [[ $(wc -l < "$HOME/transfers") == "$expected" ]]
  [[ -z "$(find "$HOME/incoming" -name '.oss-transfer.*')" ]]
}
verify 2
verify 0
echo c > "$HOME/assets/sub/b.webp"
verify 1
[[ $(<"$HOME/transfers") == sub/b.webp ]]
SUFFIX=-2 verify 2
MIME=jpeg verify 2
FAIL_LIST=1 verify 2
IAPLACS_ASSET_FORCE_UPLOAD=1 verify 2
if FAIL_PUBLIC=1 publish; then exit 1; fi
if FAIL_UPLOAD=1 IAPLACS_ASSET_FORCE_UPLOAD=1 publish; then exit 1; fi
rm "$HOME/objects/data/current/maps/fixture_20260101_00/a.png"
verify 1
verify 0
echo 'PASS: OSS reuse, missing, updated, multipart, MIME, forced upload and errors'
