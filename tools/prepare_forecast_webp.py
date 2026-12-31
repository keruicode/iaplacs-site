"""Convert a set of local PNGs once; cache only byte-verified WebP outputs."""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic

from PIL import Image, ImageChops, ImageOps
from PIL import __version__ as pillow_version

LOG = logging.getLogger(__name__)
PANEL_QUALITY = {"panel": 92, "trim": 92, "airport-panel": 95}


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def save_webp(source: Path, dest: Path, kind: str, preview: bool) -> None:
    """Keep the existing resampling and encoding rules for each product."""
    stat = source.stat()
    with NamedTemporaryFile(dir=dest.parent, prefix=".webp-", delete=False) as stream:
        tmp = Path(stream.name)
    try:
        with Image.open(source) as original:
            image = original if kind == "summary" else original.convert("RGB")
            try:
                if kind == "trim":
                    with (
                        Image.new("RGB", image.size, "white") as background,
                        ImageChops.difference(image, background) as difference,
                    ):
                        bounds = difference.getbbox()
                    if bounds:
                        cropped = image.crop(bounds)
                        image.close()
                        image = cropped
                if kind in PANEL_QUALITY:
                    # The source trim ends at the last ink pixel of each label.
                    padded = ImageOps.expand(image, border=16, fill="white")
                    image.close()
                    image = padded
                    quality = PANEL_QUALITY[kind]
                else:
                    limit, quality = (2400, 85) if preview else (6000, 95)
                    image.thumbnail((limit, limit), Image.Resampling.LANCZOS)
                image.save(tmp, "WEBP", quality=quality, method=6)
            finally:
                if image is not original:
                    image.close()
        if source.stat().st_mtime_ns != stat.st_mtime_ns:
            raise RuntimeError(f"Source changed during conversion: {source}")
        tmp.chmod(stat.st_mode & 0o666)
        os.utime(tmp, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)


def prepare(args: argparse.Namespace) -> tuple[int, int]:
    started = monotonic()
    cache = args.cache
    try:
        previous = json.loads(cache.read_text(encoding="utf-8"))
    except FileNotFoundError:
        previous = {}
    except ValueError:
        LOG.warning("Ignoring invalid conversion cache: %s", cache)
        previous = {}
    if not isinstance(previous, dict):
        previous = {}
    version = [
        pillow_version,
        digest(Path(__file__)),
        args.kind,
        os.environ.get("IAPLACS_WEBP_VERSION", ""),
        *(digest(path) for path in args.renderer),
    ]
    updated = {}
    converted = reused = 0
    for source in args.sources:
        if source.suffix != ".png":
            raise ValueError(f"Expected a PNG: {source}")
        signature = [*version, digest(source)]
        for preview in [False, True] if args.preview else [False]:
            dest = source.with_suffix(".preview.webp" if preview else ".webp")
            key = str(dest.absolute())
            force = "IAPLACS_PREVIEW_FORCE" if preview else "IAPLACS_WEBP_FORCE"
            if (
                os.environ.get(force) != "1"
                and key in previous
                and dest.is_file()
                and previous[key] == [signature, digest(dest)]
            ):
                updated[key] = previous[key]
                reused += 1
            else:
                save_webp(source, dest, args.kind, preview)
                updated[key] = [signature, digest(dest)]
                converted += 1
    if updated != previous:
        with NamedTemporaryFile(
            dir=cache.parent, prefix=".conversions-", delete=False
        ) as stream:
            tmp = Path(stream.name)
        try:
            tmp.write_text(json.dumps(updated, sort_keys=True), encoding="utf-8")
            tmp.replace(cache)
        finally:
            tmp.unlink(missing_ok=True)
    LOG.info(
        "stage=webp kind=%s converted=%d reused=%d elapsed_seconds=%.2f",
        args.kind,
        converted,
        reused,
        monotonic() - started,
    )
    return converted, reused


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--renderer", action="append", type=Path, default=[])
    parser.add_argument(
        "--kind", choices=("map", "summary", *PANEL_QUALITY), default="map"
    )
    parser.add_argument("--preview", action="store_true")
    parser.add_argument("sources", nargs="+", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    args = build_parser().parse_args(argv)
    if args.preview and args.kind in PANEL_QUALITY:
        raise ValueError("Hourly rain panels do not have previews")
    prepare(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
