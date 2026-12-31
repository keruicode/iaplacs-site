#!/usr/bin/env python3
"""Build the static forecast run catalog from published map directories."""

from __future__ import annotations

import json
import os
import re
import subprocess
from datetime import datetime, timezone, timedelta
from pathlib import Path

from forecast_publication import stamp_publications, write_catalog

ROOT = Path(__file__).resolve().parents[1]
MAPS_DIR = ROOT / "data" / "current" / "maps"
CMA_OBSERVATION_DIR = MAPS_DIR / "cma_24h_observation"
CATALOG_PATH = ROOT / "data" / "current" / "forecast-runs.json"
BJT = timezone(timedelta(hours=8))
DEFAULT_ASSET_BASE_URL = (
    "https://iaplacs-forecast-images-hk.oss-cn-hongkong.aliyuncs.com/iaplacs"
)
MAX_RUNS = int(os.environ.get("IAPLACS_MAX_RUNS", "5"))
MIN_COMPLETED_YUNNAN_PANELS = int(
    os.environ.get("IAPLACS_MIN_COMPLETED_YUNNAN_PANELS", "12")
)
ASSET_BASE_URL = os.environ.get(
    "IAPLACS_ASSET_BASE_URL", DEFAULT_ASSET_BASE_URL
).strip().rstrip("/")
MERGE_EXISTING_RUNS = os.environ.get("IAPLACS_MERGE_EXISTING_RUNS", "1") not in {
    "0",
    "false",
    "False",
    "no",
    "NO",
}


RUN_DIR_RE = re.compile(r"^wrf_montage_(\d{8}_\d{2})$")
AIRPORT_YUNNAN_DIR_RE = re.compile(r"^airport_yunnan_(\d{8}_\d{2})$")
DETAIL_RE = re.compile(r"_combined_detail_p(\d{2})_")
LEAD_RANGE_RE = re.compile(r"T(\d{2})_T(\d{2})", re.IGNORECASE)
ACCUMULATION_WINDOW_RE = re.compile(
    r"_(\d{10})-(\d{10})(?:_BJT)?(?=(?:_combined|_grid|$))"
)
CMA_OBSERVATION_RE = re.compile(r"^cma_24h_obs_(\d{10})_BJT$")
YUNNAN_HOURLY_PANEL_RE = re.compile(
    r"_(?P<area>yunnan_airport|national|yunnan_hail_warning)_rain_hour_"
    r"(?P<start>\d{10})-(?P<end>\d{10})_BJT$",
    re.IGNORECASE,
)
SERVICE_HOURLY_PANEL_RE = re.compile(
    r"^(?P<run>\d{8}_\d{2})_"
    r"(?P<area>ningxia_region|worknx_national|ningxia_hail_warning|shangrao_region|shangrao_national|shangrao_hail_warning|xinjiang_region|workxj_national|xinjiang_hail_warning)_"
    r"rain_hour_(?P<start>\d{10})-(?P<end>\d{10})_BJT$",
    re.IGNORECASE,
)
YUNNAN_AIRPORTS = [
    {"id": "dehong_mangshi", "label": "德宏芒市机场"},
    {"id": "xishuangbanna_gasa", "label": "西双版纳嘎洒机场"},
    {"id": "puer_lancang_jingmai", "label": "普洱澜沧景迈机场"},
    {"id": "lincang_boshang", "label": "临沧机场"},
]


def retained_cutoff(catalog: dict, service: str) -> str:
    """Skip prefixes that cannot enter the retained window, even after a repair."""
    if os.environ.get("IAPLACS_CATALOG_FULL_SCAN") == "1" or MAX_RUNS < 1:
        return ""
    runs = catalog.get("services", {}).get(service, {}).get("runs", [])
    prefixes = set()
    for run in runs:
        prefix = str(run.get("id", ""))
        if service == "airport":
            if not prefix.startswith(
                "airport_yunnan_"
            ) or not yunnan_airport_run_is_complete(run):
                continue
            prefix = prefix.removeprefix("airport_yunnan_")
        if not re.fullmatch(r"20\d{6}_\d{2}", prefix):
            continue
        try:
            init = datetime.strptime(prefix, "%Y%m%d_%H").replace(tzinfo=timezone.utc)
            if datetime.fromisoformat(run["run_time"]) != init:
                continue
        except (KeyError, TypeError, ValueError):
            continue
        prefixes.add(prefix)
    return sorted(prefixes)[-MAX_RUNS] if len(prefixes) >= MAX_RUNS else ""


def main() -> None:
    existing_catalog = read_existing_catalog() if MERGE_EXISTING_RUNS else {}
    airport_yunnan_runs = merge_existing_runs(
        build_yunnan_airport_runs(retained_cutoff(existing_catalog, "airport")),
        existing_catalog,
        "airport",
        id_prefix="airport_yunnan_",
    )
    airport_yunnan_runs = remove_legacy_airport_sample_products(airport_yunnan_runs)
    airport_yunnan_runs = normalize_yunnan_airport_run_metrics(airport_yunnan_runs)
    airport_runs = airport_yunnan_runs or build_airport_sample_runs()
    wrf_runs = (
        merge_existing_runs(build_wrf_runs(), existing_catalog, "shangrao")
        if datetime.now(BJT) < datetime(2026, 9, 13, 11, 30, tzinfo=BJT)
        else []
    )
    ningxia_runs = merge_existing_runs(
        build_ningxia_runs(retained_cutoff(existing_catalog, "ningxia")),
        existing_catalog,
        "ningxia",
    )
    xinjiang_runs = merge_existing_runs(
        build_xinjiang_runs(retained_cutoff(existing_catalog, "xinjiang")),
        existing_catalog,
        "xinjiang",
    )
    for runs in (airport_runs, wrf_runs, ningxia_runs, xinjiang_runs):
        discard_invalid_accumulation_products(runs)
        attach_latest_cma_24h_observation(runs)
    shangrao_runs = wrf_runs
    catalog_published_at = latest_published_at(
        airport_runs + ningxia_runs + shangrao_runs + xinjiang_runs
    )
    airport_note = (
        "机场服务页展示 WORK_yn 云南区域降水、气温和风场预报，并单独列出德宏芒市、西双版纳嘎洒、普洱澜沧景迈、临沧四个机场点的降水信息。"
        if airport_yunnan_runs
        else "主页作为机场服务入口，当前展示机场降水、气温和风场产品。"
    )
    catalog = {
        "schema_version": 1,
        "site": {"name": "IAP-LACS Forecast", "domain": "iaplacs.xyz"},
        "published_at": catalog_published_at,
        "services": {
            "airport": {
                "title": "机场气象服务",
                "subtitle": "Airport weather service",
                "note": airport_note,
                "latest_run": airport_runs[0]["id"] if airport_runs else None,
                "runs": airport_runs,
            },
            "main": {
                "title": "机场气象服务",
                "subtitle": "Airport weather service",
                "note": airport_note,
                "latest_run": airport_runs[0]["id"] if airport_runs else None,
                "runs": airport_runs,
            },
            "ningxia": {
                "title": "宁夏预报",
                "subtitle": "Ningxia forecast",
                "note": "宁夏页面集中展示 WORK_nx 发布的宁夏区域预报图，并可切换同一时次的全国模拟图。新起报时次推送到仓库后，会自动出现在顶部起报时间选择区。",
                "latest_run": ningxia_runs[0]["id"] if ningxia_runs else None,
                "runs": ningxia_runs,
            },
            "shangrao": {
                "title": "上饶专项天气服务",
                "subtitle": "Shangrao service",
                "note": "上饶服务页按起报时次展示服务器定时发布的 WRF 逐小时降水拼图，页面会在新的清单提交后自动读取最新时次。",
                "latest_run": shangrao_runs[0]["id"] if shangrao_runs else None,
                "runs": shangrao_runs,
            },
            "xinjiang": {
                "title": "新疆预报",
                "subtitle": "Xinjiang forecast",
                "note": "新疆页面展示 WORK_xj 的新疆区域和中国西部降水预报，并提供12小时、24小时累计降水及中央气象台24小时降水实况。",
                "latest_run": xinjiang_runs[0]["id"] if xinjiang_runs else None,
                "runs": xinjiang_runs,
            },
        },
    }
    stamp_publications(catalog, existing_catalog, ROOT)
    write_catalog(CATALOG_PATH, catalog)
    print(
        f"wrote {CATALOG_PATH.relative_to(ROOT)} "
        f"with {len(airport_runs)} airport run(s), "
        f"{len(ningxia_runs)} ningxia run(s), {len(shangrao_runs)} shangrao run(s), "
        f"{len(xinjiang_runs)} xinjiang run(s)"
    )


