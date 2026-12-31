# Website Plot Scheduler

## Status

Deployed on 2026-11-10. Compute preflight job `40399054` completed successfully
on `a3106n18`; the scientific-library thread check reported one thread.
Full Yunnan publication test `40399093` completed with exit code 0 on the same
compute node, including precipitation, aviation, radar and visibility products.
The unified two-minute cron was installed on login02 at 01:04 BJT.
Original scripts and cron are archived under
`crontab_archive/plot_scheduler_20261110_003225/` on IAP.
The test used isolated rendering outputs and an already-published forecast run;
it does not prove every future input or external service will be error-free.
The first real cron tick exposed a missing Slurm PATH. `runtime_paths.sh` now
adds `/opt/gridview/slurm/bin` only when Slurm is not already discoverable
(override: `IAPLACS_SLURM_BIN`). A minimal-PATH submission created job
`40399310` on `a3106n18`; the 01:08 cron tick correctly skipped the active job.
The unified cycle was still running at that observation, not yet certified complete.

## Execution Boundary

The login02 cron runs one entry every two minutes:

```cron
*/2 * * * * /bin/bash /data1/elpt_2022_00083/kerui/Website/scripts/run_website_cycle.sh >> /data1/elpt_2022_00083/kerui/Website/logs/publication-audit-submit.log 2>&1
```

On login02 this immediately hands off to the Shell-only submitter. It uses
`flock`, `squeue`, and `sbatch`, not Python, NCL, NumPy, or NetCDF inspection.
Every submitted job is named `plot`. Queue comments identify Website jobs without
interfering with other projects. Only one Website job may be queued/running through
this submitter. Scheduler failures do not fall back to direct execution. A short
submission receipt covers the 90 seconds immediately after submission, when
`squeue` might not yet show the job. This is deliberately shorter than the
120-second interval: an idle tick 119 seconds later must not be discarded.
The submit lock and queue check still run on every tick.

The compute job verifies its owner, RUNNING state, and actual allocated hostname.
Login and publication hostnames are rejected even when SLURM_JOB_ID is present.
Slurm's spool copy receives the original scripts directory as an explicit argument.

`runtime_paths.sh` gates existing render/publish entry points before data reads.
The standalone Python rendering CLIs also check the allocation before scientific
imports. Raw NCL files must be invoked through the guarded renderers or the
submitter, never directly on a login node. This is a workflow boundary, not an OS
sandbox against arbitrary commands or renamed/copied code.

## Concurrency and Thread Limits

- A scheduled cycle visits the three regions sequentially. It looks at new
  model output first, then checks the latest published products, then the
  Ningxia download. Only an idle, successful cycle performs historical repair:
  one region per 20-minute slot, rotating across the three. If current work
  takes a minute or more, the next idle cycle tries the same slot.
- An existing WRF completion allocation can run the selected region without
  waiting for the other two. The regional publish lock also covers this path.
  Exit 75 defers that region; no processes are left waiting on the
  login node. The next cycle can retry a failed upload from rendered output.
- The starting region rotates so a repeatedly timed-out job cannot always starve
  the same later regions.
- The Yunnan source-signature/d02 check is retained inside the cycle. Its separate
  odd-minute cron is removed.
- At 06:00–07:59 BJT, the first successful cycle of each 15-minute slot
  checks yesterday's 06 UTC Xinjiang run. It skips completed runs, which go
  through the normal audit. It never publishes a partial Yunnan run.
- For an incomplete Xinjiang run, netCDF4 copies only the required fields
  on the compute node, up to the shorter d01/d02 timeline. An output written
  in the last two minutes leaves its newest record out. Regional rain and
  aviation share d02 when present; d01 supplies the wider region and solid
  precipitation. The early path needs no NCO installation. A failure leaves
  the slot open for the next cycle; success records a single partial release.
- After WRF succeeds, a manifest pointing into the Xinjiang partial snapshots
  directory forces a full render even if both sets have the same panel count.
  Do not add a separate morning cron entry.
- OpenBLAS, MKL, OpenMP, BLIS, NumExpr, Accelerate and ImageMagick thread limits
  are set to 1 before subprocesses start. This does not guarantee a total of one
  OS thread and does not alter account-wide ulimit settings.
