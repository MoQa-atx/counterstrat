"""Extract real 1024x1024 radars for Office & Italy from local CS2 VPK, and fetch Cobblestone & Tuscan."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import urllib.parse
import urllib.request

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QImage

import scripts.extract_cs2_radars as vtex_mod

MAPS_DIR = ROOT_DIR / "assets" / "maps"
FANDOM_API = "https://counterstrike.fandom.com/api.php"


def _http_get(url: str, timeout: int = 18) -> bytes | None:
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


def _extract_vpk_vtex(pak, vpk_map_name: str, out_png: Path) -> bool:
    for suffix in ("_radar_psd.vtex_c", "_radar_tga.vtex_c"):
        entry = f"panorama/images/overheadmaps/{vpk_map_name}{suffix}"
        if entry in pak:
            raw = pak.get_file(entry).read()
            ok = vtex_mod._decode_vtex_c_to_png(raw, out_png)
            if ok and out_png.is_file():
                img = QImage(str(out_png))
                if not img.isNull() and img.width() >= 512:
                    return True
    return False


def _fetch_fandom_radar(page_title: str, map_key: str, out_png: Path) -> bool:
    """Query Fandom Wiki for the official map radar PNG (excluding low-res thumbnails)."""
    url = (
        f"{FANDOM_API}?action=query&titles={urllib.parse.quote(page_title)}"
        "&generator=images&gimlimit=50&prop=imageinfo&iiprop=url|size&format=json&redirects=1"
    )
    raw = _http_get(url)
    if not raw:
        return False
    best_url: str | None = None
    best_score = -1
    try:
        data = json.loads(raw.decode("utf-8", errors="ignore"))
        for pdata in data.get("query", {}).get("pages", {}).values():
            title = str(pdata.get("title", "")).lower()
            if not any(k in title for k in ("radar", "overview", "minimap")):
                continue
            if "callout" in title or ".svg" in title:
                continue
            infos = pdata.get("imageinfo", [])
            if not infos:
                continue
            ii = infos[0]
            w = int(ii.get("width", 0))
            h = int(ii.get("height", 0))
            u = str(ii.get("url", ""))
            if not u or w < 512 or h < 512:
                continue
            score = w
            if "csgo" in title or "cs2" in title or "radar" in title:
                score += 1000
            if abs(w - h) <= 32:
                score += 500
            if score > best_score:
                best_score = score
                best_url = u
    except Exception:
        return False

    if not best_url:
        return False
    img_bytes = _http_get(best_url, timeout=20)
    if not img_bytes:
        return False
    img = QImage.fromData(img_bytes)
    if img.isNull() or img.width() < 512:
        return False
    if img.width() != 1024 or img.height() != 1024:
        img = img.scaled(1024, 1024, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    return bool(img.save(str(out_png), "PNG"))


def main() -> int:
    _app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    MAPS_DIR.mkdir(parents=True, exist_ok=True)

    csgo_dir = vtex_mod.find_cs2_csgo_dir()
    pak = None
    if csgo_dir is not None and (csgo_dir / "pak01_dir.vpk").is_file():
        import vpk  # type: ignore[import-not-found]
        pak = vpk.open(str(csgo_dir / "pak01_dir.vpk"))
        print(f"[Radars] Opened CS2 VPK: {csgo_dir / 'pak01_dir.vpk'}")

    # 1. Extract Office and Italy directly from local CS2 VPK (fallback to official Fandom radar)
    for map_key, vpk_name, page_title in (("de_office", "cs_office", "Office"), ("de_italy", "cs_italy", "Italy")):
        out_png = MAPS_DIR / f"{map_key}_radar.png"
        ok_vpk = pak is not None and _extract_vpk_vtex(pak, vpk_name, out_png)
        src = "CS2 VPK"
        if not ok_vpk:
            ok_web = _fetch_fandom_radar(page_title, map_key, out_png)
            src = "OFFICIAL RADAR" if ok_web else "FALLBACK"
        img = QImage(str(out_png))
        print(f"  {map_key:10s} | source={src:14s} | {img.width()}x{img.height()} | {out_png.stat().st_size // 1024} KB")

    # 2. Fetch Cobblestone and Tuscan official CS:GO radars from Fandom / GitHub
    for map_key, page_title in (("de_cbble", "Cobblestone"), ("de_tuscan", "Tuscan")):
        out_png = MAPS_DIR / f"{map_key}_radar.png"
        ok = _fetch_fandom_radar(page_title, map_key, out_png)
        img = QImage(str(out_png))
        print(f"  {map_key:10s} | source={'OFFICIAL RADAR' if ok else 'FALLBACK':14s} | {img.width()}x{img.height()} | {out_png.stat().st_size // 1024} KB")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