def build_yunnan_airport_runs(cutoff: str = "") -> list[dict]:
    runs = []
    if not MAPS_DIR.exists():
        return runs

    for run_dir in sorted(MAPS_DIR.glob("airport_yunnan_*"), reverse=True):
        match = AIRPORT_YUNNAN_DIR_RE.match(run_dir.name)
        if not match or match.group(1) < cutoff or not run_dir.is_dir():
            continue

        fragment_path = run_dir / "manifest_fragment.json"
        fragment = {}
        if fragment_path.exists():
            fragment = json.loads(fragment_path.read_text(encoding="utf-8"))

        hourly_frames = build_yunnan_airport_frames(run_dir, fragment, accumulation_hours=None)
        if not hourly_frames:
            continue

        run_id = fragment.get("run_prefix") or match.group(1)
        run_time = fragment.get("run_time") or parse_run_time(run_id).isoformat()
        generated_at = fragment.get("generated_at") or latest_mtime(run_dir).isoformat()
        runs.append(
            {
                "id": f"airport_yunnan_{run_id}",
                "label": f"{format_run_label(run_time)} BJT",
                "run_time": run_time,
                "published_at": generated_at,
                "summary": "云南机场降水预报图集，机场信息以本批次实际产品为准。",
                "products": [
                    build_yunnan_airport_product(run_id, hourly_frames, generated_at, fragment),
                    *[
                        build_yunnan_airport_accumulation_product(
                            run_id,
                            frames,
                            generated_at,
                            hours,
                        )
                        for hours in (12, 24)
                        if (frames := build_yunnan_airport_frames(run_dir, fragment, accumulation_hours=hours))
                    ],
                    *build_airport_aviation_products(
                        run_dir, run_id, generated_at, category="机场服务"
                    ),
                    *build_airport_aviation_products(
                        run_dir, run_id, generated_at, category="机场服务", asset_subdir="radar"
                    ),
                ],
            }
        )

    runs.sort(key=lambda item: item["run_time"], reverse=True)
    return runs[:MAX_RUNS]


def build_yunnan_airport_frames(
    run_dir: Path, fragment: dict, accumulation_hours: int | None
) -> list[dict]:
    hourly_frames = (
        build_yunnan_airport_hourly_frames(run_dir)
        if accumulation_hours is None
        else {}
    )
    groups: dict[str, list[Path]] = {}
    for path in run_dir.iterdir():
        if path.suffix.lower() not in {".png", ".webp", ".jpg", ".jpeg"}:
            continue
        stem = frame_asset_stem(path)
        if "_combined_overview_" not in stem:
            continue
        if accumulation_hours is None and "_accum_" in stem:
            continue
        if accumulation_hours is not None and f"_accum_{accumulation_hours}h_" not in stem:
            continue
        groups.setdefault(stem, []).append(path)

    frames = []
    if accumulation_hours == 12 and any(
        ACCUMULATION_WINDOW_RE.search(key) for key in groups
    ):
        groups = {
            key: candidates
            for key, candidates in groups.items()
            if ACCUMULATION_WINDOW_RE.search(key)
        }
    for _, candidates in sorted(groups.items()):
        existing = [path for path in candidates if path.exists()]
        if not existing:
            continue
        path = choose_frame_candidate("_combined_overview", existing)
        preview_path = choose_preview_candidate(existing)
        full_path = choose_full_candidate("_combined_overview", existing)
        is_hail_warning = (
            accumulation_hours is None and "_WRF_YunnanAirportsFrozen_" in path.name
        )
        is_national = accumulation_hours is None and "_WRF_AllRain_" in path.name
        lead_label = lead_label_from_name(path.name)
        if is_hail_warning:
            frame_id, lead, lead_label = "airport_hail_warning", 2, "固态降水"
        elif is_national:
            frame_id, lead, lead_label = "airport_national", 1, "中国西南部"
        elif accumulation_hours is None:
            frame_id, lead, lead_label = "airport_region", 0, "云南区域"
        else:
            frame_id = "overview"
            lead = lead_value_from_label(lead_label)
            lead_label = accumulation_window_label(path.name, accumulation_hours)
        frame = {
            "id": frame_id,
            "lead": lead,
            "lead_label": lead_label,
            "file": forecast_asset_url(path),
            "bytes": path.stat().st_size,
        }
        valid_time = fragment.get("valid_time")
        if valid_time:
            frame["valid_time"] = valid_time
        if accumulation_hours is None:
            frame["individual_frames"] = hourly_frames.get(frame_id, [])
        add_preview_asset(frame, path, preview_path)
        add_full_asset(frame, path, full_path)
        frames.append(frame)

    frames.sort(key=lambda item: (item.get("lead", 0), item["file"]))
    return frames


def build_yunnan_airport_hourly_frames(run_dir: Path) -> dict[str, list[dict]]:
    frames_by_area: dict[str, list[tuple[datetime, dict]]] = {
        "airport_region": [],
        "airport_national": [],
        "airport_hail_warning": [],
    }
    for path in sorted(run_dir.glob("*_rain_hour_*_BJT.webp")):
        if is_preview_asset(path):
            continue
        match = YUNNAN_HOURLY_PANEL_RE.search(frame_asset_stem(path))
        if not match:
            continue
        start = datetime.strptime(match.group("start"), "%Y%m%d%H").replace(tzinfo=BJT)
        end = datetime.strptime(match.group("end"), "%Y%m%d%H").replace(tzinfo=BJT)
        area = match.group("area").lower()
        frame_id = {
            "yunnan_airport": "airport_region",
            "national": "airport_national",
            "yunnan_hail_warning": "airport_hail_warning",
        }[area]
        frame = {
            "id": f"{frame_id}_hour_{start:%Y%m%d%H}",
            "lead_label": f"{start:%m-%d %H:00}-{end:%H:00}",
            "valid_label": f"{start:%Y-%m-%d %H:00}-{end:%H:00} BJT",
            "valid_time": end.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
            "file": forecast_asset_url(path),
            "bytes": path.stat().st_size,
        }
        frames_by_area[frame_id].append((start, frame))

    normalized: dict[str, list[dict]] = {}
    for frame_id, candidates in frames_by_area.items():
        ordered = [frame for _, frame in sorted(candidates, key=lambda item: item[0])]
        for lead, frame in enumerate(ordered, start=1):
            frame["lead"] = lead
        normalized[frame_id] = ordered
    return normalized


def build_yunnan_airport_product(
    run_id: str, frames: list[dict], generated_at: str, fragment: dict
) -> dict:
    metrics = [
        {"label": "起报时次", "value": run_id.replace("_", " ") + " UTC"},
        {"label": "生成时间", "value": format_run_label(generated_at) + " BJT"},
        {"label": "图像数量", "value": str(len(frames))},
    ]
    metrics.extend(yunnan_airport_precip_metrics(fragment))
    included_airports = {
        point.get("id")
        for point in fragment.get("airport_precip_totals", [])
        if isinstance(point, dict)
    }
    airport_names = "、".join(
        airport["label"]
        for airport in YUNNAN_AIRPORTS
        if airport["id"] in included_airports
    )
    description = "WORK_yn 云南逐小时降水与固态降水图。"
    if airport_names:
        description += f"标注{airport_names}位置。"
    return {
        "id": "airport_yunnan_precip_series",
        "title": "云南机场降水预报图集",
        "category": "机场服务",
        "unit": "mm",
        "color": "#0f68c8",
        "description": description,
        "metrics": metrics,
        "frames": frames,
    }


