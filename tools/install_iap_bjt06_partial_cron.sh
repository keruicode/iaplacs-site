#!/usr/bin/env bash
set -Eeuo pipefail
# Compatibility entry: early publication is part of the unified compute cycle.
exec bash "$(dirname "${BASH_SOURCE[0]}")/install_iap_fast_publication_checks.sh" "$@"
