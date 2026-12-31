"""Check the early Xinjiang path without scheduler, network, or real publications."""

import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

nc = pytest.importorskip("netCDF4")
TOOLS = Path(__file__).resolve().parents[1]
EARLY = (TOOLS / "publish_bjt06_partial_forecasts.sh").read_text(encoding="utf-8")
STAMP = "2026-12-31_06:00:00"
PROFILES = ("U", "V", "PH", "PHB")


def make_input(root: Path, domain: str, count: int, skip: bool = False) -> Path:
    path = root / f"wrfout_{domain}_{STAMP}"
    start = datetime.strptime(STAMP, "%Y-%m-%d_%H:%M:%S")
    with nc.Dataset(path, "w") as src:
        src.setncattr("DX", 3000.0)
        src.createDimension("Time", None)
        src.createDimension("DateStrLen", 19)
        src.createDimension("point", 2)
        times = src.createVariable("Times", "S1", ("Time", "DateStrLen"))
        for i in range(count):
            stamp = start + timedelta(hours=i + int(skip and i >= 13))
            times[i] = np.array(list(stamp.strftime("%Y-%m-%d_%H:%M:%S")), dtype="S1")
        names = "XLAT XLONG RAINNC RAINC SNOWNC GRAUPELNC HAILNC HGT T2 U10 V10"
        for name in (*names.split(), *PROFILES, "COSALPHA", "SINALPHA", "UNUSED"):
            var = src.createVariable(name, "f4", ("Time", "point"), fill_value=-999.0)
            var.units = "mm" if name.endswith("NC") else "test"
            var[:] = np.arange(count * 2, dtype="f4").reshape(count, 2)
    return path


def snapshot(src: Path, nested: Path | None, dest: Path, count: int) -> None:
    fn = EARLY[EARLY.index("write_snapshot() {") : EARLY.index("# Sets PREP_")]
    subprocess.run(
        [
            "bash",
            "-c",
            fn + '\nwrite_snapshot "$@"',
            "snapshot-test",
            str(src),
            str(nested or ""),
            str(dest),
            str(count),
        ],
        env=dict(os.environ, PYTHON_BIN=sys.executable, OPENBLAS_NUM_THREADS="1"),
        capture_output=True,
        text=True,
        check=True,
    )


@pytest.mark.parametrize("nested", [False, True])
def test_hour_subset_retains_native_rain_and_regional_aviation(
    tmp_path: Path, nested: bool
) -> None:
    parent = make_input(tmp_path, "d01", 16)
    inner = make_input(tmp_path, "d02", 15) if nested else None
    dest = tmp_path / "snapshot"
    dest.mkdir()
    snapshot(parent, inner, dest, 15)
    for file in dest.iterdir():
        with nc.Dataset(file) as out:
            assert len(out.dimensions["Time"]) == 15
            assert out.DX == 3000
            assert "UNUSED" not in out.variables
            for name in ("RAINNC", "RAINC", "SNOWNC", "GRAUPELNC", "HAILNC"):
                assert out[name].units == "mm"
                assert out[name]._FillValue == -999
                np.testing.assert_array_equal(out[name][-1], [28.0, 29.0])
            regional = file.name == (inner or parent).name
            for name in (*PROFILES, "T2", "HGT", "U10", "V10", "COSALPHA", "SINALPHA"):
                assert (name in out.variables) == regional
                if regional:
                    np.testing.assert_array_equal(out[name][13], [26.0, 27.0])
    assert len(list(dest.iterdir())) == 1 + int(nested)


def test_bad_nested_hour_keeps_both_existing_files(tmp_path: Path) -> None:
    parent = make_input(tmp_path, "d01", 16)
    inner = make_input(tmp_path, "d02", 15, skip=True)
    dest = tmp_path / "snapshot"
    dest.mkdir()
    for path in [parent, inner]:
        (dest / path.name).write_bytes(b"previous")
    with pytest.raises(subprocess.CalledProcessError) as error:
        snapshot(parent, inner, dest, 15)
    assert "inconsistent WRF hours" in error.value.stderr
    assert {p.name: p.read_bytes() for p in dest.iterdir()} == {
        parent.name: b"previous",
        inner.name: b"previous",
    }


@pytest.mark.parametrize(
    "inner, fresh, complete, expected",
    [
        (15, "", 0, "15"),
        (15, "d01", 0, "15"),
        (15, "d02", 0, "14"),
        (14, "d02", 0, ""),
        (13, "", 0, ""),
        (16, "d01", 0, "15"),
        (17, "d02", 0, "16"),
        (15, "", 1, ""),
    ],
)
def test_early_decision(
    tmp_path: Path, inner: int, fresh: str, complete: int, expected: str
) -> None:
    directory = tmp_path / "2026123106/gfs/wrf"
    directory.mkdir(parents=True)
    for domain in ["d01", "d02"]:
        (directory / f"wrfout_{domain}_{STAMP}").touch()
    fn = EARLY[EARLY.index("prepare_snapshot() {") : EARLY.index("publish_direct() {")]
    script = "set -eu\n" + fn + r"""
TARGET_RUN=2026123106 MIN_TIME_COUNT=14 DRY_RUN=1
STATE_DIR=$1 SNAPSHOT_ROOT=$1
wrf_time_count() { if [[ $1 == *wrfout_d02_* ]]; then echo "$INNER"; else echo 16; fi; }
wrf_completed_successfully() { [[ $COMPLETE == 1 ]]; }
date() { echo 1000; }
stat() { if [[ "$3" == *wrfout_${FRESH}_* ]]; then echo 999; else echo 0; fi; }
state_value() { :; }
expected_hourly_count() { echo 2; }
rendered_hourly_count() { echo 2; }
log() { :; }
if prepare_snapshot xinjiang "$1"; then echo "$PREP_TIME_COUNT"; else test "$?" = 2; fi
"""
    result = subprocess.run(
        ["bash", "-c", script, "early-decision", str(tmp_path)],
        env=dict(os.environ, INNER=str(inner), FRESH=fresh, COMPLETE=str(complete)),
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == expected


@pytest.mark.parametrize("provisional", [False, True])
def test_success_replaces_early_even_with_matching_count(
    tmp_path: Path, provisional: bool
) -> None:
    audit = (TOOLS / "audit_iap_forecast_publication.sh").read_text(encoding="utf-8")
    fn = audit[
        audit.index("submit_missing_render() {") : audit.index(
            '\nlog "publication audit started'
        )
    ].replace("${family^^}", "$family")
    manifest = tmp_path / "20261231_06/aviation/production_manifest.json"
    manifest.parent.mkdir(parents=True)
    source = ".partial_snapshots/xinjiang" if provisional else "WORK_xj"
    manifest.write_text(
        '{"source_wrfout":"' + str(tmp_path / source) + '/2026123106/gfs/wrf/wrfout"}',
        encoding="utf-8",
    )
    script = "set -eu\n" + fn + r"""
SCRIPT_DIR=$1 SNAPSHOT_ROOT=$1/.partial_snapshots MISSING_RENDER_REPAIRS=0
list_completed_wrf() { echo wrfout_d01_fixture; }
utc_wrf_prefix() { echo 20261231_06; }
wrf_time_count() { echo 25; }
expected_hourly_count() { echo 12; }
panel_windows() { :; }
window_count() { echo 12; }
log() { :; }
run_action() { echo "$*"; }
submit_missing_render xinjiang /model "$1" publisher
"""
    result = subprocess.run(
        ["bash", "-c", script, "completed-test", str(tmp_path)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == (
        "publisher --run 20261231_06" if provisional else ""
    )