def build_airport_aviation_products(
    run_dir: Path, run_id: str, generated_at: str, *, category: str,
    asset_subdir: str = "aviation",
) -> list[dict]:
    """Build production aviation products emitted beside a regional run."""
    aviation_dir = run_dir / asset_subdir
    manifest_path = aviation_dir / "production_manifest.json"
    if not manifest_path.exists():
        return []
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if asset_subdir == "supercooled":
        from supercooled_contract import validate_manifest
        validate_manifest(manifest, aviation_dir)
    if asset_subdir in {"visibility", "radar", "supercooled"}:
        generated_at = manifest.get("generated_at") or generated_at
    products = []

    def resolve_asset(relative_name: str) -> Path:
        return aviation_dir / relative_name

    def public_asset(path: Path) -> Path:
        webp = path.with_suffix(".webp")
        return webp if webp.exists() else path

    def convert_frame(source: dict) -> dict:
        png_path = resolve_asset(source["file"])
        main_path = public_asset(png_path)
        if not main_path.exists():
            return {}
        frame = dict(source)
        frame["file"] = forecast_asset_url(main_path)
        frame["bytes"] = main_path.stat().st_size
        if main_path != png_path and png_path.exists():
            frame["full_file"] = forecast_asset_url(png_path)
            frame["full_bytes"] = png_path.stat().st_size
        if source.get("individual_frames"):
            individual = []
            for panel in source["individual_frames"]:
                converted = convert_frame(panel)
                if converted:
                    individual.append(converted)
            frame["individual_frames"] = individual
        return frame

    for source_product in manifest.get("products", []):
        frames = []
        for source_frame in source_product.get("frames", []):
            converted = convert_frame(source_frame)
            if converted:
                frames.append(converted)
        if not frames:
            continue
        title = source_product.get("title") or "机场航空气象"
        products.append(
            {
                "id": source_product.get("id"),
                "title": title,
                "category": category,
                "unit": source_product.get("unit", ""),
                "color": source_product.get("color") or ("#166ab6" if (source_product.get("id") or "").endswith("temperature") else "#168f7a"),
                "description": source_product.get("description", ""),
                "metrics": [
                    {"label": "起报时次", "value": run_id.replace("_", " ") + " UTC"},
                    {"label": "生成时间", "value": format_run_label(generated_at) + " BJT"},
                    {"label": "图像数量", "value": str(len(frames))},
                ],
                "frames": frames,
            }
        )
    return products


def remove_legacy_airport_sample_products(runs: list[dict]) -> list[dict]:
    """Remove the old static sample products after aviation products go live."""
    legacy_ids = {"airport_temperature", "airport_wind"}
    for run in runs:
        run["products"] = [
            product
            for product in run.get("products", [])
            if product.get("id") not in legacy_ids
        ]
    return runs


def build_yunnan_airport_accumulation_product(
    run_id: str, frames: list[dict], generated_at: str, hours: int
) -> dict:
    return {
        "id": f"airport_yunnan_accum_{hours}h",
        "title": f"{hours}小时累计降水",
        "category": "机场服务",
        "unit": "mm",
        "color": "#0f68c8",
        "description": accumulation_description(hours),
        "metrics": [
            {"label": "起报时次", "value": run_id.replace("_", " ") + " UTC"},
            {"label": "累计时段", "value": accumulation_schedule_label(hours)},
            {"label": "生成时间", "value": format_run_label(generated_at) + " BJT"},
        ],
        "frames": frames,
    }


def build_cma_24h_observation_product() -> list[dict]:
    if not CMA_OBSERVATION_DIR.exists():
        return []

    groups: dict[str, list[Path]] = {}
    for path in CMA_OBSERVATION_DIR.iterdir():
        if path.suffix.lower() not in {".png", ".webp", ".jpg", ".jpeg"}:
            continue
        match = CMA_OBSERVATION_RE.match(frame_asset_stem(path))
        if match:
            groups.setdefault(match.group(1), []).append(path)

    frames = []
    for end_stamp, candidates in sorted(groups.items()):
        main_path = choose_frame_candidate("cma_24h", candidates)
        full_path = choose_full_candidate("cma_24h", candidates)
        preview_path = choose_preview_candidate(candidates)
        end = datetime.strptime(end_stamp, "%Y%m%d%H").replace(tzinfo=BJT)
        start = end - timedelta(hours=24)
        frame = {
            "id": f"cma_24h_{end_stamp}",
            "lead": int(end_stamp),
            "lead_label": f"{start:%m-%d %H}-{end:%m-%d %H}",
            "valid_label": end.strftime("%Y-%m-%d %H:00 BJT"),
            "file": forecast_asset_url(main_path),
            "bytes": main_path.stat().st_size,
        }
        add_preview_asset(frame, main_path, preview_path)
        add_full_asset(frame, main_path, full_path)
        frames.append(frame)

    if not frames:
        return []
    # Keep the last three analyses in chronological order; the UI opens on
    # the newest frame while still allowing recent observations to be reviewed.
    frames = frames[-3:]
    return [
        {
            "id": "cma_observed_precip_24h",
            "title": "中央气象台24小时降水实况",
            "category": "中央气象台实况",
            "unit": "mm",
            "color": "#0f68c8",
            "description": "中央气象台24小时累计降水实况（08/20 BJT）。",
            "metrics": [
                {"label": "数据来源", "value": "中央气象台"},
                {"label": "图像数量", "value": str(len(frames))},
            ],
            "frames": frames,
        }
    ]


def attach_latest_cma_24h_observation(runs: list[dict]) -> None:
    """Keep a current observation separate from archived forecast runs."""
    for run in runs:
        run["products"] = [
            product
            for product in run.get("products", [])
            if product.get("id") != "cma_observed_precip_24h"
        ]
    if not runs:
        return

    products = runs[0]["products"]
    observations = build_cma_24h_observation_product()
    insertion_index = next(
        (
            index
            for index, product in enumerate(products)
            if product.get("id") in {
                "airport_temperature",
                "airport_wind",
                "airport_aviation_temperature",
                "airport_aviation_wind",
                "xinjiang_airport_aviation_temperature",
                "xinjiang_airport_aviation_wind",
            }
        ),
        len(products),
    )
    products[insertion_index:insertion_index] = observations


def discard_invalid_accumulation_products(runs: list[dict]) -> None:
    """Drop legacy products that pointed a cumulative tab at hourly imagery."""
    for run in runs:
        valid_products = []
        for product in run.get("products", []):
            product_id = str(product.get("id") or "")
            match = re.search(r"_accum_(12|24)h$", product_id)
            if not match:
                valid_products.append(product)
                continue
            token = f"_accum_{match.group(1)}h_"
            frames = [
                frame
                for frame in product.get("frames", [])
                if token in str(frame.get("file") or "")
            ]
            if frames:
                product["frames"] = frames
                valid_products.append(product)
        run["products"] = valid_products


def accumulation_schedule_label(hours: int) -> str:
    if hours == 12:
        return "08-20 / 20-08 BJT"
    return "08-08 / 20-20 BJT"


def accumulation_description(hours: int) -> str:
    return f"全国{hours}小时累计降水（{accumulation_schedule_label(hours)}）。"


