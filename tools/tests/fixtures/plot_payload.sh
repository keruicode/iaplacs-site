#!/usr/bin/env bash
set -Eeuo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/runtime_paths.sh"
printf '%s|%s|%s\n' "${0##*/}" "$*" "$OPENBLAS_NUM_THREADS" >> "$MOCK_ROOT/payload"
[[ "${MOCK_STAGE_FAIL:-}" != "${0##*/}" ]] || exit 23
