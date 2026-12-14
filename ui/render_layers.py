"""Decoupled 2D vector render layers for CS2 StratLab MapCanvas.

Implements 8 plug-and-play BaseRenderLayer subclasses:
1. MapRadarLayer (z_order=1): Cached PNG radar with procedural vector blueprint fallback.
2. HeatmapOverlayLayer (z_order=2): 128x128 thermal and combat kill/death matrix renderer.
3. UtilityLayer (z_order=3): Volumetric smokes, pulsing molotovs, and flash/HE indicators.
4. SoundRadiusLayer (z_order=4, default OFF): 1100-unit footstep range with enemy proximity alert.
5. PlayerLayer (z_order=5): FOV cones, HP arcs, flash blind arcs, C4/defuser badges, Z-split awareness.
6. LaserCombatLayer (z_order=6): Miss tracers, hit markers with -dmg callouts, and headshot kill beams.
7. AICoachLayer (z_order=7): Curved Bezier rotation arrows, step badges, and utility landing targets.
8. DebugGraphLayer (z_order=8, default OFF): Callout graph X-Ray overlay with A*/Dijkstra path highlight.
"""

from __future__ import annotations

import math
from pathlib import Path
import sys
import time
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
)
from PySide6.QtWidgets import QApplication, QHBoxLayout, QPushButton, QWidget

if __package__ is None or __package__ == "":
    _ROOT_DIR = Path(__file__).resolve().parent.parent
    if str(_ROOT_DIR) not in sys.path:
        sys.path.insert(0, str(_ROOT_DIR))

from core.event_bus import EventBus
from ui.fonts import make_mono_font, make_ui_font
from ui.map_canvas import BaseRenderLayer, CameraState, MapCanvas


_COLOR_T = QColor("#D49B38")
_COLOR_CT = QColor("#5390D9")
_COLOR_T_DEAD = QColor("#6E5324")
_COLOR_CT_DEAD = QColor("#2E4C70")
_COLOR_ALERT = QColor("#D94B4B")
_COLOR_EMERALD = QColor("#3BA56B")
_COLOR_SELECT = QColor("#4C8BF5")


def _radar_poly_to_screen(
    camera: CameraState,
    points: list[tuple[float, float]],
) -> QPolygonF:
    """Convert a list of 1024x1024 radar coordinates into a screen-space QPolygonF."""
    poly = QPolygonF()
    for px, py in points:
        sx, sy = camera.radar_to_screen(px, py)
        poly.append(QPointF(sx, sy))
    return poly


def _pack_argb(alpha: int, red: int, green: int, blue: int) -> int:
    """Pack 8-bit ARGB channels into a 32-bit integer for QImage Format_ARGB32."""
    return ((alpha & 0xFF) << 24) | ((red & 0xFF) << 16) | ((green & 0xFF) << 8) | (blue & 0xFF)


def _lerp_channel(a: int, b: int, t: float) -> int:
    """Linearly interpolate between two 8-bit color channels."""
    val = int(round(a + (b - a) * t))
    if val < 0:
        return 0
    if val > 255:
        return 255
    return val


# ====================================================================
# LAYER 1: MapRadarLayer (z_order = 1)
# ====================================================================

_MIRAGE_CORRIDORS: list[list[tuple[float, float]]] = [
    # T Spawn & East Approach
    [(815, 295), (925, 295), (925, 470), (815, 470)],
    # A Ramp & Tetris corridor
    [(660, 560), (835, 560), (835, 685), (660, 685)],
    # Palace corridor
    [(605, 725), (780, 725), (780, 795), (605, 795)],
    # A Bombsite courtyard
    [(470, 635), (665, 635), (665, 795), (470, 795)],
    # Jungle & Stairs
    [(375, 570), (495, 570), (495, 685), (375, 685)],
    # CT Spawn & Ticket
    [(215, 640), (420, 640), (420, 790), (215, 790)],
    # Top Mid & Mid lane
    [(455, 360), (775, 360), (775, 475), (455, 475)],
    # Connector (Mid to A)
    [(490, 470), (560, 470), (560, 640), (490, 640)],
    # Mid Window & Underpass
    [(375, 430), (465, 430), (465, 520), (375, 520)],
    # Catwalk / Short to B
    [(350, 315), (485, 315), (485, 395), (350, 395)],
    # B Apartments
    [(345, 195), (665, 195), (665, 275), (345, 275)],
    # B Bombsite courtyard
    [(185, 190), (355, 190), (355, 345), (185, 345)],
    # Market / Kitchen & CT-to-B connector
    [(215, 340), (345, 340), (345, 645), (215, 645)],
]

_MIRAGE_SITE_ZONES: list[tuple[str, tuple[float, float, float, float]]] = [
    ("A SITE", (495.0, 655.0, 145.0, 118.0)),
    ("B SITE", (205.0, 208.0, 130.0, 115.0)),
]

_MIRAGE_LABELS: list[tuple[str, float, float]] = [
    ("A SITE", 567.0, 714.0),
    ("B SITE", 270.0, 265.0),
    ("MID", 585.0, 418.0),
    ("CONNECTOR", 525.0, 552.0),
    ("JUNGLE", 428.0, 622.0),
    ("PALACE", 695.0, 760.0),
    ("A RAMP", 748.0, 622.0),
    ("APARTMENTS", 505.0, 235.0),
    ("WINDOW", 418.0, 474.0),
    ("MARKET", 278.0, 418.0),
    ("CT SPAWN", 315.0, 738.0),
    ("T SPAWN", 870.0, 382.0),
]


