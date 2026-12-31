#!/usr/bin/env bash

# Sent on stdin with the publication script, so server02 never needs a separate
# helper installation. The input directory must contain just this transaction.
iaplacs_upload_rasters() (
  set -Eeuo pipefail
  local root="${1%/}" relative="${2%/}" cache="${3:-no-cache}"
  local cli="${IAPLACS_OSSUTIL_BIN:-$HOME/bin/ossutil}"
  local prefix="${IAPLACS_OSS_PREFIX:-}" start=$SECONDS work uri url
  local extension image name key etag checksum headers first="" source
  local existing_present="" total=0 reused=0 png=0 webp=0
  export GOMAXPROCS=1
  prefix="${prefix#/}"; prefix="${prefix%/}"
  uri="oss://${IAPLACS_OSS_BUCKET}/${prefix:+$prefix/}$relative/"
  url="${IAPLACS_ASSET_BASE_URL%/}/$relative/"
  [[ -x "$cli" && -d "$root" && "$relative" == data/current/maps/* ]] || exit 64
  work="$(mktemp -d "$HOME/incoming/.oss-transfer.XXXXXXXX")"
  trap "$(printf 'rm -rf -- %q' "$work")" EXIT
  if [[ "${IAPLACS_ASSET_FORCE_UPLOAD:-0}" != 1 && ${BASH_VERSINFO[0]} -ge 4 ]] &&
     "$cli" ls "$uri" -e "$IAPLACS_OSS_ENDPOINT" > "$work/inventory"; then
    local -A existing=()
    # A multipart, missing or unrecognized ETag must not suppress an upload.
    while read -r _ _ _ _ _ _ etag key; do
      [[ "$key" == "$uri"* && "$etag" =~ ^[a-fA-F0-9]{32}$ ]] || continue
      name="${key#"$uri"}"
      [[ "$name" =~ ^[a-zA-Z0-9_./-]+$ ]] || continue
      existing["$name"]="${etag^^}"
      existing_present=1
    done < "$work/inventory"
  fi
  if [[ -n "${existing_present:-}" ]]; then mkdir "$work/delta"; fi
  find "$root" -type f \( -name '*.png' -o -name '*.webp' \) -print0 > "$work/files"
  while IFS= read -r -d '' image; do
    name="${image#"$root/"}"
    [[ "$name" =~ ^[a-zA-Z0-9_./-]+$ ]] || exit 65
    [[ -n "$first" ]] || first="$name"
    ((total += 1))
    if [[ -n "$existing_present" && -n "${existing[$name]:-}" ]]; then
      checksum="$(md5sum -- "$image")"
      checksum="${checksum%% *}"
      if [[ "${checksum^^}" == "${existing[$name]}" ]] &&
         headers="$(curl -fsSI --max-time 10 "$url$name")" &&
         grep -Fiq "etag: \"$checksum\"" <<< "$headers" &&
         grep -Fiq "content-type: image/${name##*.}" <<< "$headers"; then
        ((reused += 1))
        continue
      fi
    fi
    if [[ -d "$work/delta" ]]; then
      if [[ "$name" == */* ]]; then mkdir -p "$work/delta/${name%/*}"; fi
      ln "$image" "$work/delta/$name" || cp -p "$image" "$work/delta/$name"
    fi
    if [[ "$name" == *.png ]]; then ((png += 1)); else ((webp += 1)); fi
  done < "$work/files"
  (( total > 0 )) || { echo "No rasters to upload: $root" >&2; exit 65; }
  source="$root"
  [[ ! -d "$work/delta" ]] || source="$work/delta"
  for extension in png webp; do
    (( ${!extension} > 0 )) || continue
    "$cli" cp "$source/" "$uri" -r -f -j 1 --parallel 1 \
      --exclude '*' --include "*.$extension" --disable-ignore-error --disable-dir-object \
      -e "$IAPLACS_OSS_ENDPOINT" --acl "${IAPLACS_OSS_OBJECT_ACL:-public-read}" \
      --meta "Cache-Control:$cache#Content-Type:image/$extension"
  done
  curl -fsS --range 0-0 --max-time 30 -o /dev/null "$url$first"
  echo "stage=oss path=$relative files=$total uploaded=$((png+webp)) reused=$reused elapsed_seconds=$((SECONDS-start))"
)

iaplacs_remote_publish() {
  local force="${IAPLACS_ASSET_FORCE_UPLOAD:-0}"
  [[ "$force" == 0 || "$force" == 1 ]] || return 64
  # Parallel services may upload before taking the Git lock. Retention must
  # wait until all of them have published or abandoned their catalogs.
  {
    declare -f iaplacs_upload_rasters
    printf '%s\n' 'unset LD_LIBRARY_PATH LIBRARY_PATH LD_PRELOAD' \
      'exec 6>"$HOME/.iaplacs-oss-transfer.lock" || exit 75' \
      'flock -s -w 600 6 || exit 75'
    cat
  } | ssh "$GITHUB_HOST" "IAPLACS_ASSET_FORCE_UPLOAD=$force $1"
}
