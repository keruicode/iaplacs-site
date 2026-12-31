"""Compare the publisher's retained prefix to the rendered forecast dates."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import build_forecast_catalog as catalog
import pytest


def retained(service: str) -> dict:
    start = datetime(2026, 12, 31, 12, tzinfo=UTC)
    runs = []
    for index in (2, 1, 4, 0, 3):
        utc = start + timedelta(hours=index * 6)
        bjt = utc.astimezone(catalog.BJT)
        item = {"id": utc.strftime("%Y%m%d_%H"), "run_time": bjt.isoformat()}
        if service == "airport":
            item["id"] = "airport_yunnan_" + item["id"]
            item["products"] = [
                {
                    "id": "airport_yunnan_precip_series",
                    "frames": [
                        {"id": "airport_region", "individual_frames": [{}] * 12}
                    ],
                }
            ]
        runs.append(item)
    return {"services": {service: {"runs": runs}}}


@pytest.mark.parametrize("service", ["airport", "ningxia", "xinjiang"])
def test_cutoff_requires_full_distinct_utc_window(
    service: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(catalog, "MAX_RUNS", 5)
    monkeypatch.delenv("IAPLACS_CATALOG_FULL_SCAN", raising=False)
    data = retained(service)
    assert catalog.retained_cutoff(data, service) == "20261231_12"
    runs = data["services"][service]["runs"]
    runs[0]["run_time"] = runs[1]["run_time"]
    assert catalog.retained_cutoff(data, service) == ""
    runs[0] = runs[1]
    assert catalog.retained_cutoff(data, service) == ""
    assert catalog.retained_cutoff({}, service) == ""
    monkeypatch.setenv("IAPLACS_CATALOG_FULL_SCAN", "1")
    assert catalog.retained_cutoff(retained(service), service) == ""


def test_partial_airport_batch_cannot_evict_history(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(catalog, "MAX_RUNS", 5)
    data = retained("airport")
    data["services"]["airport"]["runs"][0]["products"] = []
    assert catalog.retained_cutoff(data, "airport") == ""


@pytest.mark.parametrize("service", ["airport", "ningxia", "xinjiang"])
def test_repair_preserves_catalog_order(
    service: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = retained(service)
    run = data["services"][service]["runs"][0]
    products = run.setdefault("products", [{"id": f"{service}_precip_series"}])
    current = {**run, "products": products.copy()}
    for kind in ("radar", "visibility", "supercooled_cloud", "supercooled_rain"):
        products.append({"id": f"{service}_{kind}"})
    if service == "xinjiang":
        products.append({"id": "xinjiang_airport_aviation_temperature"})
    expected = [item["id"] for item in products]
    updated = {"id": f"{service}_visibility", "version": 2}

    def read_product(*args: object, asset_subdir: str, **kwargs: object) -> list[dict]:
        return [updated] if asset_subdir == "visibility" else []

    monkeypatch.setattr(catalog, "build_airport_aviation_products", read_product)
    result = catalog.merge_existing_runs([current], data, service)
    actual = next(r["products"] for r in result if r["id"] == run["id"])
    assert [item["id"] for item in actual] == expected
    assert updated in actual


@pytest.mark.parametrize("service", ["ningxia", "xinjiang", "airport"])
def test_only_expired_directories_are_skipped(
    tmp_path: Path, service: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    prefix = {
        "ningxia": "worknx_summary",
        "xinjiang": "workxj_summary",
        "airport": "airport_yunnan",
    }[service]
    build = {
        "ningxia": catalog.build_ningxia_runs,
        "xinjiang": catalog.build_xinjiang_runs,
        "airport": catalog.build_yunnan_airport_runs,
    }[service]
    monkeypatch.setattr(catalog, "MAPS_DIR", tmp_path)
    for name in ["20261231_06", "20261231_12", "20270101_18"]:
        directory = tmp_path / f"{prefix}_{name}"
        directory.mkdir()
        fragment = directory / "manifest_fragment.json"
        fragment.write_text("bad" if name.endswith("06") else "{}", encoding="utf-8")
    assert build("20261231_12") == []
    with pytest.raises(ValueError, match="Expecting value"):
        build()
    for name in ["20261231_12", "20270101_18"]:
        fragment = tmp_path / f"{prefix}_{name}" / "manifest_fragment.json"
        fragment.write_text("bad", encoding="utf-8")
        with pytest.raises(ValueError, match="Expecting value"):
            build("20261231_12")
        fragment.write_text("{}", encoding="utf-8")