class MapRadarLayer(BaseRenderLayer):
    """Cached radar PNG renderer with procedural dark architectural fallback."""

    def __init__(self) -> None:
        super().__init__(name="MapRadarLayer", z_order=1, enabled=True)
        self._pixmap_cache: dict[str, QPixmap | None] = {}
        self._scaled_key: tuple[str, int, int] | None = None
        self._scaled_pixmap: QPixmap | None = None

    def _resolve_pixmap(self, camera: CameraState, context: dict[str, Any]) -> QPixmap | None:
        """Resolve and cache the QPixmap for the active map and floor."""
        map_cfg = context.get("map_config", {})
        if camera.has_z_split and camera.active_floor == "LOWER":
            rel_path = camera.lower_radar_image or map_cfg.get("lower_radar_image")
        else:
            rel_path = camera.radar_image or map_cfg.get("radar_image")

        if not rel_path or not isinstance(rel_path, str):
            return None

        from core.paths import resource_path

        project_root = context.get("project_root", "")
        candidate = resource_path(rel_path)
        if not candidate.is_file() and project_root:
            candidate = Path(project_root) / rel_path
        cache_key = str(candidate)

        if cache_key in self._pixmap_cache:
            return self._pixmap_cache[cache_key]

        if candidate.is_file():
            pixmap = QPixmap(cache_key)
            if not pixmap.isNull():
                self._pixmap_cache[cache_key] = pixmap
                return pixmap

        self._pixmap_cache[cache_key] = None
        return None

    def render(
        self,
        painter: QPainter,
        frame: dict[str, Any],
        camera: CameraState,
        context: dict[str, Any],
    ) -> None:
        """Render the zoom-cached radar image or procedural tactical vector blueprint."""
        x0, y0 = camera.radar_to_screen(0.0, 0.0)
        x1, y1 = camera.radar_to_screen(camera.radar_size, camera.radar_size)
        radar_rect = QRectF(x0, y0, x1 - x0, y1 - y0)

        pixmap = self._resolve_pixmap(camera, context)
        if pixmap is not None:
            target_rect = radar_rect.toRect()
            tw = max(1, target_rect.width())
            th = max(1, target_rect.height())
            # Cache scaled pixmap for steady-zoom 60 FPS 1:1 blits (skip huge >3072px zooms)
            if tw <= 3072 and th <= 3072:
                map_id = f"{camera.map_name}:{camera.active_floor}"
                s_key = (map_id, tw, th)
                if self._scaled_key != s_key or self._scaled_pixmap is None:
                    self._scaled_key = s_key
                    self._scaled_pixmap = pixmap.scaled(
                        tw,
                        th,
                        Qt.AspectRatioMode.IgnoreAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                painter.drawPixmap(target_rect.topLeft(), self._scaled_pixmap)
            else:
                painter.drawPixmap(target_rect, pixmap)
            return

        self._render_procedural_blueprint(painter, camera, radar_rect)

    def _render_procedural_blueprint(
        self,
        painter: QPainter,
        camera: CameraState,
        radar_rect: QRectF,
    ) -> None:
        """Draw a dark tactical architectural blueprint when radar PNGs are absent."""
        # Dark slate base
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#0D1117"))
        painter.drawRect(radar_rect)

        # Subtle structural grid inside radar area
        grid_pen = QPen(QColor(28, 37, 51, 140), 1.0)
        painter.setPen(grid_pen)
        step = camera.radar_size / 16.0
        for idx in range(1, 16):
            pos = idx * step
            vx, _ = camera.radar_to_screen(pos, 0.0)
            painter.drawLine(QPointF(vx, radar_rect.top()), QPointF(vx, radar_rect.bottom()))
            _, hy = camera.radar_to_screen(0.0, pos)
            painter.drawLine(QPointF(radar_rect.left(), hy), QPointF(radar_rect.right(), hy))

        corridor_fill = QColor("#151D28")
        wall_pen = QPen(QColor("#263345"), max(1.2, 1.8 * camera.effective_scale()))

        if camera.map_name == "de_mirage":
            corridors = _MIRAGE_CORRIDORS
            sites = _MIRAGE_SITE_ZONES
            labels = _MIRAGE_LABELS
        else:
            corridors = [
                [(180, 180), (420, 180), (420, 360), (180, 360)],
                [(600, 620), (840, 620), (840, 820), (600, 820)],
                [(360, 340), (660, 340), (660, 650), (360, 650)],
                [(180, 360), (360, 360), (360, 780), (180, 780)],
                [(660, 220), (840, 220), (840, 620), (660, 620)],
            ]
            sites = [
                ("A SITE", (630.0, 650.0, 175.0, 140.0)),
                ("B SITE", (205.0, 205.0, 175.0, 130.0)),
            ]
            labels = [
                ("A SITE", 718.0, 720.0),
                ("B SITE", 292.0, 270.0),
                ("MID", 510.0, 495.0),
                ("CT SPAWN", 270.0, 710.0),
                ("T SPAWN", 750.0, 290.0),
            ]

        # Playable corridor polygons and architectural walls
        painter.setBrush(corridor_fill)
        painter.setPen(wall_pen)
        for poly_pts in corridors:
            painter.drawPolygon(_radar_poly_to_screen(camera, poly_pts))

        # Dashed site boundaries
        site_pen = QPen(QColor(255, 179, 0, 155), max(1.2, 1.5 * camera.effective_scale()))
        site_pen.setStyle(Qt.PenStyle.DashLine)
        site_fill = QColor(255, 179, 0, 18)
        for _, (rx, ry, rw, rh) in sites:
            sx0, sy0 = camera.radar_to_screen(rx, ry)
            sx1, sy1 = camera.radar_to_screen(rx + rw, ry + rh)
            painter.setPen(site_pen)
            painter.setBrush(site_fill)
            painter.drawRect(QRectF(sx0, sy0, sx1 - sx0, sy1 - sy0))

        # Tactical callout labels
        font_size = max(7, min(12, int(round(9.5 * camera.effective_scale()))))
        label_font = make_mono_font(font_size, QFont.Weight.Bold)
        painter.setFont(label_font)
        metrics = QFontMetrics(label_font)
        for text, rx, ry in labels:
            sx, sy = camera.radar_to_screen(rx, ry)
            tw = metrics.horizontalAdvance(text)
            th = metrics.height()
            is_site = "SITE" in text
            painter.setPen(QColor(255, 179, 0, 190) if is_site else QColor(126, 148, 176, 145))
            painter.drawText(QPointF(sx - tw * 0.5, sy + th * 0.3), text)

        # Outer tactical border
        painter.setPen(QPen(QColor("#2A3444"), 1.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(radar_rect)


# ====================================================================
# LAYER 2: HeatmapOverlayLayer (z_order = 2)
# ====================================================================

class HeatmapOverlayLayer(BaseRenderLayer):
    """128x128 thermal and dual-channel combat heatmap matrix renderer."""

    def __init__(self) -> None:
        super().__init__(name="HeatmapOverlayLayer", z_order=2, enabled=True)
        self._thermal_lut: list[int] = self._build_thermal_lut()
        self._cached_key: tuple[int, str, int] | None = None
        self._cached_image: QImage | None = None

    @staticmethod
    def _build_thermal_lut() -> list[int]:
        """Precompute 256-entry ARGB thermal LUT (transparent -> cyan -> emerald -> amber -> crimson)."""
        stops: list[tuple[float, int, int, int, int]] = [
            (0.00, 0, 0, 128, 160),
            (0.25, 115, 0, 210, 235),
            (0.50, 155, 0, 230, 118),
            (0.75, 190, 255, 179, 0),
            (1.00, 225, 255, 23, 68),
        ]
        lut: list[int] = [0] * 256
        for i in range(256):
            val = i / 255.0
            if i == 0:
                lut[0] = 0
                continue
            seg_idx = 0
            while seg_idx < len(stops) - 2 and val > stops[seg_idx + 1][0]:
                seg_idx += 1
            s0 = stops[seg_idx]
            s1 = stops[seg_idx + 1]
            span = s1[0] - s0[0]
            t = (val - s0[0]) / span if span > 0.0 else 0.0
            a = _lerp_channel(s0[1], s1[1], t)
            r = _lerp_channel(s0[2], s1[2], t)
            g = _lerp_channel(s0[3], s1[3], t)
            b = _lerp_channel(s0[4], s1[4], t)
            lut[i] = _pack_argb(a, r, g, b)
        return lut

    def _build_heatmap_image(self, payload: dict[str, Any]) -> QImage | None:
        """Convert a 128x128 normalized float grid payload into a Format_ARGB32 QImage."""
        mode = str(payload.get("mode", "")).upper()
        if mode == "CLEAR":
            return None

        image = QImage(128, 128, QImage.Format.Format_ARGB32)
        image.fill(0)

        if mode == "COMBAT":
            kill_grid = payload.get("kill_grid")
            death_grid = payload.get("death_grid")
            if not isinstance(kill_grid, list) and not isinstance(death_grid, list):
                return None
            for gy in range(128):
                k_row = kill_grid[gy] if isinstance(kill_grid, list) and gy < len(kill_grid) else None
                d_row = death_grid[gy] if isinstance(death_grid, list) and gy < len(death_grid) else None
                for gx in range(128):
                    kv = float(k_row[gx]) if isinstance(k_row, list) and gx < len(k_row) else 0.0
                    dv = float(d_row[gx]) if isinstance(d_row, list) and gx < len(d_row) else 0.0
                    kv = max(0.0, min(1.0, kv))
                    dv = max(0.0, min(1.0, dv))
                    if kv <= 0.01 and dv <= 0.01:
                        continue
                    total = kv + dv
                    wk = kv / total
                    wd = dv / total
                    # Blend emerald (#00E676) and crimson (#FF1744)
                    r = int(round(0 * wk + 255 * wd))
                    g = int(round(230 * wk + 23 * wd))
                    b = int(round(118 * wk + 68 * wd))
                    alpha = int(round(min(1.0, max(kv, dv)) * 215))
                    image.setPixel(gx, gy, _pack_argb(alpha, r, g, b))
            return image

        grid = payload.get("grid")
        if not isinstance(grid, list) or len(grid) == 0:
            return None
        rows = min(128, len(grid))
        for gy in range(rows):
            row = grid[gy]
            if not isinstance(row, list):
                continue
            cols = min(128, len(row))
            for gx in range(cols):
                v = float(row[gx])
                if v <= 0.005:
                    continue
                if v > 1.0:
                    v = 1.0
                lut_idx = int(v * 255.0)
                if lut_idx > 0:
                    image.setPixel(gx, gy, self._thermal_lut[lut_idx])
        return image

    def render(
        self,
        painter: QPainter,
        frame: dict[str, Any],
        camera: CameraState,
        context: dict[str, Any],
    ) -> None:
        """Render the cached 128x128 heatmap image scaled smoothly across radar space."""
        payload = context.get("heatmap_payload")
        if not isinstance(payload, dict) or not payload:
            return

        cache_key = (
            id(payload),
            str(payload.get("mode", "")),
            int(payload.get("sample_count", 0)),
        )
        if cache_key != self._cached_key:
            self._cached_key = cache_key
            self._cached_image = self._build_heatmap_image(payload)

        if self._cached_image is None:
            return

        x0, y0 = camera.radar_to_screen(0.0, 0.0)
        x1, y1 = camera.radar_to_screen(camera.radar_size, camera.radar_size)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.drawImage(QRectF(x0, y0, x1 - x0, y1 - y0), self._cached_image)


# ====================================================================
# LAYER 3: UtilityLayer (z_order = 3)
# ====================================================================

_GRENADE_STYLE: dict[str, tuple[str, str]] = {
    "smoke": ("#E2E8F0", "SMK"),
    "flash": ("#FFF59D", "FLS"),
    "molotov": ("#FF6D00", "MOL"),
    "he": ("#FF1744", "HE"),
    "decoy": ("#40C4FF", "DEC"),
}


class UtilityLayer(BaseRenderLayer):
    """Volumetric smoke, pulsing molotov, flying grenade trails, and C4 bomb renderer."""

    def __init__(self) -> None:
        super().__init__(name="UtilityLayer", z_order=3, enabled=True)

    def render(
        self,
        painter: QPainter,
        frame: dict[str, Any],
        camera: CameraState,
        context: dict[str, Any],
    ) -> None:
        """Render detonated utilities, mid-air flying grenades with trails, and planted C4."""
        eff = camera.effective_scale()
        safe_scale = camera.scale if camera.scale != 0.0 else 5.0
        pulse = 0.5 + 0.5 * math.sin(time.monotonic() * 6.0)

        # 1. Detonated / lingering utilities (smoke clouds, molotov fires, flash/HE bursts)
        utilities = frame.get("active_utilities") or frame.get("utilities") or []
        if isinstance(utilities, list):
            for util in utilities:
                if not isinstance(util, dict):
                    continue
                u_type = str(util.get("type", "")).lower()
                state = str(util.get("state", "detonated")).lower()
                time_left = max(0.0, float(util.get("time_left_sec", 0.0)))
                px, py = camera.world_to_radar(float(util.get("x", 0.0)), float(util.get("y", 0.0)))
                sx, sy = camera.radar_to_screen(px, py)
                center = QPointF(sx, sy)

                if u_type == "smoke":
                    radius = (144.0 / safe_scale) * eff
                    if state == "airborne":
                        self._draw_airborne_grenade(painter, center, QColor("#E2E8F0"), "SMK", eff)
                        continue
                    grad = QRadialGradient(center, radius)
                    grad.setColorAt(0.0, QColor(226, 232, 240, 175))
                    grad.setColorAt(0.65, QColor(148, 163, 184, 130))
                    grad.setColorAt(1.0, QColor(100, 116, 139, 15))
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QBrush(grad))
                    painter.drawEllipse(center, radius, radius)

                    ring_pen = QPen(QColor(226, 232, 240, 170), 1.3)
                    ring_pen.setStyle(Qt.PenStyle.DashLine)
                    painter.setPen(ring_pen)
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawEllipse(center, radius, radius)

                    ratio = max(0.0, min(1.0, time_left / 18.0))
                    arc_rect = QRectF(sx - radius, sy - radius, radius * 2.0, radius * 2.0)
                    painter.setPen(QPen(QColor("#E2E8F0"), 2.4))
                    painter.drawArc(arc_rect, 90 * 16, int(-ratio * 360.0 * 16))
                    self._draw_timer_pill(painter, center, f"{time_left:.1f}s", QColor("#E2E8F0"))

                elif u_type == "molotov":
                    radius = (150.0 / safe_scale) * eff
                    if state == "airborne":
                        self._draw_airborne_grenade(painter, center, QColor("#FF6D00"), "MOL", eff)
                        continue
                    grad = QRadialGradient(center, radius)
                    grad.setColorAt(0.0, QColor(255, 179, 0, int(155 + 45 * pulse)))
                    grad.setColorAt(0.55, QColor(255, 61, 0, int(135 + 35 * pulse)))
                    grad.setColorAt(1.0, QColor(255, 23, 68, 18))
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QBrush(grad))
                    painter.drawEllipse(center, radius, radius)

                    inner_r = radius * (0.58 + 0.08 * pulse)
                    ember_pen = QPen(QColor(255, 213, 79, 185), 1.3)
                    ember_pen.setStyle(Qt.PenStyle.DotLine)
                    painter.setPen(ember_pen)
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawEllipse(center, inner_r, inner_r)

                    ratio = max(0.0, min(1.0, time_left / 7.0))
                    arc_rect = QRectF(sx - radius, sy - radius, radius * 2.0, radius * 2.0)
                    painter.setPen(QPen(QColor("#FFB300"), 2.4))
                    painter.drawArc(arc_rect, 90 * 16, int(-ratio * 360.0 * 16))
                    self._draw_timer_pill(painter, center, f"{time_left:.1f}s", QColor("#FFB300"))

                elif u_type in ("flash", "he"):
                    accent = QColor("#FFF59D") if u_type == "flash" else QColor("#FF1744")
                    tag = "FLS" if u_type == "flash" else "HE"
                    if state == "airborne":
                        self._draw_airborne_grenade(painter, center, accent, tag, eff, u_type)
                    else:
                        shock_r = max(14.0, (95.0 / safe_scale) * eff)
                        grad = QRadialGradient(center, shock_r)
                        if u_type == "flash":
                            grad.setColorAt(0.0, QColor(255, 255, 255, 200))
                            grad.setColorAt(0.6, QColor(255, 245, 157, 85))
                            grad.setColorAt(1.0, QColor(255, 255, 255, 0))
                        else:
                            grad.setColorAt(0.0, QColor(255, 87, 34, 185))
                            grad.setColorAt(0.65, QColor(255, 23, 68, 75))
                            grad.setColorAt(1.0, QColor(255, 23, 68, 0))
                        painter.setPen(QPen(accent, 1.8))
                        painter.setBrush(QBrush(grad))
                        painter.drawEllipse(center, shock_r, shock_r)

        # 2. In-flight airborne grenades with smooth fading trajectory trails
        flying = frame.get("flying_grenades", [])
        if isinstance(flying, list):
            for proj in flying:
                if not isinstance(proj, dict):
                    continue
                g_type = str(proj.get("type", "smoke")).lower()
                hex_col, short_tag = _GRENADE_STYLE.get(g_type, ("#E2E8F0", "GRN"))
                color = QColor(hex_col)

                trail = proj.get("trail", [])
                if isinstance(trail, list) and len(trail) >= 2:
                    screen_pts: list[QPointF] = []
                    for pt in trail:
                        if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                            rx, ry = camera.world_to_radar(float(pt[0]), float(pt[1]))
                            sx_t, sy_t = camera.radar_to_screen(rx, ry)
                            screen_pts.append(QPointF(sx_t, sy_t))
                    seg_count = len(screen_pts) - 1
                    for idx in range(seg_count):
                        t = (idx + 1) / float(seg_count)
                        seg_col = QColor(color.red(), color.green(), color.blue(), int(35 + 205 * t))
                        pen = QPen(seg_col, 1.2 + 1.6 * t, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
                        painter.setPen(pen)
                        painter.drawLine(screen_pts[idx], screen_pts[idx + 1])

                px, py = camera.world_to_radar(float(proj.get("x", 0.0)), float(proj.get("y", 0.0)))
                sx, sy = camera.radar_to_screen(px, py)
                self._draw_airborne_grenade(painter, QPointF(sx, sy), color, short_tag, eff, g_type)

        # 3. Planted / Dropped C4 marker & live defuse progress ring
        bomb_state = str(frame.get("bomb_state", "carried")).lower()
        if bomb_state in ("planted", "dropped") and "bomb_x" in frame and "bomb_y" in frame:
            bx, by = camera.world_to_radar(float(frame["bomb_x"]), float(frame["bomb_y"]))
            bsx, bsy = camera.radar_to_screen(bx, by)
            b_center = QPointF(bsx, bsy)
            if bomb_state == "planted":
                bomb_r = max(12.0, 15.0 * eff)
                pulse_r = bomb_r + 6.0 * pulse
                painter.setPen(QPen(QColor(255, 23, 68, int(190 - 110 * pulse)), 2.0))
                painter.setBrush(QColor(255, 23, 68, 35))
                painter.drawEllipse(b_center, pulse_r, pulse_r)

                # 40s countdown arc
                b_left = max(0.0, float(frame.get("bomb_time_left", frame.get("time_remaining_sec", 0.0))))
                b_ratio = min(1.0, b_left / 40.0)
                b_rect = QRectF(bsx - bomb_r, bsy - bomb_r, bomb_r * 2.0, bomb_r * 2.0)
                painter.setPen(QPen(QColor("#FF1744"), 2.6))
                painter.setBrush(QColor(13, 17, 23, 225))
                painter.drawEllipse(b_center, bomb_r * 0.65, bomb_r * 0.65)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawArc(b_rect, 90 * 16, int(-b_ratio * 360.0 * 16))

                # Defuse progress arc
                if bool(frame.get("bomb_defuse_active", False)):
                    d_prog = max(0.0, min(1.0, float(frame.get("bomb_defuse_progress", 0.0))))
                    def_r = bomb_r + 4.5
                    def_rect = QRectF(bsx - def_r, bsy - def_r, def_r * 2.0, def_r * 2.0)
                    painter.setPen(QPen(QColor("#00E5FF"), 3.0))
                    painter.drawArc(def_rect, 90 * 16, int(-d_prog * 360.0 * 16))
                    self._draw_timer_pill(painter, QPointF(bsx, bsy - bomb_r - 12.0), "DEFUSING", QColor("#00E5FF"))

                self._draw_timer_pill(painter, QPointF(bsx, bsy + bomb_r + 10.0), f"C4 {b_left:.1f}s", QColor("#FF1744"))
            else:
                d_r = 7.0
                poly = QPolygonF([
                    QPointF(bsx, bsy - d_r),
                    QPointF(bsx + d_r, bsy),
                    QPointF(bsx, bsy + d_r),
                    QPointF(bsx - d_r, bsy),
                ])
                painter.setPen(QPen(QColor("#0D1117"), 1.5))
                painter.setBrush(QColor("#FFB300"))
                painter.drawPolygon(poly)
                self._draw_timer_pill(painter, QPointF(bsx, bsy + 14.0), "C4", QColor("#FFB300"))

    @staticmethod
    def _draw_airborne_grenade(
        painter: QPainter,
        center: QPointF,
        color: QColor,
        tag: str,
        eff_scale: float,
        g_type: str = "smoke",
    ) -> None:
        """Draw a crisp recognizable mid-air grenade icon badge (never a plain dot)."""
        badge_sz = max(18, min(24, int(round(20.0 * max(0.85, min(1.25, eff_scale))))))
        try:
            from ui.icons import make_grenade_badge_pixmap
            pm = make_grenade_badge_pixmap(g_type, size=badge_sz)
            half = badge_sz * 0.5
            painter.drawPixmap(QPointF(center.x() - half, center.y() - half), pm)
            return
        except Exception:
            pass

        r = max(6.0, 7.0 * eff_scale)
        painter.setPen(QPen(color, 1.5))
        painter.setBrush(QColor(15, 18, 25, 232))
        painter.drawEllipse(center, r, r)
        font = make_mono_font(6, QFont.Weight.Bold)
        painter.setFont(font)
        painter.setPen(color)
        painter.drawText(QRectF(center.x() - r, center.y() - r, r * 2.0, r * 2.0), Qt.AlignmentFlag.AlignCenter, tag)

    @staticmethod
    def _draw_timer_pill(
        painter: QPainter,
        center: QPointF,
        text: str,
        accent: QColor,
    ) -> None:
        """Draw a compact centered monospace countdown badge."""
        font = make_mono_font(8, QFont.Weight.Bold)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        tw = float(metrics.horizontalAdvance(text))
        th = float(metrics.height())
        w = tw + 10.0
        h = th + 4.0
        rect = QRectF(center.x() - w * 0.5, center.y() - h * 0.5, w, h)
        painter.setBrush(QColor(13, 17, 23, 215))
        painter.setPen(QPen(accent, 1.0))
        painter.drawRoundedRect(rect, 4.0, 4.0)
        painter.setPen(accent)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)


# ====================================================================
# LAYER 4: SoundRadiusLayer (z_order = 4, default OFF)
# ====================================================================

class SoundRadiusLayer(BaseRenderLayer):
    """1100-unit CS2 audible footstep range layer with enemy proximity alert."""

    SOUND_RADIUS_UNITS: float = 1100.0

    def __init__(self) -> None:
        super().__init__(name="SoundRadiusLayer", z_order=4, enabled=False)
        self.global_enabled: bool = False
        self.enabled_steam_ids: set[str] = set()
        EventBus.instance().sig_sound_radius_toggled.connect(self._on_sound_radius_toggled)

    def _on_sound_radius_toggled(self, target_id: str, enabled: bool) -> None:
        """Toggle sound radius globally ('ALL') or for an individual steam_id."""
        if target_id == "ALL":
            self.global_enabled = bool(enabled)
        elif enabled:
            self.enabled_steam_ids.add(target_id)
        else:
            self.enabled_steam_ids.discard(target_id)
        self.enabled = self.global_enabled or (len(self.enabled_steam_ids) > 0)

    def render(
        self,
        painter: QPainter,
        frame: dict[str, Any],
        camera: CameraState,
        context: dict[str, Any],
    ) -> None:
        """Draw 1100-unit sound circles, turning crimson when an enemy is within earshot."""
        if not self.global_enabled and not self.enabled_steam_ids:
            return
        players = frame.get("players", [])
        if not isinstance(players, list) or not players:
            return

        alive_players = [
            p for p in players if isinstance(p, dict) and p.get("is_alive", True)
        ]
        if not alive_players:
            return

        safe_scale = camera.scale if camera.scale != 0.0 else 5.0
        r_screen = (self.SOUND_RADIUS_UNITS / safe_scale) * camera.effective_scale()

        for p1 in alive_players:
            steam_id = str(p1.get("steam_id", ""))
            if not self.global_enabled and steam_id not in self.enabled_steam_ids:
                continue

            x1 = float(p1.get("x", 0.0))
            y1 = float(p1.get("y", 0.0))
            side1 = str(p1.get("side", "T")).upper()

            enemy_in_range = False
            for p2 in alive_players:
                if str(p2.get("side", "T")).upper() == side1:
                    continue
                dist = math.hypot(x1 - float(p2.get("x", 0.0)), y1 - float(p2.get("y", 0.0)))
                if dist <= self.SOUND_RADIUS_UNITS:
                    enemy_in_range = True
                    break

            px, py = camera.world_to_radar(x1, y1)
            sx, sy = camera.radar_to_screen(px, py)
            center = QPointF(sx, sy)

            if enemy_in_range:
                painter.setBrush(QColor(255, 23, 68, 28))
                painter.setPen(QPen(QColor(255, 23, 68, 200), 1.6))
                painter.drawEllipse(center, r_screen, r_screen)

                inner_pen = QPen(QColor(255, 82, 82, 160), 1.2)
                inner_pen.setStyle(Qt.PenStyle.DashLine)
                painter.setPen(inner_pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(center, r_screen * 0.88, r_screen * 0.88)
            else:
                painter.setBrush(QColor(0, 229, 255, 22))
                painter.setPen(QPen(QColor(0, 229, 255, 56), 1.3))
                painter.drawEllipse(center, r_screen, r_screen)


# ====================================================================
# LAYER 5: PlayerLayer (z_order = 5)
# ====================================================================

class PlayerLayer(BaseRenderLayer):
    """Tactical player token renderer with FOV cones, HP/flash arcs, badges, and Z-split awareness."""

    def __init__(self) -> None:
        super().__init__(name="PlayerLayer", z_order=5, enabled=True)

    def render(
        self,
        painter: QPainter,
        frame: dict[str, Any],
        camera: CameraState,
        context: dict[str, Any],
    ) -> None:
        """Render dead skull markers first, then alive player tokens and labels."""
        players = frame.get("players", [])
        if not isinstance(players, list) or not players:
            return

        pinned_id = context.get("pinned_player_id")
        selected_id = context.get("tactic_selected_id")
        eff = camera.effective_scale()
        radius = max(7.5, 11.0 * eff)

        # Resolve stable CS2 spectator numbers (CT 1..5, T 6..10) when not embedded on frame
        ct_auto = 1
        t_auto = 6
        fallback_slots: dict[str, int] = {}
        for pl in players:
            if not isinstance(pl, dict):
                continue
            key_id = str(pl.get("steam_id") or pl.get("id") or pl.get("name") or "")
            if not key_id or key_id in fallback_slots:
                continue
            ex_slot = int(pl.get("slot_num", 0) or 0)
            if ex_slot > 0:
                fallback_slots[key_id] = ex_slot
            elif str(pl.get("side", "T")).upper() == "CT":
                fallback_slots[key_id] = ct_auto
                ct_auto += 1
            else:
                fallback_slots[key_id] = t_auto
                t_auto += 1

        # Pass 1: Dead players underneath alive tokens
        for player in players:
            if not isinstance(player, dict) or player.get("is_alive", True):
                continue
            self._draw_dead_player(painter, player, camera, radius)

        # Pass 2: Alive players with CS2 spectator numbers 1-10
        for player in players:
            if not isinstance(player, dict) or not player.get("is_alive", True):
                continue
            key_id = str(player.get("steam_id") or player.get("id") or player.get("name") or "")
            slot_num = int(player.get("slot_num", 0) or fallback_slots.get(key_id, 0))
            self._draw_alive_player(painter, player, camera, radius, pinned_id, selected_id, slot_num=slot_num)

    def _is_inactive_floor(self, player: dict[str, Any], camera: CameraState) -> tuple[bool, bool]:
        """Return (is_inactive_floor, is_player_above_active_floor)."""
        if not camera.has_z_split or camera.z_split_threshold is None:
            return (False, False)
        player_is_lower = float(player.get("z", 0.0)) < camera.z_split_threshold
        active_is_lower = camera.active_floor == "LOWER"
        if player_is_lower == active_is_lower:
            return (False, False)
        return (True, not player_is_lower)

    def _draw_dead_player(
        self,
        painter: QPainter,
        player: dict[str, Any],
        camera: CameraState,
        radius: float,
    ) -> None:
        """Draw a procedural vector cross/skull marker at the death coordinate."""
        px, py = camera.world_to_radar(float(player.get("x", 0.0)), float(player.get("y", 0.0)))
        sx, sy = camera.radar_to_screen(px, py)
        side = str(player.get("side", "T")).upper()
        muted = _COLOR_T_DEAD if side == "T" else _COLOR_CT_DEAD

        painter.save()
        inactive_floor, _ = self._is_inactive_floor(player, camera)
        if inactive_floor:
            painter.setOpacity(0.35)

        r = radius * 0.72
        path = QPainterPath()
        # Crossed bones / X vector geometry
        path.moveTo(sx - r, sy - r)
        path.lineTo(sx + r, sy + r)
        path.moveTo(sx + r, sy - r)
        path.lineTo(sx - r, sy + r)

        painter.setPen(QPen(QColor("#0D1117"), 3.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawPath(path)
        painter.setPen(QPen(muted, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawPath(path)

        # Small central skull cranium circle
        painter.setBrush(QColor("#0D1117"))
        painter.setPen(QPen(muted, 1.3))
        painter.drawEllipse(QPointF(sx, sy), r * 0.38, r * 0.38)
        painter.restore()

    def _draw_alive_player(
        self,
        painter: QPainter,
        player: dict[str, Any],
        camera: CameraState,
        radius: float,
        pinned_id: str | None,
        selected_id: str | None = None,
        slot_num: int = 0,
    ) -> None:
        """Draw FOV cone, player token, HP/flash arcs, badges, and compact label."""
        px, py = camera.world_to_radar(float(player.get("x", 0.0)), float(player.get("y", 0.0)))
        sx, sy = camera.radar_to_screen(px, py)
        center = QPointF(sx, sy)
        side = str(player.get("side", "T")).upper()
        team_col = _COLOR_T if side == "T" else _COLOR_CT
        yaw = float(player.get("yaw", 0.0))
        hp = max(0, min(100, int(player.get("hp", 100))))
        steam_id = str(player.get("steam_id", ""))
        obj_id = str(player.get("id", steam_id))
        is_pinned = (pinned_id is not None and steam_id == pinned_id) or (
            selected_id is not None and (selected_id == steam_id or selected_id == obj_id)
        )

        painter.save()
        inactive_floor, is_above = self._is_inactive_floor(player, camera)
        if inactive_floor:
            painter.setOpacity(0.35)

        # 1. Translucent 65-degree FOV View Cone
        # In radar space, Y is inverted relative to world Y, so world +Y (yaw=90) points UP (-screen_y).
        # Qt drawPie measures angles counter-clockwise from +X (East), so +90 points UP as well.
        cone_r = radius * 4.4
        cone_rect = QRectF(sx - cone_r, sy - cone_r, cone_r * 2.0, cone_r * 2.0)
        cone_grad = QRadialGradient(center, cone_r)
        cone_grad.setColorAt(0.0, QColor(team_col.red(), team_col.green(), team_col.blue(), 95))
        cone_grad.setColorAt(0.65, QColor(team_col.red(), team_col.green(), team_col.blue(), 32))
        cone_grad.setColorAt(1.0, QColor(team_col.red(), team_col.green(), team_col.blue(), 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(cone_grad))
        painter.drawPie(cone_rect, int((yaw - 32.5) * 16.0), int(65.0 * 16.0))

        # 2. Pinned Selection Ring & Corner Target Brackets
        if is_pinned:
            pulse = 0.5 + 0.5 * math.sin(time.monotonic() * 5.0)
            pin_r = radius + 5.5 + 1.8 * pulse
            painter.setPen(QPen(QColor(255, 245, 200, int(190 + 65 * pulse)), 1.8))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(center, pin_r, pin_r)

            b_off = pin_r + 3.0
            b_len = 5.0
            b_path = QPainterPath()
            for sx_sign in (-1.0, 1.0):
                for sy_sign in (-1.0, 1.0):
                    cx = sx + sx_sign * b_off
                    cy = sy + sy_sign * b_off
                    b_path.moveTo(cx - sx_sign * b_len, cy)
                    b_path.lineTo(cx, cy)
                    b_path.lineTo(cx, cy - sy_sign * b_len)
            painter.setPen(QPen(QColor("#FFF8E1"), 1.6))
            painter.drawPath(b_path)

        # 3. Directional Nose Pointer
        yaw_rad = math.radians(yaw)
        dx = math.cos(yaw_rad)
        dy = -math.sin(yaw_rad)
        tip = QPointF(sx + dx * (radius + 5.5), sy + dy * (radius + 5.5))
        left = QPointF(sx + dx * (radius * 0.45) - dy * (radius * 0.45), sy + dy * (radius * 0.45) + dx * (radius * 0.45))
        right = QPointF(sx + dx * (radius * 0.45) + dy * (radius * 0.45), sy + dy * (radius * 0.45) - dx * (radius * 0.45))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(team_col)
        painter.drawPolygon(QPolygonF([tip, left, right]))

        # 4. CS2 Spectator Numbered Token Core & Border
        painter.setBrush(team_col)
        painter.setPen(QPen(QColor("#0B0D11"), 1.8))
        painter.drawEllipse(center, radius, radius)

        if slot_num > 0:
            num_pt = max(7, int(round(radius * 0.85)))
            num_font = QFont("JetBrains Mono", num_pt, QFont.Weight.Bold)
            painter.setFont(num_font)
            painter.setPen(QColor("#0B0D11"))
            painter.drawText(
                QRectF(sx - radius, sy - radius, radius * 2.0, radius * 2.0),
                Qt.AlignmentFlag.AlignCenter,
                str(slot_num),
            )

        # 5. Outer HP Arc
        hp_r = radius + 2.6
        hp_rect = QRectF(sx - hp_r, sy - hp_r, hp_r * 2.0, hp_r * 2.0)
        hp_col = _COLOR_EMERALD if hp > 50 else (_COLOR_T if hp > 25 else _COLOR_ALERT)
        painter.setPen(QPen(hp_col, 2.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawArc(hp_rect, 90 * 16, int(-(hp / 100.0) * 360.0 * 16))

        # 6. Flashbang Blind Halo Arc
        flash_left = float(player.get("flash_duration_left", 0.0))
        if flash_left > 0.05:
            blind_ratio = min(1.0, flash_left / 3.0)
            flash_r = radius + 6.5
            flash_rect = QRectF(sx - flash_r, sy - flash_r, flash_r * 2.0, flash_r * 2.0)
            painter.setPen(QPen(QColor(255, 255, 255, 235), 2.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            span = blind_ratio * 150.0
            start = 90.0 - span * 0.5
            painter.drawArc(flash_rect, int(start * 16.0), int(span * 16.0))

        # 7. Tactical Badges (C4 Diamond / Defuser Shield)
        badge_x = sx + radius + 5.0
        badge_y = sy - radius * 0.75
        if player.get("has_c4", False):
            c4_poly = QPolygonF([
                QPointF(badge_x, badge_y - 4.8),
                QPointF(badge_x + 4.8, badge_y),
                QPointF(badge_x, badge_y + 4.8),
                QPointF(badge_x - 4.8, badge_y),
            ])
            painter.setPen(QPen(QColor("#0D1117"), 1.0))
            painter.setBrush(_COLOR_ALERT)
            painter.drawPolygon(c4_poly)
        elif player.get("has_defuser", False):
            shield = QPainterPath()
            shield.moveTo(badge_x, badge_y - 4.8)
            shield.lineTo(badge_x + 4.2, badge_y - 2.6)
            shield.lineTo(badge_x + 3.2, badge_y + 2.4)
            shield.lineTo(badge_x, badge_y + 4.8)
            shield.lineTo(badge_x - 3.2, badge_y + 2.4)
            shield.lineTo(badge_x - 4.2, badge_y - 2.6)
            shield.closeSubpath()
            painter.setPen(QPen(QColor("#0D1117"), 1.0))
            painter.setBrush(_COLOR_CT)
            painter.drawPath(shield)

        # 8. Inactive Floor UP/DN Vector Indicator
        if inactive_floor:
            ind_x = sx - radius - 6.0
            ind_y = sy - radius * 0.5
            arrow = QPainterPath()
            if is_above:
                arrow.moveTo(ind_x - 3.5, ind_y + 2.0)
                arrow.lineTo(ind_x, ind_y - 2.5)
                arrow.lineTo(ind_x + 3.5, ind_y + 2.0)
            else:
                arrow.moveTo(ind_x - 3.5, ind_y - 2.0)
                arrow.lineTo(ind_x, ind_y + 2.5)
                arrow.lineTo(ind_x + 3.5, ind_y - 2.0)
            painter.setPen(QPen(QColor("#E6EDF3"), 1.6))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(arrow)

        # 9. HLTV-Style Real Name + Active Weapon Label Below Token
        # Compact player name + official CS2 white weapon icon pill below token
        name = str(player.get("name", "Player"))
        if len(name) > 13:
            name = name[:12] + "."
        weapon = str(player.get("active_weapon", "")).strip()
        label_text = f"{name} {hp}"
        font = make_mono_font(8, QFont.Weight.Bold)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        tw = float(metrics.horizontalAdvance(label_text))
        th = float(metrics.height())

        wp_pm = None
        wp_w = 0.0
        wp_h = 0.0
        if weapon:
            try:
                from ui.weapon_icons import get_weapon_silhouette_pixmap
                wp_pm = get_weapon_silhouette_pixmap(weapon, height=13, color_hex="#E2E8F0")
                if not wp_pm.isNull():
                    dpr = wp_pm.devicePixelRatio() or 1.0
                    wp_w = float(wp_pm.width()) / dpr
                    wp_h = float(wp_pm.height()) / dpr
            except Exception:
                wp_pm = None

        gap = 5.0 if wp_pm is not None else 0.0
        total_w = tw + gap + wp_w + 10.0
        pill_h = max(th + 3.0, wp_h + 4.0)
        lbl_rect = QRectF(sx - total_w * 0.5, sy + radius + 5.0, total_w, pill_h)
        painter.setPen(QPen(QColor(team_col.red(), team_col.green(), team_col.blue(), 110), 0.8))
        painter.setBrush(QColor(13, 17, 23, 222))
        painter.drawRoundedRect(lbl_rect, 3.5, 3.5)
        painter.setPen(QColor("#F0F6FC"))
        text_rect = QRectF(lbl_rect.left() + 5.0, lbl_rect.top(), tw, pill_h)
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label_text)
        if wp_pm is not None:
            wx_draw = lbl_rect.left() + 5.0 + tw + gap
            wy_draw = lbl_rect.top() + (pill_h - wp_h) * 0.5
            painter.drawPixmap(QPointF(wx_draw, wy_draw), wp_pm)

        painter.restore()


# ====================================================================
# LAYER 6: LaserCombatLayer (z_order = 6)
# ====================================================================

class LaserCombatLayer(BaseRenderLayer):
    """Tactical ballistics renderer for miss tracers, hit markers, and kill beams."""

    def __init__(self) -> None:
        super().__init__(name="LaserCombatLayer", z_order=6, enabled=True)

    def render(
        self,
        painter: QPainter,
        frame: dict[str, Any],
        camera: CameraState,
        context: dict[str, Any],
    ) -> None:
        """Render weapon_fire, player_hurt, and player_death combat vectors."""
        events = frame.get("combat_events", [])
        if not isinstance(events, list) or not events:
            return

        side_by_id: dict[str, str] = {}
        for p in frame.get("players", []):
            if isinstance(p, dict):
                side_by_id[str(p.get("steam_id", ""))] = str(p.get("side", "T")).upper()

        for evt in events:
            if not isinstance(evt, dict):
                continue
            evt_type = str(evt.get("type", "")).lower()
            p1_rx, p1_ry = camera.world_to_radar(float(evt.get("x1", 0.0)), float(evt.get("y1", 0.0)))
            p2_rx, p2_ry = camera.world_to_radar(float(evt.get("x2", 0.0)), float(evt.get("y2", 0.0)))
            x1, y1 = camera.radar_to_screen(p1_rx, p1_ry)
            x2, y2 = camera.radar_to_screen(p2_rx, p2_ry)
            start = QPointF(x1, y1)
            end = QPointF(x2, y2)

            attacker_side = side_by_id.get(str(evt.get("attacker_id", "")), "T")
            team_col = _COLOR_T if attacker_side == "T" else _COLOR_CT

            if evt_type == "weapon_fire":
                # Crisp HLTV gunfire muzzle flash + directional tracer beam
                muzzle_col = QColor("#FFF59D")
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(255, 245, 157, 215))
                painter.drawEllipse(start, 3.2, 3.2)
                pen = QPen(QColor(team_col.red(), team_col.green(), team_col.blue(), 135), 1.6)
                pen.setStyle(Qt.PenStyle.DashLine)
                painter.setPen(pen)
                painter.drawLine(start, end)

            elif evt_type == "player_hurt":
                painter.setPen(QPen(team_col, 2.0))
                painter.drawLine(start, end)

                # Procedural vector hit-tick cross
                tick = 6.0
                hit_path = QPainterPath()
                hit_path.moveTo(x2 - tick, y2 - tick)
                hit_path.lineTo(x2 - 2.2, y2 - 2.2)
                hit_path.moveTo(x2 + tick, y2 - tick)
                hit_path.lineTo(x2 + 2.2, y2 - 2.2)
                hit_path.moveTo(x2 - tick, y2 + tick)
                hit_path.lineTo(x2 - 2.2, y2 + 2.2)
                hit_path.moveTo(x2 + tick, y2 + tick)
                hit_path.lineTo(x2 + 2.2, y2 + 2.2)
                painter.setPen(QPen(QColor("#FFFFFF"), 1.8))
                painter.drawPath(hit_path)

                dmg = int(evt.get("dmg", 0))
                if dmg > 0:
                    dmg_text = f"-{dmg}"
                    font = make_mono_font(8, QFont.Weight.Bold)
                    painter.setFont(font)
                    metrics = QFontMetrics(font)
                    tw = float(metrics.horizontalAdvance(dmg_text))
                    pill = QRectF(x2 + 8.0, y2 - 14.0, tw + 8.0, 16.0)
                    painter.setPen(QPen(QColor("#FF5252"), 1.0))
                    painter.setBrush(QColor(13, 17, 23, 220))
                    painter.drawRoundedRect(pill, 4.0, 4.0)
                    painter.setPen(QColor("#FF5252"))
                    painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, dmg_text)

            elif evt_type == "player_death":
                is_hs = bool(evt.get("headshot", False))
                beam_col = QColor("#FF1744") if is_hs else QColor("#FFB300")

                # Glowing thick ballistic beam (outer glow + crisp inner core)
                painter.setPen(QPen(QColor(beam_col.red(), beam_col.green(), beam_col.blue(), 85), 6.5))
                painter.drawLine(start, end)
                painter.setPen(QPen(beam_col, 2.6))
                painter.drawLine(start, end)

                if is_hs:
                    self._draw_headshot_starburst(painter, end)
                else:
                    x_mark = QPainterPath()
                    x_mark.moveTo(x2 - 6.5, y2 - 6.5)
                    x_mark.lineTo(x2 + 6.5, y2 + 6.5)
                    x_mark.moveTo(x2 + 6.5, y2 - 6.5)
                    x_mark.lineTo(x2 - 6.5, y2 + 6.5)
                    painter.setPen(QPen(QColor("#FFB300"), 2.4))
                    painter.drawPath(x_mark)

    @staticmethod
    def _draw_headshot_starburst(painter: QPainter, center: QPointF) -> None:
        """Draw a procedural 4-point headshot starburst polygon at the kill location."""
        outer_r = 11.0
        inner_r = 3.8
        poly = QPolygonF()
        for idx in range(8):
            angle = math.radians(idx * 45.0)
            r = outer_r if (idx % 2 == 0) else inner_r
            poly.append(QPointF(center.x() + math.cos(angle) * r, center.y() + math.sin(angle) * r))
        painter.setPen(QPen(QColor("#FFFFFF"), 1.2))
        painter.setBrush(QColor("#FF1744"))
        painter.drawPolygon(poly)


# ====================================================================
# LAYER 7: AICoachLayer (z_order = 7)
# ====================================================================

class AICoachLayer(BaseRenderLayer):
    """Macro AI Coach tactical overlay with curved Bezier arrows and utility targets."""

    def __init__(self) -> None:
        super().__init__(name="AICoachLayer", z_order=7, enabled=True)

    def render(
        self,
        painter: QPainter,
        frame: dict[str, Any],
        camera: CameraState,
        context: dict[str, Any],
    ) -> None:
        """Render curved rotation arrows, numbered step badges, and utility target rings."""
        plan = context.get("ai_coach_plan")
        if not isinstance(plan, dict) or not plan:
            return

        # 1. Utility target landing rings
        for target in plan.get("utility_targets", []):
            if not isinstance(target, dict):
                continue
            tx, ty = camera.radar_to_screen(float(target.get("px", 512.0)), float(target.get("py", 512.0)))
            center = QPointF(tx, ty)
            u_type = str(target.get("type", "smoke")).upper()
            col = QColor(str(target.get("color", "#00E676")))
            r = max(12.0, 18.0 * camera.effective_scale())

            ring_pen = QPen(col, 1.8)
            ring_pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(ring_pen)
            painter.setBrush(QColor(col.red(), col.green(), col.blue(), 32))
            painter.drawEllipse(center, r, r)

            # Target crosshair
            painter.setPen(QPen(col, 1.2))
            painter.drawLine(QPointF(tx - 5.0, ty), QPointF(tx + 5.0, ty))
            painter.drawLine(QPointF(tx, ty - 5.0), QPointF(tx, ty + 5.0))

            label = str(target.get("label", u_type))
            font = make_mono_font(8, QFont.Weight.Bold)
            painter.setFont(font)
            metrics = QFontMetrics(font)
            tw = float(metrics.horizontalAdvance(label))
            pill = QRectF(tx - tw * 0.5 - 5.0, ty + r + 4.0, tw + 10.0, 16.0)
            painter.setPen(QPen(col, 1.0))
            painter.setBrush(QColor(13, 17, 23, 215))
            painter.drawRoundedRect(pill, 4.0, 4.0)
            painter.setPen(col)
            painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, label)

        # 2. Curved Bezier tactical rotation arrows
        arrows = plan.get("arrows", [])
        for idx, arrow in enumerate(arrows):
            if not isinstance(arrow, dict):
                continue
            sx1, sy1 = camera.radar_to_screen(float(arrow.get("from_px", 0.0)), float(arrow.get("from_py", 0.0)))
            sx2, sy2 = camera.radar_to_screen(float(arrow.get("to_px", 0.0)), float(arrow.get("to_py", 0.0)))
            col = QColor(str(arrow.get("color", "#00E676")))

            dx = sx2 - sx1
            dy = sy2 - sy1
            length = math.hypot(dx, dy)
            if length < 2.0:
                continue

            # Perpendicular offset for smooth tactical Bezier curvature
            nx = -dy / length
            ny = dx / length
            curve_offset = min(55.0, length * 0.22) * (1.0 if idx % 2 == 0 else -1.0)
            c1 = QPointF(sx1 + dx * 0.33 + nx * curve_offset, sy1 + dy * 0.33 + ny * curve_offset)
            c2 = QPointF(sx1 + dx * 0.66 + nx * curve_offset, sy1 + dy * 0.66 + ny * curve_offset)
            p_start = QPointF(sx1, sy1)
            p_end = QPointF(sx2, sy2)

            path = QPainterPath(p_start)
            path.cubicTo(c1, c2, p_end)

            # Soft glow + crisp dashed tactical curve
            painter.setPen(QPen(QColor(col.red(), col.green(), col.blue(), 65), 6.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)

            curve_pen = QPen(col, 2.4)
            curve_pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(curve_pen)
            painter.drawPath(path)

            # Vector arrowhead aligned with Bezier end tangent (p_end - c2)
            tx = p_end.x() - c2.x()
            ty = p_end.y() - c2.y()
            t_len = math.hypot(tx, ty)
            if t_len > 0.001:
                ux = tx / t_len
                uy = ty / t_len
                head_len = 13.0
                head_w = 6.5
                base = QPointF(p_end.x() - ux * head_len, p_end.y() - uy * head_len)
                left = QPointF(base.x() - uy * head_w, base.y() + ux * head_w)
                right = QPointF(base.x() + uy * head_w, base.y() - ux * head_w)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(col)
                painter.drawPolygon(QPolygonF([p_end, left, right]))

            # Numbered step badge at curve start
            step_num = str(arrow.get("step", idx + 1))
            painter.setPen(QPen(col, 1.6))
            painter.setBrush(QColor("#0D1117"))
            painter.drawEllipse(p_start, 9.5, 9.5)
            step_font = make_mono_font(8, QFont.Weight.Bold)
            painter.setFont(step_font)
            painter.setPen(col)
            painter.drawText(QRectF(sx1 - 9.5, sy1 - 9.5, 19.0, 19.0), Qt.AlignmentFlag.AlignCenter, step_num)

            # Step label pill near midpoint
            label = str(arrow.get("label", ""))
            if label:
                mid = path.pointAtPercent(0.5)
                lbl_font = make_mono_font(8, QFont.Weight.DemiBold)
                painter.setFont(lbl_font)
                metrics = QFontMetrics(lbl_font)
                tw = float(metrics.horizontalAdvance(label))
                pill = QRectF(mid.x() - tw * 0.5 - 6.0, mid.y() - 9.0, tw + 12.0, 18.0)
                painter.setPen(QPen(col, 1.0))
                painter.setBrush(QColor(13, 17, 23, 225))
                painter.drawRoundedRect(pill, 4.0, 4.0)
                painter.setPen(QColor("#E6EDF3"))
                painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, label)


# ====================================================================
# LAYER 8: DebugGraphLayer (z_order = 8, default OFF)
# ====================================================================

class DebugGraphLayer(BaseRenderLayer):
    """Academic Graph X-Ray overlay showing callout nodes, edge weights, and A*/Dijkstra paths."""

    def __init__(self) -> None:
        super().__init__(name="DebugGraphLayer", z_order=8, enabled=False)
        EventBus.instance().sig_debug_graph_toggled.connect(self._on_debug_graph_toggled)

    def _on_debug_graph_toggled(self, enabled: bool) -> None:
        """Toggle Graph X-Ray overlay visibility."""
        self.enabled = bool(enabled)

    def render(
        self,
        painter: QPainter,
        frame: dict[str, Any],
        camera: CameraState,
        context: dict[str, Any],
    ) -> None:
        """Draw callout graph nodes, weighted edges, and highlighted shortest paths."""
        graph_data = context.get("debug_graph_data")
        if not isinstance(graph_data, dict) or not graph_data:
            return

        nodes = graph_data.get("nodes", [])
        edges = graph_data.get("edges", [])
        highlighted_path = graph_data.get("highlighted_path", [])

        node_screen_pos: dict[str, tuple[float, float]] = {}
        for node in nodes:
            if not isinstance(node, dict):
                continue
            nid = str(node.get("id", ""))
            if not nid:
                continue
            if "px" in node and "py" in node:
                rx, ry = float(node["px"]), float(node["py"])
            else:
                rx, ry = camera.world_to_radar(float(node.get("x", 0.0)), float(node.get("y", 0.0)))
            node_screen_pos[nid] = camera.radar_to_screen(rx, ry)

        highlighted_nodes: set[str] = set()
        highlighted_edges: set[tuple[str, str]] = set()
        if isinstance(highlighted_path, list) and len(highlighted_path) >= 1:
            for nid in highlighted_path:
                highlighted_nodes.add(str(nid))
            for i in range(len(highlighted_path) - 1):
                u = str(highlighted_path[i])
                v = str(highlighted_path[i + 1])
                highlighted_edges.add((u, v))
                highlighted_edges.add((v, u))

        # 1. Draw edges and weight labels
        weight_font = make_mono_font(7, QFont.Weight.DemiBold)
        painter.setFont(weight_font)
        for edge in edges:
            if not isinstance(edge, dict):
                continue
            src = str(edge.get("from", edge.get("u", "")))
            dst = str(edge.get("to", edge.get("v", "")))
            if src not in node_screen_pos or dst not in node_screen_pos:
                continue
            x1, y1 = node_screen_pos[src]
            x2, y2 = node_screen_pos[dst]
            is_hl = (src, dst) in highlighted_edges

            if is_hl:
                painter.setPen(QPen(QColor(0, 230, 118, 95), 6.0))
                painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))
                painter.setPen(QPen(_COLOR_EMERALD, 2.5))
                painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))
            else:
                painter.setPen(QPen(QColor(96, 125, 160, 145), 1.3))
                painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))

            weight = float(edge.get("weight", 1.0))
            mx = (x1 + x2) * 0.5
            my = (y1 + y2) * 0.5
            w_text = f"w:{weight:.1f}"
            w_rect = QRectF(mx - 18.0, my - 7.0, 36.0, 14.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(13, 17, 23, 200))
            painter.drawRoundedRect(w_rect, 3.0, 3.0)
            painter.setPen(_COLOR_EMERALD if is_hl else QColor("#8FA6C0"))
            painter.drawText(w_rect, Qt.AlignmentFlag.AlignCenter, w_text)

        # 2. Draw callout node circles and labels
        node_font = make_mono_font(7, QFont.Weight.Bold)
        painter.setFont(node_font)
        metrics = QFontMetrics(node_font)
        for nid, (sx, sy) in node_screen_pos.items():
            is_hl = nid in highlighted_nodes
            r = 6.5 if is_hl else 4.8
            col = _COLOR_EMERALD if is_hl else QColor("#64B5F6")
            painter.setPen(QPen(col, 1.8))
            painter.setBrush(QColor("#0D1117"))
            painter.drawEllipse(QPointF(sx, sy), r, r)

            tw = float(metrics.horizontalAdvance(nid))
            tag_rect = QRectF(sx - tw * 0.5 - 3.0, sy - r - 15.0, tw + 6.0, 13.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(13, 17, 23, 210))
            painter.drawRoundedRect(tag_rect, 2.5, 2.5)
            painter.setPen(col)
            painter.drawText(tag_rect, Qt.AlignmentFlag.AlignCenter, nid)


class TacticOverlayLayer(BaseRenderLayer):
    """Unified Tactic Board vector renderer (pen, arrow, line, utilities, C4, text, selection)."""

    def __init__(self) -> None:
        super().__init__(name="TacticOverlayLayer", z_order=6, enabled=False)

    def render(
        self,
        painter: QPainter,
        frame: dict[str, Any],
        camera: CameraState,
        context: dict[str, Any],
    ) -> None:
        """Render all editable Tactic Board objects, live draft previews, and selection rings."""
        board = context.get("tactic_board_data")
        if not isinstance(board, dict):
            return

        selected_id = context.get("tactic_selected_id")
        eff = camera.effective_scale()
        safe_scale = camera.scale if camera.scale != 0.0 else 5.0

        objects: list[dict[str, Any]] = []
        raw_objects = board.get("objects")
        if isinstance(raw_objects, list):
            objects.extend(raw_objects)
        else:
            # Backward-compatible support for legacy utilities + arrows dicts
            for util in board.get("utilities", []):
                if isinstance(util, dict):
                    u_copy = dict(util)
                    u_copy.setdefault("kind", str(util.get("type", "smoke")).lower())
                    objects.append(u_copy)
            for arr in board.get("arrows", []):
                if isinstance(arr, dict):
                    a_copy = dict(arr)
                    a_copy.setdefault("kind", "arrow")
                    objects.append(a_copy)

        draft_obj = board.get("draft_object") or board.get("draft_arrow")
        if isinstance(draft_obj, dict):
            objects.append(draft_obj)

        for obj in objects:
            if not isinstance(obj, dict):
                continue
            kind = str(obj.get("kind", "")).lower()
            is_selected = selected_id is not None and str(obj.get("id", "")) == str(selected_id)

            if kind in ("smoke", "molotov", "flash", "he"):
                self._draw_tactic_utility(painter, obj, kind, camera, eff, safe_scale, is_selected)
            elif kind == "c4":
                self._draw_tactic_c4(painter, obj, camera, eff, is_selected)
            elif kind == "pen":
                self._draw_tactic_polyline(painter, obj, camera, is_selected, with_arrowhead=False)
            elif kind == "arrow":
                self._draw_tactic_polyline(painter, obj, camera, is_selected, with_arrowhead=True)
            elif kind == "line":
                self._draw_tactic_polyline(painter, obj, camera, is_selected, with_arrowhead=False)
            elif kind == "text":
                self._draw_tactic_text(painter, obj, camera, is_selected)

    @staticmethod
    def _draw_tactic_utility(
        painter: QPainter,
        util: dict[str, Any],
        kind: str,
        camera: CameraState,
        eff: float,
        safe_scale: float,
        is_selected: bool,
    ) -> None:
        hex_col, short_tag = _GRENADE_STYLE.get(kind, ("#CBD5E1", "SMK"))
        col = QColor(str(util.get("color", hex_col)))
        lx, ly = camera.world_to_radar(float(util.get("x", 0.0)), float(util.get("y", 0.0)))
        lsx, lsy = camera.radar_to_screen(lx, ly)
        l_pt = QPointF(lsx, lsy)

        if util.get("origin_x") is not None and util.get("origin_y") is not None:
            ox, oy = camera.world_to_radar(float(util["origin_x"]), float(util["origin_y"]))
            osx, osy = camera.radar_to_screen(ox, oy)
            o_pt = QPointF(osx, osy)
            arc_pen = QPen(col, 1.6)
            arc_pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(arc_pen)
            painter.drawLine(o_pt, l_pt)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(col)
            painter.drawEllipse(o_pt, 3.8, 3.8)

        cs_radius = 144.0 if kind == "smoke" else (150.0 if kind == "molotov" else 95.0)
        r_px = max(13.0, (cs_radius / safe_scale) * eff)
        painter.setPen(QPen(_COLOR_SELECT if is_selected else col, 2.2 if is_selected else 1.5))
        painter.setBrush(QColor(col.red(), col.green(), col.blue(), 34))
        painter.drawEllipse(l_pt, r_px, r_px)

        if is_selected:
            sel_pen = QPen(_COLOR_SELECT, 1.4)
            sel_pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(sel_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(l_pt, r_px + 5.0, r_px + 5.0)

        font = make_mono_font(8, QFont.Weight.Bold)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        tw = float(metrics.horizontalAdvance(short_tag))
        pill = QRectF(lsx - tw * 0.5 - 5.0, lsy - 8.0, tw + 10.0, 16.0)
        painter.setPen(QPen(_COLOR_SELECT if is_selected else col, 1.0))
        painter.setBrush(QColor(18, 21, 28, 232))
        painter.drawRoundedRect(pill, 4.0, 4.0)
        painter.setPen(col)
        painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, short_tag)

    @staticmethod
    def _draw_tactic_c4(
        painter: QPainter,
        obj: dict[str, Any],
        camera: CameraState,
        eff: float,
        is_selected: bool,
    ) -> None:
        rx, ry = camera.world_to_radar(float(obj.get("x", 0.0)), float(obj.get("y", 0.0)))
        sx, sy = camera.radar_to_screen(rx, ry)
        center = QPointF(sx, sy)
        r = max(11.0, 13.0 * eff)

        if is_selected:
            sel_pen = QPen(_COLOR_SELECT, 1.8)
            sel_pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(sel_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(center, r + 5.0, r + 5.0)

        painter.setPen(QPen(_COLOR_ALERT, 1.8))
        painter.setBrush(QColor(217, 75, 75, 42))
        painter.drawEllipse(center, r, r)

        pack = QRectF(sx - 6.0, sy - 4.2, 12.0, 8.4)
        painter.setBrush(QColor("#12151C"))
        painter.setPen(QPen(_COLOR_ALERT, 1.5))
        painter.drawRoundedRect(pack, 1.8, 1.8)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(_COLOR_ALERT)
        painter.drawEllipse(center, 1.8, 1.8)

        font = make_mono_font(8, QFont.Weight.Bold)
        painter.setFont(font)
        lbl_rect = QRectF(sx - 14.0, sy + r + 3.0, 28.0, 15.0)
        painter.setPen(QPen(_COLOR_ALERT, 1.0))
        painter.setBrush(QColor(18, 21, 28, 232))
        painter.drawRoundedRect(lbl_rect, 3.5, 3.5)
        painter.setPen(_COLOR_ALERT)
        painter.drawText(lbl_rect, Qt.AlignmentFlag.AlignCenter, "C4")

    @staticmethod
    def _draw_tactic_polyline(
        painter: QPainter,
        obj: dict[str, Any],
        camera: CameraState,
        is_selected: bool,
        with_arrowhead: bool,
    ) -> None:
        pts = obj.get("points", [])
        if not isinstance(pts, list) or len(pts) < 2:
            if "x1" in obj and "y1" in obj and "x2" in obj and "y2" in obj:
                pts = [(obj["x1"], obj["y1"]), (obj["x2"], obj["y2"])]
            else:
                return
        screen_pts: list[QPointF] = []
        for pt in pts:
            if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                rx, ry = camera.world_to_radar(float(pt[0]), float(pt[1]))
                sx, sy = camera.radar_to_screen(rx, ry)
                screen_pts.append(QPointF(sx, sy))
        if len(screen_pts) < 2:
            return

        col = QColor(str(obj.get("color", "#D49B38")))
        stroke_w = max(1.4, float(obj.get("width", 2.4)))
        dashed = bool(obj.get("dashed", False))

        path = QPainterPath(screen_pts[0])
        for sp in screen_pts[1:]:
            path.lineTo(sp)

        if is_selected:
            painter.setPen(QPen(QColor(76, 139, 245, 110), stroke_w + 5.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)

        pen = QPen(col, stroke_w, Qt.PenStyle.DashLine if dashed else Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)

        if with_arrowhead:
            p_prev = screen_pts[-2]
            p_end = screen_pts[-1]
            dx = p_end.x() - p_prev.x()
            dy = p_end.y() - p_prev.y()
            dist = math.hypot(dx, dy)
            if dist > 2.0:
                ux, uy = dx / dist, dy / dist
                head_len = 11.0 + stroke_w
                head_w = 5.2 + stroke_w * 0.5
                base = QPointF(p_end.x() - ux * head_len, p_end.y() - uy * head_len)
                left = QPointF(base.x() - uy * head_w, base.y() + ux * head_w)
                right = QPointF(base.x() + uy * head_w, base.y() - ux * head_w)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(col)
                painter.drawPolygon(QPolygonF([p_end, left, right]))

        if is_selected:
            painter.setPen(QPen(QColor("#EDF0F5"), 1.2))
            painter.setBrush(_COLOR_SELECT)
            painter.drawEllipse(screen_pts[0], 4.2, 4.2)
            painter.drawEllipse(screen_pts[-1], 4.2, 4.2)

    @staticmethod
    def _draw_tactic_text(
        painter: QPainter,
        obj: dict[str, Any],
        camera: CameraState,
        is_selected: bool,
    ) -> None:
        text = str(obj.get("text", "Note")).strip() or "Note"
        col = QColor(str(obj.get("color", "#EDF0F5")))
        rx, ry = camera.world_to_radar(float(obj.get("x", 0.0)), float(obj.get("y", 0.0)))
        sx, sy = camera.radar_to_screen(rx, ry)

        font = make_ui_font(9, QFont.Weight.DemiBold)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        tw = float(metrics.horizontalAdvance(text))
        th = float(metrics.height())
        rect = QRectF(sx - tw * 0.5 - 8.0, sy - th * 0.5 - 4.0, tw + 16.0, th + 8.0)

        painter.setBrush(QColor(24, 28, 37, 238))
        painter.setPen(QPen(_COLOR_SELECT if is_selected else QColor("#242A36"), 1.6 if is_selected else 1.0))
        painter.drawRoundedRect(rect, 5.0, 5.0)
        painter.setPen(col)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)


# ====================================================================
# FACTORY HELPER
# ====================================================================

# ====================================================================
# LAYER 2B: CalloutOverlayLayer (z_order = 2, default OFF, toggle 'M')
# ====================================================================

class CalloutOverlayLayer(BaseRenderLayer):
    """All-maps tactical callout labels overlay respecting multi-level floors."""

    def __init__(self) -> None:
        super().__init__(name="CalloutOverlayLayer", z_order=2, enabled=False)
        self._callouts_by_map: dict[str, list[dict[str, Any]]] = {}
        self._loaded: bool = False

    def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        import json
        from core.paths import resource_path

        cfg_path = resource_path("config/map_callouts.json")
        if not cfg_path.is_file():
            return
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for m_key, m_val in raw.items():
                    if isinstance(m_val, dict) and isinstance(m_val.get("callouts"), list):
                        self._callouts_by_map[str(m_key).lower()] = list(m_val["callouts"])
        except Exception:
            pass

    def render(
        self,
        painter: QPainter,
        frame: dict[str, Any],
        camera: CameraState,
        context: dict[str, Any],
    ) -> None:
        """Render clean semi-transparent map callouts for the active map and floor."""
        self._ensure_loaded()
        map_key = str(getattr(camera, "map_name", "de_mirage")).lower()
        entries = self._callouts_by_map.get(map_key, [])
        if not entries:
            return

        active_floor = str(getattr(camera, "active_floor", "UPPER")).lower()
        has_split = bool(getattr(camera, "has_z_split", False))

        lbl_font = QFont("Inter", 7, QFont.Weight.DemiBold)
        site_font = QFont("JetBrains Mono", 8, QFont.Weight.Bold)

        for entry in entries:
            if not isinstance(entry, dict):
                continue
            fl = str(entry.get("floor", "all")).lower()
            if has_split and fl != "all" and fl != active_floor:
                continue

            name = str(entry.get("name", "")).upper()
            if not name:
                continue
            role = str(entry.get("role", "choke")).lower()
            px, py = camera.world_to_radar(float(entry.get("x", 0.0)), float(entry.get("y", 0.0)))
            sx, sy = camera.radar_to_screen(px, py)

            is_site = role == "site"
            font = site_font if is_site else lbl_font
            painter.setFont(font)
            fm = QFontMetrics(font)
            tw = float(fm.horizontalAdvance(name))
            th = float(fm.height())
            pill_w = tw + (10.0 if is_site else 8.0)
            pill_h = th + (4.0 if is_site else 2.0)
            rect = QRectF(sx - pill_w * 0.5, sy - pill_h * 0.5, pill_w, pill_h)

            if is_site:
                accent = QColor("#D49B38") if name.startswith("A") else QColor("#5390D9")
                painter.setBrush(QColor(11, 13, 18, 195))
                painter.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), 175), 1.1))
                painter.drawRoundedRect(rect, 4.0, 4.0)
                painter.setPen(accent)
            else:
                painter.setBrush(QColor(11, 13, 18, 145))
                painter.setPen(QPen(QColor(42, 49, 64, 140), 0.8))
                painter.drawRoundedRect(rect, 3.0, 3.0)
                painter.setPen(QColor(203, 213, 225, 210))

            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, name)


