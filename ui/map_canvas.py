"""High-performance 2D tactical map viewport and camera host for CS2 StratLab.

Implements:
- CameraState with exact Valve radar world-to-radar and radar-to-screen math.
- BaseRenderLayer abstract interface and BlueprintFallbackLayer.
- MapCanvas QWidget with fault-tolerant LayerStack, cursor-centered zoom,
  right-click pan, player hover/pin hitboxes, and procedural vector HUD overlays.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
import json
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
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QResizeEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import QApplication, QWidget

if __package__ is None or __package__ == "":
    _ROOT_DIR = Path(__file__).resolve().parent.parent
    if str(_ROOT_DIR) not in sys.path:
        sys.path.insert(0, str(_ROOT_DIR))

from core.event_bus import EventBus
from ui.fonts import make_mono_font, make_ui_font


_DEFAULT_MAPS_CONFIG: dict[str, dict[str, Any]] = {
    "de_mirage": {
        "display_name": "Mirage",
        "pos_x": -3230.0,
        "pos_y": 1713.0,
        "scale": 5.0,
        "radar_size": 1024,
        "has_z_split": False,
        "z_split_threshold": None,
        "radar_image": "assets/maps/de_mirage_radar.png",
        "lower_radar_image": None,
    }
}

_ERROR_TOAST_COOLDOWN_SEC: float = 3.0
_HITBOX_RADIUS_RADAR_PX: float = 16.0


@dataclass
class CameraState:
    """Viewport projection state for Valve CS2 1024x1024 radar coordinates."""

    zoom: float = 1.0
    min_zoom: float = 0.4
    max_zoom: float = 6.0
    offset_x: float = 0.0
    offset_y: float = 0.0
    viewport_width: int = 1024
    viewport_height: int = 1024
    radar_size: float = 1024.0
    map_name: str = "de_mirage"
    display_name: str = "Mirage"
    pos_x: float = -3230.0
    pos_y: float = 1713.0
    scale: float = 5.0
    has_z_split: bool = False
    z_split_threshold: float | None = None
    active_floor: str = "UPPER"
    radar_image: str | None = "assets/maps/de_mirage_radar.png"
    lower_radar_image: str | None = None

    def base_scale(self) -> float:
        """Compute fit-to-viewport scale factor, guarded against zero dimensions."""
        if self.viewport_width <= 0 or self.viewport_height <= 0 or self.radar_size <= 0.0:
            return 1.0
        return float(min(self.viewport_width, self.viewport_height)) / self.radar_size

    def effective_scale(self) -> float:
        """Return active pixels-per-radar-pixel scaling factor."""
        return self.base_scale() * self.zoom

    def world_to_radar(self, wx: float, wy: float) -> tuple[float, float]:
        """Project CS2 world coordinates (wx, wy) into 1024x1024 radar space."""
        safe_scale = self.scale if self.scale != 0.0 else 1.0
        px = (wx - self.pos_x) / safe_scale
        py = (self.pos_y - wy) / safe_scale
        return (px, py)

    def radar_to_world(self, px: float, py: float) -> tuple[float, float]:
        """Project 1024x1024 radar coordinates (px, py) back to CS2 world space."""
        wx = self.pos_x + px * self.scale
        wy = self.pos_y - py * self.scale
        return (wx, wy)

    def radar_to_screen(self, px: float, py: float) -> tuple[float, float]:
        """Project radar pixel coordinates into widget screen coordinates."""
        cx = self.viewport_width * 0.5 + self.offset_x
        cy = self.viewport_height * 0.5 + self.offset_y
        eff = self.effective_scale()
        sx = cx + (px - self.radar_size * 0.5) * eff
        sy = cy + (py - self.radar_size * 0.5) * eff
        return (sx, sy)

    def screen_to_radar(self, sx: float, sy: float) -> tuple[float, float]:
        """Project widget screen coordinates back into 1024x1024 radar space."""
        cx = self.viewport_width * 0.5 + self.offset_x
        cy = self.viewport_height * 0.5 + self.offset_y
        eff = self.effective_scale()
        if eff == 0.0:
            return (self.radar_size * 0.5, self.radar_size * 0.5)
        px = (sx - cx) / eff + self.radar_size * 0.5
        py = (sy - cy) / eff + self.radar_size * 0.5
        return (px, py)

    def zoom_at_screen_point(self, factor: float, sx: float, sy: float) -> None:
        """Zoom while keeping the radar point under (sx, sy) stationary."""
        if factor <= 0.0:
            return
        anchor_px, anchor_py = self.screen_to_radar(sx, sy)
        new_zoom = self.zoom * factor
        if new_zoom < self.min_zoom:
            new_zoom = self.min_zoom
        elif new_zoom > self.max_zoom:
            new_zoom = self.max_zoom
        self.zoom = new_zoom
        eff = self.effective_scale()
        self.offset_x = sx - self.viewport_width * 0.5 - (anchor_px - self.radar_size * 0.5) * eff
        self.offset_y = sy - self.viewport_height * 0.5 - (anchor_py - self.radar_size * 0.5) * eff

    def reset(self) -> None:
        """Reset zoom and pan offsets to centered default framing."""
        self.zoom = 1.0
        self.offset_x = 0.0
        self.offset_y = 0.0

    def load_map_config(self, map_name: str, config_dict: dict[str, Any]) -> None:
        """Apply map calibration parameters safely from a config entry."""
        self.map_name = map_name
        self.display_name = str(config_dict.get("display_name", map_name))
        self.pos_x = float(config_dict.get("pos_x", -3230.0))
        self.pos_y = float(config_dict.get("pos_y", 1713.0))
        raw_scale = float(config_dict.get("scale", 5.0))
        self.scale = raw_scale if raw_scale != 0.0 else 5.0
        raw_radar_size = float(config_dict.get("radar_size", 1024.0))
        self.radar_size = raw_radar_size if raw_radar_size > 0.0 else 1024.0
        self.has_z_split = bool(config_dict.get("has_z_split", False))
        threshold = config_dict.get("z_split_threshold", None)
        self.z_split_threshold = float(threshold) if threshold is not None else None
        self.active_floor = "UPPER"
        raw_radar = config_dict.get("radar_image", None)
        self.radar_image = str(raw_radar) if raw_radar else None
        raw_lower = config_dict.get("lower_radar_image", None)
        self.lower_radar_image = str(raw_lower) if raw_lower else None


class BaseRenderLayer(ABC):
    """Abstract base class for all decoupled MapCanvas render layers."""

    def __init__(self, name: str, z_order: int, enabled: bool = True) -> None:
        self.name: str = name
        self.z_order: int = z_order
        self.enabled: bool = enabled

    @abstractmethod
    def render(
        self,
        painter: QPainter,
        frame: dict[str, Any],
        camera: CameraState,
        context: dict[str, Any],
    ) -> None:
        """Render this layer onto the active QPainter."""


class BlueprintFallbackLayer(BaseRenderLayer):
    """Dark esports tactical blueprint grid rendered at z_order 0."""

    def __init__(self) -> None:
        super().__init__(name="BlueprintFallbackLayer", z_order=0, enabled=True)

    def render(
        self,
        painter: QPainter,
        frame: dict[str, Any],
        camera: CameraState,
        context: dict[str, Any],
    ) -> None:
        """Draw the 1024x1024 blueprint box, 16x16 grid, corner brackets, and labels."""
        x0, y0 = camera.radar_to_screen(0.0, 0.0)
        x1, y1 = camera.radar_to_screen(camera.radar_size, camera.radar_size)
        box_rect = QRectF(x0, y0, x1 - x0, y1 - y0)

        # Radar canvas surface (matte obsidian)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#101319"))
        painter.drawRect(box_rect)

        # Subtle 16x16 structural grid
        minor_pen = QPen(QColor("#171C24"), 1.0)
        major_pen = QPen(QColor("#1E2430"), 1.0)
        step = camera.radar_size / 16.0

        for idx in range(1, 16):
            pos = idx * step
            is_major = (idx % 4) == 0
            painter.setPen(major_pen if is_major else minor_pen)

            vx, _ = camera.radar_to_screen(pos, 0.0)
            painter.drawLine(QPointF(vx, y0), QPointF(vx, y1))

            _, hy = camera.radar_to_screen(0.0, pos)
            painter.drawLine(QPointF(x0, hy), QPointF(x1, hy))

        # Hairline outer frame border (calm, no neon glow)
        painter.setPen(QPen(QColor("#242A36"), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(box_rect)

        # Subtle corner alignment ticks
        bracket_len = max(10.0, min(20.0, (x1 - x0) * 0.025))
        bracket_path = QPainterPath()
        bracket_path.moveTo(x0, y0 + bracket_len)
        bracket_path.lineTo(x0, y0)
        bracket_path.lineTo(x0 + bracket_len, y0)
        bracket_path.moveTo(x1 - bracket_len, y0)
        bracket_path.lineTo(x1, y0)
        bracket_path.lineTo(x1, y0 + bracket_len)
        bracket_path.moveTo(x1, y1 - bracket_len)
        bracket_path.lineTo(x1, y1)
        bracket_path.lineTo(x1 - bracket_len, y1)
        bracket_path.moveTo(x0 + bracket_len, y1)
        bracket_path.lineTo(x0, y1)
        bracket_path.lineTo(x0, y1 - bracket_len)

        painter.setPen(QPen(QColor("#384152"), 1.4))
        painter.drawPath(bracket_path)

        # Coordinate axis labels at major ticks
        axis_font = make_mono_font(8)
        painter.setFont(axis_font)
        painter.setPen(QColor("#4B5566"))
        for tick_idx in range(0, 5):
            coord_val = int(tick_idx * (camera.radar_size / 4.0))
            lx, _ = camera.radar_to_screen(float(coord_val), 0.0)
            painter.drawText(QPointF(lx + 4.0, y0 + 13.0), str(coord_val))
            if 0 < tick_idx < 4:
                _, ly = camera.radar_to_screen(0.0, float(coord_val))
                painter.drawText(QPointF(x0 + 5.0, ly - 4.0), str(coord_val))

        # Subtle map name watermark in bottom-right corner of the 1024x1024 frame
        watermark_font = make_ui_font(18, QFont.Weight.Bold)
        painter.setFont(watermark_font)
        painter.setPen(QColor(139, 158, 181, 45))
        watermark_text = f"{camera.display_name.upper()} // {camera.map_name.upper()}"
        metrics = QFontMetrics(watermark_font)
        text_w = metrics.horizontalAdvance(watermark_text)
        painter.drawText(QPointF(x1 - text_w - 16.0, y1 - 16.0), watermark_text)


class MapCanvas(QWidget):
    """Plug-and-play 2D tactical map viewport powered by QPainter."""

    def __init__(self, parent: QWidget | None = None, connect_bus: bool = True) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(320, 240)

        self._project_root: Path = Path(__file__).resolve().parent.parent
        self.maps_config: dict[str, dict[str, Any]] = self._load_maps_config()

        self.camera: CameraState = CameraState()
        self._layers: list[BaseRenderLayer] = []
        self._layer_error_timestamps: dict[str, float] = {}

        self.current_frame: dict[str, Any] = self._empty_frame()
        self.extra_context: dict[str, Any] = {}
        self.hovered_player_id: str | None = None
        self.pinned_player_id: str | None = None

        self._is_panning: bool = False
        self._pan_button: Qt.MouseButton | None = None
        self._pan_start_pos: QPointF = QPointF(0.0, 0.0)
        self._pan_moved_dist: float = 0.0
        self._last_pan_pos: QPointF = QPointF(0.0, 0.0)
        self._space_pan_held: bool = False
        self.show_match_hud: bool = True
        self.interaction_handler: Any = None

        self.load_map("de_mirage")
        self.add_layer(BlueprintFallbackLayer())
        if connect_bus:
            self._connect_event_bus()

    @staticmethod
    def _empty_frame() -> dict[str, Any]:
        """Return a safe default TickFrameDict when no match frame is loaded."""
        return {
            "tick": 0,
            "round_num": 1,
            "time_remaining_sec": 115.0,
            "bomb_state": "carried",
            "t_score": 0,
            "ct_score": 0,
            "players": [],
            "active_utilities": [],
            "combat_events": [],
        }

    def _load_maps_config(self) -> dict[str, dict[str, Any]]:
        """Load config/maps_config.json via frozen-safe resource_path with safe fallback."""
        from core.paths import get_bundle_root, resource_path

        self._project_root = get_bundle_root()
        config_path = resource_path("config/maps_config.json")
        if not config_path.is_file():
            return dict(_DEFAULT_MAPS_CONFIG)
        try:
            with config_path.open("r", encoding="utf-8") as handle:
                parsed = json.load(handle)
            if isinstance(parsed, dict) and parsed:
                return parsed
        except (OSError, json.JSONDecodeError):
            pass
        return dict(_DEFAULT_MAPS_CONFIG)

    def _connect_event_bus(self) -> None:
        """Subscribe to global EventBus signals."""
        bus = EventBus.instance()
        bus.sig_tick_changed.connect(self.set_frame)
        bus.sig_tactic_phase_frame.connect(self.set_frame)
        bus.sig_player_unpinned.connect(self._on_player_unpinned)
        bus.sig_demo_loaded.connect(self._on_demo_loaded)

    def load_map(self, map_name: str) -> None:
        """Switch camera calibration to the requested map name."""
        key = map_name.strip().lower() if isinstance(map_name, str) else "de_mirage"
        config_entry = self.maps_config.get(key)
        if config_entry is None:
            config_entry = self.maps_config.get("de_mirage", _DEFAULT_MAPS_CONFIG["de_mirage"])
            key = "de_mirage"
        self.camera.load_map_config(key, config_entry)
        self.camera.reset()
        self.update()

    def set_frame(self, frame: dict[str, Any]) -> None:
        """Update the active TickFrameDict and trigger a viewport repaint."""
        if not isinstance(frame, dict):
            return
        self.current_frame = frame
        self._sync_pinned_player_floor()
        self.update()

    def reset_view(self) -> None:
        """Reset camera zoom and pan to default framing."""
        self.camera.reset()
        self.update()

    def zoom_in(self) -> None:
        """Zoom in smoothly around the center of the viewport."""
        self.camera.zoom_at_screen_point(1.18, self.width() * 0.5, self.height() * 0.5)
        self.update()

    def zoom_out(self) -> None:
        """Zoom out smoothly around the center of the viewport."""
        self.camera.zoom_at_screen_point(1.0 / 1.18, self.width() * 0.5, self.height() * 0.5)
        self.update()

    def set_context_value(self, key: str, value: Any) -> None:
        """Store shared overlay state (heatmap, AI plan, debug graph) and repaint."""
        self.extra_context[key] = value
        self.update()

    def clear_state(self) -> None:
        """Reset frame, pinned/hovered state, and dynamic overlay context cleanly."""
        self.current_frame = self._empty_frame()
        self.extra_context.clear()
        self.hovered_player_id = None
        self.pinned_player_id = None
        self.camera.reset()
        self.update()

    def _on_player_unpinned(self) -> None:
        """Clear pinned player state when requested by EventBus."""
        self.pinned_player_id = None
        self.update()

    @property
    def map_name(self) -> str:
        """Return the currently loaded map identifier."""
        return self.camera.map_name

    def _on_demo_loaded(self, payload: dict[str, Any]) -> None:
        """Load map calibration and initial frame from a MatchPayloadDict cleanly."""
        if not isinstance(payload, dict):
            return
        self.pinned_player_id = None
        self.hovered_player_id = None
        self.extra_context.pop("heatmap_payload", None)
        self.extra_context.pop("ai_coach_plan", None)
        map_name = str(payload.get("map_name", "de_mirage"))
        self.load_map(map_name)
        frames = payload.get("frames")
        if isinstance(frames, list) and len(frames) > 0 and isinstance(frames[0], dict):
            self.set_frame(frames[0])

    def _sync_pinned_player_floor(self) -> None:
        """Auto-sync active_floor on split-floor maps for the currently pinned player."""
        if not self.camera.has_z_split or self.camera.z_split_threshold is None:
            return
        if self.pinned_player_id is None:
            return
        players = self.current_frame.get("players", [])
        if not isinstance(players, list):
            return
        for player in players:
            if isinstance(player, dict) and player.get("steam_id") == self.pinned_player_id:
                z_val = float(player.get("z", 0.0))
                self.camera.active_floor = "LOWER" if z_val < self.camera.z_split_threshold else "UPPER"
                return

    # ------------------------------------------------------------------
    # Plug-and-Play LayerStack API (explicit inline insertion sort)
    # ------------------------------------------------------------------

    def add_layer(self, layer: BaseRenderLayer) -> None:
        """Insert or replace a render layer while keeping z_order ascending."""
        replaced = False
        for idx in range(len(self._layers)):
            if self._layers[idx].name == layer.name:
                self._layers[idx] = layer
                replaced = True
                break
        if not replaced:
            self._layers.append(layer)

        # Inline insertion sort by ascending z_order (no built-in sort/sorted)
        for i in range(1, len(self._layers)):
            current = self._layers[i]
            j = i - 1
            while j >= 0 and self._layers[j].z_order > current.z_order:
                self._layers[j + 1] = self._layers[j]
                j -= 1
            self._layers[j + 1] = current

        self.update()

    def remove_layer(self, name: str) -> bool:
        """Remove a render layer by name. Returns True if removed."""
        for idx in range(len(self._layers)):
            if self._layers[idx].name == name:
                del self._layers[idx]
                self.update()
                return True
        return False

    def set_layer_enabled(self, name: str, enabled: bool) -> bool:
        """Enable or disable a render layer by name. Returns True if found."""
        layer = self.get_layer(name)
        if layer is None:
            return False
        layer.enabled = bool(enabled)
        self.update()
        return True

    def get_layer(self, name: str) -> BaseRenderLayer | None:
        """Retrieve a render layer by name, or None if not registered."""
        for layer in self._layers:
            if layer.name == name:
                return layer
        return None

    def list_layer_names(self) -> list[str]:
        """Return registered layer names in ascending z_order."""
        return [layer.name for layer in self._layers]

    # ------------------------------------------------------------------
    # Hitbox & Player Lookup
    # ------------------------------------------------------------------

    def _find_player_at_screen_pos(self, sx: float, sy: float) -> dict[str, Any] | None:
        """Return the closest alive player within 16.0 radar pixels of (sx, sy)."""
        players = self.current_frame.get("players", [])
        if not isinstance(players, list) or not players:
            return None

        cursor_rx, cursor_ry = self.camera.screen_to_radar(sx, sy)
        closest_player: dict[str, Any] | None = None
        closest_dist = _HITBOX_RADIUS_RADAR_PX

        for player in players:
            if not isinstance(player, dict):
                continue
            if not player.get("is_alive", True):
                continue
            px, py = self.camera.world_to_radar(
                float(player.get("x", 0.0)),
                float(player.get("y", 0.0)),
            )
            dist = math.hypot(cursor_rx - px, cursor_ry - py)
            if dist < closest_dist:
                closest_dist = dist
                closest_player = player

        return closest_player

    def _get_player_by_id(self, steam_id: str | None) -> dict[str, Any] | None:
        """Find a player dictionary in current_frame by steam_id."""
        if steam_id is None:
            return None
        players = self.current_frame.get("players", [])
        if not isinstance(players, list):
            return None
        for player in players:
            if isinstance(player, dict) and player.get("steam_id") == steam_id:
                return player
        return None

    # ------------------------------------------------------------------
    # Qt Event Handlers
    # ------------------------------------------------------------------

    def resizeEvent(self, event: QResizeEvent) -> None:
        """Keep CameraState viewport dimensions synchronized with widget size."""
        self.camera.viewport_width = max(1, event.size().width())
        self.camera.viewport_height = max(1, event.size().height())
        super().resizeEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        """Smooth cursor-centered zoom on mouse wheel scroll."""
        delta_y = event.angleDelta().y()
        if delta_y == 0:
            event.ignore()
            return
        factor = 1.15 if delta_y > 0 else (1.0 / 1.15)
        pos = event.position()
        self.camera.zoom_at_screen_point(factor, pos.x(), pos.y())
        self.update()
        event.accept()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """Handle panning (Middle/Right/Space+Left), Tactic interaction, and player pinning."""
        pos = event.position()
        btn = event.button()

        if btn == Qt.MouseButton.MiddleButton or (btn == Qt.MouseButton.LeftButton and self._space_pan_held):
            self._is_panning = True
            self._pan_button = btn
            self._pan_start_pos = pos
            self._last_pan_pos = pos
            self._pan_moved_dist = 0.0
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return

        if btn == Qt.MouseButton.RightButton:
            self._is_panning = True
            self._pan_button = btn
            self._pan_start_pos = pos
            self._last_pan_pos = pos
            self._pan_moved_dist = 0.0
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return

        if btn == Qt.MouseButton.LeftButton:
            if callable(self.interaction_handler):
                rx, ry = self.camera.screen_to_radar(pos.x(), pos.y())
                wx, wy = self.camera.radar_to_world(rx, ry)
                if self.interaction_handler("press", wx, wy, btn):
                    self.update()
                    event.accept()
                    return
            hit_player = self._find_player_at_screen_pos(pos.x(), pos.y())
            if hit_player is not None:
                self.pinned_player_id = str(hit_player.get("steam_id", ""))
                self._sync_pinned_player_floor()
                EventBus.instance().sig_player_pinned.emit(hit_player)
                self.update()
            event.accept()
            return

        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        """Handle camera panning, Tactic Board dragging, and player hover detection."""
        pos = event.position()
        if self._is_panning:
            dx = pos.x() - self._last_pan_pos.x()
            dy = pos.y() - self._last_pan_pos.y()
            self._pan_moved_dist += math.hypot(dx, dy)
            self.camera.offset_x += dx
            self.camera.offset_y += dy
            self._last_pan_pos = pos
            self.update()
            event.accept()
            return

        if callable(self.interaction_handler):
            rx, ry = self.camera.screen_to_radar(pos.x(), pos.y())
            wx, wy = self.camera.radar_to_world(rx, ry)
            if self.interaction_handler("move", wx, wy, event.buttons()):
                self.update()
                event.accept()
                return

        hit_player = self._find_player_at_screen_pos(pos.x(), pos.y())
        new_hover_id = str(hit_player.get("steam_id")) if hit_player is not None else None
        if new_hover_id != self.hovered_player_id:
            self.hovered_player_id = new_hover_id
            if new_hover_id is not None:
                self.setCursor(Qt.CursorShape.PointingHandCursor)
            else:
                self.unsetCursor()
            self.update()

        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        """End camera pan, trigger context menu on short right-click, or finish Tactic drag."""
        btn = event.button()
        if self._is_panning and (btn == self._pan_button or btn in (Qt.MouseButton.RightButton, Qt.MouseButton.MiddleButton, Qt.MouseButton.LeftButton)):
            was_right = self._pan_button == Qt.MouseButton.RightButton
            moved = self._pan_moved_dist
            self._is_panning = False
            self._pan_button = None
            if self.hovered_player_id is not None:
                self.setCursor(Qt.CursorShape.PointingHandCursor)
            else:
                self.unsetCursor()
            # Short right-click (<= 4px drag) triggers Tactic Board context menu
            if was_right and moved <= 4.0 and callable(self.interaction_handler):
                pos = event.position()
                rx, ry = self.camera.screen_to_radar(pos.x(), pos.y())
                wx, wy = self.camera.radar_to_world(rx, ry)
                self.interaction_handler("context_menu", wx, wy, event.globalPosition().toPoint())
            event.accept()
            return
        if btn == Qt.MouseButton.LeftButton and callable(self.interaction_handler):
            pos = event.position()
            rx, ry = self.camera.screen_to_radar(pos.x(), pos.y())
            wx, wy = self.camera.radar_to_world(rx, ry)
            if self.interaction_handler("release", wx, wy, btn):
                self.update()
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        """Reset camera on right double-click, or edit object on left double-click in Tactic Board."""
        if event.button() == Qt.MouseButton.RightButton:
            self._is_panning = False
            self._pan_button = None
            self.unsetCursor()
            self.reset_view()
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and callable(self.interaction_handler):
            pos = event.position()
            rx, ry = self.camera.screen_to_radar(pos.x(), pos.y())
            wx, wy = self.camera.radar_to_world(rx, ry)
            if self.interaction_handler("double_click", wx, wy, event.button()):
                self.update()
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Handle Space-pan in Tactic Board mode."""
        if event.key() == Qt.Key.Key_Space and callable(self.interaction_handler) and not event.isAutoRepeat():
            self._space_pan_held = True
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:
        """Release Space-pan cursor."""
        if event.key() == Qt.Key.Key_Space and self._space_pan_held and not event.isAutoRepeat():
            self._space_pan_held = False
            if not self._is_panning:
                self.unsetCursor()
            event.accept()
            return
        super().keyReleaseEvent(event)

    # ------------------------------------------------------------------
    # Fault-Tolerant Painting & Embedded Vector HUD
    # ------------------------------------------------------------------

    def paintEvent(self, event: Any) -> None:
        """Render background, fault-isolated LayerStack, hover tag, and HUD."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        # Viewport background (deep matte obsidian)
        painter.fillRect(self.rect(), QColor("#0B0D11"))

        render_context: dict[str, Any] = dict(self.extra_context)
        render_context["hovered_player_id"] = self.hovered_player_id
        render_context["pinned_player_id"] = self.pinned_player_id
        render_context["map_config"] = self.maps_config.get(self.camera.map_name, {})
        render_context["project_root"] = str(self._project_root)

        for layer in self._layers:
            if not layer.enabled:
                continue
            painter.save()
            try:
                layer.render(painter, self.current_frame, self.camera, render_context)
            except Exception as exc:
                self._report_layer_error(layer.name, exc)
            finally:
                painter.restore()

        # Screen-space overlays drawn after all map layers
        self._draw_hover_callout(painter)
        self._draw_top_center_hud(painter)
        self._draw_bottom_left_telemetry(painter)

        painter.end()

    def _report_layer_error(self, layer_name: str, exc: Exception) -> None:
        """Emit a rate-limited ERROR toast when a render layer raises."""
        now = time.monotonic()
        last_ts = self._layer_error_timestamps.get(layer_name, 0.0)
        if now - last_ts >= _ERROR_TOAST_COOLDOWN_SEC:
            self._layer_error_timestamps[layer_name] = now
            EventBus.instance().emit_toast(
                "ERROR",
                f"Render layer '{layer_name}' error: {exc}",
            )

    def _draw_hover_callout(self, painter: QPainter) -> None:
        """Draw a screen-space callout tag above the hovered player."""
        player = self._get_player_by_id(self.hovered_player_id)
        if player is None or not player.get("is_alive", True):
            return

        px, py = self.camera.world_to_radar(
            float(player.get("x", 0.0)),
            float(player.get("y", 0.0)),
        )
        sx, sy = self.camera.radar_to_screen(px, py)

        name = str(player.get("name", "Player"))
        hp = int(player.get("hp", 0))
        weapon = str(player.get("active_weapon", "Knife"))
        side = str(player.get("side", "T")).upper()
        accent = QColor("#FFB300") if side == "T" else QColor("#00E5FF")

        label_text = f"{name} | {hp} HP | {weapon}"
        font = make_mono_font(9, QFont.Weight.DemiBold)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        text_w = metrics.horizontalAdvance(label_text)
        text_h = metrics.height()

        pad_x = 10.0
        pad_y = 5.0
        tag_w = text_w + pad_x * 2.0
        tag_h = text_h + pad_y * 2.0
        tag_x = sx - tag_w * 0.5
        tag_y = sy - 22.0 - tag_h

        # Keep tag inside viewport bounds
        tag_x = max(8.0, min(float(self.width()) - tag_w - 8.0, tag_x))
        if tag_y < 8.0:
            tag_y = sy + 20.0

        tag_rect = QRectF(tag_x, tag_y, tag_w, tag_h)
        painter.save()
        painter.setBrush(QColor(18, 24, 33, 235))
        painter.setPen(QPen(accent, 1.2))
        painter.drawRoundedRect(tag_rect, 6.0, 6.0)

        painter.setPen(QColor("#E6EDF3"))
        painter.drawText(
            tag_rect,
            Qt.AlignmentFlag.AlignCenter,
            label_text,
        )
        painter.restore()

    def _draw_top_center_hud(self, painter: QPainter) -> None:
        """Draw the HLTV-style Top-Center Broadcast Scoreboard, Clock, Map, Bomb, and Floor HUD."""
        if not self.show_match_hud:
            return
        painter.save()

        t_score = int(self.current_frame.get("t_score", 0))
        ct_score = int(self.current_frame.get("ct_score", 0))
        round_num = int(self.current_frame.get("round_num", 1))
        time_rem = max(0.0, float(self.current_frame.get("time_remaining_sec", 0.0)))
        bomb_state = str(self.current_frame.get("bomb_state", "carried")).lower()
        bomb_left = max(0.0, float(self.current_frame.get("bomb_time_left", time_rem)))

        if bomb_state == "planted":
            clock_text = f"BOMB: {bomb_left:.1f}s"
            is_urgent = True
        else:
            minutes = int(time_rem) // 60
            seconds = int(time_rem) % 60
            clock_text = f"{minutes:02d}:{seconds:02d}"
            is_urgent = time_rem < 10.0

        pill_w = 360.0
        pill_h = 48.0
        pill_x = (self.width() - pill_w) * 0.5
        pill_y = 14.0
        pill_rect = QRectF(pill_x, pill_y, pill_w, pill_h)

        # Glass background pill (refined matte surface + hairline border)
        painter.setBrush(QColor(18, 21, 28, 238))
        border_col = QColor("#D94B4B") if bomb_state == "planted" else QColor("#242A36")
        painter.setPen(QPen(border_col, 1.2 if bomb_state == "planted" else 1.0))
        painter.drawRoundedRect(pill_rect, 8.0, 8.0)

        # Left T color accent bar (#D49B38 tactical sand/gold)
        t_bar = QRectF(pill_x + 8.0, pill_y + 9.0, 3.5, pill_h - 18.0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#D49B38"))
        painter.drawRoundedRect(t_bar, 1.8, 1.8)

        # Right CT color accent bar (#5390D9 tactical steel blue)
        ct_bar = QRectF(pill_x + pill_w - 11.5, pill_y + 9.0, 3.5, pill_h - 18.0)
        painter.setBrush(QColor("#5390D9"))
        painter.drawRoundedRect(ct_bar, 1.8, 1.8)

        # T label and bold score
        side_font = make_ui_font(9, QFont.Weight.DemiBold)
        score_font = make_mono_font(15, QFont.Weight.Bold)
        painter.setFont(side_font)
        painter.setPen(QColor("#D49B38"))
        painter.drawText(
            QRectF(pill_x + 18.0, pill_y, 24.0, pill_h),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            "T",
        )
        painter.setFont(score_font)
        painter.setPen(QColor("#EDF0F5"))
        painter.drawText(
            QRectF(pill_x + 38.0, pill_y, 48.0, pill_h),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignCenter,
            str(t_score),
        )

        # CT bold score and label
        painter.setFont(score_font)
        painter.setPen(QColor("#EDF0F5"))
        painter.drawText(
            QRectF(pill_x + pill_w - 86.0, pill_y, 48.0, pill_h),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignCenter,
            str(ct_score),
        )
        painter.setFont(side_font)
        painter.setPen(QColor("#5390D9"))
        painter.drawText(
            QRectF(pill_x + pill_w - 42.0, pill_y, 24.0, pill_h),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
            "CT",
        )

        # Subtle vertical dividers around center broadcast section
        painter.setPen(QPen(QColor("#242A36"), 1.0))
        painter.drawLine(QPointF(pill_x + 96.0, pill_y + 8.0), QPointF(pill_x + 96.0, pill_y + pill_h - 8.0))
        painter.drawLine(
            QPointF(pill_x + pill_w - 96.0, pill_y + 8.0),
            QPointF(pill_x + pill_w - 96.0, pill_y + pill_h - 8.0),
        )

        # Center round clock / bomb timer and round + map tag
        clock_font = make_mono_font(12, QFont.Weight.Bold)
        painter.setFont(clock_font)
        if bomb_state == "planted":
            flash_alpha = 190 + int(65 * math.sin(time.monotonic() * 7.0))
            painter.setPen(QColor(217, 75, 75, max(140, min(255, flash_alpha))))
        else:
            painter.setPen(QColor("#D94B4B") if is_urgent else QColor("#EDF0F5"))
        painter.drawText(
            QRectF(pill_x + 96.0, pill_y + 4.0, pill_w - 192.0, 23.0),
            Qt.AlignmentFlag.AlignCenter,
            clock_text,
        )

        round_font = make_mono_font(8, QFont.Weight.DemiBold)
        painter.setFont(round_font)
        painter.setPen(QColor("#949EAE"))
        map_tag = self.camera.display_name.upper()
        painter.drawText(
            QRectF(pill_x + 96.0, pill_y + 26.0, pill_w - 192.0, 16.0),
            Qt.AlignmentFlag.AlignCenter,
            f"ROUND {round_num}  |  {map_tag}",
        )

        # Sub-badges below the scoreboard pill
        sub_y = pill_y + pill_h + 6.0
        sub_badges: list[tuple[str, str]] = []
        if bomb_state == "planted":
            sub_badges.append(("BOMB", "C4 PLANTED"))
        elif bomb_state == "dropped":
            sub_badges.append(("BOMB_DROPPED", "C4 DROPPED"))
        if self.camera.has_z_split:
            floor_label = "UPPER LEVEL" if self.camera.active_floor == "UPPER" else "LOWER LEVEL"
            sub_badges.append(("FLOOR", floor_label))

        if sub_badges:
            badge_h = 22.0
            badge_gap = 8.0
            badge_widths: list[float] = []
            badge_font = make_mono_font(8, QFont.Weight.Bold)
            painter.setFont(badge_font)
            b_metrics = QFontMetrics(badge_font)
            for _, text in sub_badges:
                badge_widths.append(float(b_metrics.horizontalAdvance(text)) + 34.0)

            total_w = sum(badge_widths) + badge_gap * (len(badge_widths) - 1)
            cursor_x = (self.width() - total_w) * 0.5

            for idx, (kind, text) in enumerate(sub_badges):
                bw = badge_widths[idx]
                b_rect = QRectF(cursor_x, sub_y, bw, badge_h)

                if kind == "BOMB":
                    border_col = QColor("#FF1744")
                    text_col = QColor("#FF5252")
                elif kind == "BOMB_DROPPED":
                    border_col = QColor("#FFB300")
                    text_col = QColor("#FFD54F")
                else:
                    border_col = QColor("#00E5FF")
                    text_col = QColor("#7CEBFF")

                painter.setBrush(QColor(22, 27, 34, 225))
                painter.setPen(QPen(border_col, 1.0))
                painter.drawRoundedRect(b_rect, 6.0, 6.0)

                icon_cx = cursor_x + 12.0
                icon_cy = sub_y + badge_h * 0.5
                if kind in ("BOMB", "BOMB_DROPPED"):
                    self._draw_c4_vector_icon(painter, icon_cx, icon_cy, border_col)
                else:
                    is_upper = self.camera.active_floor == "UPPER"
                    self._draw_floor_chevron_icon(painter, icon_cx, icon_cy, is_upper, border_col)

                painter.setPen(text_col)
                painter.drawText(
                    QRectF(cursor_x + 22.0, sub_y, bw - 26.0, badge_h),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    text,
                )
                cursor_x += bw + badge_gap

        painter.restore()

    @staticmethod
    def _draw_c4_vector_icon(painter: QPainter, cx: float, cy: float, accent: QColor) -> None:
        """Draw a procedural C4 pack vector glyph centered at (cx, cy)."""
        painter.save()
        body = QPainterPath()
        body.addRoundedRect(QRectF(cx - 5.5, cy - 4.0, 11.0, 8.0), 1.5, 1.5)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(accent, 1.3))
        painter.drawPath(body)

        # Center LED core
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(accent)
        painter.drawEllipse(QPointF(cx, cy), 1.8, 1.8)
        painter.restore()

    @staticmethod
    def _draw_floor_chevron_icon(
        painter: QPainter,
        cx: float,
        cy: float,
        is_upper: bool,
        accent: QColor,
    ) -> None:
        """Draw an upward or downward floor chevron vector glyph."""
        painter.save()
        path = QPainterPath()
        if is_upper:
            path.moveTo(cx - 4.5, cy + 2.5)
            path.lineTo(cx, cy - 2.5)
            path.lineTo(cx + 4.5, cy + 2.5)
        else:
            path.moveTo(cx - 4.5, cy - 2.5)
            path.lineTo(cx, cy + 2.5)
            path.lineTo(cx + 4.5, cy - 2.5)
        painter.setPen(QPen(accent, 1.6))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        painter.restore()

    def _draw_bottom_left_telemetry(self, painter: QPainter) -> None:
        """Draw the subtle bottom-left camera telemetry pill."""
        painter.save()
        telemetry_text = f"{self.camera.display_name} | ZOOM {self.camera.zoom:.2f}x | [R] Reset"
        if self.camera.has_z_split:
            telemetry_text = f"{telemetry_text} | [F] Floor"

        font = make_mono_font(8)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        text_w = metrics.horizontalAdvance(telemetry_text)
        pill_w = text_w + 18.0
        pill_h = 24.0
        pill_x = 14.0
        pill_y = float(self.height()) - pill_h - 14.0

        pill_rect = QRectF(pill_x, pill_y, pill_w, pill_h)
        painter.setBrush(QColor(22, 27, 34, 210))
        painter.setPen(QPen(QColor("#2A3444"), 1.0))
        painter.drawRoundedRect(pill_rect, 6.0, 6.0)

        painter.setPen(QColor("#8B949E"))
        painter.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, telemetry_text)
        painter.restore()


if __name__ == "__main__":
    class _TestPlayerDotLayer(BaseRenderLayer):
        """Temporary standalone test layer drawing team circles and facing notches."""

        def __init__(self) -> None:
            super().__init__(name="_TestPlayerDotLayer", z_order=50, enabled=True)

        def render(
            self,
            painter: QPainter,
            frame: dict[str, Any],
            camera: CameraState,
            context: dict[str, Any],
        ) -> None:
            players = frame.get("players", [])
            pinned_id = context.get("pinned_player_id")
            hovered_id = context.get("hovered_player_id")
            radius = max(7.0, 10.0 * camera.effective_scale())

            for player in players:
                if not player.get("is_alive", True):
                    continue
                px, py = camera.world_to_radar(float(player["x"]), float(player["y"]))
                sx, sy = camera.radar_to_screen(px, py)
                side = str(player.get("side", "T")).upper()
                fill_col = QColor("#FFB300") if side == "T" else QColor("#00E5FF")
                steam_id = str(player.get("steam_id", ""))

                # Directional facing notch
                yaw_rad = math.radians(float(player.get("yaw", 0.0)))
                dx = math.cos(yaw_rad)
                dy = -math.sin(yaw_rad)
                tip = QPointF(sx + dx * (radius + 6.0), sy + dy * (radius + 6.0))
                left = QPointF(sx - dy * (radius * 0.45), sy + dx * (radius * 0.45))
                right = QPointF(sx + dy * (radius * 0.45), sy - dx * (radius * 0.45))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(fill_col)
                painter.drawPolygon(QPolygonF([tip, left, right]))

                # Player circle
                border_col = QColor("#FFFFFF") if steam_id in (pinned_id, hovered_id) else QColor("#0D1117")
                border_w = 2.4 if steam_id == pinned_id else 1.5
                painter.setPen(QPen(border_col, border_w))
                painter.setBrush(fill_col)
                painter.drawEllipse(QPointF(sx, sy), radius, radius)

    class _FaultyTestLayer(BaseRenderLayer):
        """Temporary layer used to assert fault isolation in LayerStack."""

        def __init__(self) -> None:
            super().__init__(name="_FaultyTestLayer", z_order=25, enabled=True)

        def render(
            self,
            painter: QPainter,
            frame: dict[str, Any],
            camera: CameraState,
            context: dict[str, Any],
        ) -> None:
            raise RuntimeError("Intentional fault isolation verification error")

    def _build_mock_mirage_frame() -> dict[str, Any]:
        """Build a realistic 10-player de_mirage TickFrameDict for interactive testing."""
        return {
            "tick": 14820,
            "round_num": 16,
            "time_remaining_sec": 74.5,
            "bomb_state": "carried",
            "t_score": 7,
            "ct_score": 8,
            "players": [
                {
                    "steam_id": "76561198000000001", "name": "karrigan", "side": "T",
                    "x": 380.0, "y": -1450.0, "z": -160.0, "yaw": 165.0, "velocity": 215.0,
                    "hp": 100, "armor": 100, "has_helmet": True, "has_defuser": False, "has_c4": True,
                    "money": 4150, "active_weapon": "AK-47", "inventory": ["AK-47", "Glock-18", "Smoke", "Flash"],
                    "flash_duration_left": 0.0, "is_alive": True,
                    "kills": 11, "deaths": 10, "assists": 5, "adr": 76.4, "hs_pct": 45.5,
                    "enemy_blind_sec_total": 14.2, "friendly_flashes_total": 1, "utility_dmg_total": 142,
                    "node_id": "A_RAMP",
                },
                {
                    "steam_id": "76561198000000002", "name": "ropz", "side": "T",
                    "x": 220.0, "y": -2050.0, "z": -40.0, "yaw": 120.0, "velocity": 130.0,
                    "hp": 94, "armor": 96, "has_helmet": True, "has_defuser": False, "has_c4": False,
                    "money": 5300, "active_weapon": "AK-47", "inventory": ["AK-47", "Glock-18", "Molotov"],
                    "flash_duration_left": 0.0, "is_alive": True,
                    "kills": 17, "deaths": 8, "assists": 3, "adr": 98.1, "hs_pct": 64.7,
                    "enemy_blind_sec_total": 8.5, "friendly_flashes_total": 0, "utility_dmg_total": 88,
                    "node_id": "PALACE",
                },
                {
                    "steam_id": "76561198000000003", "name": "broky", "side": "T",
                    "x": -350.0, "y": -320.0, "z": -168.0, "yaw": 180.0, "velocity": 0.0,
                    "hp": 100, "armor": 100, "has_helmet": True, "has_defuser": False, "has_c4": False,
                    "money": 2900, "active_weapon": "AWP", "inventory": ["AWP", "Deagle", "Smoke"],
                    "flash_duration_left": 0.0, "is_alive": True,
                    "kills": 15, "deaths": 7, "assists": 2, "adr": 84.3, "hs_pct": 26.7,
                    "enemy_blind_sec_total": 3.1, "friendly_flashes_total": 0, "utility_dmg_total": 40,
                    "node_id": "TOP_MID",
                },
                {
                    "steam_id": "76561198000000004", "name": "frozen", "side": "T",
                    "x": -980.0, "y": 540.0, "z": -80.0, "yaw": 175.0, "velocity": 185.0,
                    "hp": 82, "armor": 90, "has_helmet": True, "has_defuser": False, "has_c4": False,
                    "money": 3600, "active_weapon": "AK-47", "inventory": ["AK-47", "Glock-18", "HE"],
                    "flash_duration_left": 0.0, "is_alive": True,
                    "kills": 13, "deaths": 9, "assists": 4, "adr": 81.2, "hs_pct": 53.8,
                    "enemy_blind_sec_total": 10.4, "friendly_flashes_total": 0, "utility_dmg_total": 115,
                    "node_id": "B_APPS",
                },
                {
                    "steam_id": "76561198000000005", "name": "rain", "side": "T",
                    "x": -620.0, "y": -890.0, "z": -168.0, "yaw": 210.0, "velocity": 225.0,
                    "hp": 100, "armor": 100, "has_helmet": True, "has_defuser": False, "has_c4": False,
                    "money": 4800, "active_weapon": "AK-47", "inventory": ["AK-47", "Glock-18", "Flash"],
                    "flash_duration_left": 0.0, "is_alive": True,
                    "kills": 12, "deaths": 11, "assists": 6, "adr": 79.0, "hs_pct": 58.3,
                    "enemy_blind_sec_total": 12.0, "friendly_flashes_total": 1, "utility_dmg_total": 96,
                    "node_id": "CONNECTOR",
                },
                {
                    "steam_id": "76561198000000006", "name": "b1t", "side": "CT",
                    "x": -1150.0, "y": -1420.0, "z": -168.0, "yaw": 10.0, "velocity": 45.0,
                    "hp": 100, "armor": 100, "has_helmet": False, "has_defuser": True, "has_c4": False,
                    "money": 3400, "active_weapon": "M4A1-S", "inventory": ["M4A1-S", "USP-S", "Smoke", "Flash"],
                    "flash_duration_left": 0.0, "is_alive": True,
                    "kills": 16, "deaths": 9, "assists": 2, "adr": 92.5, "hs_pct": 68.8,
                    "enemy_blind_sec_total": 9.2, "friendly_flashes_total": 0, "utility_dmg_total": 72,
                    "node_id": "JUNGLE",
                },
                {
                    "steam_id": "76561198000000007", "name": "Aleksib", "side": "CT",
                    "x": -1420.0, "y": -1920.0, "z": -168.0, "yaw": 25.0, "velocity": 0.0,
                    "hp": 78, "armor": 88, "has_helmet": False, "has_defuser": True, "has_c4": False,
                    "money": 2650, "active_weapon": "M4A4", "inventory": ["M4A4", "USP-S", "Incendiary"],
                    "flash_duration_left": 0.0, "is_alive": True,
                    "kills": 9, "deaths": 11, "assists": 7, "adr": 68.0, "hs_pct": 44.4,
                    "enemy_blind_sec_total": 19.6, "friendly_flashes_total": 0, "utility_dmg_total": 154,
                    "node_id": "CT_TICKET",
                },
                {
                    "steam_id": "76561198000000008", "name": "w0nderful", "side": "CT",
                    "x": -1150.0, "y": -640.0, "z": -80.0, "yaw": 355.0, "velocity": 12.0,
                    "hp": 100, "armor": 100, "has_helmet": False, "has_defuser": False, "has_c4": False,
                    "money": 2100, "active_weapon": "AWP", "inventory": ["AWP", "USP-S", "Smoke"],
                    "flash_duration_left": 0.0, "is_alive": True,
                    "kills": 14, "deaths": 8, "assists": 3, "adr": 82.9, "hs_pct": 21.4,
                    "enemy_blind_sec_total": 4.0, "friendly_flashes_total": 0, "utility_dmg_total": 35,
                    "node_id": "MID_WINDOW",
                },
                {
                    "steam_id": "76561198000000009", "name": "jL", "side": "CT",
                    "x": -1980.0, "y": 420.0, "z": -168.0, "yaw": 15.0, "velocity": 80.0,
                    "hp": 100, "armor": 100, "has_helmet": False, "has_defuser": True, "has_c4": False,
                    "money": 4200, "active_weapon": "M4A1-S", "inventory": ["M4A1-S", "USP-S", "HE", "Smoke"],
                    "flash_duration_left": 0.0, "is_alive": True,
                    "kills": 13, "deaths": 10, "assists": 4, "adr": 85.4, "hs_pct": 53.8,
                    "enemy_blind_sec_total": 7.8, "friendly_flashes_total": 1, "utility_dmg_total": 110,
                    "node_id": "B_SITE",
                },
                {
                    "steam_id": "76561198000000010", "name": "iM", "side": "CT",
                    "x": -1820.0, "y": -260.0, "z": -168.0, "yaw": 75.0, "velocity": 150.0,
                    "hp": 91, "armor": 95, "has_helmet": False, "has_defuser": False, "has_c4": False,
                    "money": 3900, "active_weapon": "M4A4", "inventory": ["M4A4", "USP-S", "Flash"],
                    "flash_duration_left": 0.0, "is_alive": True,
                    "kills": 12, "deaths": 10, "assists": 3, "adr": 77.6, "hs_pct": 50.0,
                    "enemy_blind_sec_total": 6.4, "friendly_flashes_total": 0, "utility_dmg_total": 64,
                    "node_id": "MARKET",
                },
            ],
            "active_utilities": [],
            "combat_events": [],
        }

    app = QApplication(sys.argv)
    canvas = MapCanvas()
    canvas.setWindowTitle("CS2 StratLab - Phase 1A & 1B MapCanvas Verification")
    canvas.resize(1280, 820)

    # Verify LayerStack ordering and removal
    dot_layer = _TestPlayerDotLayer()
    faulty_layer = _FaultyTestLayer()
    canvas.add_layer(dot_layer)
    canvas.add_layer(faulty_layer)
    assert canvas.list_layer_names() == [
        "BlueprintFallbackLayer",
        "_FaultyTestLayer",
        "_TestPlayerDotLayer",
    ], f"Unexpected layer ordering: {canvas.list_layer_names()}"

    # Verify fault isolation during an offscreen paint
    captured_toasts: list[tuple[str, str]] = []
    EventBus.instance().sig_toast_message.connect(
        lambda lvl, msg: captured_toasts.append((lvl, msg))
    )
    canvas.grab()
    assert any(lvl == "ERROR" and "_FaultyTestLayer" in msg for lvl, msg in captured_toasts), (
        "Expected fault isolation to emit an ERROR toast for _FaultyTestLayer"
    )
    assert canvas.remove_layer("_FaultyTestLayer") is True
    assert canvas.remove_layer("_FaultyTestLayer") is False
    assert canvas.list_layer_names() == ["BlueprintFallbackLayer", "_TestPlayerDotLayer"]

    # Wire player pin signal to stdout
    EventBus.instance().sig_player_pinned.connect(
        lambda p: print(f"[PINNED] {p.get('name')} ({p.get('side')}) @ {p.get('node_id')}")
    )

    EventBus.instance().sig_tick_changed.emit(_build_mock_mirage_frame())
    print("LEAD PHASE 1A & 1B VERIFIED SUCCESSFULLY")
    canvas.show()
    sys.exit(app.exec())
