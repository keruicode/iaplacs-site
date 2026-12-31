from pathlib import Path

import fetch_cma_24h_precipitation as cma
import pytest


def entry(local: str, utc: str) -> str:
    return (
        f'<div data-time1="{local}" data-img="https://image.nmc.cn/product/'
        f'SEVP_NMC_GISP_S99_EE0_ACHN_LNO_P9_{utc}0000000.JPG?v=1"></div>'
    )


PAGE = "".join(
    [
        entry("2027/01/01 08:00", "2027010100"),
        entry("2026/12/31 08:00", "2026123100"),
        entry("2026/12/31 20:00", "2026123112"),
        entry("2027/01/01 08:00", "2027010100"),
        entry("2027/01/01 07:00", "2026123123"),
        entry("2027/01/01 08:30", "2027010100"),
        entry("2027/01/01 20:00", "2027010111"),
        entry("2027/01/02 20:00", "2027010212").replace("image.nmc.cn", "test.invalid"),
    ]
)


def test_times_and_source_constraints() -> None:
    entries = cma.parse_entries(PAGE)
    assert [dt.isoformat() for dt, _ in entries] == [
        "2027-01-01T08:00:00+08:00",
        "2026-12-31T20:00:00+08:00",
        "2026-12-31T08:00:00+08:00",
    ]


@pytest.mark.parametrize("bad", ["missing", "not_image", "older"])
def test_failed_download_retains_existing_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad: str
) -> None:
    def fetch(url: str, _context: object) -> bytes:
        if url == cma.PAGE_URL:
            return PAGE.encode()
        return b"\xff\xd8\xffTEST\xff\xd9"

    monkeypatch.setattr(cma, "fetch_bytes", fetch)
    argv = ["--output-dir", str(tmp_path)]
    assert cma.main(argv) == 0
    assert len(list(tmp_path.glob("*.jpg"))) == 3
    if bad == "older":
        (tmp_path / "cma_24h_obs_2027010120_BJT.jpg").write_bytes(b"new")
    saved = {path: path.read_bytes() for path in tmp_path.iterdir()}

    def broken(url: str, ctx: object) -> bytes:
        if url == cma.PAGE_URL and bad == "missing":
            return b"<html>"
        if "2026123112" in url and bad == "not_image":
            return b"<html>temporarily unavailable"
        return fetch(url, ctx)

    monkeypatch.setattr(cma, "fetch_bytes", broken)
    with pytest.raises((RuntimeError, ValueError)):
        cma.main(argv)
    assert {path: path.read_bytes() for path in tmp_path.iterdir()} == saved
