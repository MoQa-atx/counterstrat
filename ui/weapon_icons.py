"""Authentic CS2 monochrome white vector silhouettes for Killfeed weapons and modifiers.

Renders crisp 2x HiDPI side-profile QPainterPath silhouettes for CS2 rifles,
snipers, SMGs, shotguns, pistols, knife, Zeus, utility, C4, and all 5 killfeed
modifier glyphs (headshot, wallbang/penetrated, thru_smoke, noscope, flash assist).

Cached per (key, height, color) using a plain dictionary (no functools.lru_cache).
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPainterPath, QPen, QPixmap, QPolygonF

_WEAPON_CACHE: dict[tuple[str, int, str], QPixmap] = {}
_MODIFIER_CACHE: dict[tuple[str, int, str], QPixmap] = {}

_ALIASES: dict[str, str] = {
    "ak47": "ak47",
    "ak-47": "ak47",
    "m4a1_silencer": "m4a1_silencer",
    "m4a1_s": "m4a1_silencer",
    "m4a1-s": "m4a1_silencer",
    "m4a1s": "m4a1_silencer",
    "m4a1": "m4a4",
    "m4a4": "m4a4",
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
    "taser": "taser",
    "zeus": "taser",
    "hegrenade": "hegrenade",
    "he": "hegrenade",
    "inferno": "molotov",
    "molotov": "molotov",
    "incgrenade": "incgrenade",
    "incendiary": "incgrenade",
    "flashbang": "flashbang",
    "flash": "flashbang",
    "smokegrenade": "smokegrenade",
    "smoke": "smokegrenade",
    "c4": "c4",
    "planted_c4": "c4",
}

_COMPACT_WEAPONS: set[str] = {
    "deagle", "usp_silencer", "glock", "hkp2000", "p250", "fiveseven",
    "tec9", "cz75a", "elite", "revolver", "taser",
    "hegrenade", "molotov", "incgrenade", "flashbang", "smokegrenade", "c4",
    "knife", "mac10", "mp9",
}


def normalize_weapon_key(raw_weapon: str) -> str:
    """Normalize demoparser2 or HUD weapon string into canonical silhouette key."""
    low = str(raw_weapon or "").strip().lower()
    if low.startswith("weapon_"):
        low = low[7:]
    if any(k in low for k in ("knife", "bayonet", "karambit", "butterfly", "dagger", "m9", "stiletto", "talon", "ursus", "navaja", "skeleton", "nomad", "paracord", "kukri")):
        return "knife"
    if low in _ALIASES:
        return _ALIASES[low]
    compact = low.replace("-", "").replace("_", "").replace(" ", "")
    for k, v in _ALIASES.items():
        if k.replace("-", "").replace("_", "").replace(" ", "") == compact:
            return v
    return "generic_rifle"


def _poly(pts: list[tuple[float, float]]) -> QPolygonF:
    return QPolygonF([QPointF(x, y) for x, y in pts])


def _draw_weapon_silhouette(painter: QPainter, key: str, w: float, h: float, color: QColor) -> None:
    """Draw side-profile CS2 killfeed silhouette inside logical (w x h) box."""
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QBrush(color))

    # Scale coordinate system onto canonical canvas: 44x18 for rifles, 26x18 for compact
    is_compact = key in _COMPACT_WEAPONS
    cw = 26.0 if is_compact else 44.0
    ch = 18.0
    sx = w / cw
    sy = h / ch
    painter.save()
    painter.scale(sx, sy)

    if key == "ak47":
        # Distinctive curved banana magazine, angled buttstock, gas block & sight post
        painter.drawPolygon(_poly([
            (1.5, 7.2), (10.5, 5.8), (11.5, 9.8), (1.5, 11.4),  # wooden stock
        ]))
        painter.drawPolygon(_poly([
            (10.5, 5.6), (27.5, 5.6), (27.5, 9.6), (11.2, 9.6),  # receiver + handguard
        ]))
        painter.drawRect(QRectF(27.5, 6.2, 13.5, 1.8))  # barrel
        painter.drawRect(QRectF(27.5, 5.1, 7.5, 1.2))   # gas tube
        painter.drawRect(QRectF(38.2, 4.1, 1.3, 2.2))   # front sight post
        painter.drawPolygon(_poly([(13.8, 9.5), (16.5, 9.5), (15.0, 14.8), (12.4, 14.5)]))  # grip
        # Curved AK banana magazine
        mag = QPainterPath()
        mag.moveTo(21.0, 9.5)
        mag.lineTo(24.3, 9.5)
        mag.quadTo(26.0, 13.4, 28.4, 15.8)
        mag.lineTo(25.4, 16.5)
        mag.quadTo(22.6, 13.8, 21.0, 9.5)
        painter.drawPath(mag)

    elif key == "m4a1_silencer":
        # Straight collapsible stock, carry handle, straight mag, long suppressor
        painter.drawPolygon(_poly([(1.0, 6.2), (9.5, 6.2), (9.5, 9.4), (2.2, 11.2), (1.0, 11.2)]))
        painter.drawRect(QRectF(9.5, 6.0, 18.0, 3.6))   # receiver + handguard
        painter.drawRect(QRectF(12.2, 4.4, 6.5, 1.7))   # carry handle
        painter.drawRect(QRectF(27.5, 6.6, 4.5, 1.6))   # barrel
        painter.drawRoundedRect(QRectF(32.0, 5.9, 10.8, 2.9), 0.7, 0.7)  # suppressor
        painter.drawPolygon(_poly([(12.5, 9.5), (15.0, 9.5), (13.6, 14.4), (11.2, 14.1)]))
        painter.drawPolygon(_poly([(19.5, 9.5), (22.3, 9.5), (23.0, 15.2), (20.2, 15.2)]))

    elif key == "m4a4":
        painter.drawPolygon(_poly([(1.2, 5.8), (10.2, 6.0), (10.2, 9.6), (1.2, 11.4)]))
        painter.drawRect(QRectF(10.2, 5.6, 19.5, 3.8))
        painter.drawRect(QRectF(13.0, 4.5, 7.2, 1.3))
        painter.drawRect(QRectF(29.7, 6.4, 11.2, 1.7))
        painter.drawRect(QRectF(36.0, 4.4, 1.4, 2.1))
        painter.drawPolygon(_poly([(13.2, 9.4), (15.8, 9.4), (14.4, 14.5), (12.0, 14.2)]))
        painter.drawPolygon(_poly([(20.8, 9.4), (23.7, 9.4), (24.8, 15.4), (22.0, 15.6)]))

    elif key in ("awp", "ssg08", "scar20", "g3sg1"):
        # Iconic sniper silhouette: thumbhole stock, elevated scope, long barrel, muzzle brake
        painter.drawPolygon(_poly([
            (1.0, 6.8), (11.2, 6.5), (12.0, 10.6), (7.6, 11.4), (1.0, 12.2),
        ]))
        painter.drawRect(QRectF(11.0, 6.5, 14.5, 3.7))  # receiver/chassis
        # Elevated scope + rings
        painter.drawRect(QRectF(14.5, 5.1, 1.5, 1.5))
        painter.drawRect(QRectF(20.2, 5.1, 1.5, 1.5))
        painter.drawRoundedRect(QRectF(12.2, 3.0, 12.4, 2.3), 0.7, 0.7)
        # Long sniper barrel + muzzle brake
        b_h = 1.6 if key == "awp" else 1.3
        painter.drawRect(QRectF(25.5, 6.9, 14.2, b_h))
        painter.drawRect(QRectF(39.2, 6.3, 3.4, 2.7))
        # Box mag + pistol grip
        painter.drawPolygon(_poly([(13.0, 10.0), (15.4, 10.0), (14.4, 14.4), (12.2, 14.2)]))
        if key in ("awp", "scar20", "g3sg1"):
            painter.drawRect(QRectF(18.5, 10.0, 3.8, 4.0 if key == "awp" else 5.0))

    elif key in ("famas", "aug", "sg556"):
        # Bullpup / scoped rifle silhouette
        painter.drawPolygon(_poly([(2.0, 6.0), (26.5, 6.0), (26.5, 10.2), (2.0, 10.8)]))
        if key == "famas":
            painter.drawPolygon(_poly([(9.0, 6.0), (11.2, 3.6), (24.5, 3.6), (26.0, 6.0)]))
            painter.drawRect(QRectF(7.2, 10.2, 3.2, 4.8))  # rear bullpup mag
        else:
            painter.drawRoundedRect(QRectF(13.0, 3.4, 9.8, 2.1), 0.6, 0.6)
            painter.drawPolygon(_poly([(19.8, 10.0), (22.6, 10.0), (23.8, 15.2), (21.0, 15.4)]))
        painter.drawRect(QRectF(26.5, 6.8, 13.5, 1.8))
        painter.drawPolygon(_poly([(15.0, 10.0), (17.5, 10.0), (16.4, 14.8), (14.0, 14.6)]))

    elif key in ("galilar", "ump45", "mp7", "mp5sd", "p90", "bizon"):
        if key == "p90":
            painter.drawRoundedRect(QRectF(4.0, 5.8, 28.0, 5.2), 1.5, 1.5)
            painter.drawRect(QRectF(11.0, 4.4, 17.0, 1.4))
            painter.drawRect(QRectF(32.0, 7.0, 5.5, 1.8))
            painter.drawPolygon(_poly([(15.0, 10.8), (18.0, 10.8), (16.8, 15.2), (14.2, 15.0)]))
        else:
            painter.drawPolygon(_poly([(2.5, 6.4), (11.0, 6.4), (11.0, 9.5), (2.5, 10.8)]))
            painter.drawRect(QRectF(11.0, 5.8, 17.5, 4.0))
            painter.drawRect(QRectF(28.5, 6.5, 10.5, 2.1 if key == "mp5sd" else 1.6))
            painter.drawPolygon(_poly([(13.8, 9.7), (16.4, 9.7), (15.2, 14.6), (12.8, 14.3)]))
            if key == "bizon":
                painter.drawRoundedRect(QRectF(20.0, 9.7, 11.5, 2.6), 1.0, 1.0)
            else:
                painter.drawPolygon(_poly([(21.0, 9.7), (23.6, 9.7), (24.8, 15.5), (22.2, 15.7)]))

    elif key in ("xm1014", "nova", "mag7", "sawedoff", "negev", "m249"):
        painter.drawPolygon(_poly([(1.5, 7.4), (11.0, 6.2), (11.4, 9.6), (1.5, 11.8)]))
        painter.drawRect(QRectF(11.0, 5.8, 17.0, 3.8))
        painter.drawRect(QRectF(28.0, 6.2, 13.0, 1.6))
        painter.drawRect(QRectF(28.0, 8.2, 9.5, 1.3))
        if key in ("negev", "m249"):
            painter.drawRect(QRectF(17.5, 9.6, 6.8, 5.2))  # ammo box
            painter.drawPolygon(_poly([(12.5, 9.5), (15.0, 9.5), (13.8, 14.6), (11.6, 14.4)]))
        elif key == "mag7":
            painter.drawRect(QRectF(14.5, 9.6, 3.5, 5.2))

    elif key in ("mp9", "mac10"):
        # Compact SMG (26x18)
        painter.drawRect(QRectF(4.0, 4.8, 15.0, 4.6))
        painter.drawRect(QRectF(19.0, 5.8, 5.2, 1.7))
        painter.drawPolygon(_poly([(7.0, 9.4), (10.0, 9.4), (9.2, 15.6), (6.4, 15.4)]))
        if key == "mp9":
            painter.drawPolygon(_poly([(14.0, 9.4), (16.6, 9.4), (17.2, 15.2), (14.6, 15.2)]))

    elif key in ("deagle", "usp_silencer", "glock", "hkp2000", "p250", "fiveseven", "tec9", "cz75a", "elite", "revolver", "taser"):
        # Compact sidearm / Zeus (26x18)
        if key == "usp_silencer":
            painter.drawRect(QRectF(3.0, 4.6, 12.2, 3.6))
            painter.drawRoundedRect(QRectF(15.2, 5.1, 8.8, 2.5), 0.6, 0.6)
            painter.drawPolygon(_poly([(4.4, 8.2), (8.2, 8.2), (6.6, 14.8), (3.0, 14.4)]))
        elif key == "deagle":
            painter.drawPolygon(_poly([(3.0, 4.2), (21.5, 4.2), (21.5, 7.6), (13.5, 8.4), (3.0, 8.4)]))
            painter.drawPolygon(_poly([(4.4, 8.2), (8.6, 8.2), (6.6, 15.4), (2.8, 15.0)]))
        elif key == "revolver":
            painter.drawRect(QRectF(9.5, 4.4, 13.0, 2.8))
            painter.drawRoundedRect(QRectF(7.8, 6.2, 5.2, 3.6), 1.0, 1.0)
            painter.drawPolygon(_poly([(4.8, 8.2), (8.2, 8.2), (6.0, 15.0), (3.0, 14.4)]))
        elif key == "elite":
            # Dual silhouettes staggered
            painter.drawRect(QRectF(2.5, 3.4, 13.0, 3.0))
            painter.drawPolygon(_poly([(3.5, 6.4), (6.5, 6.4), (5.2, 11.4), (2.4, 11.0)]))
            painter.drawRect(QRectF(10.0, 7.6, 13.0, 3.0))
            painter.drawPolygon(_poly([(11.0, 10.6), (14.0, 10.6), (12.7, 15.6), (9.9, 15.2)]))
        elif key == "taser":
            painter.drawPolygon(_poly([(4.5, 4.8), (18.0, 4.8), (20.5, 6.8), (18.0, 9.0), (4.5, 9.0)]))
            painter.drawPolygon(_poly([(6.0, 9.0), (9.8, 9.0), (8.0, 15.2), (4.6, 14.8)]))
        else:
            slide_len = 16.5 if key == "tec9" else 15.0
            painter.drawRect(QRectF(4.2, 4.6, slide_len, 3.8))
            painter.drawPolygon(_poly([(5.6, 8.4), (9.4, 8.4), (7.6, 15.0), (4.0, 14.6)]))
            if key in ("tec9", "cz75a"):
                painter.drawPolygon(_poly([(13.8, 8.4), (16.4, 8.4), (17.2, 15.2), (14.8, 15.2)]))

    elif key == "knife":
        # Crisp tactical combat knife (26x18)
        painter.drawRoundedRect(QRectF(2.5, 7.4, 7.2, 3.2), 1.0, 1.0)
        painter.drawRect(QRectF(9.4, 6.2, 1.8, 5.6))
        painter.drawPolygon(_poly([
            (11.2, 7.0), (23.8, 7.2), (21.5, 10.2), (11.2, 10.6),
        ]))

    elif key == "hegrenade":
        painter.drawEllipse(QPointF(13.0, 10.8), 4.8, 5.4)
        painter.drawRect(QRectF(10.8, 3.8, 4.4, 2.2))
        painter.setPen(QPen(color, 1.3))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawLine(QPointF(15.0, 4.8), QPointF(18.5, 8.6))
        painter.drawEllipse(QPointF(9.2, 5.2), 1.6, 1.6)

    elif key in ("molotov", "incgrenade"):
        # Bottle + flame silhouette
        painter.drawRoundedRect(QRectF(9.2, 8.2, 7.6, 8.2), 2.2, 2.2)
        painter.drawRect(QRectF(11.5, 5.2, 3.0, 3.6))
        flame = QPainterPath()
        flame.moveTo(13.0, 1.4)
        flame.cubicTo(15.6, 3.2, 15.4, 5.4, 13.0, 5.8)
        flame.cubicTo(10.6, 5.4, 10.4, 3.2, 13.0, 1.4)
        painter.drawPath(flame)

    elif key == "flashbang":
        painter.drawRoundedRect(QRectF(9.6, 5.2, 6.8, 10.8), 1.6, 1.6)
        painter.drawRect(QRectF(11.2, 3.2, 3.6, 2.0))
        painter.setPen(QPen(QColor("#0F1219"), 1.6))
        painter.drawLine(QPointF(9.6, 10.6), QPointF(16.4, 10.6))

    elif key == "smokegrenade":
        painter.drawRoundedRect(QRectF(9.4, 5.2, 7.2, 11.2), 1.2, 1.2)
        painter.drawRect(QRectF(11.0, 3.0, 4.0, 2.2))
        painter.setPen(QPen(color, 1.3))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawLine(QPointF(15.0, 3.8), QPointF(18.0, 7.2))

    elif key == "c4":
        painter.drawRoundedRect(QRectF(5.0, 4.6, 16.0, 9.6), 1.6, 1.6)
        painter.setPen(QPen(QColor("#0F1219"), 1.4))
        painter.drawLine(QPointF(9.5, 4.6), QPointF(9.5, 14.2))
        painter.drawLine(QPointF(16.5, 4.6), QPointF(16.5, 14.2))

    else:
        # Clean generic rifle silhouette fallback
        painter.drawPolygon(_poly([(1.5, 6.4), (10.5, 6.2), (10.5, 9.8), (1.5, 11.4)]))
        painter.drawRect(QRectF(10.5, 5.8, 19.0, 3.8))
        painter.drawRect(QRectF(29.5, 6.5, 11.5, 1.7))
        painter.drawPolygon(_poly([(13.5, 9.6), (16.0, 9.6), (14.6, 14.6), (12.2, 14.3)]))
        painter.drawPolygon(_poly([(21.0, 9.6), (23.8, 9.6), (24.6, 15.0), (21.8, 15.0)]))

    painter.restore()


def get_weapon_silhouette_pixmap(
    weapon_name: str,
    height: int = 16,
    color_hex: str = "#EDF0F5",
) -> QPixmap:
    """Return cached 2x HiDPI side-profile CS2 killfeed weapon QPixmap."""
    key = normalize_weapon_key(weapon_name)
    h = max(12, int(height))
    cache_key = (key, h, color_hex)
    cached = _WEAPON_CACHE.get(cache_key)
    if cached is not None:
        return cached

    is_compact = key in _COMPACT_WEAPONS
    w = int(round(h * (1.45 if is_compact else 2.45)))
    dpr = 2
    pm = QPixmap(w * dpr, h * dpr)
    pm.fill(Qt.GlobalColor.transparent)
    pm.setDevicePixelRatio(float(dpr))

    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    _draw_weapon_silhouette(painter, key, float(w), float(h), QColor(color_hex))
    painter.end()

    _WEAPON_CACHE[cache_key] = pm
    return pm


def get_modifier_icon_pixmap(
    modifier: str,
    size: int = 15,
    color_hex: str = "#EDF0F5",
) -> QPixmap:
    """Return cached 2x HiDPI white vector QPixmap for CS2 killfeed modifiers.

    Supported modifiers: ``headshot``, ``penetrated``, ``thru_smoke``,
    ``noscope``, ``assisted_flash``, ``attacker_blind``.
    """
    key = str(modifier or "").strip().lower()
    sz = max(12, int(size))
    cache_key = (key, sz, color_hex)
    cached = _MODIFIER_CACHE.get(cache_key)
    if cached is not None:
        return cached

    dpr = 2
    pm = QPixmap(sz * dpr, sz * dpr)
    pm.fill(Qt.GlobalColor.transparent)
    pm.setDevicePixelRatio(float(dpr))

    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    s = float(sz)
    painter.scale(s / 18.0, s / 18.0)

    col = QColor(color_hex)
    pen = QPen(col, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    if key == "headshot":
        # Authentic CS2 headshot: target crosshair circle over stylized head silhouette
        painter.setBrush(QBrush(QColor(col.red(), col.green(), col.blue(), 45)))
        painter.drawEllipse(QPointF(9.0, 9.0), 5.0, 5.0)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawLine(QPointF(9.0, 1.8), QPointF(9.0, 5.2))
        painter.drawLine(QPointF(9.0, 12.8), QPointF(9.0, 16.2))
        painter.drawLine(QPointF(1.8, 9.0), QPointF(5.2, 9.0))
        painter.drawLine(QPointF(12.8, 9.0), QPointF(16.2, 9.0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(col))
        painter.drawEllipse(QPointF(9.0, 9.0), 1.6, 1.6)

    elif key == "penetrated":
        # Wallbang: solid vertical wall block pierced by bullet arrow
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(col))
        painter.drawRect(QRectF(7.4, 2.5, 3.2, 4.6))
        painter.drawRect(QRectF(7.4, 10.9, 3.2, 4.6))
        painter.setPen(QPen(col, 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(2.0, 9.0), QPointF(15.6, 9.0))
        painter.drawLine(QPointF(12.4, 6.2), QPointF(15.8, 9.0))
        painter.drawLine(QPointF(12.4, 11.8), QPointF(15.8, 9.0))

    elif key == "thru_smoke":
        # Smoke cloud outline pierced by horizontal dashed bullet trajectory
        cloud = QPainterPath()
        cloud.addEllipse(QPointF(6.5, 10.5), 3.4, 3.2)
        cloud.addEllipse(QPointF(11.6, 10.4), 3.3, 3.1)
        cloud.addEllipse(QPointF(9.0, 7.2), 3.6, 3.3)
        painter.setBrush(QBrush(QColor(col.red(), col.green(), col.blue(), 40)))
        painter.drawPath(cloud)
        painter.setPen(QPen(col, 1.6))
        painter.drawLine(QPointF(1.8, 9.0), QPointF(16.2, 9.0))

    elif key == "noscope":
        # Scope crosshair with diagonal slash
        painter.drawEllipse(QPointF(9.0, 9.0), 5.6, 5.6)
        painter.drawLine(QPointF(9.0, 3.4), QPointF(9.0, 14.6))
        painter.drawLine(QPointF(3.4, 9.0), QPointF(14.6, 9.0))
        painter.setPen(QPen(col, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(2.5, 15.5), QPointF(15.5, 2.5))

    elif key in ("assisted_flash", "attacker_blind"):
        # Crisp 8-ray CS2 flash starburst
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(col))
        painter.drawEllipse(QPointF(9.0, 9.0), 2.5, 2.5)
        painter.setPen(QPen(col, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for deg in range(0, 360, 45):
            rad = math.radians(deg)
            r_in = 4.0
            r_out = 7.4 if deg % 90 == 0 else 6.0
            painter.drawLine(
                QPointF(9.0 + math.cos(rad) * r_in, 9.0 + math.sin(rad) * r_in),
                QPointF(9.0 + math.cos(rad) * r_out, 9.0 + math.sin(rad) * r_out),
            )

    painter.end()
    _MODIFIER_CACHE[cache_key] = pm
    return pm
