"""Procedural monochrome vector icon factory for CS2 StratLab.

Draws crisp 18x18 / 20x20 antialiased Qt vector icons via QPainterPath
with clean 1.5px strokes (zero text emojis, zero external icon dependencies).
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap


_DEFAULT_COLOR = "#DCE2EC"
_ACTIVE_COLOR = "#4C8BF5"
_ICON_CACHE: dict[tuple[str, str, int], QIcon] = {}


def clear_icon_cache() -> None:
    """Clear the cached vector icon table."""
    _ICON_CACHE.clear()


def _draw_icon_geometry(painter: QPainter, name: str, size: int, color: QColor) -> None:
    """Draw normalized vector geometry in a 20x20 logical coordinate grid."""
    scale = size / 20.0
    painter.scale(scale, scale)

    pen = QPen(color, 1.55, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    if name == "play":
        path = QPainterPath()
        path.moveTo(6.5, 4.5)
        path.lineTo(15.5, 10.0)
        path.lineTo(6.5, 15.5)
        path.closeSubpath()
        painter.setBrush(color)
        painter.drawPath(path)

    elif name == "pause":
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(QRectF(5.5, 4.5, 3.0, 11.0), 0.8, 0.8)
        painter.drawRoundedRect(QRectF(11.5, 4.5, 3.0, 11.0), 0.8, 0.8)

    elif name == "step_back":
        painter.drawLine(QPointF(5.0, 5.0), QPointF(5.0, 15.0))
        path = QPainterPath()
        path.moveTo(14.5, 5.2)
        path.lineTo(7.8, 10.0)
        path.lineTo(14.5, 14.8)
        path.closeSubpath()
        painter.drawPath(path)

    elif name == "step_forward":
        painter.drawLine(QPointF(15.0, 5.0), QPointF(15.0, 15.0))
        path = QPainterPath()
        path.moveTo(5.5, 5.2)
        path.lineTo(12.2, 10.0)
        path.lineTo(5.5, 14.8)
        path.closeSubpath()
        painter.drawPath(path)

    elif name == "speed":
        path = QPainterPath()
        path.moveTo(4.0, 6.0)
        path.lineTo(9.5, 10.0)
        path.lineTo(4.0, 14.0)
        path.moveTo(10.5, 6.0)
        path.lineTo(16.0, 10.0)
        path.lineTo(10.5, 14.0)
        painter.drawPath(path)

    elif name == "folder":
        path = QPainterPath()
        path.moveTo(3.0, 6.0)
        path.lineTo(3.0, 15.0)
        path.lineTo(17.0, 15.0)
        path.lineTo(17.0, 7.5)
        path.lineTo(10.0, 7.5)
        path.lineTo(8.3, 5.2)
        path.lineTo(3.0, 5.2)
        path.closeSubpath()
        painter.drawPath(path)

    elif name == "home":
        path = QPainterPath()
        path.moveTo(3.2, 9.8)
        path.lineTo(10.0, 3.8)
        path.lineTo(16.8, 9.8)
        path.moveTo(5.2, 8.6)
        path.lineTo(5.2, 16.0)
        path.lineTo(14.8, 16.0)
        path.lineTo(14.8, 8.6)
        painter.drawPath(path)

    elif name == "send_board":
        painter.drawRoundedRect(QRectF(3.0, 4.0, 14.0, 11.5), 1.6, 1.6)
        path = QPainterPath()
        path.moveTo(6.5, 12.2)
        path.lineTo(13.2, 7.2)
        path.moveTo(9.8, 7.0)
        path.lineTo(13.4, 7.0)
        path.lineTo(13.2, 10.5)
        painter.drawPath(path)

    elif name == "fullscreen":
        path = QPainterPath()
        path.moveTo(3.5, 7.5)
        path.lineTo(3.5, 3.5)
        path.lineTo(7.5, 3.5)
        path.moveTo(12.5, 3.5)
        path.lineTo(16.5, 3.5)
        path.lineTo(16.5, 7.5)
        path.moveTo(16.5, 12.5)
        path.lineTo(16.5, 16.5)
        path.lineTo(12.5, 16.5)
        path.moveTo(7.5, 16.5)
        path.lineTo(3.5, 16.5)
        path.lineTo(3.5, 12.5)
        painter.drawPath(path)

    elif name == "layers":
        path = QPainterPath()
        path.moveTo(10.0, 3.8)
        path.lineTo(16.8, 7.3)
        path.lineTo(10.0, 10.8)
        path.lineTo(3.2, 7.3)
        path.closeSubpath()
        path.moveTo(3.2, 10.6)
        path.lineTo(10.0, 14.1)
        path.lineTo(16.8, 10.6)
        path.moveTo(3.2, 13.6)
        path.lineTo(10.0, 17.0)
        path.lineTo(16.8, 13.6)
        painter.drawPath(path)

    elif name == "sidebar":
        painter.drawRoundedRect(QRectF(3.0, 4.0, 14.0, 12.0), 1.5, 1.5)
        painter.drawLine(QPointF(12.5, 4.0), QPointF(12.5, 16.0))

    elif name == "select":
        path = QPainterPath()
        path.moveTo(5.2, 3.5)
        path.lineTo(5.2, 15.5)
        path.lineTo(8.8, 12.2)
        path.lineTo(11.4, 16.5)
        path.lineTo(13.1, 15.5)
        path.lineTo(10.6, 11.4)
        path.lineTo(15.0, 11.0)
        path.closeSubpath()
        painter.drawPath(path)

    elif name == "pen":
        path = QPainterPath()
        path.moveTo(4.0, 16.0)
        path.lineTo(5.5, 11.8)
        path.lineTo(13.2, 4.1)
        path.lineTo(15.9, 6.8)
        path.lineTo(8.2, 14.5)
        path.closeSubpath()
        painter.drawPath(path)

    elif name == "arrow":
        path = QPainterPath()
        path.moveTo(4.2, 15.8)
        path.lineTo(15.5, 4.5)
        path.moveTo(9.2, 4.5)
        path.lineTo(15.5, 4.5)
        path.lineTo(15.5, 10.8)
        painter.drawPath(path)

    elif name == "line":
        painter.drawLine(QPointF(4.2, 15.8), QPointF(15.8, 4.2))
        painter.setBrush(color)
        painter.drawEllipse(QPointF(4.2, 15.8), 1.2, 1.2)
        painter.drawEllipse(QPointF(15.8, 4.2), 1.2, 1.2)

    elif name == "smoke":
        # CS2 M18 cylindrical smoke canister with cap, spoon lever, pin ring, and smoke curl
        painter.drawRoundedRect(QRectF(6.5, 6.2, 6.8, 10.6), 1.2, 1.2)
        painter.drawLine(QPointF(6.6, 9.2), QPointF(13.2, 9.2))
        painter.drawRect(QRectF(8.3, 4.0, 3.2, 2.2))
        painter.drawLine(QPointF(11.5, 4.6), QPointF(14.8, 7.6))
        painter.drawEllipse(QPointF(6.4, 5.1), 1.3, 1.3)
        curl = QPainterPath()
        curl.moveTo(10.0, 3.8)
        curl.cubicTo(9.0, 2.2, 12.2, 2.2, 11.4, 1.1)
        painter.drawPath(curl)

    elif name == "molotov":
        # Recognizable Molotov glass bottle with neck, wick, and stylized flame tip
        bottle = QPainterPath()
        bottle.moveTo(8.5, 6.6)
        bottle.lineTo(11.5, 6.6)
        bottle.lineTo(11.5, 8.6)
        bottle.cubicTo(13.8, 9.6, 14.0, 11.2, 14.0, 15.4)
        bottle.cubicTo(14.0, 16.8, 6.0, 16.8, 6.0, 15.4)
        bottle.cubicTo(6.0, 11.2, 6.2, 9.6, 8.5, 8.6)
        bottle.closeSubpath()
        painter.drawPath(bottle)
        painter.drawLine(QPointF(6.4, 12.8), QPointF(13.6, 12.8))
        flame = QPainterPath()
        flame.moveTo(10.0, 1.8)
        flame.cubicTo(12.6, 3.6, 12.4, 5.8, 10.0, 6.4)
        flame.cubicTo(7.6, 5.8, 7.4, 3.6, 10.0, 1.8)
        painter.setBrush(QBrush(color))
        painter.drawPath(flame)

    elif name == "flash":
        # CS2 M84 stun canister with central band + crisp 4-point stun spark
        painter.drawRoundedRect(QRectF(6.6, 6.2, 6.6, 10.4), 1.4, 1.4)
        painter.drawRect(QRectF(8.3, 4.1, 3.2, 2.1))
        painter.drawLine(QPointF(6.6, 10.2), QPointF(13.2, 10.2))
        painter.drawLine(QPointF(6.6, 12.6), QPointF(13.2, 12.6))
        # Crisp 4-point flash spark on upper-right
        painter.drawLine(QPointF(15.6, 2.6), QPointF(15.6, 6.8))
        painter.drawLine(QPointF(13.5, 4.7), QPointF(17.7, 4.7))

    elif name == "he":
        # Classic ribbed frag grenade body with top fuse, spoon lever, and pull ring
        painter.drawEllipse(QPointF(9.6, 11.8), 4.8, 5.0)
        painter.drawLine(QPointF(5.2, 10.6), QPointF(14.0, 10.6))
        painter.drawLine(QPointF(5.2, 13.0), QPointF(14.0, 13.0))
        painter.drawLine(QPointF(9.6, 7.0), QPointF(9.6, 16.6))
        painter.drawRect(QRectF(8.0, 4.4, 3.2, 2.2))
        painter.drawLine(QPointF(11.2, 5.0), QPointF(15.4, 8.8))
        painter.drawEllipse(QPointF(6.2, 5.6), 1.4, 1.4)

    elif name == "callouts":
        # Map location pin + tag lines for Callouts Overlay toggle
        pin = QPainterPath()
        pin.moveTo(10.0, 16.6)
        pin.cubicTo(5.6, 12.4, 5.2, 9.2, 5.2, 7.6)
        pin.arcTo(QRectF(5.2, 3.2, 9.6, 9.2), 180.0, -180.0)
        pin.cubicTo(14.8, 9.2, 14.4, 12.4, 10.0, 16.6)
        painter.drawPath(pin)
        painter.drawEllipse(QPointF(10.0, 7.8), 1.9, 1.9)

    elif name == "c4":
        painter.drawRoundedRect(QRectF(3.8, 5.5, 12.4, 9.0), 1.6, 1.6)
        painter.drawLine(QPointF(7.2, 5.5), QPointF(7.2, 14.5))
        painter.drawLine(QPointF(12.8, 5.5), QPointF(12.8, 14.5))
        painter.setBrush(color)
        painter.drawEllipse(QPointF(10.0, 10.0), 1.4, 1.4)

    elif name == "add_t" or name == "add_ct":
        painter.drawEllipse(QPointF(8.2, 6.8), 2.8, 2.8)
        path = QPainterPath()
        path.moveTo(3.5, 15.8)
        path.cubicTo(4.0, 11.8, 12.4, 11.8, 12.9, 15.8)
        painter.drawPath(path)
        # Plus glyph
        painter.drawLine(QPointF(14.8, 7.2), QPointF(14.8, 12.2))
        painter.drawLine(QPointF(12.3, 9.7), QPointF(17.3, 9.7))

    elif name == "text":
        painter.drawLine(QPointF(4.5, 5.0), QPointF(15.5, 5.0))
        painter.drawLine(QPointF(10.0, 5.0), QPointF(10.0, 15.5))
        painter.drawLine(QPointF(7.5, 15.5), QPointF(12.5, 15.5))

    elif name == "eraser":
        path = QPainterPath()
        path.moveTo(4.0, 12.5)
        path.lineTo(10.5, 5.0)
        path.lineTo(16.2, 10.0)
        path.lineTo(11.0, 15.8)
        path.lineTo(6.8, 15.8)
        path.closeSubpath()
        painter.drawPath(path)
        painter.drawLine(QPointF(4.0, 15.8), QPointF(16.5, 15.8))

    elif name == "undo":
        path = QPainterPath()
        path.moveTo(7.5, 5.5)
        path.lineTo(4.0, 8.8)
        path.lineTo(7.5, 12.0)
        path.moveTo(4.2, 8.8)
        path.lineTo(12.5, 8.8)
        path.cubicTo(16.2, 8.8, 16.2, 15.0, 12.0, 15.0)
        path.lineTo(8.5, 15.0)
        painter.drawPath(path)

    elif name == "redo":
        path = QPainterPath()
        path.moveTo(12.5, 5.5)
        path.lineTo(16.0, 8.8)
        path.lineTo(12.5, 12.0)
        path.moveTo(15.8, 8.8)
        path.lineTo(7.5, 8.8)
        path.cubicTo(3.8, 8.8, 3.8, 15.0, 8.0, 15.0)
        path.lineTo(11.5, 15.0)
        painter.drawPath(path)

    elif name == "trash":
        painter.drawLine(QPointF(4.5, 6.2), QPointF(15.5, 6.2))
        painter.drawLine(QPointF(8.0, 4.0), QPointF(12.0, 4.0))
        painter.drawRoundedRect(QRectF(6.0, 6.2, 8.0, 9.8), 1.0, 1.0)
        painter.drawLine(QPointF(8.6, 8.8), QPointF(8.6, 13.5))
        painter.drawLine(QPointF(11.4, 8.8), QPointF(11.4, 13.5))

    elif name == "clear":
        painter.drawLine(QPointF(5.0, 5.0), QPointF(15.0, 15.0))
        painter.drawLine(QPointF(15.0, 5.0), QPointF(5.0, 15.0))

    elif name == "save":
        path = QPainterPath()
        path.moveTo(4.0, 4.0)
        path.lineTo(13.8, 4.0)
        path.lineTo(16.0, 6.2)
        path.lineTo(16.0, 16.0)
        path.lineTo(4.0, 16.0)
        path.closeSubpath()
        painter.drawPath(path)
        painter.drawRect(QRectF(7.0, 4.0, 5.5, 4.0))
        painter.drawRect(QRectF(6.5, 11.2, 7.0, 4.8))

    elif name == "keyboard":
        painter.drawRoundedRect(QRectF(2.8, 5.2, 14.4, 9.6), 1.6, 1.6)
        for kx in (5.5, 8.5, 11.5, 14.5):
            painter.drawPoint(QPointF(kx, 8.5))
        painter.drawLine(QPointF(6.5, 12.0), QPointF(13.5, 12.0))

    elif name == "sound":
        path = QPainterPath()
        path.moveTo(4.0, 8.0)
        path.lineTo(7.2, 8.0)
        path.lineTo(10.8, 5.0)
        path.lineTo(10.8, 15.0)
        path.lineTo(7.2, 12.0)
        path.lineTo(4.0, 12.0)
        path.closeSubpath()
        painter.drawPath(path)
        painter.drawArc(QRectF(10.0, 6.8, 4.5, 6.4), -50 * 16, 100 * 16)
        painter.drawArc(QRectF(11.0, 4.6, 6.2, 10.8), -50 * 16, 100 * 16)

    elif name == "heatmap":
        painter.drawEllipse(QPointF(10.0, 10.0), 6.2, 6.2)
        painter.drawEllipse(QPointF(10.0, 10.0), 3.6, 3.6)
        painter.setBrush(color)
        painter.drawEllipse(QPointF(10.0, 10.0), 1.3, 1.3)

    elif name == "ai":
        painter.drawEllipse(QPointF(10.0, 4.8), 1.8, 1.8)
        painter.drawEllipse(QPointF(5.2, 14.2), 1.8, 1.8)
        painter.drawEllipse(QPointF(14.8, 14.2), 1.8, 1.8)
        painter.drawLine(QPointF(9.2, 6.4), QPointF(6.0, 12.6))
        painter.drawLine(QPointF(10.8, 6.4), QPointF(14.0, 12.6))
        painter.drawLine(QPointF(7.0, 14.2), QPointF(13.0, 14.2))

    elif name == "graph":
        painter.drawEllipse(QPointF(5.0, 6.0), 1.7, 1.7)
        painter.drawEllipse(QPointF(15.0, 5.5), 1.7, 1.7)
        painter.drawEllipse(QPointF(10.0, 14.8), 1.7, 1.7)
        painter.drawLine(QPointF(6.7, 5.9), QPointF(13.3, 5.6))
        painter.drawLine(QPointF(5.8, 7.5), QPointF(9.1, 13.3))
        painter.drawLine(QPointF(14.1, 7.0), QPointF(10.9, 13.3))

    elif name == "scoreboard":
        painter.drawRoundedRect(QRectF(3.2, 4.2, 13.6, 11.6), 1.5, 1.5)
        painter.drawLine(QPointF(3.2, 8.0), QPointF(16.8, 8.0))
        painter.drawLine(QPointF(3.2, 11.8), QPointF(16.8, 11.8))
        painter.drawLine(QPointF(10.0, 4.2), QPointF(10.0, 15.8))

    elif name == "warning":
        path = QPainterPath()
        path.moveTo(10.0, 3.8)
        path.lineTo(16.5, 15.4)
        path.lineTo(3.5, 15.4)
        path.closeSubpath()
        painter.drawPath(path)
        painter.drawLine(QPointF(10.0, 8.2), QPointF(10.0, 11.6))
        painter.drawPoint(QPointF(10.0, 13.6))

    elif name == "plus":
        painter.drawLine(QPointF(10.0, 4.5), QPointF(10.0, 15.5))
        painter.drawLine(QPointF(4.5, 10.0), QPointF(15.5, 10.0))

    else:
        painter.drawEllipse(QPointF(10.0, 10.0), 5.0, 5.0)


def make_vector_icon(name: str, color: str = _DEFAULT_COLOR, size: int = 18) -> QIcon:
    """Return a cached crisp monochrome procedural QIcon."""
    key = (name, color, size)
    cached = _ICON_CACHE.get(key)
    if cached is not None:
        return cached

    # Render at 2x resolution for crisp HiDPI edges
    px_size = size * 2
    pm = QPixmap(px_size, px_size)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    _draw_icon_geometry(painter, name, px_size, QColor(color))
    painter.end()
    pm.setDevicePixelRatio(2.0)

    icon = QIcon(pm)
    _ICON_CACHE[key] = icon
    return icon


def make_toggle_icon(name: str, normal_color: str = _DEFAULT_COLOR, active_color: str = _ACTIVE_COLOR, size: int = 18) -> QIcon:
    """Return a dual-state QIcon (normal monochrome + subtle steel-blue checked state)."""
    key = (f"toggle:{name}", f"{normal_color}|{active_color}", size)
    cached = _ICON_CACHE.get(key)
    if cached is not None:
        return cached

    icon = QIcon()
    for state, col_hex in ((QIcon.State.Off, normal_color), (QIcon.State.On, active_color)):
        px_size = size * 2
        pm = QPixmap(px_size, px_size)
        pm.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        _draw_icon_geometry(painter, name, px_size, QColor(col_hex))
        painter.end()
        pm.setDevicePixelRatio(2.0)
        icon.addPixmap(pm, QIcon.Mode.Normal, state)
    _ICON_CACHE[key] = icon
    return icon


_GRENADE_BADGE_CACHE: dict[tuple[str, int], QPixmap] = {}


def make_grenade_badge_pixmap(grenade_type: str, size: int = 20) -> QPixmap:
    """Return a cached dark circular radar badge containing the crisp grenade vector icon."""
    gtype = str(grenade_type or "smoke").strip().lower()
    if gtype in ("incendiary", "incgrenade", "inferno"):
        gtype = "molotov"
    elif gtype in ("flashbang",):
        gtype = "flash"
    elif gtype in ("hegrenade",):
        gtype = "he"
    elif gtype in ("smokegrenade",):
        gtype = "smoke"

    sz = max(14, int(size))
    cache_key = (gtype, sz)
    cached = _GRENADE_BADGE_CACHE.get(cache_key)
    if cached is not None:
        return cached

    palette = {
        "smoke": ("#DCE2EC", "#9BA7B8"),
        "flash": ("#F2D879", "#D4BA5E"),
        "molotov": ("#E57A3C", "#D46528"),
        "he": ("#E05555", "#C94444"),
        "decoy": ("#6EB2E8", "#5390D9"),
    }
    fg_hex, ring_hex = palette.get(gtype, ("#DCE2EC", "#9BA7B8"))
    icon_name = gtype if gtype in ("smoke", "flash", "molotov", "he") else "smoke"

    dpr = 2
    px = sz * dpr
    pm = QPixmap(px, px)
    pm.fill(Qt.GlobalColor.transparent)
    pm.setDevicePixelRatio(float(dpr))

    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    half = sz * 0.5
    painter.setBrush(QBrush(QColor(15, 18, 25, 232)))
    painter.setPen(QPen(QColor(ring_hex), 1.35))
    painter.drawEllipse(QPointF(half, half), half - 1.2, half - 1.2)

    inner = sz * 0.72
    off = (sz - inner) * 0.5
    painter.save()
    painter.translate(off, off)
    _draw_icon_geometry(painter, icon_name, inner, QColor(fg_hex))
    painter.restore()
    painter.end()

    _GRENADE_BADGE_CACHE[cache_key] = pm
    return pm
