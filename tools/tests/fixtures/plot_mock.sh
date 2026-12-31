#!/usr/bin/env bash
set -eu
case "${0##*/}" in
  hostname) printf '%s\n' "${MOCK_NODE:-login02}" ;;
  squeue)
    [[ "${MOCK_QUEUE_FAIL:-0}" == 0 ]] || exit 1
    if [[ " $* " == *' -j '* ]]; then
      printf '%s|%s|%s\n' "${MOCK_OWNER:-$(id -un)}" "${MOCK_STATE:-RUNNING}" "${MOCK_ALLOCATED:-c001}"
    else
      printf '%s\n' "${MOCK_QUEUE:-}"
    fi ;;
  scontrol) printf '%s\n' "${MOCK_ALLOCATED:-c001}" ;;
  flock) exit "${MOCK_LOCK_STATUS:-0}" ;;
  sbatch)
    [[ "${MOCK_SBATCH_FAIL:-0}" == 0 ]] || exit 1
    printf '%s\n' "$@" >> "$MOCK_ROOT/submissions"
    printf '12345\n' ;;
  crontab)
    if [[ "${1:-}" == -l ]]; then
      if [[ "${MOCK_CRON_FAIL:-0}" == 1 ]]; then
        echo 'crontab: permission denied' >&2
        exit 1
      fi
      cat "$MOCK_ROOT/crontab"
    else
      cp "$1" "$MOCK_ROOT/crontab"
    fi ;;
  date)
    if [[ "$*" == +%H && -n "${MOCK_HOUR:-}" ]]; then
      printf '%s\n' "$MOCK_HOUR"
    else
      /bin/date "$@"
    fi ;;
  python|python3|ncl)
    echo 'Unexpected scientific command in submission path' >&2
    touch "$MOCK_ROOT/science-started"
    exit 99 ;;
  *) exit 99 ;;
esac