def yunnan_airport_precip_metrics(fragment: dict) -> list[dict]:
    totals = fragment.get("airport_precip_totals") or []
    by_id = {
        str(item.get("id")): item
        for item in totals
        if isinstance(item, dict) and item.get("id")
    }
    metrics = []
    for airport in YUNNAN_AIRPORTS:
        total = by_id.get(airport["id"], {})
        value = yunnan_airport_metric_value(total)
        if value:
            metrics.append({"label": airport["label"], "value": value})
    return metrics


def normalize_yunnan_airport_run_metrics(runs: list[dict]) -> list[dict]:
    airport_labels = {airport["label"] for airport in YUNNAN_AIRPORTS}
    for run in runs:
        normalize_solid_precipitation_labels(run)
        for product in run.get("products", []):
            if product.get("id") != "airport_yunnan_precip_series":
                continue
            normalized_metrics = []
            for metric in product.get("metrics", []):
                if metric.get("label") in airport_labels:
                    metric["value"] = normalize_yunnan_airport_metric_text(
                        str(metric.get("value") or "")
                    )
                    if not metric["value"]:
                        continue
                normalized_metrics.append(metric)
            product["metrics"] = normalized_metrics
    return runs


def normalize_yunnan_airport_metric_text(value: str) -> str:
    if not value:
        return value

    parts = [part.strip() for part in value.split("；") if part.strip()]
    normalized = []
    nearest_grid = False
    for part in parts:
        if part == "近邻网格":
            nearest_grid = True
            continue
        if part.startswith("累计 "):
            continue
        match = re.match(r"最大小时(?:降水)?\s+([0-9.]+)\s*mm(?:\s+(.+))?$", part)
        if not match:
            normalized.append(part)
            continue
        peak_mm = numeric_value(match.group(1))
        if peak_mm is not None and peak_mm > 0:
            peak_time = (match.group(2) or "时间未定").strip()
            normalized.append(f"最大小时降水 {format_mm(peak_mm)} {peak_time}")
    if nearest_grid:
        normalized.append("近邻网格")
    return "；".join(normalized)


def yunnan_airport_metric_value(total: dict) -> str:
    if total.get("status") == "outside_domain":
        return "无网格覆盖"
    parts = []
    peak_mm = numeric_value(total.get("max_hourly_mm"))
    if peak_mm is not None and peak_mm > 0:
        peak_value = format_mm(peak_mm)
        peak_time = total.get("max_hourly_time") or "时间未定"
        parts.append(f"最大小时降水 {peak_value} {peak_time}")
    if total.get("status") == "nearest_grid" and total.get("total_mm") is not None:
        parts.append("近邻网格")
    return "；".join(parts)


def build_airport_sample_products(include_precip: bool = True) -> list[dict]:
    products = [
        build_airport_product(
            product_id="airport_precip",
            title="机场降水预报",
            category="机场服务",
            unit="mm",
            color="#0f68c8",
            description="机场周边降水落区和强度样例产品，用于后续接入机场短临保障数据。",
            metrics=[
                {"label": "产品状态", "value": "样例接入"},
                {"label": "图像数量", "value": "2"},
                {"label": "服务对象", "value": "机场保障"},
            ],
            frames=[
                ("f024", 24, "F024", "2026-07-10T08:00:00+08:00", "precip_f024.svg"),
                ("f048", 48, "F048", "2026-07-11T08:00:00+08:00", "precip_f048.svg"),
            ],
        ),
        build_airport_product(
            product_id="airport_temperature",
            title="机场 2 米气温",
            category="机场服务",
            unit="degC",
            color="#b73b3b",
            description="",
            metrics=[
                {"label": "区域最高", "value": "36.2 degC"},
                {"label": "区域最低", "value": "17.4 degC"},
                {"label": "产品状态", "value": "样例接入"},
            ],
            frames=[
                ("f024", 24, "F024", "2026-07-10T08:00:00+08:00", "temp_f024.svg"),
                ("f048", 48, "F048", "2026-07-11T08:00:00+08:00", "temp_f048.svg"),
            ],
        ),
        build_airport_product(
            product_id="airport_wind",
            title="机场 10 米风场",
            category="机场服务",
            unit="m/s",
            color="#2c5f9e",
            description="",
            metrics=[
                {"label": "最大风速", "value": "15.8 m/s"},
                {"label": "主导风向", "value": "SE"},
                {"label": "产品状态", "value": "样例接入"},
            ],
            frames=[
                ("f024", 24, "F024", "2026-07-10T08:00:00+08:00", "wind_f024.svg"),
                ("f048", 48, "F048", "2026-07-11T08:00:00+08:00", "wind_f048.svg"),
            ],
        ),
    ]
    if not include_precip:
        products = [product for product in products if product["id"] != "airport_precip"]
    return [product for product in products if product["frames"]]


def build_airport_sample_runs() -> list[dict]:
    products = build_airport_sample_products(include_precip=True)
    if not products:
        return []
    return [
        {
            "id": "airport_20260709_08",
            "label": "2026-07-09 08:00 BJT",
            "run_time": "2026-07-09T08:00:00+08:00",
            "published_at": latest_airport_mtime(products).isoformat(),
            "summary": "机场服务样例产品，包含降水、气温和风场。",
            "products": products,
        }
    ]


def build_airport_product(
    product_id: str,
    title: str,
    category: str,
    unit: str,
    color: str,
    description: str,
    metrics: list[dict],
    frames: list[tuple[str, int, str, str, str]],
) -> dict:
    built_frames = []
    for frame_id, lead, lead_label, valid_time, file_name in frames:
        file_path = MAPS_DIR / file_name
        if not file_path.exists():
            continue
        built_frames.append(
            {
                "id": frame_id,
                "lead": lead,
                "lead_label": lead_label,
                "valid_time": valid_time,
                "file": "./" + file_path.relative_to(ROOT).as_posix(),
                "bytes": file_path.stat().st_size,
            }
        )
    return {
        "id": product_id,
        "title": title,
        "category": category,
        "unit": unit,
        "color": color,
        "description": description,
        "metrics": metrics,
        "frames": built_frames,
    }


def build_wrf_runs() -> list[dict]:
    runs = []
    if not MAPS_DIR.exists():
        return runs

    for run_dir in sorted(MAPS_DIR.iterdir()):
        if not run_dir.is_dir():
            continue
        match = RUN_DIR_RE.match(run_dir.name)
        if not match:
            continue
        run_id = match.group(1)
        hourly_frames = build_frames(run_id, run_dir, accumulation_hours=None)
        if not hourly_frames:
            continue
        run_time = parse_run_time(run_id)
        runs.append(
            {
                "id": run_id,
                "label": f"{run_time:%Y-%m-%d %H:%M} BJT",
                "run_time": run_time.isoformat(),
                "published_at": latest_mtime(run_dir).isoformat(),
                "summary": f"WRF 逐小时降水拼图，共 {len(hourly_frames)} 张图",
                "products": [
                    build_wrf_product(run_id, hourly_frames, latest_mtime(run_dir).isoformat()),
                    *[
                        build_wrf_accumulation_product(
                            run_id, frames, hours, latest_mtime(run_dir).isoformat()
                        )
                        for hours in (12, 24)
                        if (frames := build_frames(run_id, run_dir, accumulation_hours=hours))
                    ],
                ],
            }
        )

    runs.sort(key=lambda item: item["run_time"], reverse=True)
    return runs[:MAX_RUNS]