- Failure in one stage is logged and later regions still run. A nonzero job exit
  preserves the failure signal; subsequent cron ticks retry. A hard scheduler
  timeout is handled by the next job, not a login-node fallback.

Defaults: partition `iap_nav`, one node/task, two CPUs, 16G memory, four hours.
Overrides: `IAPLACS_PLOT_PARTITION`, `IAPLACS_PLOT_CPUS`, `IAPLACS_PLOT_MEM`,
`IAPLACS_PLOT_TIME`. These are provisional until resource usage is checked on IAP.
Serial processing can delay later products; two-minute cron frequency is not a
two-minute publication guarantee.

## Checking a late publication

Read `logs/publication-audit-submit.log` for the job ID and
`logs/plot-<job>.out` and `.err` for the cycle. For an existing WRF hook, use
that allocation's output. Look for `stage=queue`, `stage=diagnostic_render`,
`stage=webp`, `stage=transfer`, `stage=oss`, and `stage=catalog_push`.
Queue time starts at eligibility, not at submission of a dependent job.
Parent stages can include child stages; do not sum the durations. A successful
upload alone is not proof that the public catalog references the assets.

After a successful batch push the run directory records the Unix time in
`.catalog-pushed`. If both public rain views and the solid precipitation
view are still absent, the audit allows up to four minutes for Pages to switch
before sending the same run again. It never sleeps. Missing, invalid, future
or expired receipts do not delay repair. A partially visible rain sequence
is checked immediately. The receipt does not replace diagnostic checks.

Compare the run ID and the actual list of valid times in the public catalog.
Only compare like-for-like model initializations. The first precipitation
interval ends at T+13; the hourly air temperature and winds are instantaneous.
Do not infer missing 12/24-hour accumulations from the number of product buttons:
only complete post-spin-up windows aligned to 08/20 BJT qualify.

## Asset storage

Keep each original PNG. New airport temperature and wind hourly maps use
that same file for display and download, without a duplicate WebP. This
includes the two wind diagnostics, but not the montages, time series,
precipitation, radar, visibility or water paths. Existing runs remain valid.
Set `IAPLACS_AIRPORT_HOURLY_PNG_ONLY=0` in a compute job to restore dual output.

Use `IAPLACS_WEBP_FORCE=1` or `IAPLACS_PREVIEW_FORCE=1` to bypass the
respective conversion cache, and `IAPLACS_ASSET_FORCE_UPLOAD=1` to bypass
remote reuse. Only use them for a targeted repair, never across all cron jobs.
On the publishing host, `IAPLACS_CATALOG_FULL_SCAN=1` forces a full catalog
scan. No rollback requires deleting published images or changing model output.

## Tests and Deployment

The local failure-path review additionally covers lock backend errors (not treated
as normal contention), missing scheduler helpers (no unguarded execution), and
malformed managed cron blocks (refuse installation without changing crontab).
Installation checks the full helper-file set, not just the worker and submitter.

Local Shell mocks (no connection, no model data, no scientific imports):

```bash
bash tools/tests/test_plot_scheduler.sh
```

On IAP, after permission to connect and an archived copy of the user's crontab and
production scripts: pause only Website compute entries, sync the changed tools to
Website/scripts (including the new helper files), retaining `.runtime-root`.
Do not delete/move output directories, SHP, model data, or unrelated cron entries.
Do not reinstall cron until a compute preflight and a supervised cycle succeed.

Submit the environment test, never run it as a login-node Python command:

```bash
bash scripts/submit_plot_job.sh "$PWD/scripts/validate_plot_job.sh"
```

Check `logs/plot-JOBID.out` and `.err` for actual node, job, thread count and exit
status. Next submit one supervised `run_website_cycle.sh` and verify publication
receipts and scheduler completion. Then install the consolidated cron:

```bash
bash scripts/install_iap_fast_publication_checks.sh
```

The installer archives the existing crontab, preserves unrelated lines, and is
idempotent. The old early-publication installer delegates to this installer so it
cannot accidentally recreate an independent early-render cron.

To roll back, pause Website compute cron first and restore the archived scripts.
Do not restore direct login-node rendering cron while the incident remains open.
Inspect existing processes separately; this change does not terminate already
running programs. Do not kill all Python, all tmux sessions, or another project's
jobs. Local pre-change archive: `.tmp/website_plot_scheduler_before_20261109.tar.gz`.
