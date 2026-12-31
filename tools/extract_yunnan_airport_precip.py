#!/usr/bin/env python3
"""Extract point precipitation totals for Yunnan airport products."""

from __future__ import annotations

import argparse
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np
from netCDF4 import Dataset

BJT = timezone(timedelta(hours=8))
RAIN_BASE_VARIABLES = ("RAINNC", "RAINC")
ICE_PHASE_VARIABLES = ("GRAUPELNC", "HAILNC")


AIRPORTS = [
    {
        "id": "dehong_mangshi",
        "name": "德宏芒市国际机场",
        "lat": 24.400000,
        "lon": 98.533300,
    },
    {
        "id": "xishuangbanna_gasa",
        "name": "西双版纳嘎洒国际机场",
        "lat": 21.973611,
        "lon": 100.762222,
    },
    {
        "id": "puer_lancang_jingmai",
        "name": "普洱澜沧景迈机场",
        "lat": 22.417778,
        "lon": 99.783889,
    },
    {
        "id": "lincang_boshang",
        # Yunnan Airport Group 2023 offering circular, table 5-31 (page 102).
        "name": "临沧机场",
        "lat": 23.738333,
        "lon": 100.022500,
    },
]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--wrf-dir", type=Path)
    source.add_argument("--input", type=Path)
    parser.add_argument("--domain", choices=("d01", "d02"), default="d01")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--start", default=13, type=int)
    parser.add_argument("--end", default=48, type=int)
    parser.add_argument("--max-distance-deg", default=0.35, type=float)
    return parser


def nearest_grid(
    lat2d: np.ndarray, lon2d: np.ndarray, lat: float, lon: float
) -> tuple[int, int, float]:
    distance = (lat2d - lat) ** 2 + (lon2d - lon) ** 2
    y, x = np.unravel_index(np.nanargmin(distance), distance.shape)
    return int(y), int(x), float(np.sqrt(distance[y, x]))


def read_times(ds: Dataset) -> list[str]:
    times = ds.variables.get("Times")
    if times is None:
        return []
    return ["".join(chars.astype(str)).strip() for chars in times[:]]


def parse_wrf_time(value: str) -> datetime | None:
    if not value:
        return None
    for fmt in ("%Y-%m-%d_%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(value, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def bjt_iso(value: str) -> str:
    parsed = parse_wrf_time(value)
    return parsed.astimezone(BJT).isoformat() if parsed else ""


def bjt_interval_label(start_value: str, end_value: str) -> str:
    start_dt = parse_wrf_time(start_value)
    end_dt = parse_wrf_time(end_value)
    if not start_dt or not end_dt:
        return ""
    start_bjt = start_dt.astimezone(BJT)
    end_bjt = end_dt.astimezone(BJT)
    return f"{start_bjt:%m-%d %H}:00-{end_bjt:%H}:00"


def precipitation_variables(ds: Dataset) -> tuple[str, ...]:
    missing = [name for name in RAIN_BASE_VARIABLES if name not in ds.variables]
    if missing:
        raise ValueError(
            f"WRF output is missing rain accumulator(s): {', '.join(missing)}"
        )
    return RAIN_BASE_VARIABLES + tuple(
        name for name in ICE_PHASE_VARIABLES if name in ds.variables
    )


def accumulated_precipitation(
    ds: Dataset, variables: tuple[str, ...], y: int, x: int
) -> np.ndarray:
    total = np.zeros(ds.variables[variables[0]].shape[0], dtype="float64")
    for name in variables:
        total += ds.variables[name][:, y, x].astype("float64")
    return total


def extract_file(
    path: Path, start: int, end: int, max_distance_deg: float, domain: str
) -> dict:
    with Dataset(path) as ds:
        time_count = len(ds.dimensions["Time"])
        if time_count <= start:
            raise ValueError(f"{path} has only {time_count} time steps")
        end_idx = min(end, time_count - 1)

        lat2d = ds.variables["XLAT"][0, :, :]
        lon2d = ds.variables["XLONG"][0, :, :]
        times = read_times(ds)
        precip_variables = precipitation_variables(ds)

        results = []
        for airport in AIRPORTS:
            y, x, distance_deg = nearest_grid(
                lat2d, lon2d, airport["lat"], airport["lon"]
            )
            point = {
                **airport,
                "nearest_lat": round(float(lat2d[y, x]), 6),
                "nearest_lon": round(float(lon2d[y, x]), 6),
                "nearest_distance_deg": round(distance_deg, 3),
                "grid_y": y,
                "grid_x": x,
            }
            accum = accumulated_precipitation(ds, precip_variables, y, x)
            hourly = accum[start : end_idx + 1] - accum[start - 1 : end_idx]
            hourly = np.maximum(hourly, 0.0)
            total_mm = round(float(np.sum(hourly)), 1)
            max_hourly_offset = int(np.argmax(hourly))
            max_hourly_mm = round(float(hourly[max_hourly_offset]), 1)
            max_start_idx = start - 1 + max_hourly_offset
            max_end_idx = start + max_hourly_offset
            max_start = times[max_start_idx] if len(times) > max_start_idx else ""
            max_end = times[max_end_idx] if len(times) > max_end_idx else ""
            hourly_peak = {
                "max_hourly_mm": max_hourly_mm,
                "max_hourly_start": bjt_iso(max_start),
                "max_hourly_end": bjt_iso(max_end),
                "max_hourly_time": bjt_interval_label(max_start, max_end),
            }

            if distance_deg > max_distance_deg:
                results.append(
                    {
                        **point,
                        "status": "nearest_grid",
                        "total_mm": total_mm,
                        **hourly_peak,
                        "note": f"机场点超出当前 WORK_yn {domain} 网格覆盖范围，数值取最近网格",
                    }
                )
                continue

            results.append(
                {
                    **point,
                    "status": "ok",
                    "total_mm": total_mm,
                    **hourly_peak,
                }
            )

        return {
            "source_wrfout": str(path),
            "source_domain": domain,
            "lead_start": start,
            "lead_end": end_idx,
            "unit": "mm",
            "precipitation_variables": list(precip_variables),
            "valid_time_start": times[start - 1] if len(times) > start - 1 else "",
            "valid_time_end": times[end_idx] if len(times) > end_idx else "",
            "airports": results,
        }


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    source = args.input
    if source is None:
        # Directory mode is kept for manual runs; production supplies the map source.
        wrf_files = sorted(args.wrf_dir.glob(f"wrfout_{args.domain}_*"))
        if not wrf_files:
            raise SystemExit(f"no wrfout_{args.domain}_* files in {args.wrf_dir}")
        source = wrf_files[0]
    if not source.name.startswith(f"wrfout_{args.domain}_"):
        raise SystemExit(f"expected {args.domain} input, got {source.name}")
    payload = extract_file(
        source, args.start, args.end, args.max_distance_deg, args.domain
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=args.output.parent, delete=False) as stream:
        tmp = Path(stream.name)
    try:
        tmp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        tmp.replace(args.output)
    finally:
        tmp.unlink(missing_ok=True)
    logging.getLogger(__name__).info("wrote %s", args.output)
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    raise SystemExit(main())