def build_ningxia_runs(cutoff: str = "") -> list[dict]:
    runs = []
    if not MAPS_DIR.exists():
        return runs

    for run_dir in sorted(MAPS_DIR.glob("worknx_summary_*"), reverse=True):
        if run_dir.name < f"worknx_summary_{cutoff}" or not run_dir.is_dir():
            continue
        fragment_path = run_dir / "manifest_fragment.json"
        if not fragment_path.exists():
            continue
        fragment = json.loads(fragment_path.read_text(encoding="utf-8"))
        hourly_frames = build_ningxia_frames(run_dir, fragment, accumulation_hours=None)
        if not hourly_frames:
            continue

        run_id = fragment.get("run_prefix") or run_dir.name.replace("worknx_summary_", "")
        run_time = fragment.get("run_time") or parse_run_time(run_id).isoformat()
        generated_at = fragment.get("generated_at") or latest_mtime(run_dir).isoformat()

        runs.append(
            {
                "id": run_id,
                "label": f"{format_run_label(run_time)} BJT",
                "run_time": run_time,
                "published_at": generated_at,
                "summary": f"宁夏区域与全国预报图集，共 {len(hourly_frames)} 张图",
                "products": [
                    build_ningxia_product(run_id, hourly_frames, generated_at),
                    *[
                        build_ningxia_accumulation_product(run_id, frames, generated_at, hours)
                        for hours in (12, 24)
                        if (frames := build_ningxia_frames(run_dir, fragment, accumulation_hours=hours))
                    ],
                    *build_airport_aviation_products(
                        run_dir, run_id, generated_at, category="中国中东部预报",
                        asset_subdir="visibility",
                    ),
                    *build_airport_aviation_products(
                        run_dir, run_id, generated_at, category="中国中东部预报",
                        asset_subdir="radar",
                    ),
                ],
            }
        )

    runs.sort(key=lambda item: item["run_time"], reverse=True)
    return runs[:MAX_RUNS]


def build_xinjiang_runs(cutoff: str = "") -> list[dict]:
    runs = []
    if not MAPS_DIR.exists():
        return runs

    for run_dir in sorted(MAPS_DIR.glob("workxj_summary_*"), reverse=True):
        if run_dir.name < f"workxj_summary_{cutoff}" or not run_dir.is_dir():
            continue
        fragment_path = run_dir / "manifest_fragment.json"
        if not fragment_path.exists():
            continue
        fragment = json.loads(fragment_path.read_text(encoding="utf-8"))
        hourly_frames = build_xinjiang_frames(run_dir, fragment, accumulation_hours=None)
        if not hourly_frames:
            continue

        run_id = fragment.get("run_prefix") or run_dir.name.replace("workxj_summary_", "")
        run_time = fragment.get("run_time") or parse_run_time(run_id).isoformat()
        generated_at = fragment.get("generated_at") or latest_mtime(run_dir).isoformat()
        runs.append(
            {
                "id": run_id,
                "label": f"{format_run_label(run_time)} BJT",
                "run_time": run_time,
                "published_at": generated_at,
                "summary": f"新疆区域与中国西部预报图集，共 {len(hourly_frames)} 张图",
                "products": [
                    build_xinjiang_product(run_id, hourly_frames, generated_at),
                    *[
                        build_xinjiang_accumulation_product(
                            run_id, frames, generated_at, hours
                        )
                        for hours in (12, 24)
                        if (
                            frames := build_xinjiang_frames(
                                run_dir, fragment, accumulation_hours=hours
                            )
                        )
                    ],
                    *build_airport_aviation_products(
                        run_dir, run_id, generated_at, category="新疆预报"
                    ),
                    *build_airport_aviation_products(
                        run_dir, run_id, generated_at, category="新疆预报", asset_subdir="radar"
                    ),
                ],
            }
        )

    runs.sort(key=lambda item: item["run_time"], reverse=True)
    return runs[:MAX_RUNS]


def build_ningxia_frames(
    run_dir: Path, fragment: dict, accumulation_hours: int | None
) -> list[dict]:
    return build_regional_frames(
        run_dir,
        fragment,
        accumulation_hours,
        region_id="ningxia_region",
        national_id="worknx_national",
        region_label="宁夏区域",
        national_label="中国中东部",
        accumulation_prefix="ningxia",
    )


def build_xinjiang_frames(
    run_dir: Path, fragment: dict, accumulation_hours: int | None
) -> list[dict]:
    return build_regional_frames(
        run_dir,
        fragment,
        accumulation_hours,
        region_id="xinjiang_region",
        national_id="workxj_national",
        region_label="新疆区域",
        national_label="中国西部",
        accumulation_prefix="xinjiang",
    )


def build_regional_frames(
    run_dir: Path,
    fragment: dict,
    accumulation_hours: int | None,
    *,
    region_id: str,
    national_id: str,
    region_label: str,
    national_label: str,
    accumulation_prefix: str,
) -> list[dict]:
    hourly_frame_ids = {region_id, national_id}
    hourly_frame_ids.add(f"{accumulation_prefix}_hail_warning")
    individual_frames = (
        build_service_hourly_frames(
            run_dir,
            hourly_frame_ids,
        )
        if accumulation_hours is None
        else {}
    )
    groups: dict[str, list[Path]] = {}
    for path in run_dir.iterdir():
        if path.suffix.lower() not in {".png", ".webp", ".jpg", ".jpeg"}:
            continue
        groups.setdefault(frame_asset_stem(path), []).append(path)

    if not groups and fragment.get("file"):
        fallback = ROOT / fragment["file"].replace("./", "", 1)
        groups.setdefault(fallback.stem, []).append(fallback)

    regional_groups = {
        key: candidates
        for key, candidates in groups.items()
        if "_combined_overview_" in key
        and (
            (accumulation_hours is None and "_accum_" not in key)
            or (accumulation_hours is not None and f"_accum_{accumulation_hours}h_" in key)
        )
    }
    national_groups = {
        key: candidates
        for key, candidates in groups.items()
        if accumulation_hours is None and "_WRF_AllRain_" in key
    }
    if accumulation_hours == 12 and any(
        ACCUMULATION_WINDOW_RE.search(key) for key in regional_groups
    ):
        regional_groups = {
            key: candidates
            for key, candidates in regional_groups.items()
            if ACCUMULATION_WINDOW_RE.search(key)
        }
    primary_groups = {**regional_groups, **national_groups}
    if primary_groups:
        groups = primary_groups

    frames = []
    hourly_frames_by_id: dict[str, tuple[float, dict]] = {}
    fragment_file = fragment.get("file", "")
    fragment_stem = Path(fragment_file).stem if fragment_file else ""
    for key, candidates in sorted(groups.items(), key=ningxia_frame_sort_key):
        existing = [path for path in candidates if path.exists()]
        if not existing:
            continue
        path = choose_frame_candidate("", existing)
        preview_path = choose_preview_candidate(existing)
        full_path = choose_full_candidate("", existing)
        if not path.exists():
            continue
        frame_id, lead_value, lead_label, valid_label = regional_frame_meta(
            key,
            path,
            accumulation_hours,
            region_id=region_id,
            national_id=national_id,
            region_label=region_label,
            national_label=national_label,
            accumulation_prefix=accumulation_prefix,
        )
        frame = {
            "id": frame_id,
            "lead": lead_value,
            "lead_label": lead_label,
            "valid_label": valid_label,
            "file": forecast_asset_url(path),
            "bytes": path.stat().st_size,
        }
        if accumulation_hours is None:
            frame["individual_frames"] = individual_frames.get(frame_id, [])
        add_preview_asset(frame, path, preview_path)
        add_full_asset(frame, path, full_path)
        if fragment_stem and path.stem == fragment_stem:
            valid_time = fragment.get("valid_time")
            if valid_time:
                frame["valid_time"] = valid_time
        if accumulation_hours is None:
            source_mtime = max(candidate.stat().st_mtime for candidate in existing)
            previous = hourly_frames_by_id.get(frame_id)
            if previous is None or source_mtime > previous[0]:
                hourly_frames_by_id[frame_id] = (source_mtime, frame)
        else:
            frames.append(frame)
    if accumulation_hours is None:
        frames = [item[1] for item in hourly_frames_by_id.values()]
    frames.sort(key=lambda item: (item.get("lead", 0), item["file"]))
    return frames


