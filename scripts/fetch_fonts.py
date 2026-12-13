"""Download official open-source Inter and JetBrains Mono TTF fonts from Google Fonts GitHub.

Saves verified TrueType files locally under assets/fonts/ so CS2 StratLab
renders crisp, consistent pro typography with zero runtime network requests.
"""

from __future__ import annotations

import sys
import urllib.request
from pathlib import Path

from PySide6.QtGui import QFontDatabase, QGuiApplication

USER_AGENT = "CS2StratLab/1.0 (+https://github.com/google/fonts)"

# Official raw google/fonts repository URLs (static + variable TTF fallbacks)
FONT_SOURCES: list[tuple[str, tuple[str, ...]]] = [
    (
        "Inter-Regular.ttf",
        (
            "https://raw.githubusercontent.com/google/fonts/main/ofl/inter/Inter%5Bopsz%2Cwght%5D.ttf",
        ),
    ),
    (
        "JetBrainsMono-Regular.ttf",
        (
            "https://raw.githubusercontent.com/google/fonts/main/ofl/jetbrainsmono/JetBrainsMono%5Bwght%5D.ttf",
        ),
    ),
]


def _download_ttf(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=25) as resp:
        return resp.read()


def _is_valid_ttf(data: bytes) -> bool:
    if len(data) < 12000:
        return False
    magic = data[:4]
    return magic in (b"\x00\x01\x00\x00", b"OTTO", b"true", b"typ1")


def fetch_fonts(output_dir: Path) -> int:
    output_dir.mkdir(parents=True, exist_ok=True)
    ok_count = 0

    for filename, urls in FONT_SOURCES:
        dest = output_dir / filename
        loaded_ok = False
        for url in urls:
            try:
                raw = _download_ttf(url)
                if not _is_valid_ttf(raw):
                    continue
                dest.write_bytes(raw)
                fid = QFontDatabase.addApplicationFont(str(dest))
                if fid < 0:
                    dest.unlink(missing_ok=True)
                    continue
                fams = QFontDatabase.applicationFontFamilies(fid)
                print(
                    f"[OK] {filename:<28} -> {len(raw) / 1024.0:6.1f} KB | families={fams}"
                )
                ok_count += 1
                loaded_ok = True
                break
            except Exception as exc:
                print(f"[WARN] {filename} failed from {url}: {exc}")
        if not loaded_ok:
            print(f"[SKIP] {filename}: Could not download (fallback fonts will be used).")

    print(f"Fetched {ok_count}/{len(FONT_SOURCES)} official TTF fonts into {output_dir}")
    return ok_count


def main() -> int:
    _app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    root = Path(__file__).resolve().parent.parent
    out_dir = root / "assets" / "fonts"
    count = fetch_fonts(out_dir)
    return 0 if count >= 2 else 1


if __name__ == "__main__":
    raise SystemExit(main())
