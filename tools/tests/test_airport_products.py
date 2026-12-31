"""Airport production inputs, map timestamps and original-only hourly files."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import build_forecast_catalog as catalog
import extract_yunnan_airport_precip as points
import numpy as np
import pytest
import render_yunnan_airport_aviation_preview as aviation
from netCDF4 import Dataset
from PIL import Image


@pytest.mark.parametrize(
    ("count", "expected"),
    [(12, "T13_T24_3x4"), (24, "T13_T36_4x6"), (36, "T13_T48_4x9")],
)
def test_aviation_grid_keeps_all_hours(count: int, expected: str) -> None:
    assert aviation.montage_filename("wind", 13, count) == f"wind_{expected}.png"


def test_airport_points_use_the_selected_domain_and_run(tmp_path: Path) -> None:
    (tmp_path / "wrfout_d02_2026-12-30_00:00:00_bak").touch()
    source = tmp_path / "wrfout_d02_2026-12-31_00:00:00"
    output = tmp_path / "totals.json"
    with Dataset(source, "w") as ds:
        ds.createDimension("Time", 25)
        ds.createDimension("lat", 1)
        ds.createDimension("lon", 4)
        for name, coord in [("XLAT", "lat"), ("XLONG", "lon")]:
            var = ds.createVariable(name, "f4", ("Time", "lat", "lon"))
            var[:] = np.tile([a[coord] for a in points.AIRPORTS], (25, 1, 1))
        for name in ("RAINC", "RAINNC"):
            var = ds.createVariable(name, "f4", ("Time", "lat", "lon"))
            var[:] = np.broadcast_to(np.arange(25)[:, None, None], (25, 1, 4))
    args = ["--input", str(source), "--output", str(output)]
    assert points.main([*args, "--domain", "d02"]) == 0
    actual = json.loads(output.read_text(encoding="utf-8"))
    assert actual["source_wrfout"] == str(source)
    assert [item["total_mm"] for item in actual["airports"]] == [24] * 4
    with pytest.raises(SystemExit, match="expected d01"):
        points.main([*args, "--domain", "d01"])
    assert json.loads(output.read_text(encoding="utf-8")) == actual


@pytest.mark.parametrize("profile", ["yunnan", "xinjiang"])
def test_aviation_uses_the_wrf_timestamp_and_one_original(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, profile: str
) -> None:
    monkeypatch.setattr(catalog, "ROOT", tmp_path)
    monkeypatch.setattr(catalog, "ASSET_BASE_URL", "")
    start = datetime(2026, 12, 31, 13, tzinfo=UTC)
    times = [start + timedelta(hours=n) for n in range(12)]
    run = "20261231_00"
    config = aviation.REGION_PROFILES[profile]
    directory = tmp_path / "aviation"
    directory.mkdir()
    aviation.write_production_manifest(
        directory,
        run,
        tmp_path / "wrfout",
        times,
        13,
        config["airports"],
        config["product_prefix"],
        profile,
    )
    manifest = json.loads(
        (directory / "production_manifest.json").read_text(encoding="utf-8")
    )
    with Image.new("RGB", (48, 32), "white") as image:
        for product in manifest["products"]:
            for frame in product["frames"]:
                for item in [frame, *frame.get("individual_frames", [])]:
                    path = directory / item["file"]
                    path.parent.mkdir(exist_ok=True)
                    image.save(path)
                image.save((directory / frame["file"]).with_suffix(".webp"))
    products = catalog.build_airport_aviation_products(
        tmp_path, run, start.isoformat(), category="airport"
    )
    assert [len(p["frames"]) for p in products] == [2, 4]
    panels = []
    for product in products:
        for frame in product["frames"]:
            assert frame["file"].endswith(".webp")
            assert frame["full_file"].endswith(".png")
            hours = frame.get("individual_frames")
            if hours:
                assert len(hours) == 12
                assert hours[3]["valid_label"] == "01-01 00:00 BJT"
                assert hours[3]["valid_time"] == "2027-01-01T00:00:00+08:00"
                panels.extend(hours)
    assert len(panels) == 48
    for item in panels:
        assert item["time_kind"] == "instant"
        assert "full_file" not in item
        assert item["file"].endswith(".png")
        assert (tmp_path / item["file"]).stat().st_size == item["bytes"]