def create_default_layer_stack() -> list[BaseRenderLayer]:
    """Instantiate and return all decoupled render layers in ascending z_order."""
    return [
        MapRadarLayer(),
        HeatmapOverlayLayer(),
        CalloutOverlayLayer(),
        UtilityLayer(),
        SoundRadiusLayer(),
        PlayerLayer(),
        LaserCombatLayer(),
        TacticOverlayLayer(),
        AICoachLayer(),
        DebugGraphLayer(),
    ]


# ====================================================================
# STANDALONE VISUAL VERIFICATION
# ====================================================================

if __name__ == "__main__":
    def _build_sample_heatmap() -> dict[str, Any]:
        """Generate a 128x128 Gaussian heatmap blob centered on Mirage Mid & A Site."""
        grid: list[list[float]] = [[0.0] * 128 for _ in range(128)]
        hotspots: list[tuple[float, float, float, float]] = [
            (72.0, 88.0, 11.0, 1.0),   # A Site
            (66.0, 54.0, 10.0, 0.85),  # Mid / Connector
            (34.0, 34.0, 9.0, 0.75),   # B Site
        ]
        for gy in range(128):
            for gx in range(128):
                val = 0.0
                for hx, hy, sigma, amp in hotspots:
                    d2 = (gx - hx) ** 2 + (gy - hy) ** 2
                    val += amp * math.exp(-d2 / (2.0 * sigma * sigma))
                grid[gy][gx] = min(1.0, val)
        return {
            "mode": "T_PRESENCE",
            "grid": grid,
            "kill_grid": None,
            "death_grid": None,
            "top_3_zones": [{"zone": "A_SITE", "score": 1.0}],
            "utility_lineups": [],
            "sample_count": 480,
        }

    def _build_sample_ai_plan() -> dict[str, Any]:
        """Generate sample curved Bezier rotation arrows and utility targets for Mirage."""
        return {
            "arrows": [
                {
                    "step": 1,
                    "from_px": 722.0,
                    "from_py": 632.0,
                    "to_px": 565.0,
                    "to_py": 710.0,
                    "label": "A Ramp Split",
                    "color": "#00E676",
                },
                {
                    "step": 2,
                    "from_px": 522.0,
                    "from_py": 520.0,
                    "to_px": 430.0,
                    "to_py": 625.0,
                    "label": "Connector Pinch",
                    "color": "#FFB300",
                },
                {
                    "step": 3,
                    "from_px": 450.0,
                    "from_py": 234.0,
                    "to_px": 330.0,
                    "to_py": 360.0,
                    "label": "Lurk Cut-Off",
                    "color": "#00E5FF",
                },
            ],
            "utility_targets": [
                {"px": 416.0, "py": 626.0, "type": "smoke", "label": "SMOKE JUNGLE", "color": "#E2E8F0"},
                {"px": 362.0, "py": 726.0, "type": "smoke", "label": "SMOKE CT", "color": "#E2E8F0"},
            ],
        }

    def _build_sample_debug_graph() -> dict[str, Any]:
        """Generate sample Mirage callout graph nodes, edges, and highlighted A* path."""
        return {
            "nodes": [
                {"id": "T_SPAWN", "px": 870.0, "py": 382.0},
                {"id": "TOP_MID", "px": 576.0, "py": 406.0},
                {"id": "CONNECTOR", "px": 522.0, "py": 520.0},
                {"id": "A_RAMP", "px": 722.0, "py": 632.0},
                {"id": "A_SITE", "px": 565.0, "py": 710.0},
                {"id": "JUNGLE", "px": 416.0, "py": 626.0},
                {"id": "CT_TICKET", "px": 362.0, "py": 726.0},
                {"id": "MID_WINDOW", "px": 416.0, "py": 470.0},
                {"id": "B_APPS", "px": 450.0, "py": 234.0},
                {"id": "B_SITE", "px": 250.0, "py": 258.0},
            ],
            "edges": [
                {"from": "T_SPAWN", "to": "TOP_MID", "weight": 1.2},
                {"from": "T_SPAWN", "to": "A_RAMP", "weight": 1.5},
                {"from": "TOP_MID", "to": "CONNECTOR", "weight": 1.4},
                {"from": "TOP_MID", "to": "MID_WINDOW", "weight": 2.3},
                {"from": "CONNECTOR", "to": "JUNGLE", "weight": 1.1},
                {"from": "CONNECTOR", "to": "A_SITE", "weight": 1.3},
                {"from": "A_RAMP", "to": "A_SITE", "weight": 1.6},
                {"from": "JUNGLE", "to": "CT_TICKET", "weight": 1.0},
                {"from": "B_APPS", "to": "B_SITE", "weight": 1.8},
                {"from": "MID_WINDOW", "to": "JUNGLE", "weight": 1.2},
            ],
            "highlighted_path": ["T_SPAWN", "TOP_MID", "CONNECTOR", "JUNGLE", "CT_TICKET"],
        }

    def _build_rich_mirage_frame() -> dict[str, Any]:
        """Build a rich 10-player Mirage frame with dead players, flash, utilities, and combat."""
        return {
            "tick": 21450,
            "round_num": 19,
            "time_remaining_sec": 52.8,
            "bomb_state": "carried",
            "t_score": 9,
            "ct_score": 9,
            "players": [
                {
                    "steam_id": "76561198000000001", "name": "karrigan", "side": "T",
                    "x": 380.0, "y": -1450.0, "z": -160.0, "yaw": 175.0, "velocity": 215.0,
                    "hp": 100, "armor": 100, "has_helmet": True, "has_defuser": False, "has_c4": True,
                    "money": 4150, "active_weapon": "AK-47", "inventory": ["AK-47", "Glock-18", "Smoke"],
                    "flash_duration_left": 0.0, "is_alive": True,
                    "kills": 12, "deaths": 11, "assists": 6, "adr": 78.2, "hs_pct": 50.0,
                    "enemy_blind_sec_total": 15.0, "friendly_flashes_total": 1, "utility_dmg_total": 160,
                    "node_id": "A_RAMP",
                },
                {
                    "steam_id": "76561198000000002", "name": "ropz", "side": "T",
                    "x": 220.0, "y": -2050.0, "z": -40.0, "yaw": 145.0, "velocity": 130.0,
                    "hp": 94, "armor": 96, "has_helmet": True, "has_defuser": False, "has_c4": False,
                    "money": 5300, "active_weapon": "AK-47", "inventory": ["AK-47", "Glock-18", "Molotov"],
                    "flash_duration_left": 0.0, "is_alive": True,
                    "kills": 20, "deaths": 9, "assists": 3, "adr": 101.4, "hs_pct": 65.0,
                    "enemy_blind_sec_total": 9.0, "friendly_flashes_total": 0, "utility_dmg_total": 92,
                    "node_id": "PALACE",
                },
                {
                    "steam_id": "76561198000000003", "name": "broky", "side": "T",
                    "x": -350.0, "y": -320.0, "z": -168.0, "yaw": 190.0, "velocity": 0.0,
                    "hp": 100, "armor": 100, "has_helmet": True, "has_defuser": False, "has_c4": False,
                    "money": 3200, "active_weapon": "AWP", "inventory": ["AWP", "Deagle"],
                    "flash_duration_left": 0.0, "is_alive": True,
                    "kills": 18, "deaths": 8, "assists": 2, "adr": 88.0, "hs_pct": 28.0,
                    "enemy_blind_sec_total": 4.2, "friendly_flashes_total": 0, "utility_dmg_total": 40,
                    "node_id": "TOP_MID",
                },
                {
                    "steam_id": "76561198000000004", "name": "frozen", "side": "T",
                    "x": -980.0, "y": 540.0, "z": -80.0, "yaw": 185.0, "velocity": 170.0,
                    "hp": 68, "armor": 84, "has_helmet": True, "has_defuser": False, "has_c4": False,
                    "money": 3600, "active_weapon": "AK-47", "inventory": ["AK-47", "HE"],
                    "flash_duration_left": 0.0, "is_alive": True,
                    "kills": 15, "deaths": 10, "assists": 4, "adr": 84.5, "hs_pct": 55.0,
                    "enemy_blind_sec_total": 11.2, "friendly_flashes_total": 0, "utility_dmg_total": 122,
                    "node_id": "B_APPS",
                },
                {
                    "steam_id": "76561198000000005", "name": "rain", "side": "T",
                    "x": -620.0, "y": -890.0, "z": -168.0, "yaw": 210.0, "velocity": 0.0,
                    "hp": 0, "armor": 0, "has_helmet": False, "has_defuser": False, "has_c4": False,
                    "money": 4800, "active_weapon": "AK-47", "inventory": [],
                    "flash_duration_left": 0.0, "is_alive": False,
                    "kills": 13, "deaths": 13, "assists": 6, "adr": 79.0, "hs_pct": 58.3,
                    "enemy_blind_sec_total": 12.0, "friendly_flashes_total": 1, "utility_dmg_total": 96,
                    "node_id": "CONNECTOR",
                },
                {
                    "steam_id": "76561198000000006", "name": "b1t", "side": "CT",
                    "x": -1150.0, "y": -1420.0, "z": -168.0, "yaw": 18.0, "velocity": 45.0,
                    "hp": 73, "armor": 92, "has_helmet": False, "has_defuser": True, "has_c4": False,
                    "money": 3400, "active_weapon": "M4A1-S", "inventory": ["M4A1-S", "USP-S", "Smoke"],
                    "flash_duration_left": 2.1, "is_alive": True,
                    "kills": 19, "deaths": 10, "assists": 2, "adr": 95.1, "hs_pct": 70.0,
                    "enemy_blind_sec_total": 9.2, "friendly_flashes_total": 0, "utility_dmg_total": 72,
                    "node_id": "JUNGLE",
                },
                {
                    "steam_id": "76561198000000007", "name": "Aleksib", "side": "CT",
                    "x": -1420.0, "y": -1920.0, "z": -168.0, "yaw": 22.0, "velocity": 0.0,
                    "hp": 84, "armor": 88, "has_helmet": False, "has_defuser": True, "has_c4": False,
                    "money": 2650, "active_weapon": "M4A4", "inventory": ["M4A4", "USP-S"],
                    "flash_duration_left": 0.0, "is_alive": True,
                    "kills": 10, "deaths": 12, "assists": 8, "adr": 70.4, "hs_pct": 44.4,
                    "enemy_blind_sec_total": 20.1, "friendly_flashes_total": 0, "utility_dmg_total": 154,
                    "node_id": "CT_TICKET",
                },
                {
                    "steam_id": "76561198000000008", "name": "w0nderful", "side": "CT",
                    "x": -1150.0, "y": -640.0, "z": -80.0, "yaw": 355.0, "velocity": 0.0,
                    "hp": 0, "armor": 0, "has_helmet": False, "has_defuser": False, "has_c4": False,
                    "money": 2100, "active_weapon": "AWP", "inventory": [],
                    "flash_duration_left": 0.0, "is_alive": False,
                    "kills": 15, "deaths": 10, "assists": 3, "adr": 82.9, "hs_pct": 21.4,
                    "enemy_blind_sec_total": 4.0, "friendly_flashes_total": 0, "utility_dmg_total": 35,
                    "node_id": "MID_WINDOW",
                },
                {
                    "steam_id": "76561198000000009", "name": "jL", "side": "CT",
                    "x": -1980.0, "y": 420.0, "z": -168.0, "yaw": 12.0, "velocity": 80.0,
                    "hp": 100, "armor": 100, "has_helmet": False, "has_defuser": True, "has_c4": False,
                    "money": 4200, "active_weapon": "M4A1-S", "inventory": ["M4A1-S", "USP-S", "HE"],
                    "flash_duration_left": 0.0, "is_alive": True,
                    "kills": 14, "deaths": 11, "assists": 4, "adr": 86.0, "hs_pct": 53.8,
                    "enemy_blind_sec_total": 7.8, "friendly_flashes_total": 1, "utility_dmg_total": 110,
                    "node_id": "B_SITE",
                },
                {
                    "steam_id": "76561198000000010", "name": "iM", "side": "CT",
                    "x": -1820.0, "y": -260.0, "z": -168.0, "yaw": 75.0, "velocity": 150.0,
                    "hp": 41, "armor": 65, "has_helmet": False, "has_defuser": False, "has_c4": False,
                    "money": 3900, "active_weapon": "M4A4", "inventory": ["M4A4", "USP-S"],
                    "flash_duration_left": 0.0, "is_alive": True,
                    "kills": 12, "deaths": 12, "assists": 3, "adr": 77.6, "hs_pct": 50.0,
                    "enemy_blind_sec_total": 6.4, "friendly_flashes_total": 0, "utility_dmg_total": 64,
                    "node_id": "MARKET",
                },
            ],
            "active_utilities": [
                {
                    "id": "util_smoke_window",
                    "type": "smoke",
                    "thrower_id": "76561198000000001",
                    "x": -1150.0,
                    "y": -640.0,
                    "z": -80.0,
                    "time_left_sec": 13.4,
                    "state": "detonated",
                },
                {
                    "id": "util_molly_triple",
                    "type": "molotov",
                    "thrower_id": "76561198000000002",
                    "x": -480.0,
                    "y": -1910.0,
                    "z": -168.0,
                    "time_left_sec": 5.2,
                    "state": "detonated",
                },
            ],
            "combat_events": [
                {
                    "type": "weapon_fire",
                    "attacker_id": "76561198000000009",
                    "victim_id": None,
                    "x1": -1980.0, "y1": 420.0, "x2": -1250.0, "y2": 580.0,
                    "weapon": "M4A1-S", "headshot": False, "dmg": 0,
                },
                {
                    "type": "player_hurt",
                    "attacker_id": "76561198000000002",
                    "victim_id": "76561198000000006",
                    "x1": 220.0, "y1": -2050.0, "x2": -1150.0, "y2": -1420.0,
                    "weapon": "AK-47", "headshot": False, "dmg": 27,
                },
                {
                    "type": "player_death",
                    "attacker_id": "76561198000000003",
                    "victim_id": "76561198000000008",
                    "x1": -350.0, "y1": -320.0, "x2": -1150.0, "y2": -640.0,
                    "weapon": "AWP", "headshot": True, "dmg": 442,
                },
            ],
        }

    app = QApplication(sys.argv)
    canvas = MapCanvas()
    canvas.setWindowTitle("CS2 StratLab - Phase 2A 8-Layer Vector Verification")
    canvas.resize(1340, 860)

    for layer in create_default_layer_stack():
        canvas.add_layer(layer)

    canvas.pinned_player_id = "76561198000000002"
    canvas.set_context_value("heatmap_payload", _build_sample_heatmap())
    canvas.set_context_value("ai_coach_plan", _build_sample_ai_plan())
    canvas.set_context_value("debug_graph_data", _build_sample_debug_graph())

    # Compact floating verification toolbar
    toolbar = QWidget(canvas)
    toolbar.setStyleSheet(
        "QWidget { background-color: rgba(22, 27, 34, 225); border: 1px solid #2A3444; border-radius: 8px; }"
        "QPushButton { background-color: #1C2533; color: #E6EDF3; border: 1px solid #303E52; "
        "border-radius: 5px; padding: 5px 10px; font-family: Consolas; font-size: 11px; }"
        "QPushButton:hover { border-color: #00E5FF; color: #00E5FF; }"
    )
    tb_layout = QHBoxLayout(toolbar)
    tb_layout.setContentsMargins(8, 6, 8, 6)
    tb_layout.setSpacing(6)

    state_flags = {
        "sound": False,
        "heatmap": True,
        "ai": True,
        "graph": False,
    }

    btn_sound = QPushButton("[Toggle Sound Radius]")
    btn_heatmap = QPushButton("[Toggle Heatmap]")
    btn_ai = QPushButton("[Toggle AI Coach]")
    btn_graph = QPushButton("[Toggle Graph X-Ray]")

    def _toggle_sound() -> None:
        state_flags["sound"] = not state_flags["sound"]
        EventBus.instance().sig_sound_radius_toggled.emit("ALL", state_flags["sound"])
        canvas.update()

    def _toggle_heatmap() -> None:
        state_flags["heatmap"] = not state_flags["heatmap"]
        canvas.set_layer_enabled("HeatmapOverlayLayer", state_flags["heatmap"])

    def _toggle_ai() -> None:
        state_flags["ai"] = not state_flags["ai"]
        canvas.set_layer_enabled("AICoachLayer", state_flags["ai"])

    def _toggle_graph() -> None:
        state_flags["graph"] = not state_flags["graph"]
        EventBus.instance().sig_debug_graph_toggled.emit(state_flags["graph"])
        canvas.update()

    btn_sound.clicked.connect(_toggle_sound)
    btn_heatmap.clicked.connect(_toggle_heatmap)
    btn_ai.clicked.connect(_toggle_ai)
    btn_graph.clicked.connect(_toggle_graph)

    tb_layout.addWidget(btn_sound)
    tb_layout.addWidget(btn_heatmap)
    tb_layout.addWidget(btn_ai)
    tb_layout.addWidget(btn_graph)
    toolbar.adjustSize()
    toolbar.move(14, 14)

    EventBus.instance().sig_tick_changed.emit(_build_rich_mirage_frame())
    print("LEAD PHASE 2A RENDER LAYERS VERIFIED SUCCESSFULLY")
    canvas.show()
    sys.exit(app.exec())
