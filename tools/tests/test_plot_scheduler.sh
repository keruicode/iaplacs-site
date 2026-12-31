#!/usr/bin/env bash
# Pure shell mocks; never connects to a cluster or imports scientific libraries.
set -Eeuo pipefail
tools="$(cd "$(dirname "$0")/.." && pwd)"
fixture="$tools/tests/fixtures"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
export MOCK_ROOT="$work"
mkdir -p "$work/bin" "$work/scripts" "$work/spool"
cp "$fixture/plot_mock.sh" "$work/bin/mock"
chmod +x "$work/bin/mock"
for name in hostname squeue scontrol flock sbatch crontab date python python3 ncl; do
  ln -s mock "$work/bin/$name"
done
export PATH="$work/bin:$PATH"
for name in runtime_paths.sh plot_scheduler.sh plot_runtime.py submit_plot_job.sh run_plot_job.sh run_website_cycle.sh require_plot_compute.sh install_iap_fast_publication_checks.sh; do
  cp "$tools/$name" "$work/scripts/"
done
ln -s .. "$work/scripts/.runtime-root"
for name in audit_iap_forecast_publication.sh publish_workyn_yunnan_airports_if_new.sh publish_bjt06_partial_forecasts.sh; do
  cp "$fixture/plot_payload.sh" "$work/scripts/$name"
