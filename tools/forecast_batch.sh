#!/usr/bin/env bash

# All products in this staging area belong to exactly one service and run.
# The caller owns the publication lock. Receipts are written only after Git
# and OSS succeed, so the normal audit can retry an incomplete batch.
stage_diagnostics() {
  local profile="$1" run="$2" entry
  for entry in publish_work_visibility publish_yunnan_radar publish_supercooled_water_path; do
    if ! bash "$IAPLACS_SCRIPT_DIR/$entry.sh" --profile "$profile" --run "$run"; then
      echo "WARNING: $profile $entry $run deferred to product audit" >&2
    fi
  done
}

confirm_diagnostics() {
  local output="$1" product manifest receipt
  for product in visibility radar supercooled; do
    manifest="$NX_BATCH_DIR/$product/production_manifest.json"
    [[ -s "$manifest" ]] || continue
    receipt="$output/$product/.published-sha256"
    sha256sum "$manifest" | cut -d' ' -f1 > "$receipt.tmp.$$"
    mv "$receipt.tmp.$$" "$receipt"
  done
  receipt="$output/.catalog-pushed"
  date +%s > "$receipt.tmp.$$"
  mv "$receipt.tmp.$$" "$receipt"
}