def ningxia_frame_sort_key(item: tuple[str, list[Path]]) -> tuple[int, str]:
    key = item[0]
    if "_WRF_AllRain_" in key:
        return (0, key)
    if "_combined_overview_" in key:
        return (1, key)
    return (2, key)


def regional_frame_meta(
    key: str,
    path: Path,
    accumulation_hours: int | None,
    *,
    region_id: str,
    national_id: str,
    region_label: str,
    national_label: str,
    accumulation_prefix: str,
) -> tuple[str, int, str, str]:
    if accumulation_hours is not None:
        return (
            f"{accumulation_prefix}_accum_{accumulation_hours}h",
            0,
            accumulation_window_label(path.name, accumulation_hours),
            "",
        )
    if "Frozen_" in key:
        return (
            f"{accumulation_prefix}_hail_warning",
            2,
            "固态降水",
            "当前显示：固态降水",
        )
    if "_WRF_AllRain_" in key:
        return (national_id, 1, national_label, f"当前显示：{national_label}")
    if "_combined_overview_" in key:
        return (region_id, 0, region_label, f"当前显示：{region_label}")

    lead_label = (
        "T13-T48"
        if "_combined_overview_" in path.stem and "T13_T48" in path.name
        else lead_label_from_name(path.name)
    )
    return (path.stem.lower().replace("-", "_"), lead_value_from_label(lead_label), lead_label, "")


def build_ningxia_product(run_id: str, frames: list[dict], generated_at: str) -> dict:
    return {
        "id": "ningxia_precip_series",
        "title": "降水预报图集",
        "category": "宁夏预报",
        "unit": "mm",
        "color": "#0f68c8",
        "description": "默认显示宁夏区域图，可切换中国中东部和固态降水图。",
        "metrics": [
            {"label": "起报时次", "value": run_id.replace("_", " ") + " UTC"},
            {"label": "生成时间", "value": format_run_label(generated_at) + " BJT"},
            {"label": "图像数量", "value": str(len(frames))},
        ],
        "frames": frames,
    }


def build_ningxia_accumulation_product(
    run_id: str, frames: list[dict], generated_at: str, hours: int
) -> dict:
    return {
        "id": f"ningxia_accum_{hours}h",
        "title": f"{hours}小时累计降水",
        "category": "宁夏预报",
        "unit": "mm",
        "color": "#0f68c8",
        "description": accumulation_description(hours),
        "metrics": [
            {"label": "起报时次", "value": run_id.replace("_", " ") + " UTC"},
            {"label": "累计时段", "value": accumulation_schedule_label(hours)},
            {"label": "生成时间", "value": format_run_label(generated_at) + " BJT"},
        ],
        "frames": frames,
    }


def build_xinjiang_product(run_id: str, frames: list[dict], generated_at: str) -> dict:
    return {
        "id": "xinjiang_precip_series",
        "title": "降水预报图集",
        "category": "新疆预报",
        "unit": "mm",
        "color": "#0f68c8",
        "description": "默认显示新疆区域图，可切换中国西部和固态降水图。",
        "metrics": [
            {"label": "起报时次", "value": run_id.replace("_", " ") + " UTC"},
            {"label": "生成时间", "value": format_run_label(generated_at) + " BJT"},
            {"label": "图像数量", "value": str(len(frames))},
        ],
        "frames": frames,
    }


def build_xinjiang_accumulation_product(
    run_id: str, frames: list[dict], generated_at: str, hours: int
) -> dict:
    return {
        "id": f"xinjiang_accum_{hours}h",
        "title": f"{hours}小时累计降水",
        "category": "新疆预报",
        "unit": "mm",
        "color": "#0f68c8",
        "description": accumulation_description(hours),
        "metrics": [
            {"label": "起报时次", "value": run_id.replace("_", " ") + " UTC"},
            {"label": "累计时段", "value": accumulation_schedule_label(hours)},
            {"label": "生成时间", "value": format_run_label(generated_at) + " BJT"},
        ],
        "frames": frames,
    }


def build_wrf_product(run_id: str, frames: list[dict], generated_at: str) -> dict:
    run_time = parse_run_time(run_id).astimezone(timezone.utc)
    return {
        "id": "wrf_rain_montage",
        "title": "上饶 WRF 逐小时降水拼图",
        "category": "上饶预报",
        "unit": "mm",
        "color": "#0f68c8",
        "description": f"上饶服务起报时次 {run_id}，包含总览图和分段细节图。",
        "metrics": [
            {"label": "起报时次", "value": run_time.strftime("%Y%m%d %H UTC")},
            {"label": "生成时间", "value": format_run_label(generated_at) + " BJT"},
            {"label": "图像数量", "value": str(len(frames))},
        ],
        "frames": frames,
    }


def build_wrf_accumulation_product(
    run_id: str, frames: list[dict], hours: int, generated_at: str
) -> dict:
    run_time = parse_run_time(run_id).astimezone(timezone.utc)
    return {
        "id": f"shangrao_accum_{hours}h",
        "title": f"{hours}小时累计降水",
        "category": "上饶预报",
        "unit": "mm",
        "color": "#0f68c8",
        "description": accumulation_description(hours),
        "metrics": [
            {"label": "起报时次", "value": run_time.strftime("%Y%m%d %H UTC")},
            {"label": "累计时段", "value": accumulation_schedule_label(hours)},
            {"label": "生成时间", "value": format_run_label(generated_at) + " BJT"},
        ],
        "frames": frames,
    }


def build_frames(
    run_id: str, run_dir: Path, accumulation_hours: int | None
) -> list[dict]:
    individual_frames = (
        build_service_hourly_frames(
            run_dir,
            {"shangrao_region", "shangrao_national", "shangrao_hail_warning"},
        )
        if accumulation_hours is None
        else {}
    )
    groups: dict[str, list[Path]] = {}
    for path in run_dir.iterdir():
        if path.suffix.lower() not in {".png", ".webp", ".jpg", ".jpeg"}:
            continue
        stem = frame_asset_stem(path)
        if not stem.startswith(run_id + "_combined_"):
            continue
        if accumulation_hours is None and "_combined_accum_" in stem:
            continue
        if accumulation_hours is not None and f"_combined_accum_{accumulation_hours}h_" not in stem:
            continue
        key = stem
        if key.endswith("_grid"):
            key = key[: -len("_grid")]
        if "_combined_overview_" in key:
            key = f"{run_id}_combined_overview"
        groups.setdefault(key, []).append(path)

    frames = []
    has_national = accumulation_hours is None and any(
        "_combined_national_" in key for key in groups
    )
    if accumulation_hours == 12 and any(
        ACCUMULATION_WINDOW_RE.search(key) for key in groups
    ):
        groups = {
            key: candidates
            for key, candidates in groups.items()
            if ACCUMULATION_WINDOW_RE.search(key)
        }
    for key, candidates in sorted(groups.items(), key=frame_sort_key):
        chosen = choose_frame_candidate(key, candidates)
        full = choose_full_candidate(key, candidates)
        frame = frame_meta(run_id, key)
        if has_national and frame["id"] == "overview":
            frame.update(
                {
                    "id": "shangrao_region",
                    "lead": 0,
                    "lead_label": "上饶区域",
                    "valid_label": "当前显示：上饶区域",
                }
            )
        if accumulation_hours is None:
            frame["individual_frames"] = individual_frames.get(frame["id"], [])
        frame["file"] = forecast_asset_url(chosen)
        frame["bytes"] = chosen.stat().st_size
        preview = choose_preview_candidate(candidates)
        add_preview_asset(frame, chosen, preview)
        add_full_asset(frame, chosen, full)
        frames.append(frame)
    return frames


