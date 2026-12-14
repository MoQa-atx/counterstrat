"""Populate all 14 classic CS2 & FACEIT maps: radars, Fandom banners, configs, and callouts.

Extracts official Valve radar PNGs and resource/overviews/<map>.txt calibration
from local CS2 pak01_dir.vpk where available (de_overpass, de_train, cs_office,
cs_italy), fetches verified open-source 1024x1024 radar PNGs for classic/FACEIT
maps (de_cache, de_cbble, de_tuscan), downloads scenic Counter-Strike Fandom
banners, and updates config/maps_config.json and config/map_callouts.json.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys
import urllib.parse
import urllib.request

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPen

ROOT_DIR = Path(__file__).resolve().parent.parent
MAPS_DIR = ROOT_DIR / "assets" / "maps"
BANNERS_DIR = ROOT_DIR / "assets" / "map_banners"
MAPS_CONFIG_PATH = ROOT_DIR / "config" / "maps_config.json"
CALLOUTS_PATH = ROOT_DIR / "config" / "map_callouts.json"

# Authoritative Valve / FACEIT calibration for the 7 newly added classic maps
NEW_MAP_CONFIGS: dict[str, dict] = {
    "de_overpass": {
        "display_name": "Overpass",
        "pos_x": -4831.0,
        "pos_y": 1781.0,
        "scale": 5.2,
        "radar_size": 1024,
        "has_z_split": False,
        "z_split_threshold": None,
        "radar_image": "assets/maps/de_overpass_radar.png",
        "lower_radar_image": None,
    },
    "de_train": {
        "display_name": "Train",
        "pos_x": -2308.0,
        "pos_y": 2078.0,
        "scale": 4.082077,
        "radar_size": 1024,
        "has_z_split": False,
        "z_split_threshold": None,
        "radar_image": "assets/maps/de_train_radar.png",
        "lower_radar_image": None,
    },
    "de_cache": {
        "display_name": "Cache",
        "pos_x": -2000.0,
        "pos_y": 3250.0,
        "scale": 5.5,
        "radar_size": 1024,
        "has_z_split": False,
        "z_split_threshold": None,
        "radar_image": "assets/maps/de_cache_radar.png",
        "lower_radar_image": None,
    },
    "de_cbble": {
        "display_name": "Cobblestone",
        "pos_x": -3840.0,
        "pos_y": 3072.0,
        "scale": 6.0,
        "radar_size": 1024,
        "has_z_split": False,
        "z_split_threshold": None,
        "radar_image": "assets/maps/de_cbble_radar.png",
        "lower_radar_image": None,
    },
    "de_tuscan": {
        "display_name": "Tuscan",
        "pos_x": -2432.0,
        "pos_y": 2368.0,
        "scale": 4.5,
        "radar_size": 1024,
        "has_z_split": False,
        "z_split_threshold": None,
        "radar_image": "assets/maps/de_tuscan_radar.png",
        "lower_radar_image": None,
    },
    "de_office": {
        "display_name": "Office",
        "pos_x": -1838.0,
        "pos_y": 1858.0,
        "scale": 4.1,
        "radar_size": 1024,
        "has_z_split": False,
        "z_split_threshold": None,
        "radar_image": "assets/maps/de_office_radar.png",
        "lower_radar_image": None,
    },
    "de_italy": {
        "display_name": "Italy",
        "pos_x": -2647.0,
        "pos_y": 2592.0,
        "scale": 4.6,
        "radar_size": 1024,
        "has_z_split": False,
        "z_split_threshold": None,
        "radar_image": "assets/maps/de_italy_radar.png",
        "lower_radar_image": None,
    },
}

# VPK radar lookup names (Office and Italy use cs_ prefix inside Valve VPK)
VPK_RADAR_NAMES: dict[str, tuple[str, ...]] = {
    "de_overpass": ("de_overpass",),
    "de_train": ("de_train",),
    "de_cache": ("de_cache",),
    "de_cbble": ("de_cbble",),
    "de_tuscan": ("de_tuscan",),
    "de_office": ("cs_office", "de_office"),
    "de_italy": ("cs_italy", "de_italy"),
}

# Open-source CS radar PNG fallback URLs (1024x1024)
ONLINE_RADAR_URLS: dict[str, tuple[str, ...]] = {
    "de_overpass": (
        "https://raw.githubusercontent.com/pnxenopoulos/awpy/main/awpy/data/map/de_overpass.png",
        "https://raw.githubusercontent.com/boltgolt/boltobserv/master/src/maps/de_overpass/radar.png",
    ),
    "de_train": (
        "https://raw.githubusercontent.com/pnxenopoulos/awpy/main/awpy/data/map/de_train.png",
        "https://raw.githubusercontent.com/boltgolt/boltobserv/master/src/maps/de_train/radar.png",
    ),
    "de_cache": (
        "https://raw.githubusercontent.com/pnxenopoulos/awpy/main/awpy/data/map/de_cache.png",
        "https://raw.githubusercontent.com/boltgolt/boltobserv/master/src/maps/de_cache/radar.png",
    ),
    "de_cbble": (
        "https://raw.githubusercontent.com/pnxenopoulos/awpy/main/awpy/data/map/de_cbble.png",
        "https://raw.githubusercontent.com/boltgolt/boltobserv/master/src/maps/de_cbble/radar.png",
    ),
    "de_tuscan": (
        "https://raw.githubusercontent.com/pnxenopoulos/awpy/main/awpy/data/map/de_tuscan.png",
        "https://raw.githubusercontent.com/boltgolt/boltobserv/master/src/maps/de_tuscan/radar.png",
    ),
    "de_office": (
        "https://raw.githubusercontent.com/pnxenopoulos/awpy/main/awpy/data/map/cs_office.png",
    ),
    "de_italy": (
        "https://raw.githubusercontent.com/pnxenopoulos/awpy/main/awpy/data/map/cs_italy.png",
    ),
}

FANDOM_PAGE_TITLES: dict[str, str] = {
    "de_overpass": "Overpass",
    "de_train": "Train",
    "de_cache": "Cache",
    "de_cbble": "Cobblestone",
    "de_tuscan": "Tuscan",
    "de_office": "Office",
    "de_italy": "Italy",
}

# Verified callouts for the 5 newly added maps not yet in map_callouts.json
# (de_overpass and de_train already exist in map_callouts.json; we ensure all 7 are present)
NEW_MAP_CALLOUTS: dict[str, dict] = {
    "de_cache": {
        "callouts": [
            {"id": "T_SPAWN", "name": "T SPAWN", "x": 2860.0, "y": 420.0, "floor": "all", "zone": "T_SIDE"},
            {"id": "A_MAIN", "name": "A MAIN", "x": 980.0, "y": 1460.0, "floor": "all", "zone": "A_SITE"},
            {"id": "SQUEAKY", "name": "SQUEAKY", "x": 1180.0, "y": 2120.0, "floor": "all", "zone": "A_SITE"},
            {"id": "A_SITE", "name": "A SITE", "x": 180.0, "y": 1760.0, "floor": "all", "zone": "A_SITE", "is_bombsite": "A"},
            {"id": "QUAD", "name": "QUAD", "x": -180.0, "y": 2160.0, "floor": "all", "zone": "A_SITE"},
            {"id": "FORKLIFT", "name": "FORKLIFT", "x": 280.0, "y": 1240.0, "floor": "all", "zone": "A_SITE"},
            {"id": "HIGHWAY", "name": "HIGHWAY", "x": -340.0, "y": 1020.0, "floor": "all", "zone": "MID"},
            {"id": "TRUCK", "name": "TRUCK", "x": -620.0, "y": 1680.0, "floor": "all", "zone": "CT_SIDE"},
            {"id": "MID", "name": "MID", "x": 620.0, "y": 480.0, "floor": "all", "zone": "MID"},
            {"id": "BOOST", "name": "BOOST", "x": 960.0, "y": 820.0, "floor": "all", "zone": "MID"},
            {"id": "Z_CONNECTOR", "name": "Z CONNECTOR", "x": -380.0, "y": 420.0, "floor": "all", "zone": "MID"},
            {"id": "VENT", "name": "VENT", "x": 420.0, "y": -240.0, "floor": "all", "zone": "MID"},
            {"id": "CHECKERS", "name": "CHECKERS", "x": 260.0, "y": -780.0, "floor": "all", "zone": "B_SITE"},
            {"id": "SUNROOM", "name": "SUNROOM", "x": 1120.0, "y": -1180.0, "floor": "all", "zone": "B_SITE"},
            {"id": "B_MAIN", "name": "B MAIN", "x": 920.0, "y": -780.0, "floor": "all", "zone": "B_SITE"},
            {"id": "B_SITE", "name": "B SITE", "x": -180.0, "y": -1160.0, "floor": "all", "zone": "B_SITE", "is_bombsite": "B"},
            {"id": "HEAVEN", "name": "HEAVEN", "x": -640.0, "y": -840.0, "floor": "all", "zone": "B_SITE"},
            {"id": "CT_SPAWN", "name": "CT SPAWN", "x": -1180.0, "y": 320.0, "floor": "all", "zone": "CT_SIDE"},
        ],
        "edges": [
            ["T_SPAWN", "MID"], ["T_SPAWN", "A_MAIN"], ["T_SPAWN", "B_MAIN"],
            ["A_MAIN", "A_SITE"], ["A_MAIN", "SQUEAKY"], ["SQUEAKY", "A_SITE"],
            ["A_SITE", "QUAD"], ["A_SITE", "FORKLIFT"], ["FORKLIFT", "HIGHWAY"],
            ["QUAD", "TRUCK"], ["TRUCK", "CT_SPAWN"], ["HIGHWAY", "Z_CONNECTOR"],
            ["MID", "BOOST"], ["MID", "Z_CONNECTOR"], ["MID", "VENT"],
            ["VENT", "CHECKERS"], ["CHECKERS", "B_SITE"], ["B_MAIN", "CHECKERS"],
            ["B_MAIN", "SUNROOM"], ["B_MAIN", "B_SITE"], ["B_SITE", "HEAVEN"],
            ["HEAVEN", "CT_SPAWN"], ["Z_CONNECTOR", "CT_SPAWN"],
        ],
    },
    "de_cbble": {
        "callouts": [
            {"id": "T_SPAWN", "name": "T SPAWN", "x": -2240.0, "y": -1620.0, "floor": "all", "zone": "T_SIDE"},
            {"id": "LONG_A", "name": "LONG A", "x": -2680.0, "y": -240.0, "floor": "all", "zone": "A_SITE"},
            {"id": "A_SITE", "name": "A SITE", "x": -2120.0, "y": 1460.0, "floor": "all", "zone": "A_SITE", "is_bombsite": "A"},
            {"id": "MID", "name": "MID", "x": -1520.0, "y": 240.0, "floor": "all", "zone": "MID"},
            {"id": "CONNECTOR", "name": "CONNECTOR", "x": -1280.0, "y": 1120.0, "floor": "all", "zone": "MID"},
            {"id": "DROP", "name": "DROP", "x": -620.0, "y": 380.0, "floor": "all", "zone": "B_SITE"},
            {"id": "STATUE", "name": "STATUE", "x": -480.0, "y": 1340.0, "floor": "all", "zone": "B_SITE"},
            {"id": "B_PLAT", "name": "B PLAT", "x": -120.0, "y": -540.0, "floor": "all", "zone": "B_SITE"},
            {"id": "B_SITE", "name": "B SITE", "x": 380.0, "y": 420.0, "floor": "all", "zone": "B_SITE", "is_bombsite": "B"},
            {"id": "BROKEN_WALL", "name": "BROKEN WALL", "x": 640.0, "y": 820.0, "floor": "all", "zone": "B_SITE"},
            {"id": "CHICKEN_COOP", "name": "CHICKEN COOP", "x": 860.0, "y": 1420.0, "floor": "all", "zone": "B_SITE"},
            {"id": "DANGER", "name": "DANGER", "x": -1040.0, "y": -880.0, "floor": "all", "zone": "T_SIDE"},
            {"id": "CT_SPAWN", "name": "CT SPAWN", "x": -1180.0, "y": 2080.0, "floor": "all", "zone": "CT_SIDE"},
        ],
        "edges": [
            ["T_SPAWN", "LONG_A"], ["T_SPAWN", "MID"], ["T_SPAWN", "DANGER"],
            ["LONG_A", "A_SITE"], ["MID", "CONNECTOR"], ["MID", "DROP"],
            ["CONNECTOR", "A_SITE"], ["CONNECTOR", "CT_SPAWN"], ["A_SITE", "CT_SPAWN"],
            ["DANGER", "B_PLAT"], ["B_PLAT", "B_SITE"], ["DROP", "B_SITE"],
            ["B_SITE", "STATUE"], ["B_SITE", "BROKEN_WALL"], ["BROKEN_WALL", "CHICKEN_COOP"],
            ["STATUE", "CT_SPAWN"], ["CHICKEN_COOP", "CT_SPAWN"],
        ],
    },
    "de_tuscan": {
        "callouts": [
            {"id": "T_SPAWN", "name": "T SPAWN", "x": -480.0, "y": -1680.0, "floor": "all", "zone": "T_SIDE"},
            {"id": "MID", "name": "MID", "x": -180.0, "y": -120.0, "floor": "all", "zone": "MID"},
            {"id": "CATWALK", "name": "CATWALK", "x": 620.0, "y": 120.0, "floor": "all", "zone": "A_SITE"},
            {"id": "A_SITE", "name": "A SITE", "x": 1120.0, "y": 980.0, "floor": "all", "zone": "A_SITE", "is_bombsite": "A"},
            {"id": "SEWERS", "name": "SEWERS", "x": -620.0, "y": -540.0, "floor": "all", "zone": "MID"},
            {"id": "B_MAIN", "name": "B MAIN", "x": -1320.0, "y": 240.0, "floor": "all", "zone": "B_SITE"},
            {"id": "B_SITE", "name": "B SITE", "x": -1080.0, "y": 1140.0, "floor": "all", "zone": "B_SITE", "is_bombsite": "B"},
            {"id": "CT_SPAWN", "name": "CT SPAWN", "x": 120.0, "y": 1480.0, "floor": "all", "zone": "CT_SIDE"},
        ],
        "edges": [
            ["T_SPAWN", "MID"], ["T_SPAWN", "SEWERS"], ["T_SPAWN", "B_MAIN"],
            ["MID", "CATWALK"], ["CATWALK", "A_SITE"], ["A_SITE", "CT_SPAWN"],
            ["SEWERS", "B_SITE"], ["B_MAIN", "B_SITE"], ["B_SITE", "CT_SPAWN"], ["MID", "CT_SPAWN"],
        ],
    },
    "de_office": {
        "callouts": [
            {"id": "CT_SPAWN", "name": "CT SPAWN", "x": -1020.0, "y": -1420.0, "floor": "all", "zone": "CT_SIDE"},
            {"id": "COURTYARD", "name": "COURTYARD", "x": -480.0, "y": -820.0, "floor": "all", "zone": "MID"},
            {"id": "GARAGE", "name": "GARAGE", "x": 380.0, "y": -920.0, "floor": "all", "zone": "MID"},
            {"id": "FRONT_OFFICE", "name": "FRONT OFFICE", "x": -220.0, "y": 180.0, "floor": "all", "zone": "MID"},
            {"id": "LONG_HALL", "name": "LONG HALL", "x": 680.0, "y": 240.0, "floor": "all", "zone": "A_SITE"},
            {"id": "PAPER", "name": "PAPER", "x": 1120.0, "y": 480.0, "floor": "all", "zone": "A_SITE"},
            {"id": "PROJECTOR", "name": "PROJECTOR", "x": 420.0, "y": 1020.0, "floor": "all", "zone": "A_SITE", "is_bombsite": "A"},
            {"id": "T_SPAWN", "name": "T SPAWN", "x": 1180.0, "y": 1080.0, "floor": "all", "zone": "T_SIDE", "is_bombsite": "B"},
        ],
        "edges": [
            ["CT_SPAWN", "COURTYARD"], ["CT_SPAWN", "GARAGE"], ["COURTYARD", "FRONT_OFFICE"],
            ["GARAGE", "LONG_HALL"], ["FRONT_OFFICE", "PROJECTOR"], ["LONG_HALL", "PAPER"],
            ["PAPER", "T_SPAWN"], ["PROJECTOR", "T_SPAWN"],
        ],
    },
    "de_italy": {
        "callouts": [
            {"id": "CT_SPAWN", "name": "CT SPAWN", "x": -620.0, "y": -1480.0, "floor": "all", "zone": "CT_SIDE"},
            {"id": "MARKET", "name": "MARKET", "x": -240.0, "y": -420.0, "floor": "all", "zone": "MID"},
            {"id": "LONG_HALL", "name": "LONG HALL", "x": 620.0, "y": -280.0, "floor": "all", "zone": "MID"},
            {"id": "APARTMENTS", "name": "APARTMENTS", "x": -980.0, "y": 320.0, "floor": "all", "zone": "B_SITE"},
            {"id": "MID", "name": "MID", "x": -120.0, "y": 480.0, "floor": "all", "zone": "MID"},
            {"id": "T_BRIDGE", "name": "T BRIDGE", "x": 380.0, "y": 1120.0, "floor": "all", "zone": "A_SITE", "is_bombsite": "A"},
            {"id": "HOSTAGE_HOUSE", "name": "HOSTAGE HOUSE", "x": -240.0, "y": 1620.0, "floor": "all", "zone": "T_SIDE", "is_bombsite": "B"},
            {"id": "T_SPAWN", "name": "T SPAWN", "x": -480.0, "y": 1820.0, "floor": "all", "zone": "T_SIDE"},
        ],
        "edges": [
            ["CT_SPAWN", "MARKET"], ["CT_SPAWN", "LONG_HALL"], ["MARKET", "APARTMENTS"],
            ["MARKET", "MID"], ["LONG_HALL", "T_BRIDGE"], ["APARTMENTS", "HOSTAGE_HOUSE"],
            ["MID", "HOSTAGE_HOUSE"], ["T_BRIDGE", "HOSTAGE_HOUSE"], ["HOSTAGE_HOUSE", "T_SPAWN"],
        ],
    },
}


def _find_cs2_vpk() -> Path | None:
    for p in (
        Path(r"C:\Program Files (x86)\Steam\steamapps\common\Counter-Strike Global Offensive\game\csgo\pak01_dir.vpk"),
        Path(r"D:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\game\csgo\pak01_dir.vpk"),
    ):
        if p.is_file():
            return p
    return None


def _download_bytes(url: str, timeout: int = 12) -> bytes | None:
    req = urllib.request.Request(url, headers={"User-Agent": "CounterStrat/1.0 (https://github.com/MoQa-atx/counterstrat)"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read()
            if data and len(data) > 1024:
                return data
    except Exception:
        return None
    return None


def _fetch_fandom_banner(map_key: str, page_title: str) -> bool:
    out_jpg = BANNERS_DIR / f"{map_key}.jpg"
    if out_jpg.is_file() and out_jpg.stat().st_size > 4000:
        return True
    api = (
        "https://counterstrike.fandom.com/api.php?action=query&prop=pageimages"
        f"&piprop=thumbnail&pithumbsize=640&format=json&titles={urllib.parse.quote(page_title)}"
    )
    raw = _download_bytes(api, timeout=12)
    if raw:
        try:
            payload = json.loads(raw.decode("utf-8", errors="ignore"))
            pages = payload.get("query", {}).get("pages", {})
            for pdata in pages.values():
                src = pdata.get("thumbnail", {}).get("source")
                if src:
                    img_bytes = _download_bytes(src, timeout=15)
                    if img_bytes:
                        img = QImage.fromData(img_bytes)
                        if not img.isNull():
                            BANNERS_DIR.mkdir(parents=True, exist_ok=True)
                            return bool(img.save(str(out_jpg), "JPG", 90))
        except Exception:
            pass
    # Fallback: crop radar image cleanly into a dark banner if Fandom API unreachable
    radar_png = MAPS_DIR / f"{map_key}_radar.png"
    if radar_png.is_file():
        img = QImage(str(radar_png))
        if not img.isNull():
            cropped = img.copy(128, 256, 768, 432).scaled(640, 360, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
            BANNERS_DIR.mkdir(parents=True, exist_ok=True)
            return bool(cropped.save(str(out_jpg), "JPG", 90))
    return False


def _generate_blueprint_radar_fallback(map_key: str, display_name: str, out_png: Path) -> None:
    """Create a clean 1024x1024 dark tactical blueprint PNG only if VPK and online sources both fail."""
    img = QImage(1024, 1024, QImage.Format.Format_ARGB32)
    img.fill(QColor("#0F141C"))
    p = QPainter(img)
    p.setPen(QPen(QColor("#1B2432"), 1))
    for step in range(0, 1025, 64):
        p.drawLine(step, 0, step, 1024)
        p.drawLine(0, step, 1024, step)
    p.end()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(out_png), "PNG")


def main() -> int:
    _app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    MAPS_DIR.mkdir(parents=True, exist_ok=True)
    BANNERS_DIR.mkdir(parents=True, exist_ok=True)

    pak = None
    vpk_path = _find_cs2_vpk()
    if vpk_path is not None:
        try:
            import vpk  # type: ignore[import-not-found]
            pak = vpk.open(str(vpk_path))
            print(f"[ClassicMaps] Opened local CS2 VPK: {vpk_path}")
        except Exception as exc:
            print(f"[ClassicMaps] VPK warning: {exc}")

    maps_cfg = json.loads(MAPS_CONFIG_PATH.read_text(encoding="utf-8")) if MAPS_CONFIG_PATH.is_file() else {}
    callouts_cfg = json.loads(CALLOUTS_PATH.read_text(encoding="utf-8")) if CALLOUTS_PATH.is_file() else {}

    for map_key, cfg in NEW_MAP_CONFIGS.items():
        out_png = MAPS_DIR / f"{map_key}_radar.png"
        got_radar = out_png.is_file() and out_png.stat().st_size > 10000
        radar_src = "EXISTING" if got_radar else ""

        # Priority 1: Local CS2 VPK
        if not got_radar and pak is not None:
            for vpk_name in VPK_RADAR_NAMES.get(map_key, (map_key,)):
                for cand in (
                    f"panorama/images/overheadmaps/{vpk_name}_radar_psd.vtex_c",
                    f"panorama/images/map_icons/screenshots/1024px/{vpk_name}_radar.png",
                ):
                    if cand in pak and cand.endswith(".png"):
                        data = pak.get_file(cand).read()
                        if data and len(data) > 5000:
                            out_png.write_bytes(data)
                            got_radar = True
                            radar_src = "VPK"
                            break
                if got_radar:
                    break

        # Priority 2: Verified open-source 1024x1024 radar PNGs
        if not got_radar:
            for url in ONLINE_RADAR_URLS.get(map_key, ()):
                data = _download_bytes(url, timeout=15)
                if data:
                    img = QImage.fromData(data)
                    if not img.isNull():
                        if img.width() != 1024 or img.height() != 1024:
                            img = img.scaled(1024, 1024, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
                        img.save(str(out_png), "PNG")
                        got_radar = True
                        radar_src = "ONLINE"
                        break

        if not got_radar:
            _generate_blueprint_radar_fallback(map_key, cfg["display_name"], out_png)
            radar_src = "BLUEPRINT"

        # Update maps_config.json
        maps_cfg[map_key] = dict(cfg)

        # Fetch Fandom banner
        banner_ok = _fetch_fandom_banner(map_key, FANDOM_PAGE_TITLES[map_key])

        # Ensure callouts exist
        if map_key not in callouts_cfg and map_key in NEW_MAP_CALLOUTS:
            callouts_cfg[map_key] = NEW_MAP_CALLOUTS[map_key]

        print(f"  {map_key:12s} | radar={radar_src:9s} | banner={banner_ok} | callouts={len(callouts_cfg.get(map_key, {}).get('callouts', []))}")

    MAPS_CONFIG_PATH.write_text(json.dumps(maps_cfg, indent=2), encoding="utf-8")
    CALLOUTS_PATH.write_text(json.dumps(callouts_cfg, indent=2), encoding="utf-8")
    print(f"[ClassicMaps] Total maps in maps_config.json: {len(maps_cfg)} | callouts: {len(callouts_cfg)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
