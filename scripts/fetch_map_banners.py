"""Fetch real Counter-Strike Fandom Wiki scenic landscape banners for all 14 maps.

Queries https://counterstrike.fandom.com/api.php using pageimages first, and
falls back to prop=images + prop=imageinfo to select the highest-resolution
landscape showcase/loading photo (strictly excluding radars, icons, logos, and
small thumbnails). Saves locally to assets/map_banners/<map_key>.jpg.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import urllib.parse
import urllib.request

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QGuiApplication, QImage

ROOT_DIR = Path(__file__).resolve().parent.parent
BANNERS_DIR = ROOT_DIR / "assets" / "map_banners"
FANDOM_API = "https://counterstrike.fandom.com/api.php"

ALL_14_FANDOM_PAGES: dict[str, tuple[str, ...]] = {
    "de_mirage": ("Mirage",),
    "de_inferno": ("Inferno",),
    "de_dust2": ("Dust_II",),
    "de_nuke": ("Nuke",),
    "de_vertigo": ("Vertigo",),
    "de_ancient": ("Ancient",),
    "de_anubis": ("Anubis",),
    "de_overpass": ("Overpass",),
    "de_train": ("Train",),
    "de_cache": ("Cache", "Cache_(map)"),
    "de_cbble": ("Cobblestone",),
    "de_tuscan": ("Tuscan",),
    "de_office": ("Office",),
    "de_italy": ("Italy",),
}

# Maps whose existing banner was a radar/blueprint fallback and MUST be replaced
FORCE_REFRESH_KEYS: set[str] = {"de_cache", "de_cbble", "de_tuscan", "de_office", "de_italy"}

_BAD_TOKENS: tuple[str, ...] = (
    "radar", "overview", "minimap", "icon", "logo", "pin", "patch", "badge",
    "graffiti", "spray", "medal", "coin", "trophy", "flag", "stub",
    "hud", "killfeed", "svg", "gif", "map_callout", "callout",
)


def _http_get(url: str, timeout: int = 15) -> bytes | None:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Referer": "https://counterstrike.fandom.com/",
            "Accept": "image/png,image/jpeg,*/*;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except Exception:
        return None


def _is_good_filename(title: str) -> bool:
    low = title.lower()
    if not any(ext in low for ext in (".jpg", ".jpeg", ".png", ".webp")):
        return False
    for bad in _BAD_TOKENS:
        if bad in low:
            return False
    return True


def _pick_best_page_image_url(page_title: str, map_name_hint: str) -> str | None:
    """Query Fandom pageimages, then prop=images+imageinfo to find a real scenic landscape photo."""
    # 1. Try pageimages thumbnail
    url_pi = (
        f"{FANDOM_API}?action=query&titles={urllib.parse.quote(page_title)}"
        "&prop=pageimages&piprop=original|thumbnail&pithumbsize=960&format=json&redirects=1"
    )
    raw = _http_get(url_pi)
    if raw:
        try:
            data = json.loads(raw.decode("utf-8", errors="ignore"))
            for pdata in data.get("query", {}).get("pages", {}).values():
                for key in ("original", "thumbnail"):
                    info = pdata.get(key, {})
                    src = str(info.get("source", ""))
                    w = int(info.get("width", 0))
                    h = int(info.get("height", 0))
                    if src and w >= 400 and w > h and _is_good_filename(src.split("?")[0]):
                        return src
        except Exception:
            pass

    # 2. Query prop=images + imageinfo on the wiki page
    url_imgs = (
        f"{FANDOM_API}?action=query&titles={urllib.parse.quote(page_title)}"
        "&generator=images&gimlimit=40&prop=imageinfo&iiprop=url|size&format=json&redirects=1"
    )
    raw2 = _http_get(url_imgs)
    if not raw2:
        return None

    best_url: str | None = None
    best_score = -1
    hint = map_name_hint.lower().replace("de_", "")
    try:
        data2 = json.loads(raw2.decode("utf-8", errors="ignore"))
        for pdata in data2.get("query", {}).get("pages", {}).values():
            title = str(pdata.get("title", ""))
            if not _is_good_filename(title):
                continue
            infos = pdata.get("imageinfo", [])
            if not infos:
                continue
            ii = infos[0]
            w = int(ii.get("width", 0))
            h = int(ii.get("height", 0))
            img_url = str(ii.get("url", ""))
            if not img_url or w < 480 or h < 240 or w <= h:
                continue
            low = title.lower()
            score = min(w, 1920)
            if "cs2" in low:
                score += 1200
            if "csgo" in low or "go_" in low or "loading" in low:
                score += 600
            if hint in low:
                score += 500
            if score > best_score:
                best_score = score
                best_url = img_url
    except Exception:
        return None
    return best_url


def main() -> int:
    _app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    BANNERS_DIR.mkdir(parents=True, exist_ok=True)

    for map_key, titles in ALL_14_FANDOM_PAGES.items():
        out_jpg = BANNERS_DIR / f"{map_key}.jpg"
        need_fetch = (map_key in FORCE_REFRESH_KEYS) or (not out_jpg.is_file()) or (out_jpg.stat().st_size < 10000)

        if need_fetch:
            fetched = False
            for title in titles:
                img_url = _pick_best_page_image_url(title, map_key)
                if not img_url:
                    continue
                img_bytes = _http_get(img_url, timeout=20)
                if not img_bytes:
                    continue
                img = QImage.fromData(img_bytes)
                if not img.isNull() and img.width() >= 400:
                    if img.width() > 960:
                        img = img.scaledToWidth(960)
                    img.save(str(out_jpg), "JPG", 90)
                    fetched = True
                    break
            if not fetched:
                print(f"  WARNING: Could not fetch Fandom scenic photo for {map_key}")

        img_check = QImage(str(out_jpg))
        print(f"  {map_key:12s} -> {out_jpg.name:18s} | {img_check.width()}x{img_check.height()} | {out_jpg.stat().st_size // 1024} KB")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
