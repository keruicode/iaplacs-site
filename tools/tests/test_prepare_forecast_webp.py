"""Regression checks for reuse, conversion parity, and interrupted writes."""

import os
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image, ImageChops, ImageDraw
from prepare_forecast_webp import build_parser, digest, prepare


def make_source(path: Path, color: str = "red") -> None:
    with Image.new("RGBA", (2520, 192), "white") as image:
        ImageDraw.Draw(image).rectangle((4, 2, 2517, 170), fill=color)
        image.save(path)


@pytest.mark.parametrize("kind", ["trim", "panel", "airport-panel", "map", "summary"])
def test_conversions_match_original_recipes(tmp_path: Path, kind: str) -> None:
    path = tmp_path / "hour.png"
    cache = tmp_path / "cache.json"
    make_source(path)
    original = digest(path)
    preview = kind in ("map", "summary")
    arguments = ["--kind", kind, "--cache", str(cache), str(path)]
    args = build_parser().parse_args(arguments + (["--preview"] if preview else []))
    count = 2 if preview else 1
    assert prepare(args) == (count, 0)
    assert prepare(args) == (0, count)
    assert digest(path) == original
    for small in [False, True] if preview else [False]:
        target = path.with_suffix(".preview.webp" if small else ".webp")
        with Image.open(path) as png:
            expected = png.copy() if kind == "summary" else png.convert("RGB")
        if kind == "trim":
            diff = ImageChops.difference(
                expected, Image.new("RGB", expected.size, "white")
            )
            expected = expected.crop(diff.getbbox())
        if preview:
            limit = 2400 if small else 6000
            expected.thumbnail((limit, limit), Image.Resampling.LANCZOS)
        else:
            w, h = expected.size
            canvas = Image.new("RGB", (w + 32, h + 32), "white")
            canvas.paste(expected, (16, 16))
            expected.close()
            expected = canvas
        encoded = BytesIO()
        quality = (85 if small else 95) if preview or kind == "airport-panel" else 92
        expected.save(encoded, "WEBP", quality=quality, method=6)
        assert target.read_bytes() == encoded.getvalue()
        with Image.open(target) as result:
            assert result.size == expected.size
            assert result.format == "WEBP"
        expected.close()


def test_cache_is_content_sensitive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "map.png"
    cache = tmp_path / "cache.json"
    renderer = tmp_path / "renderer"
    renderer.write_text("1", encoding="utf-8")
    args = build_parser().parse_args(
        ["--renderer", str(renderer), "--preview", "--cache", str(cache), str(path)]
    )
    make_source(path)
    assert prepare(args) == (2, 0)
    t = path.stat().st_mtime_ns
    os.utime(path, ns=(t + 500, t + 500))
    assert prepare(args) == (0, 2)
    make_source(path, "green")
    os.utime(path, ns=(t, t))
    assert prepare(args) == (2, 0)
    path.with_suffix(".webp").write_bytes(b"broken")
    assert prepare(args) == (1, 1)
    renderer.write_text("2", encoding="utf-8")
    assert prepare(args) == (2, 0)
    cache.write_bytes(b"broken")
    assert prepare(args) == (2, 0)
    monkeypatch.setenv("IAPLACS_PREVIEW_FORCE", "1")
    assert prepare(args) == (1, 1)
    monkeypatch.setenv("IAPLACS_WEBP_FORCE", "1")
    assert prepare(args) == (2, 0)


def test_failed_rewrite_keeps_known_good_image_and_cache(tmp_path: Path) -> None:
    path = tmp_path / "map.png"
    cache = tmp_path / "cache.json"
    args = build_parser().parse_args(["--cache", str(cache), str(path)])
    make_source(path)
    prepare(args)
    webp = path.with_suffix(".webp")
    before = digest(cache), digest(webp)
    path.write_bytes(b"not PNG")
    with pytest.raises(OSError):
        prepare(args)
    assert (digest(cache), digest(webp)) == before
    assert not list(tmp_path.glob(".webp-*"))