def build_service_hourly_frames(
    run_dir: Path, allowed_frame_ids: set[str]
) -> dict[str, list[dict]]:
    frames_by_area: dict[str, list[tuple[datetime, dict]]] = {
        frame_id: [] for frame_id in allowed_frame_ids
    }
    for path in sorted(run_dir.glob("*_rain_hour_*_BJT.webp")):
        if is_preview_asset(path):
            continue
        match = SERVICE_HOURLY_PANEL_RE.match(frame_asset_stem(path))
        if not match:
            continue
        frame_id = match.group("area").lower()
        if frame_id not in allowed_frame_ids:
            continue
        start = datetime.strptime(match.group("start"), "%Y%m%d%H").replace(tzinfo=BJT)
        end = datetime.strptime(match.group("end"), "%Y%m%d%H").replace(tzinfo=BJT)
        frame = {
            "id": f"{frame_id}_hour_{start:%Y%m%d%H}",
            "lead_label": f"{start:%m-%d %H:00}-{end:%H:00}",
            "valid_label": f"{start:%Y-%m-%d %H:00}-{end:%H:00} BJT",
            "valid_time": end.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
            "file": forecast_asset_url(path),
            "bytes": path.stat().st_size,
        }
        frames_by_area[frame_id].append((start, frame))

    normalized: dict[str, list[dict]] = {}
    for frame_id, candidates in frames_by_area.items():
        ordered = [frame for _, frame in sorted(candidates, key=lambda item: item[0])]
        for lead, frame in enumerate(ordered, start=1):
            frame["lead"] = lead
        normalized[frame_id] = ordered
    return normalized


def choose_frame_candidate(key: str, candidates: list[Path]) -> Path:
    if "_combined_overview" in key:
        six_by_six = [path for path in candidates if "_6x6_" in path.name]
        if six_by_six:
            candidates = six_by_six
    candidates = [path for path in candidates if not is_preview_asset(path)] or candidates
    return min(candidates, key=lambda item: (frame_candidate_score(item), item.stat().st_size))


def choose_preview_candidate(candidates: list[Path]) -> Path:
    previews = [path for path in candidates if is_preview_asset(path)]
    if previews:
        return min(previews, key=lambda item: item.stat().st_size)
    return min(
        [path for path in candidates if not is_preview_asset(path)] or candidates,
        key=lambda item: (frame_candidate_score(item), item.stat().st_size),
    )


def choose_full_candidate(key: str, candidates: list[Path]) -> Path:
    if "_combined_overview" in key:
        six_by_six = [path for path in candidates if "_6x6_" in path.name]
        if six_by_six:
            candidates = six_by_six
    candidates = [path for path in candidates if not is_preview_asset(path)] or candidates
    pngs = [path for path in candidates if path.suffix.lower() == ".png"]
    if pngs:
        return max(pngs, key=lambda item: item.stat().st_size)
    return max(candidates, key=lambda item: item.stat().st_size)


def add_preview_asset(frame: dict, main_path: Path, preview_path: Path) -> None:
    if preview_path == main_path:
        return
    frame["preview_file"] = forecast_asset_url(preview_path)
    frame["preview_bytes"] = preview_path.stat().st_size


def add_full_asset(frame: dict, preview_path: Path, full_path: Path) -> None:
    if full_path == preview_path:
        return
    frame["full_file"] = forecast_asset_url(full_path)
    frame["full_bytes"] = full_path.stat().st_size


def is_preview_asset(path: Path) -> bool:
    return path.stem.endswith(".preview")


def frame_asset_stem(path: Path) -> str:
    stem = path.stem
    return stem[: -len(".preview")] if stem.endswith(".preview") else stem


def frame_candidate_score(path: Path) -> int:
    suffix = path.suffix.lower()
    if suffix == ".webp":
        return 0
    if suffix == ".png":
        return 1
    return 2


def forecast_asset_url(path: Path) -> str:
    relative = path.relative_to(ROOT).as_posix()
    if ASSET_BASE_URL:
        return f"{ASSET_BASE_URL}/{relative}"
    return f"./{relative}"


def frame_sort_key(item: tuple[str, list[Path]]) -> tuple[int, int, str]:
    key = item[0]
    if "_combined_national_" in key:
        return (0, 1, key)
    if "_combined_hail_warning_" in key:
        return (0, 2, key)
    if "_combined_overview" in key:
        return (0, 0, key)
    detail = DETAIL_RE.search(key)
    if detail:
        return (1, int(detail.group(1)), key)
    return (2, 0, key)


def frame_meta(run_id: str, key: str) -> dict:
    accumulation = re.search(r"_combined_accum_(12|24)h_", key)
    if accumulation:
        hours = int(accumulation.group(1))
        return {
            "id": f"shangrao_accum_{hours}h",
            "lead": 0,
            "lead_label": accumulation_window_label(key, hours),
            "valid_label": "",
        }
    if "_combined_national_" in key:
        return {
            "id": "shangrao_national",
            "lead": 1,
            "lead_label": "中国东南部",
            "valid_label": "当前显示：中国东南部",
        }
    if "_combined_hail_warning_" in key:
        return {
            "id": "shangrao_hail_warning",
            "lead": 2,
            "lead_label": "固态降水",
            "valid_label": "当前显示：固态降水",
        }
    if "_combined_overview" in key:
        return {
            "id": "overview",
            "lead": 48,
            "lead_label": "总览",
            "valid_label": "",
        }

    detail = DETAIL_RE.search(key)
    if detail:
        page = int(detail.group(1))
        lead = 24 + (page - 1) * 12
        return {
            "id": f"detail_p{page:02d}",
            "lead": lead,
            "lead_label": detail_window_label(run_id, page),
            "valid_label": "",
        }

    return {
        "id": key.replace(run_id + "_combined_", ""),
        "lead": 0,
        "lead_label": key.replace(run_id + "_combined_", ""),
        "valid_label": "组合图",
    }


def detail_window_label(run_id: str, page: int) -> str:
    run_time = parse_run_time(run_id)
    start = run_time + timedelta(hours=12 + (page - 1) * 12)
    end = run_time + timedelta(hours=24 + (page - 1) * 12)
    return f"{start:%m-%d %H}-{end:%H}"


def lead_label_from_name(file_name: str) -> str:
    match = LEAD_RANGE_RE.search(file_name)
    if match:
        return f"T{match.group(1)}-T{match.group(2)}"
    return Path(file_name).stem


def lead_value_from_label(label: str) -> int:
    match = re.search(r"(\d+)(?!.*\d)", label)
    return int(match.group(1)) if match else 0


def accumulation_window_label(file_name: str, hours: int) -> str:
    match = ACCUMULATION_WINDOW_RE.search(file_name)
    if not match:
        return f"T13起 {hours}小时累计"
    start = datetime.strptime(match.group(1), "%Y%m%d%H")
    end = datetime.strptime(match.group(2), "%Y%m%d%H")
    return f"{start:%m-%d %H}-{end:%m-%d %H}"


def parse_run_time(run_id: str) -> datetime:
    return datetime.strptime(run_id, "%Y%m%d_%H").replace(tzinfo=BJT)


def format_run_label(value: str) -> str:
    try:
        return datetime.fromisoformat(value).astimezone(BJT).strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return value


def human_size(byte_count: int) -> str:
    units = ["B", "KB", "MB", "GB"]
    value = float(byte_count)
    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{byte_count} B"


def format_mm(value: object) -> str:
    try:
        return f"{float(value):.1f} mm"
    except (TypeError, ValueError):
        return "--"


def numeric_value(value: object) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def read_existing_catalog() -> dict:
    catalog = read_catalog_file(CATALOG_PATH)
    for ref in ("HEAD", "HEAD~1", "HEAD~2"):
        catalog = merge_catalog_service_runs(catalog, read_git_catalog(ref))
    return catalog