done
chmod +x "$work/scripts/"*.sh
cp "$fixture/plot_crontab.txt" "$work/crontab"
expect_status() {
  local expected="$1" status
  shift
  set +e
  "$@" > "$work/last-output" 2>&1
  status=$?
  set -e
  if [[ "$status" != "$expected" ]]; then
    cat "$work/last-output" >&2
    echo "Expected $expected, got $status: $*" >&2
    exit 1
  fi
}
unset SLURM_JOB_ID
# Login invocation submits, preserving arguments, without entering the payload.
expect_status 0 bash "$work/scripts/audit_iap_forecast_publication.sh" --service yunnan
grep -qx -- '--job-name=plot' "$work/submissions"
grep -qx -- '--service' "$work/submissions"
grep -qx -- "$work/scripts" "$work/submissions"
[[ ! -e "$work/payload" && ! -e "$work/science-started" ]]
before="$(wc -l < "$work/submissions")"
expect_status 0 bash "$work/scripts/audit_iap_forecast_publication.sh" --service yunnan
[[ "$(wc -l < "$work/submissions")" == "$before" ]]
# A slightly early tick is allowed only when the previous job has cleared.
printf '12345 %s\n' "$(( $(date +%s) - 119 ))" > "$work/logs/plot-last-submit"
export MOCK_QUEUE='iaplacs-plot:other'
expect_status 75 bash "$work/scripts/run_website_cycle.sh"
[[ "$(wc -l < "$work/submissions")" == "$before" ]]
unset MOCK_QUEUE
expect_status 0 bash "$work/scripts/run_website_cycle.sh"
[[ "$(wc -l < "$work/submissions")" -gt "$before" ]]
before="$(wc -l < "$work/submissions")"
export MOCK_QUEUE_FAIL=1
expect_status 75 bash "$work/scripts/run_website_cycle.sh"
unset MOCK_QUEUE_FAIL
rm "$work/logs/plot-last-submit"
export MOCK_SBATCH_FAIL=1
expect_status 1 bash "$work/scripts/run_website_cycle.sh"
[[ ! -e "$work/logs/plot-last-submit" && ! -e "$work/payload" ]]
unset MOCK_SBATCH_FAIL
# Lock backend errors are not a normal busy skip.
export MOCK_LOCK_STATUS=2
expect_status 2 bash "$work/scripts/run_website_cycle.sh"
unset MOCK_LOCK_STATUS
# A partial deployment must fail before the render payload, not run unguarded.
mv "$work/scripts/plot_scheduler.sh" "$work/scripts/plot_scheduler.saved"
expect_status 77 bash "$work/scripts/audit_iap_forecast_publication.sh"
[[ ! -e "$work/payload" ]]
mv "$work/scripts/plot_scheduler.saved" "$work/scripts/plot_scheduler.sh"
# A fake job id must never make a login node eligible.
export SLURM_JOB_ID=12345
expect_status 77 bash "$work/scripts/audit_iap_forecast_publication.sh"
export MOCK_NODE=c999
expect_status 77 bash "$work/scripts/audit_iap_forecast_publication.sh"
export MOCK_NODE=c001 MOCK_STATE=PENDING
expect_status 77 bash "$work/scripts/audit_iap_forecast_publication.sh"
export MOCK_STATE=RUNNING MOCK_OWNER=another_user
expect_status 77 bash "$work/scripts/audit_iap_forecast_publication.sh"
unset MOCK_OWNER
# Run Slurm's copied worker, not the source path. Nested scripts remain in job.
cp "$work/scripts/run_plot_job.sh" "$work/spool/slurm_script"
export OPENBLAS_NUM_THREADS=64 OMP_NUM_THREADS=64 MKL_NUM_THREADS=64
expect_status 0 bash "$work/spool/slurm_script" "$work/scripts" "$work/scripts/audit_iap_forecast_publication.sh" --service yunnan
grep -qx 'audit_iap_forecast_publication.sh|--service yunnan|1' "$work/payload"
[[ "$(wc -l < "$work/submissions")" == "$before" ]]
rm "$work/payload"
# Failure in one stage still reaches all later services; no background launch.
export MOCK_STAGE_FAIL=audit_iap_forecast_publication.sh
export MOCK_HOUR=06
expect_status 1 bash "$work/scripts/run_website_cycle.sh"
grep -q -- '--service ningxia|1' "$work/payload"
grep -q -- '--service xinjiang|1' "$work/payload"
grep -q -- '--service yunnan|1' "$work/payload"
[[ "$(grep -c '^publish_bjt06_partial_forecasts.sh' "$work/payload")" == 1 ]]
[[ "$(cat "$work/state/plot-cycle/next-service")" == 1 ]]
unset MOCK_STAGE_FAIL
expect_status 0 bash "$work/scripts/run_website_cycle.sh"
[[ "$(grep -c '^publish_bjt06_partial_forecasts.sh' "$work/payload")" == 1 ]]
[[ "$(cat "$work/state/plot-cycle/next-service")" == 2 ]]
unset MOCK_STAGE_FAIL SLURM_JOB_ID
# Installer is idempotent and preserves unrelated cron lines.
expect_status 0 bash "$work/scripts/install_iap_fast_publication_checks.sh"
cp "$work/crontab" "$work/installed"
expect_status 0 bash "$work/scripts/install_iap_fast_publication_checks.sh"
cmp "$work/crontab" "$work/installed"
export MOCK_CRON_FAIL=1
expect_status 1 bash "$work/scripts/install_iap_fast_publication_checks.sh"
cmp "$work/crontab" "$work/installed"
unset MOCK_CRON_FAIL
# A damaged managed block must not swallow unrelated trailing jobs.
sed '/^# IAPLACS fast publication checks end$/d' "$work/installed" > "$work/crontab"
cp "$work/crontab" "$work/damaged"
expect_status 1 bash "$work/scripts/install_iap_fast_publication_checks.sh"
cmp "$work/crontab" "$work/damaged"
cp "$work/installed" "$work/crontab"
grep -qx '5 \* \* \* \* /other/project/check.sh' "$work/crontab"
[[ "$(grep -c 'run_website_cycle.sh' "$work/crontab")" == 1 ]]
! grep -q 'OLD/' "$work/crontab"
[[ ! -e "$work/science-started" ]]
# Cron's minimal PATH must discover Slurm without sourcing a login profile.
PATH=/usr/bin:/bin IAPLACS_SLURM_BIN="$work/bin" bash -c '
  source "$1/runtime_paths.sh"
  [[ "$(command -v squeue)" == "$IAPLACS_SLURM_BIN/squeue" ]]
  [[ "$(command -v sbatch)" == "$IAPLACS_SLURM_BIN/sbatch" ]]
' _ "$work/scripts"
echo 'PASS: plot submission, guards, thread limits, serial failure handling, cron merge'
