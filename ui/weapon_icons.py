"""Official CS2 transparent white weapon and killfeed modifier icon loader.

Loads authentic Counter-Strike 2 Panorama icons extracted to assets/weapon_icons/
via core.paths.resource_path, tints cleanly on demand, and caches 2x HiDPI
scaled QPixmaps in plain dictionaries (zero functools.lru_cache).
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap

from core.paths import resource_path

_RAW_IMAGE_CACHE: dict[str, QImage | None] = {}
_WEAPON_CACHE: dict[tuple[str, int, str], QPixmap] = {}
_MODIFIER_CACHE: dict[tuple[str, int, str], QPixmap] = {}

_ALIASES: dict[str, str] = {
    "ak47": "ak47",
    "ak-47": "ak47",
    "m4a1_silencer": "m4a1_silencer",
    "m4a1_s": "m4a1_silencer",
    "m4a1-s": "m4a1_silencer",
    "m4a1s": "m4a1_silencer",
    "m4a1": "m4a1",
    "m4a4": "m4a1",
    "awp": "awp",
    "ssg08": "ssg08",
    "ssg 08": "ssg08",
    "scout": "ssg08",
    "galilar": "galilar",
    "galil": "galilar",
    "galil ar": "galilar",
    "famas": "famas",
    "aug": "aug",
    "sg556": "sg556",
    "sg553": "sg556",
    "sg 553": "sg556",
    "scar20": "scar20",
    "scar-20": "scar20",
    "g3sg1": "g3sg1",
    "mp9": "mp9",
    "mac10": "mac10",
    "mac-10": "mac10",
    "mp7": "mp7",
    "mp5sd": "mp5sd",
    "mp5-sd": "mp5sd",
    "ump45": "ump45",
    "ump-45": "ump45",
    "p90": "p90",
    "bizon": "bizon",
    "pp-bizon": "bizon",
    "xm1014": "xm1014",
    "nova": "nova",
    "mag7": "mag7",
    "mag-7": "mag7",
    "sawedoff": "sawedoff",
    "sawed-off": "sawedoff",
    "negev": "negev",
    "m249": "m249",
    "deagle": "deagle",
    "desert eagle": "deagle",
    "usp_silencer": "usp_silencer",
    "usp-s": "usp_silencer",
    "usps": "usp_silencer",
    "glock": "glock",
    "glock-18": "glock",
    "glock18": "glock",
    "hkp2000": "hkp2000",
    "p2000": "hkp2000",
    "p250": "p250",
    "fiveseven": "fiveseven",
    "five-seven": "fiveseven",
    "tec9": "tec9",
    "tec-9": "tec9",
    "cz75a": "cz75a",
    "cz75-auto": "cz75a",
    "elite": "elite",
    "dualies": "elite",
    "dual berettas": "elite",
    "revolver": "revolver",
    "r8": "revolver",
    "r8 revolver": "revolver",
    "taser": "taser",
    "zeus": "taser",
    "zeus x27": "taser",
    "hegrenade": "hegrenade",
    "he": "hegrenade",
    "he grenade": "hegrenade",
    "inferno": "inferno",
    "molotov": "molotov",
    "incgrenade": "incgrenade",
    "incendiary": "incgrenade",
    "flashbang": "flashbang",
    "flash": "flashbang",
    "smokegrenade": "smokegrenade",
    "smoke": "smokegrenade",
    "decoy": "decoy",
    "c4": "c4",
    "c4 explosive": "c4",
    "planted_c4": "planted_c4",
    "defuser": "defuser",
    "kevlar": "kevlar",
    "assaultsuit": "assaultsuit",
    "knife": "knife",
    "knife_t": "knife_t",
}

_MODIFIER_ALIASES: dict[str, str] = {
    "headshot": "headshot",
    "hs": "headshot",
    "penetrated": "penetrated",
    "wallbang": "penetrated",
    "thru_smoke": "thru_smoke",
    "thrusmoke": "thru_smoke",
    "smoke": "thru_smoke",
    "noscope": "noscope",
    "attacker_blind": "attacker_blind",
    "attackerblind": "attacker_blind",
    "blind": "attacker_blind",
    "assisted_flash": "assisted_flash",
    "assistedflash": "assisted_flash",
    "flash_assist": "assisted_flash",
}

_KNIFE_TOKENS: tuple[str, ...] = (
    "knife",
    "bayonet",
    "karambit",
    "butterfly",
    "dagger",
    "m9",
    "stiletto",
    "talon",
    "ursus",
    "navaja",
    "skeleton",
    "nomad",
    "paracord",
    "kukri",
    "falchion",
    "bowie",
    "huntsman",
    "flip",
    "gut",
    "survival",
    "classic",
)


def normalize_weapon_key(raw_weapon: str) -> str:
    """Normalize demoparser2 or HUD weapon string into canonical icon filename stem."""
    low = str(raw_weapon or "").strip().lower()
    if low.startswith("weapon_"):
        low = low[7:]
    if low in _ALIASES:
        return _ALIASES[low]
    for tok in _KNIFE_TOKENS:
        if tok in low:
            return "knife_t" if low == "knife_t" else "knife"
    compact = low.replace("-", "").replace("_", "").replace(" ", "")
    for k, v in _ALIASES.items():
        if k.replace("-", "").replace("_", "").replace(" ", "") == compact:
            return v
    return "ak47"


def _load_raw_icon_image(key: str) -> QImage | None:
    """Load and cache the raw 96px transparent white PNG for a canonical key."""
    if key in _RAW_IMAGE_CACHE:
        return _RAW_IMAGE_CACHE[key]
    png_path: Path = resource_path(f"assets/weapon_icons/{key}.png")
    if png_path.is_file():
        img = QImage(str(png_path))
        if not img.isNull():
            img = img.convertToFormat(QImage.Format.Format_ARGB32)
            _RAW_IMAGE_CACHE[key] = img
            return img
    _RAW_IMAGE_CACHE[key] = None
    return None


def _render_tinted_pixmap(key: str, height: int, color_hex: str) -> QPixmap:
    """Scale and tint a cached official PNG at 2x HiDPI."""
    h = max(10, int(height))
    dpr = 2
    img = _load_raw_icon_image(key)
    if img is None:
        img = _load_raw_icon_image("ak47")
    if img is None:
        pm = QPixmap(h * dpr, h * dpr)
        pm.fill(Qt.GlobalColor.transparent)
        pm.setDevicePixelRatio(float(dpr))
        return pm

    scaled = img.scaledToHeight(h * dpr, Qt.TransformationMode.SmoothTransformation)
    col = QColor(color_hex)
    if col.red() != 255 or col.green() != 255 or col.blue() != 255 or col.alpha() != 255:
        tinted = QImage(scaled.size(), QImage.Format.Format_ARGB32)
        tinted.fill(Qt.GlobalColor.transparent)
        p = QPainter(tinted)
        p.drawImage(0, 0, scaled)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        p.fillRect(tinted.rect(), col)
        p.end()
        scaled = tinted

    pm = QPixmap.fromImage(scaled)
    pm.setDevicePixelRatio(float(dpr))
    return pm


def get_weapon_silhouette_pixmap(
    raw_weapon: str,
    height: int = 16,
    color_hex: str = "#EDF0F5",
) -> QPixmap:
    """Return a cached 2x HiDPI official CS2 transparent white weapon QPixmap."""
    key = normalize_weapon_key(raw_weapon)
    h = max(10, int(height))
    cache_key = (key, h, color_hex.upper())
    if cache_key in _WEAPON_CACHE:
        return _WEAPON_CACHE[cache_key]
    pm = _render_tinted_pixmap(key, h, color_hex)
    _WEAPON_CACHE[cache_key] = pm
    return pm


def get_modifier_icon_pixmap(
    modifier_key: str,
    size: int = 14,
    color_hex: str = "#EDF0F5",
) -> QPixmap:
    """Return a cached 2x HiDPI official CS2 killfeed modifier QPixmap."""
    norm = _MODIFIER_ALIASES.get(str(modifier_key or "").strip().lower(), "headshot")
    sz = max(10, int(size))
    cache_key = (norm, sz, color_hex.upper())
    if cache_key in _MODIFIER_CACHE:
        return _MODIFIER_CACHE[cache_key]
    pm = _render_tinted_pixmap(norm, sz, color_hex)
    _MODIFIER_CACHE[cache_key] = pm
    return pm
