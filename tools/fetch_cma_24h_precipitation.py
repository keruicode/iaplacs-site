"""Download BJT 08/20 CMA 24-hour precipitation observation maps."""

from __future__ import annotations

import argparse
import json
import logging
import re
import ssl
import urllib.request
from datetime import UTC, datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlparse

LOG = logging.getLogger(__name__)
PAGE_URL = "https://www.nmc.cn/publish/observations/24hour-precipitation.html"
IMAGE_HOST = "image.nmc.cn"
TIME_FORMAT = "%Y/%m/%d %H:%M"
BJT = timezone(timedelta(hours=8))


class ObservationPageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.entries: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "div":
            return
        values = dict(attrs)
        timestamp = values.get("data-time1")
        image_url = values.get("data-img")
        if timestamp and image_url:
            self.entries.append((timestamp, image_url))


def fetch_bytes(url: str, context: ssl.SSLContext) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "IAP-LACS/1.0"})
    with urllib.request.urlopen(request, timeout=60, context=context) as response:
        final = urlparse(response.geturl())
        if final.scheme != "https" or final.hostname != urlparse(url).hostname:
            raise ValueError("Unexpected redirect while retrieving CMA data")
        return response.read()


def parse_entries(html: str) -> list[tuple[datetime, str]]:
    parser = ObservationPageParser()
    parser.feed(html)
    entries: list[tuple[datetime, str]] = []
    seen: set[datetime] = set()
    for timestamp, image_url in parser.entries:
        try:
            end = datetime.strptime(timestamp, TIME_FORMAT).replace(tzinfo=BJT)
        except ValueError:
            continue
        if end.hour not in {8, 20} or end.minute or end in seen:
            continue
        parsed = urlparse(image_url)
        if parsed.scheme != "https" or parsed.hostname != IMAGE_HOST:
            continue
        # The page displays Beijing time, but the product filename uses UTC.
        stamp = re.search(r"_P9_(\d{10})0{7}\.jpe?g$", parsed.path, re.IGNORECASE)
        if not stamp or stamp[1] != end.astimezone(UTC).strftime("%Y%m%d%H"):
            continue
        seen.add(end)
        entries.append((end, image_url))
    return sorted(entries, reverse=True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--page-url", default=PAGE_URL)
    parser.add_argument("--limit", type=int, default=3)
    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.limit < 1:
        parser.error("--limit must be positive")

    context = ssl.create_default_context()
    page = fetch_bytes(args.page_url, context).decode("utf-8", errors="replace")
    entries = parse_entries(page)[: args.limit]
    if len(entries) < min(args.limit, 3):
        raise RuntimeError("Incomplete CMA observations; keeping previous images")

    dest = args.output_dir
    dest.mkdir(parents=True, exist_ok=True)
    latest = entries[0][0].strftime("%Y%m%d%H")
    old = list(dest.glob("cma_24h_obs_*_BJT.*"))
    if any(path.stem.split("_")[3] > latest for path in old):
        raise RuntimeError("CMA page is older than existing observations")

    # Fetch and validate the whole set before replacing any working files.
    with TemporaryDirectory(dir=dest) as temp:
        staging = Path(temp)
        manifest = []
        kept = set()
        for end, image_url in entries:
            name = f"cma_24h_obs_{end:%Y%m%d%H}_BJT.jpg"
            image = fetch_bytes(image_url, context)
            if not image.startswith(b"\xff\xd8\xff") or not image.endswith(b"\xff\xd9"):
                raise ValueError(f"Invalid CMA JPEG for {end}")
            (staging / name).write_bytes(image)
            kept.add(dest / name)
            manifest.append(
                {
                    "end_bjt": end.strftime("%Y-%m-%d %H:%M"),
                    "image": name,
                    "source_url": image_url,
                }
            )
        index = staging / "manifest.json"
        index.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        for output in kept:
            (staging / output.name).replace(output)
        index.replace(dest / index.name)
        for candidate in old:
            if candidate not in kept:
                candidate.unlink()
    LOG.info("Downloaded %d CMA observations through %s BJT", len(entries), latest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