def read_catalog_file(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def read_git_catalog(ref: str) -> dict:
    try:
        result = subprocess.run(
            ["git", "-C", str(ROOT), "show", f"{ref}:data/current/forecast-runs.json"],
            check=True,
            capture_output=True,
            text=True,
        )
    except (subprocess.CalledProcessError, FileNotFoundError):
        return {}
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        return {}


def merge_catalog_service_runs(primary: dict, fallback: dict) -> dict:
    if not primary:
        return fallback
    if not fallback:
        return primary

    services = primary.setdefault("services", {})
    fallback_services = fallback.get("services") or {}
    for service_key, fallback_service in fallback_services.items():
        if not isinstance(fallback_service, dict):
            continue
        current_service = services.get(service_key)
        if not isinstance(current_service, dict):
            services[service_key] = fallback_service
            continue

        current_runs = current_service.get("runs") or []
        fallback_runs = fallback_service.get("runs") or []
        merged_runs: dict[str, dict] = {}
        for run in fallback_runs + current_runs:
            run_id = str(run.get("id", ""))
            if run_id:
                merged_runs[run_id] = run

        if len(merged_runs) <= len(current_runs):
            continue

        runs = list(merged_runs.values())
        runs.sort(key=lambda item: item.get("run_time", ""), reverse=True)
        preserved = {**fallback_service, **current_service}
        preserved["runs"] = runs[:MAX_RUNS]
        latest_run = current_service.get("latest_run")
        if not any(run.get("id") == latest_run for run in preserved["runs"]):
            latest_run = preserved["runs"][0].get("id") if preserved["runs"] else None
        preserved["latest_run"] = latest_run
        services[service_key] = preserved
    return primary


def merge_existing_runs(
    local_runs: list[dict],
    existing_catalog: dict,
    service_key: str,
    id_prefix: str = "",
) -> list[dict]:
    service = existing_catalog.get("services", {}).get(service_key, {})
    existing_runs = service.get("runs") or []
    merged: dict[str, dict] = {}

    for run in existing_runs:
        run_id = str(run.get("id", ""))
        if not run_id:
            continue
        if id_prefix and not run_id.startswith(id_prefix):
            continue
        if id_prefix == "airport_yunnan_" and not yunnan_airport_run_is_complete(run):
            continue
        merged[run_id] = run

    for run in local_runs:
        run_id = str(run.get("id", ""))
        if run_id:
            if run_id in merged:
                preserve_individual_frames(run, merged[run_id])
                if service_key in {"airport", "ningxia", "xinjiang"}:
                    preserve_missing_products(
                        run, merged[run_id], prefix=f"{service_key}_supercooled_",
                    )
                if service_key == "xinjiang":
                    preserve_missing_products(run, merged[run_id], prefix="xinjiang_radar")
                    preserve_missing_products(run, merged[run_id], prefix="xinjiang_visibility")
                    preserve_missing_products(
                        run,
                        merged[run_id],
                        prefix="xinjiang_airport_aviation_",
                    )
                if service_key == "ningxia":
                    preserve_missing_products(run, merged[run_id], prefix="ningxia_radar")
                    preserve_missing_products(
                        run, merged[run_id], prefix="ningxia_visibility",
                    )
                if service_key == "airport":
                    preserve_missing_products(run, merged[run_id], prefix="airport_radar")
                    preserve_missing_products(run, merged[run_id], prefix="airport_visibility")
            merged[run_id] = run

    # Diagnostic uploads may have no local rain assets after OSS staging cleanup.
    diagnostics = {
        "airport": [("airport_yunnan_", "radar", "机场服务"),
                    ("airport_yunnan_", "visibility", "机场服务"),
                    ("airport_yunnan_", "supercooled", "机场服务")],
        "ningxia": [("worknx_summary_", "visibility", "中国中东部预报"),
                    ("worknx_summary_", "radar", "中国中东部预报"),
                    ("worknx_summary_", "supercooled", "中国中东部预报")],
        "xinjiang": [("workxj_summary_", "visibility", "新疆预报"),
                     ("workxj_summary_", "radar", "新疆预报"),
                     ("workxj_summary_", "supercooled", "新疆预报")],
    }.get(service_key, [])
    for family, subdir, category in diagnostics:
        for run_id, run in merged.items():
            prefix = run_id.removeprefix("airport_yunnan_")
            additions = build_airport_aviation_products(
                ROOT / "data/current/maps" / f"{family}{prefix}",
                prefix, run.get("published_at", ""), category=category, asset_subdir=subdir,
            )
            if additions:
                ids = {product["id"] for product in additions}
                run["products"] = [p for p in run.get("products", []) if p.get("id") not in ids] + additions

    runs = list(merged.values())
    for run in runs:
        normalize_solid_precipitation_labels(run)
        for product in run.get("products", []):
            if product.get("id") in {"airport_radar", "ningxia_radar", "xinjiang_radar"}:
                product["title"] = "雷达回波"
            elif product.get("id") in {"ningxia_visibility", "airport_visibility", "xinjiang_visibility"}:
                product["color"] = "#0f68c8"
    runs.sort(key=lambda item: item.get("run_time", ""), reverse=True)
    return runs[:MAX_RUNS]


def normalize_solid_precipitation_labels(value):
    """Update retained display labels without changing product IDs or assets."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key in {"title", "description", "lead_label", "valid_label", "summary", "note"} and isinstance(item, str):
                value[key] = item.replace("冰雹预警", "固态降水")
            elif isinstance(item, (dict, list)):
                normalize_solid_precipitation_labels(item)
    elif isinstance(value, list):
        for item in value:
            normalize_solid_precipitation_labels(item)


def yunnan_airport_run_is_complete(run: dict) -> bool:
    """Reject retained airport runs that were published before WRF completed."""
    for product in run.get("products", []):
        if product.get("id") != "airport_yunnan_precip_series":
            continue
        for frame in product.get("frames", []):
            if frame.get("id") == "airport_region":
                return len(frame.get("individual_frames") or []) >= MIN_COMPLETED_YUNNAN_PANELS
    return False


def preserve_individual_frames(current_run: dict, existing_run: dict) -> None:
    existing_products = {
        str(product.get("id", "")): product
        for product in existing_run.get("products", [])
        if product.get("id")
    }
    for product in current_run.get("products", []):
        existing_product = existing_products.get(str(product.get("id", "")))
        if not existing_product:
            continue
        existing_frames = {
            str(frame.get("id", "")): frame
            for frame in existing_product.get("frames", [])
            if frame.get("id")
        }
        for frame in product.get("frames", []):
            if frame.get("individual_frames"):
                continue
            existing_frame = existing_frames.get(str(frame.get("id", "")))
            if existing_frame and existing_frame.get("individual_frames"):
                frame["individual_frames"] = existing_frame["individual_frames"]


def preserve_missing_products(
    current_run: dict, existing_run: dict, *, prefix: str
) -> None:
    """Retain OSS-only products after temporary server-side rasters are cleaned."""
    current_ids = {
        str(product.get("id", "")) for product in current_run.get("products", [])
    }
    for product in existing_run.get("products", []):
        product_id = str(product.get("id", ""))
        if product_id.startswith(prefix) and product_id not in current_ids:
            current_run.setdefault("products", []).append(product)


def latest_published_at(runs: list[dict]) -> str:
    if not runs:
        return iso_now()
    return max(run["published_at"] for run in runs)


def latest_airport_mtime(products: list[dict]) -> datetime:
    mtimes = []
    for product in products:
        for frame in product.get("frames", []):
            path = ROOT / frame["file"].replace("./", "", 1)
            if path.exists():
                mtimes.append(path.stat().st_mtime)
    if not mtimes:
        return datetime.now(tz=BJT)
    return datetime.fromtimestamp(max(mtimes), tz=BJT)


def latest_mtime(path: Path) -> datetime:
    latest = max(child.stat().st_mtime for child in path.iterdir() if child.is_file())
    return datetime.fromtimestamp(latest, tz=BJT)


def iso_now() -> str:
    return datetime.now(tz=BJT).replace(microsecond=0).isoformat()


if __name__ == "__main__":
    main()
