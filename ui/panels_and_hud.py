"""CS2 StratLab Phase 2: BERO command bar, inspector, timeline, and HUD panels.

Presentation layer delivered by BERO. Every widget is a self-contained Qt6
component talking to the shared EventBus singleton, with defensive fallback
imports so the module can run standalone without ImportError.

Design guarantees:
    * Zero text emojis anywhere; all icons and gauges are painted procedurally
      via QPainter, QPainterPath, QPolygonF, and QLinearGradient.
    * Zero built-in deque, queue.Queue, lru_cache, or OrderedDict usage.
    * Weak-reference EventBus forwarders prevent dangling callbacks after
      widget destruction.
"""

from __future__ import annotations

import contextlib
import math
import sys
import time
import weakref
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

# ---------------------------------------------------------------------------
# Import path hardening: allow "python ui/panels_and_hud.py" to work.
# ---------------------------------------------------------------------------

_THIS_FILE = Path(__file__).resolve()
_ROOT_DIR = _THIS_FILE.parent.parent
if __package__ in (None, "") and str(_ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(_ROOT_DIR))

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSize, Qt, QTimer, Signal  # noqa: E402
from PySide6.QtGui import (  # noqa: E402
    QBrush,
    QColor,
    QFont,
    QIcon,
    QKeyEvent,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import (  # noqa: E402
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSlider,
    QStyle,
    QStyleOptionSlider,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

# ---------------------------------------------------------------------------
# Defensive fallback imports (standalone safety)
# ---------------------------------------------------------------------------

try:
    from core.event_bus import EventBus  # noqa: E402
except Exception:  # pragma: no cover - standalone fallback

    class _FallbackSignal:
        """Minimal signal replacement when core.event_bus is absent."""

        def __init__(self) -> None:
            self._callbacks: list[Callable[..., None]] = []

        def connect(self, callback: Callable[..., None]) -> None:
            if callback not in self._callbacks:
                self._callbacks.append(callback)

        def disconnect(self, callback: Callable[..., None]) -> None:
            if callback in self._callbacks:
                self._callbacks.remove(callback)

        def emit(self, *args: Any) -> None:
            for cb in list(self._callbacks):
                with contextlib.suppress(Exception):
                    cb(*args)

    class EventBus(QObject):  # type: ignore[no-redef]
        """Minimal EventBus singleton stand-in for standalone execution."""

        _instance: EventBus | None = None

        sig_demo_loaded = _FallbackSignal()
        sig_tick_changed = _FallbackSignal()
        sig_round_changed = _FallbackSignal()
        sig_player_pinned = _FallbackSignal()
        sig_player_unpinned = _FallbackSignal()
        sig_sound_radius_toggled = _FallbackSignal()
        sig_heatmap_requested = _FallbackSignal()
        sig_ai_analysis_requested = _FallbackSignal()
        sig_debug_graph_toggled = _FallbackSignal()
        sig_tactic_mode_toggled = _FallbackSignal()
        sig_tactic_phase_frame = _FallbackSignal()
        sig_toast_message = _FallbackSignal()

        @classmethod
        def instance(cls) -> EventBus:
            if cls._instance is None:
                cls._instance = cls()
            return cls._instance

        @classmethod
        def reset_instance(cls) -> None:
            cls._instance = None

        def emit_toast(self, level: str, message: str) -> None:
            self.sig_toast_message.emit(str(level).upper(), str(message))


try:
    from core.io_and_structures import TaskQueue  # noqa: E402
except Exception:  # pragma: no cover - standalone fallback

    class _FallbackQNode:
        __slots__ = ("value", "next")

        def __init__(self, value: Any) -> None:
            self.value = value
            self.next: _FallbackQNode | None = None

    class TaskQueue:  # type: ignore[no-redef]
        """Pointer-based FIFO fallback when core.io_and_structures is absent."""

        def __init__(self, max_items: int | None = None) -> None:
            self._head: _FallbackQNode | None = None
            self._tail: _FallbackQNode | None = None
            self._size: int = 0
            self._max_items: int | None = max_items

        def enqueue(self, item: Any) -> None:
            if self._max_items is not None and self._max_items <= 0:
                return
            if self._max_items is not None and self._size >= self._max_items:
                self.dequeue()
            node = _FallbackQNode(item)
            if self._tail is None:
                self._head = node
                self._tail = node
            else:
                self._tail.next = node
                self._tail = node
            self._size += 1

        def dequeue(self) -> Any | None:
            node = self._head
            if node is None:
                return None
            self._head = node.next
            node.next = None
            self._size -= 1
            if self._head is None:
                self._tail = None
            return node.value

        def peek(self) -> Any | None:
            return None if self._head is None else self._head.value

        def is_empty(self) -> bool:
            return self._head is None

        def clear(self) -> None:
            self._head = None
            self._tail = None
            self._size = 0

        def size(self) -> int:
            return self._size

        def to_list(self) -> list[Any]:
            out: list[Any] = []
            cur = self._head
            while cur is not None:
                out.append(cur.value)
                cur = cur.next
            return out


try:
    from core.ds_library import Trie as _ExternalTrie  # noqa: E402
    from core.ds_library import binary_search_tick as _external_binary_search_tick  # noqa: E402
    from core.ds_library import quick_sort as _external_quick_sort  # noqa: E402
except Exception:  # pragma: no cover - standalone fallback
    _ExternalTrie = None
    _external_binary_search_tick = None
    _external_quick_sort = None


def _quick_sort_dicts(items: list[dict[str, Any]], key_name: str, descending: bool = True) -> list[dict[str, Any]]:
    """Sort list of dicts using core.ds_library.quick_sort with insertion-sort fallback."""
    if len(items) <= 1:
        return list(items)
    if _external_quick_sort is not None:
        try:
            res = _external_quick_sort(list(items), key_name=key_name, descending=descending)
            if isinstance(res, list) and len(res) == len(items):
                return res
        except Exception:
            pass
    out = list(items)
    for i in range(1, len(out)):
        cur = out[i]
        cur_k = cur.get(key_name, 0)
        j = i - 1
        while j >= 0:
            prev_k = out[j].get(key_name, 0)
            if not ((prev_k < cur_k) if descending else (prev_k > cur_k)):
                break
            out[j + 1] = out[j]
            j -= 1
        out[j + 1] = cur
    return out


class _FallbackTrie:
    """Simple prefix index used only if core.ds_library.Trie is unavailable."""

    def __init__(self) -> None:
        self._entries: list[tuple[str, dict[str, Any]]] = []

    def insert(self, word: str, meta_data: dict[str, Any]) -> None:
        clean = str(word).strip().lower()
        if not clean:
            return
        self._entries.append((clean, dict(meta_data)))

    def autocomplete(self, prefix: str, limit: int = 8) -> list[dict[str, Any]]:
        key = str(prefix).strip().lower()
        results: list[dict[str, Any]] = []
        for word, meta in self._entries:
            if not key or word.startswith(key) or key in word:
                results.append(dict(meta))
                if len(results) >= limit:
                    break
        return results


def _binary_search_index(values: Sequence[int], target: int) -> int:
    """Return the index of the frame tick closest to ``target``."""
    if not values:
        return 0
    if _external_binary_search_tick is not None:
        try:
            idx = int(_external_binary_search_tick(list(values), int(target)))
            if 0 <= idx < len(values):
                return idx
        except Exception:
            pass
    low = 0
    high = len(values) - 1
    if target <= values[0]:
        return 0
    if target >= values[high]:
        return high
    while low <= high:
        middle = (low + high) // 2
        value = values[middle]
        if value == target:
            return middle
        if value < target:
            low = middle + 1
        else:
            high = middle - 1
    if abs(values[low] - target) < abs(values[high] - target):
        return low
    return high


# ---------------------------------------------------------------------------
# Palette, theme, and constants
# ---------------------------------------------------------------------------

COLOR_BG: str = "#0B0D11"
COLOR_PANEL: str = "#12151C"
COLOR_SURFACE: str = "#181C25"
COLOR_BORDER: str = "#242A36"
COLOR_TEXT: str = "#EDF0F5"
COLOR_MUTED: str = "#949EAE"
COLOR_CYAN: str = "#4C8BF5"
COLOR_AMBER: str = "#D49B38"
COLOR_GREEN: str = "#3BA56B"
COLOR_RED: str = "#D94B4B"
COLOR_T_SIDE: str = "#D49B38"
COLOR_CT_SIDE: str = "#5390D9"

TOAST_VISIBLE_MS: int = 3500
TOAST_DEDUPE_SEC: float = 1.5
TOAST_MAX_CHARS: int = 240
TOAST_MAX_STACK: int = 4
KILLFEED_MAX_ROWS: int = 5
KILLFEED_EXPIRE_SEC: float = 5.0

SCOREBOARD_COLUMNS: tuple[str, ...] = (
    "STATUS",
    "PLAYER",
    "$",
    "K",
    "D",
    "A",
    "HS%",
    "DMG",
    "ADR",
)

WEAPON_COSTS: dict[str, int] = {
    "awp": 4750,
    "m4a4": 3100,
    "m4a1-s": 2900,
    "m4a1_silencer": 2900,
    "ak-47": 2700,
    "ak47": 2700,
    "famas": 2050,
    "galil": 1800,
    "galil ar": 1800,
    "mp9": 1250,
    "mac-10": 1050,
    "deagle": 700,
    "desert eagle": 700,
    "usp-s": 200,
    "glock-18": 200,
    "smoke": 300,
    "smokegrenade": 300,
    "flash": 200,
    "flashbang": 200,
    "molotov": 400,
    "incgrenade": 600,
    "he": 300,
    "hegrenade": 300,
}

# ---------------------------------------------------------------------------
# Procedural QPainterPath Vector Icon Factory (ZERO text emojis)
# ---------------------------------------------------------------------------


def make_vector_icon(kind: str, color: str = COLOR_TEXT, size: int = 16) -> QIcon:
    """Render a procedural vector icon onto a QPixmap using QPainterPath."""
    dpr = 2
    px = size * dpr
    pixmap = QPixmap(px, px)
    pixmap.fill(Qt.GlobalColor.transparent)
    pixmap.setDevicePixelRatio(float(dpr))

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    qcolor = QColor(color)
    pen = QPen(qcolor, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)

    s = float(size)
    if kind == "close":
        path = QPainterPath()
        m = s * 0.24
        path.moveTo(m, m)
        path.lineTo(s - m, s - m)
        path.moveTo(s - m, m)
        path.lineTo(m, s - m)
        painter.drawPath(path)

    elif kind == "play":
        poly = QPolygonF(
            [
                QPointF(s * 0.28, s * 0.18),
                QPointF(s * 0.82, s * 0.50),
                QPointF(s * 0.28, s * 0.82),
            ]
        )
        painter.setBrush(QBrush(qcolor))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawPolygon(poly)

    elif kind == "pause":
        painter.setBrush(QBrush(qcolor))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(QRectF(s * 0.24, s * 0.20, s * 0.18, s * 0.60), 1.5, 1.5)
        painter.drawRoundedRect(QRectF(s * 0.58, s * 0.20, s * 0.18, s * 0.60), 1.5, 1.5)

    elif kind == "step_prev":
        painter.setBrush(QBrush(qcolor))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRect(QRectF(s * 0.20, s * 0.22, s * 0.12, s * 0.56))
        poly = QPolygonF(
            [
                QPointF(s * 0.78, s * 0.22),
                QPointF(s * 0.36, s * 0.50),
                QPointF(s * 0.78, s * 0.78),
            ]
        )
        painter.drawPolygon(poly)

    elif kind == "step_next":
        painter.setBrush(QBrush(qcolor))
        painter.setPen(Qt.PenStyle.NoPen)
        poly = QPolygonF(
            [
                QPointF(s * 0.22, s * 0.22),
                QPointF(s * 0.64, s * 0.50),
                QPointF(s * 0.22, s * 0.78),
            ]
        )
        painter.drawPolygon(poly)
        painter.drawRect(QRectF(s * 0.68, s * 0.22, s * 0.12, s * 0.56))

    elif kind == "sound":
        poly = QPolygonF(
            [
                QPointF(s * 0.14, s * 0.38),
                QPointF(s * 0.30, s * 0.38),
                QPointF(s * 0.48, s * 0.20),
                QPointF(s * 0.48, s * 0.80),
                QPointF(s * 0.30, s * 0.62),
                QPointF(s * 0.14, s * 0.62),
            ]
        )
        painter.setBrush(QBrush(qcolor))
        painter.drawPolygon(poly)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        arc1 = QPainterPath()
        arc1.arcMoveTo(QRectF(s * 0.44, s * 0.30, s * 0.26, s * 0.40), -50)
        arc1.arcTo(QRectF(s * 0.44, s * 0.30, s * 0.26, s * 0.40), -50, 100)
        painter.drawPath(arc1)
        arc2 = QPainterPath()
        arc2.arcMoveTo(QRectF(s * 0.48, s * 0.18, s * 0.40, s * 0.64), -50)
        arc2.arcTo(QRectF(s * 0.48, s * 0.18, s * 0.40, s * 0.64), -50, 100)
        painter.drawPath(arc2)

    elif kind == "search":
        path = QPainterPath()
        path.addEllipse(QRectF(s * 0.16, s * 0.16, s * 0.46, s * 0.46))
        path.moveTo(s * 0.56, s * 0.56)
        path.lineTo(s * 0.84, s * 0.84)
        painter.drawPath(path)

    elif kind == "shield":
        path = QPainterPath()
        path.moveTo(s * 0.50, s * 0.14)
        path.lineTo(s * 0.82, s * 0.26)
        path.lineTo(s * 0.78, s * 0.60)
        path.quadTo(s * 0.50, s * 0.88, s * 0.50, s * 0.88)
        path.quadTo(s * 0.50, s * 0.88, s * 0.22, s * 0.60)
        path.lineTo(s * 0.18, s * 0.26)
        path.closeSubpath()
        painter.drawPath(path)

    elif kind == "headshot":
        path = QPainterPath()
        path.addEllipse(QRectF(s * 0.24, s * 0.24, s * 0.52, s * 0.52))
        path.moveTo(s * 0.50, s * 0.10)
        path.lineTo(s * 0.50, s * 0.32)
        path.moveTo(s * 0.50, s * 0.68)
        path.lineTo(s * 0.50, s * 0.90)
        path.moveTo(s * 0.10, s * 0.50)
        path.lineTo(s * 0.32, s * 0.50)
        path.moveTo(s * 0.68, s * 0.50)
        path.lineTo(s * 0.90, s * 0.50)
        painter.drawPath(path)

    elif kind == "weapon":
        path = QPainterPath()
        path.moveTo(s * 0.10, s * 0.48)
        path.lineTo(s * 0.76, s * 0.48)
        path.lineTo(s * 0.90, s * 0.44)
        path.lineTo(s * 0.90, s * 0.52)
        path.lineTo(s * 0.64, s * 0.56)
        path.lineTo(s * 0.56, s * 0.74)
        path.lineTo(s * 0.46, s * 0.74)
        path.lineTo(s * 0.50, s * 0.56)
        path.lineTo(s * 0.26, s * 0.56)
        path.lineTo(s * 0.16, s * 0.68)
        path.lineTo(s * 0.10, s * 0.64)
        path.closeSubpath()
        painter.setBrush(QBrush(qcolor))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawPath(path)

    elif kind == "warning":
        poly = QPolygonF(
            [
                QPointF(s * 0.50, s * 0.14),
                QPointF(s * 0.88, s * 0.82),
                QPointF(s * 0.12, s * 0.82),
            ]
        )
        painter.drawPolygon(poly)
        painter.drawLine(QPointF(s * 0.50, s * 0.38), QPointF(s * 0.50, s * 0.60))
        painter.drawPoint(QPointF(s * 0.50, s * 0.72))

    elif kind == "error":
        path = QPainterPath()
        path.addEllipse(QRectF(s * 0.14, s * 0.14, s * 0.72, s * 0.72))
        path.moveTo(s * 0.34, s * 0.34)
        path.lineTo(s * 0.66, s * 0.66)
        path.moveTo(s * 0.66, s * 0.34)
        path.lineTo(s * 0.34, s * 0.66)
        painter.drawPath(path)

    elif kind == "info":
        path = QPainterPath()
        path.addEllipse(QRectF(s * 0.14, s * 0.14, s * 0.72, s * 0.72))
        path.moveTo(s * 0.50, s * 0.44)
        path.lineTo(s * 0.50, s * 0.72)
        painter.drawPath(path)
        painter.drawPoint(QPointF(s * 0.50, s * 0.30))

    elif kind == "chart":
        path = QPainterPath()
        path.moveTo(s * 0.14, s * 0.80)
        path.lineTo(s * 0.38, s * 0.48)
        path.lineTo(s * 0.60, s * 0.62)
        path.lineTo(s * 0.86, s * 0.22)
        painter.drawPath(path)

    elif kind == "graph":
        path = QPainterPath()
        path.moveTo(s * 0.24, s * 0.72)
        path.lineTo(s * 0.50, s * 0.26)
        path.lineTo(s * 0.78, s * 0.66)
        path.lineTo(s * 0.24, s * 0.72)
        painter.drawPath(path)
        painter.setBrush(QBrush(qcolor))
        for cx, cy in ((0.24, 0.72), (0.50, 0.26), (0.78, 0.66)):
            painter.drawEllipse(QPointF(s * cx, s * cy), s * 0.10, s * 0.10)

    elif kind == "tactic":
        path = QPainterPath()
        path.addRoundedRect(QRectF(s * 0.14, s * 0.18, s * 0.72, s * 0.64), 2.0, 2.0)
        path.moveTo(s * 0.28, s * 0.64)
        path.lineTo(s * 0.68, s * 0.34)
        painter.drawPath(path)
        poly = QPolygonF(
            [
                QPointF(s * 0.72, s * 0.30),
                QPointF(s * 0.56, s * 0.32),
                QPointF(s * 0.66, s * 0.46),
            ]
        )
        painter.setBrush(QBrush(qcolor))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawPolygon(poly)

    painter.end()
    return QIcon(pixmap)


# ---------------------------------------------------------------------------
# Utility helpers
# ---------------------------------------------------------------------------


def _mono(size: int, bold: bool = False) -> QFont:
    """Return the monospace UI font used across every panel."""
    from ui.fonts import make_mono_font
    weight = QFont.Weight.Bold if bold else QFont.Weight.Normal
    return make_mono_font(size, weight)


def _make_label(text: str, color: str, size: int, bold: bool = False) -> QLabel:
    """Create a transparent monospace label with a fixed colour."""
    label = QLabel(text)
    label.setFont(_mono(size, bold))
    label.setStyleSheet(f"color: {color}; background: transparent; border: none;")
    return label


def _make_button(
    text: str,
    checkable: bool = False,
    accent: bool = False,
    icon_kind: str | None = None,
    icon_color: str = COLOR_TEXT,
) -> QPushButton:
    """Create a compact command button with optional procedural vector icon."""
    button = QPushButton(text)
    button.setFont(_mono(9, True))
    if checkable:
        button.setCheckable(True)
    if accent:
        button.setObjectName("AccentT")
    if icon_kind:
        button.setIcon(make_vector_icon(icon_kind, icon_color, 14))
        button.setIconSize(QSize(14, 14))
    return button


def _as_int(value: Any, default: int = 0) -> int:
    """Coerce a loose scalar into int, tolerating None and numeric strings."""
    if value is None:
        return default
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return default


def _as_float(value: Any, default: float = 0.0) -> float:
    """Coerce a loose scalar into float, tolerating None and bad strings."""
    if value is None:
        return default
    if isinstance(value, bool):
        return float(value)
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return default


def _as_text(value: Any, default: str = "") -> str:
    """Coerce a loose scalar into a stripped string."""
    if value is None:
        return default
    text = str(value).strip()
    return text if text else default


def _clamp_text(message: str, limit: int = TOAST_MAX_CHARS) -> str:
    """Collapse whitespace and clamp a toast string to the display budget."""
    text = " ".join(str(message).split())
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def _side_color(side: str) -> str:
    """Return the accent colour for a team side label."""
    return COLOR_CT_SIDE if str(side).strip().upper() == "CT" else COLOR_T_SIDE


def _side_rank(side: str) -> int:
    """Order T players before CT players in tabular views."""
    return 0 if str(side).strip().upper() == "T" else 1


def _connect(signal: Any, widget: QObject, callback: Callable[..., None]) -> None:
    """Subscribe a widget to a signal through a weak forwarder."""
    reference = weakref.ref(widget)

    def forwarder(*args: Any) -> None:
        target = reference()
        if target is None:
            return
        callback(target, *args)

    signal.connect(forwarder)


def _call_parent(parent: QObject | None, method_name: str, *args: Any) -> bool:
    """Call an optional window behaviour, reporting whether it existed."""
    if parent is None:
        return False
    method = getattr(parent, method_name, None)
    if not callable(method):
        return False
    try:
        method(*args)
    except Exception:
        return False
    return True


def _format_clock(seconds: float) -> str:
    """Format a countdown in MM:SS for the timeline readout."""
    total = max(0, int(seconds))
    return f"{total // 60:02d}:{total % 60:02d}"


def _sorted_int_keys(values: Iterable[Any]) -> list[int]:
    """Return unique non-negative ints in ascending order via insertion sort."""
    items: list[int] = []
    seen: set[int] = set()
    for value in values:
        number = _as_int(value, -1)
        if number < 0 or number in seen:
            continue
        seen.add(number)
        items.append(number)
    for index in range(1, len(items)):
        current = items[index]
        cursor = index - 1
        while cursor >= 0 and items[cursor] > current:
            items[cursor + 1] = items[cursor]
            cursor -= 1
        items[cursor + 1] = current
    return items


def _ordered_players(players: Iterable[Any]) -> list[dict[str, Any]]:
    """Return T-then-CT players ordered by kills desc then name via insertion sort."""
    rows = [dict(player) for player in players if isinstance(player, dict)]
    for index in range(1, len(rows)):
        current = rows[index]
        current_key = (
            _side_rank(current.get("side", "T")),
            -_as_int(current.get("kills")),
            _as_text(current.get("name")).lower(),
        )
        cursor = index - 1
        while cursor >= 0:
            other = rows[cursor]
            other_key = (
                _side_rank(other.get("side", "T")),
                -_as_int(other.get("kills")),
                _as_text(other.get("name")).lower(),
            )
            if other_key <= current_key:
                break
            rows[cursor + 1] = other
            cursor -= 1
        rows[cursor + 1] = current
    return rows


def _frame_players(frame: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the list of player dicts held by a tick frame."""
    players = frame.get("players", [])
    if not isinstance(players, list):
        return []
    return [player for player in players if isinstance(player, dict)]


def _player_by_id(frame: dict[str, Any], steam_id: str) -> dict[str, Any] | None:
    """Locate one player dict inside a frame by SteamID."""
    for player in _frame_players(frame):
        if _as_text(player.get("steam_id")) == steam_id:
            return player
    return None


def _names_by_id(frame: dict[str, Any]) -> dict[str, str]:
    """Build a SteamID to display-name map for the current frame."""
    names: dict[str, str] = {}
    for player in _frame_players(frame):
        steam_id = _as_text(player.get("steam_id"))
        if steam_id:
            names[steam_id] = _as_text(player.get("name"), steam_id)
    return names


def _sides_by_id(frame: dict[str, Any]) -> dict[str, str]:
    """Build a SteamID to side map for the current frame."""
    sides: dict[str, str] = {}
    for player in _frame_players(frame):
        steam_id = _as_text(player.get("steam_id"))
        if steam_id:
            sides[steam_id] = _as_text(player.get("side"), "T").upper()
    return sides


def _estimate_player_equip_value(player: dict[str, Any]) -> int:
    """Estimate equipment value from inventory, armor, helmet, and defuser."""
    total = 0
    armor = _as_int(player.get("armor"))
    if armor > 0:
        total += 1000 if bool(player.get("has_helmet", False)) else 650
    if bool(player.get("has_defuser", False)):
        total += 400
    inv = player.get("inventory", [])
    if isinstance(inv, list) and inv:
        for item in inv:
            total += WEAPON_COSTS.get(_as_text(item).lower(), 200)
    else:
        weapon = _as_text(player.get("active_weapon")).lower()
        total += WEAPON_COSTS.get(weapon, 200)
    return total


def _compute_utility_score(player: dict[str, Any]) -> int:
    """Compute a deterministic Leetify-style utility score in [0, 100]."""
    blind_sec = _as_float(player.get("enemy_blind_sec_total"))
    util_dmg = _as_int(player.get("utility_dmg_total"))
    friendly = _as_int(player.get("friendly_flashes_total"))
    raw = 35.0 + min(35.0, blind_sec * 2.8) + min(35.0, util_dmg * 0.22) - friendly * 8.0
    return max(0, min(100, int(round(raw))))


# ---------------------------------------------------------------------------
# Custom-painted HP bar and vector status widgets
# ---------------------------------------------------------------------------


class _HealthBarWidget(QWidget):
    """Custom-painted gradient health bar (0-100) with armor/helmet readout."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(22)
        self._hp: int = 0
        self._armor: int = 0
        self._has_helmet: bool = False

    def set_vitals(self, hp: int, armor: int, has_helmet: bool) -> None:
        self._hp = max(0, min(100, int(hp)))
        self._armor = max(0, min(100, int(armor)))
        self._has_helmet = bool(has_helmet)
        self.update()

    def paintEvent(self, _event: Any) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(1.0, 1.0, max(1.0, self.width() - 2.0), max(1.0, self.height() - 2.0))

        painter.setBrush(QBrush(QColor(COLOR_BG)))
        painter.setPen(QPen(QColor(COLOR_BORDER), 1.0))
        painter.drawRoundedRect(rect, 4.0, 4.0)

        ratio = self._hp / 100.0
        if ratio > 0.0:
            fill_rect = QRectF(rect.x() + 1.0, rect.y() + 1.0, (rect.width() - 2.0) * ratio, rect.height() - 2.0)
            grad = QLinearGradient(fill_rect.topLeft(), fill_rect.topRight())
            if self._hp >= 60:
                grad.setColorAt(0.0, QColor("#00A854"))
                grad.setColorAt(1.0, QColor(COLOR_GREEN))
            elif self._hp >= 25:
                grad.setColorAt(0.0, QColor("#D48A00"))
                grad.setColorAt(1.0, QColor(COLOR_AMBER))
            else:
                grad.setColorAt(0.0, QColor("#B71C1C"))
                grad.setColorAt(1.0, QColor(COLOR_RED))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(grad))
            painter.drawRoundedRect(fill_rect, 3.0, 3.0)

        painter.setFont(_mono(9, True))
        painter.setPen(QPen(QColor(COLOR_TEXT)))
        helmet_tag = "+H" if self._has_helmet else ""
        painter.drawText(
            rect.adjusted(8.0, 0.0, -8.0, 0.0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            f"HP {self._hp:3d}",
        )
        painter.drawText(
            rect.adjusted(8.0, 0.0, -8.0, 0.0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
            f"ARM {self._armor:3d}{helmet_tag}",
        )
        painter.end()


# ---------------------------------------------------------------------------
# Top command bar (with Trie autocomplete search)
# ---------------------------------------------------------------------------


class TopCommandBar(QFrame):
    """Command strip with demo loading, Trie search, coach tools, and overlays."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TopBar")
        self.setFixedHeight(48)
        self._bus = EventBus.instance()
        self._window = parent
        self._trie: Any = _ExternalTrie() if _ExternalTrie is not None else _FallbackTrie()
        self._search_results: list[dict[str, Any]] = []
        self._build_ui()
        self._wire_actions()
        self._wire_state_signals()
        self.refresh_module_badge()

    def _build_ui(self) -> None:
        """Assemble brand, action buttons, Trie autocomplete search, and badge."""
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(6)

        brand = _make_label("COUNTERSTRAT", COLOR_CYAN, 11, True)
        brand.setContentsMargins(0, 0, 6, 0)
        layout.addWidget(brand)

        self.btn_open_demo = _make_button("Open .dem")
        self.btn_load_sim = _make_button("Load Mirage Sim")
        self.btn_ai_coach = _make_button("AI Coach", accent=True)
        self.btn_scan_mistakes = _make_button("Scan Mistakes")
        self.btn_sound_radius = _make_button("Sound Radius", checkable=True, icon_kind="sound", icon_color=COLOR_CYAN)
        self.btn_heatmap = _make_button("Heatmap", checkable=True)
        self.btn_graph_xray = _make_button("Graph X-Ray", checkable=True, icon_kind="graph", icon_color=COLOR_CYAN)
        self.btn_tactic_mode = _make_button("Tactic Mode", checkable=True, icon_kind="tactic", icon_color=COLOR_AMBER)
        self.btn_ds_stats = _make_button("DS Stats", icon_kind="chart", icon_color=COLOR_GREEN)

        for button in self.action_buttons():
            layout.addWidget(button)
        layout.addWidget(self.btn_ds_stats)

        # Trie autocomplete search box
        self.search_input = QLineEdit()
        self.search_input.setFont(_mono(9))
        self.search_input.setPlaceholderText("Search round / player / tactic...")
        self.search_input.setFixedWidth(190)
        self.search_input.setStyleSheet(
            f"QLineEdit {{ background-color: {COLOR_BG}; color: {COLOR_TEXT}; "
            f"border: 1px solid {COLOR_BORDER}; border-radius: 5px; padding: 4px 8px; }}"
            f"QLineEdit:focus {{ border-color: {COLOR_CYAN}; }}"
        )
        self.search_input.addAction(
            make_vector_icon("search", COLOR_MUTED, 14),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        layout.addWidget(self.search_input)

        self.search_popup = QListWidget(self.window() or self)
        self.search_popup.setWindowFlags(Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.search_popup.setFont(_mono(9))
        self.search_popup.setStyleSheet(
            f"QListWidget {{ background-color: {COLOR_PANEL}; color: {COLOR_TEXT}; "
            f"border: 1px solid {COLOR_CYAN}; border-radius: 4px; }}"
            f"QListWidget::item:selected {{ background-color: #112A36; color: {COLOR_CYAN}; }}"
        )
        self.search_popup.hide()

        layout.addStretch(1)

        self.lbl_module_badge = QLabel("Modules: --/-- Live")
        self.lbl_module_badge.setFont(_mono(9, True))
        self.lbl_module_badge.setStyleSheet(
            "background-color: #112A36; color: #00E5FF; border: 1px solid #00E5FF; "
            "border-radius: 5px; padding: 4px 8px;"
        )
        layout.addWidget(self.lbl_module_badge)

    def action_buttons(self) -> list[QPushButton]:
        """Return the 8 primary command buttons in display order."""
        return [
            self.btn_open_demo,
            self.btn_load_sim,
            self.btn_ai_coach,
            self.btn_scan_mistakes,
            self.btn_sound_radius,
            self.btn_heatmap,
            self.btn_graph_xray,
            self.btn_tactic_mode,
        ]

    def _wire_actions(self) -> None:
        self.btn_open_demo.clicked.connect(self._open_demo)
        self.btn_load_sim.clicked.connect(self._load_simulation)
        self.btn_ai_coach.clicked.connect(self._request_ai_analysis)
        self.btn_scan_mistakes.clicked.connect(self._scan_mistakes)
        self.btn_sound_radius.clicked.connect(self._toggle_sound_radius)
        self.btn_heatmap.clicked.connect(self._toggle_heatmap)
        self.btn_graph_xray.clicked.connect(self._toggle_graph_xray)
        self.btn_tactic_mode.clicked.connect(self._toggle_tactic_mode)
        self.btn_ds_stats.clicked.connect(self._show_ds_stats)
        self.search_input.textChanged.connect(self._on_search_changed)
        self.search_popup.itemClicked.connect(self._on_search_item_clicked)

    def _open_demo(self) -> None:
        _call_parent(self._window, "_on_open_demo_clicked")

    def _load_simulation(self) -> None:
        if not _call_parent(self._window, "_load_mirage_simulation"):
            self._bus.emit_toast("INFO", "No simulation loader is attached to this window.")

    def _request_ai_analysis(self) -> None:
        self._bus.sig_ai_analysis_requested.emit()

    def _scan_mistakes(self) -> None:
        _call_parent(self._window, "_run_mistake_scan")

    def _toggle_sound_radius(self) -> None:
        if not _call_parent(self._window, "_toggle_global_sound_radius"):
            self._bus.sig_sound_radius_toggled.emit("ALL", self.btn_sound_radius.isChecked())

    def _toggle_heatmap(self) -> None:
        if not _call_parent(self._window, "_toggle_heatmap_quick"):
            mode = "T_PRESENCE" if self.btn_heatmap.isChecked() else "CLEAR"
            self._bus.sig_heatmap_requested.emit("ALL", mode)

    def _toggle_graph_xray(self) -> None:
        if not _call_parent(self._window, "_toggle_debug_graph"):
            self._bus.sig_debug_graph_toggled.emit(self.btn_graph_xray.isChecked())

    def _toggle_tactic_mode(self) -> None:
        if not _call_parent(self._window, "_toggle_tactic_mode"):
            self._bus.sig_tactic_mode_toggled.emit(self.btn_tactic_mode.isChecked())

    def _show_ds_stats(self) -> None:
        self.refresh_module_badge()
        self._bus.emit_toast(
            "INFO",
            f"DS & Module Telemetry: {self.lbl_module_badge.text()} | Trie Search Ready",
        )

    def _wire_state_signals(self) -> None:
        _connect(self._bus.sig_demo_loaded, self, TopCommandBar._on_demo_loaded)
        _connect(self._bus.sig_sound_radius_toggled, self, TopCommandBar._on_sound_state)
        _connect(self._bus.sig_heatmap_requested, self, TopCommandBar._on_heatmap_state)
        _connect(self._bus.sig_debug_graph_toggled, self, TopCommandBar._on_graph_state)
        _connect(self._bus.sig_tactic_mode_toggled, self, TopCommandBar._on_tactic_state)

    def _on_demo_loaded(self, payload: dict[str, Any]) -> None:
        """Index rounds, players, and default tactics in the Trie."""
        if not isinstance(payload, dict):
            return
        self._trie = _ExternalTrie() if _ExternalTrie is not None else _FallbackTrie()
        frames = payload.get("frames", [])
        snapshots = payload.get("round_snapshots", {})
        if isinstance(snapshots, dict):
            for rnum in _sorted_int_keys(snapshots.keys()):
                fidx = _as_int(snapshots.get(rnum))
                tick = 0
                if isinstance(frames, list) and 0 <= fidx < len(frames):
                    tick = _as_int(frames[fidx].get("tick"))
                meta = {
                    "label": f"Round {rnum} (Tick {tick})",
                    "kind": "round",
                    "round_num": rnum,
                    "frame_idx": fidx,
                    "tick": tick,
                }
                self._trie.insert(f"r{rnum}", meta)
                self._trie.insert(f"round {rnum}", meta)

        if isinstance(frames, list) and frames and isinstance(frames[0], dict):
            for player in _frame_players(frames[0]):
                name = _as_text(player.get("name"))
                sid = _as_text(player.get("steam_id"))
                if name and sid:
                    meta = {
                        "label": f"Player: {name} [{_as_text(player.get('side'), 'T')}]",
                        "kind": "player",
                        "steam_id": sid,
                        "player": dict(player),
                    }
                    self._trie.insert(name.lower(), meta)

        for tactic_name in ("A-Site Execute", "Mid Split", "B-Site Rush"):
            self._trie.insert(
                tactic_name.lower(),
                {"label": f"Tactic: {tactic_name}", "kind": "tactic", "name": tactic_name},
            )

    def index_saved_tactic(self, name: str, meta: dict[str, Any] | None = None) -> None:
        """Register a saved tactic name into the live Trie autocomplete index."""
        clean = _as_text(name)
        if not clean:
            return
        entry = dict(meta or {})
        entry.setdefault("label", f"Tactic: {clean}")
        entry.setdefault("kind", "tactic")
        entry.setdefault("name", clean)
        self._trie.insert(clean.lower(), entry)

    def search_autocomplete(self, prefix: str, limit: int = 8) -> list[dict[str, Any]]:
        """Query the underlying Trie and return deduplicated suggestion metadata."""
        raw = self._trie.autocomplete(prefix.strip().lower(), limit=limit)
        seen: set[str] = set()
        results: list[dict[str, Any]] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            label = _as_text(item.get("label"))
            if not label or label in seen:
                continue
            seen.add(label)
            results.append(item)
        return results

    def _on_search_changed(self, text: str) -> None:
        prefix = text.strip()
        if not prefix:
            self.search_popup.hide()
            return
        self._search_results = self.search_autocomplete(prefix, limit=8)
        self.search_popup.clear()
        if not self._search_results:
            self.search_popup.hide()
            return
        for entry in self._search_results:
            item = QListWidgetItem(_as_text(entry.get("label")))
            item.setData(Qt.ItemDataRole.UserRole, entry)
            self.search_popup.addItem(item)
        pos = self.search_input.mapToGlobal(self.search_input.rect().bottomLeft())
        self.search_popup.setFixedWidth(max(self.search_input.width(), 220))
        self.search_popup.setFixedHeight(min(200, len(self._search_results) * 26 + 8))
        self.search_popup.move(pos)
        self.search_popup.show()

    def _on_search_item_clicked(self, item: QListWidgetItem) -> None:
        meta = item.data(Qt.ItemDataRole.UserRole)
        self.search_popup.hide()
        if not isinstance(meta, dict):
            return
        kind = _as_text(meta.get("kind"))
        if kind == "round":
            self._bus.sig_round_changed.emit(_as_int(meta.get("round_num"), 1))
        elif kind == "player" and isinstance(meta.get("player"), dict):
            self._bus.sig_player_pinned.emit(dict(meta["player"]))
        elif kind == "tactic":
            self._bus.sig_tactic_mode_toggled.emit(True)
            self._bus.emit_toast("INFO", f"Selected tactic: {_as_text(meta.get('name'))}")

    def _on_sound_state(self, target_id: str, enabled: bool) -> None:
        if _as_text(target_id).upper() == "ALL":
            self.btn_sound_radius.setChecked(bool(enabled))

    def _on_heatmap_state(self, _steam_id: str, mode: str) -> None:
        self.btn_heatmap.setChecked(_as_text(mode).upper() != "CLEAR")

    def _on_graph_state(self, enabled: bool) -> None:
        self.btn_graph_xray.setChecked(bool(enabled))

    def _on_tactic_state(self, enabled: bool) -> None:
        self.btn_tactic_mode.setChecked(bool(enabled))

    def refresh_module_badge(self) -> None:
        status: dict[str, Any] = {}
        bridge = getattr(self._window, "bridge", None) if self._window is not None else None
        if bridge is not None:
            provider = getattr(bridge, "module_status", None)
            if callable(provider):
                try:
                    status = dict(provider())
                except Exception:
                    status = {}
        if status:
            live = sum(1 for value in status.values() if value)
            self.lbl_module_badge.setText(f"Modules: {live}/{len(status)} Live")
            return
        self.lbl_module_badge.setText("Modules: BERO UI Live")

    def module_badge_text(self) -> str:
        return self.lbl_module_badge.text()

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        self.refresh_module_badge()


# ---------------------------------------------------------------------------
# Pin inspector drawer (Leetify-style Utility Card + 6 Heatmap Filters + Top 3 Zones)
# ---------------------------------------------------------------------------


class PinInspectorDrawer(QWidget):
    """Right-side collapsible inspector locked onto the pinned player."""

    HEATMAP_MODES: tuple[str, ...] = (
        "T_PRESENCE",
        "CT_PRESENCE",
        "UTILITY",
        "COMBAT",
        "FIRST_20S",
        "CLEAR",
    )

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumWidth(300)
        self.setMaximumWidth(350)
        self._bus = EventBus.instance()
        self._pinned: dict[str, Any] | None = None
        self._sound_ids: set[str] = set()
        self._samples_by_id: dict[str, list[dict[str, Any]]] = {}
        self._heatmap_buttons: dict[str, QPushButton] = {}
        self._build_ui()
        self._wire_bus()
        self._render()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        outer.addWidget(scroll)

        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(12, 10, 12, 12)
        layout.setSpacing(8)
        scroll.setWidget(body)

        # Header row: team badge + name + alive badge + vector [X] close button
        header_row = QHBoxLayout()
        header_row.setSpacing(6)
        self.lbl_header = _make_label("NO PLAYER PINNED", COLOR_CYAN, 11, True)
        header_row.addWidget(self.lbl_header, stretch=1)

        self.lbl_alive_badge = _make_label("IDLE", COLOR_MUTED, 8, True)
        self.lbl_alive_badge.setStyleSheet(
            f"background-color: {COLOR_BG}; color: {COLOR_MUTED}; "
            f"border: 1px solid {COLOR_BORDER}; border-radius: 4px; padding: 2px 6px;"
        )
        header_row.addWidget(self.lbl_alive_badge)

        self.btn_unpin = _make_button("", icon_kind="close", icon_color=COLOR_RED)
        self.btn_unpin.setFixedSize(26, 26)
        self.btn_unpin.setToolTip("Unpin player")
        self.btn_unpin.clicked.connect(self._unpin)
        header_row.addWidget(self.btn_unpin)
        layout.addLayout(header_row)

        self.lbl_hint = _make_label(
            "Left-click any alive player on the map to inspect telemetry.",
            COLOR_MUTED,
            9,
        )
        self.lbl_hint.setWordWrap(True)
        layout.addWidget(self.lbl_hint)

        # Custom-painted HP/Armor bar
        self.hp_bar = _HealthBarWidget()
        layout.addWidget(self.hp_bar)

        # Combat & Loadout telemetry box
        self.lbl_stats = QLabel("")
        self.lbl_stats.setFont(_mono(9))
        self.lbl_stats.setWordWrap(True)
        self.lbl_stats.setStyleSheet(
            f"background-color: {COLOR_BG}; border: 1px solid {COLOR_BORDER}; "
            f"border-radius: 6px; padding: 8px; color: {COLOR_TEXT};"
        )
        self.lbl_stats.setMinimumHeight(110)
        self.lbl_stats.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.lbl_stats)

        # Leetify-style Utility Card
        util_card = QFrame()
        util_card.setStyleSheet(
            f"QFrame {{ background-color: {COLOR_BG}; border: 1px solid {COLOR_BORDER}; border-radius: 6px; }}"
        )
        util_layout = QVBoxLayout(util_card)
        util_layout.setContentsMargins(8, 6, 8, 6)
        util_layout.setSpacing(3)
        util_header = QHBoxLayout()
        util_header.addWidget(_make_label("UTILITY IMPACT CARD", COLOR_CYAN, 8, True))
        util_header.addStretch(1)
        self.lbl_util_score = _make_label("SCORE --/100", COLOR_GREEN, 9, True)
        util_header.addWidget(self.lbl_util_score)
        util_layout.addLayout(util_header)
        self.lbl_util_details = _make_label(
            "Enemy Blind: 0.0s | Friendly Flash: 0 | Util Dmg: 0",
            COLOR_MUTED,
            8,
        )
        self.lbl_util_details.setWordWrap(True)
        util_layout.addWidget(self.lbl_util_details)
        layout.addWidget(util_card)

        # Personal Sound Radius toggle
        self.btn_player_sound = _make_button(
            "Show Player Sound Radius (1100u)",
            checkable=True,
            icon_kind="sound",
            icon_color=COLOR_CYAN,
        )
        self.btn_player_sound.setToolTip("Toggle 1100-Unit Audible Footstep Ring for Pinned Player")
        self.btn_player_sound.clicked.connect(self._toggle_pinned_sound)
        layout.addWidget(self.btn_player_sound)

        # Personal Heatmap Filter Group (all 6 modes)
        heatmap_title = _make_label("PERSONAL HEATMAP FILTERS", COLOR_MUTED, 8, True)
        heatmap_title.setContentsMargins(0, 4, 0, 0)
        layout.addWidget(heatmap_title)

        row_a = QHBoxLayout()
        row_b = QHBoxLayout()
        row_c = QHBoxLayout()
        mode_rows = (
            ("T_PRESENCE", row_a),
            ("CT_PRESENCE", row_a),
            ("UTILITY", row_b),
            ("COMBAT", row_b),
            ("FIRST_20S", row_c),
            ("CLEAR", row_c),
        )
        mode_tooltips = {
            "T_PRESENCE": "Show Pinned Player T-Side Positional Heatmap",
            "CT_PRESENCE": "Show Pinned Player CT-Side Positional Heatmap",
            "UTILITY": "Show Pinned Player Utility Usage Heatmap",
            "COMBAT": "Show Pinned Player Kill / Death Combat Heatmap",
            "FIRST_20S": "Show Pinned Player First 20 Seconds Opening Heatmap",
            "CLEAR": "Clear Active Personal Heatmap Overlay",
        }
        for mode, row in mode_rows:
            btn = _make_button(mode)
            btn.setToolTip(mode_tooltips.get(mode, f"Heatmap Mode: {mode}"))
            btn.clicked.connect(
                lambda _checked=False, requested=mode: self._request_heatmap(requested)
            )
            self._heatmap_buttons[mode] = btn
            row.addWidget(btn)
        layout.addLayout(row_a)
        layout.addLayout(row_b)
        layout.addLayout(row_c)

        # Top 3 Most Played Zones card
        zones_card = QFrame()
        zones_card.setStyleSheet(
            f"QFrame {{ background-color: {COLOR_BG}; border: 1px solid {COLOR_BORDER}; border-radius: 6px; }}"
        )
        zones_layout = QVBoxLayout(zones_card)
        zones_layout.setContentsMargins(8, 6, 8, 6)
        zones_layout.setSpacing(3)
        zones_layout.addWidget(_make_label("TOP 3 MOST PLAYED ZONES", COLOR_AMBER, 8, True))
        self.lbl_top_zones = _make_label("Pin a player to rank positional zones.", COLOR_MUTED, 8)
        self.lbl_top_zones.setWordWrap(True)
        zones_layout.addWidget(self.lbl_top_zones)
        layout.addWidget(zones_card)

        layout.addStretch(1)

    def _wire_bus(self) -> None:
        _connect(self._bus.sig_demo_loaded, self, PinInspectorDrawer._on_demo_loaded)
        _connect(self._bus.sig_player_pinned, self, PinInspectorDrawer._on_pinned)
        _connect(self._bus.sig_player_unpinned, self, PinInspectorDrawer._on_unpinned)
        _connect(self._bus.sig_tick_changed, self, PinInspectorDrawer._on_tick_changed)

    def _on_demo_loaded(self, payload: dict[str, Any]) -> None:
        if not isinstance(payload, dict):
            return
        samples = payload.get("player_samples_by_id", {})
        if isinstance(samples, dict):
            self._samples_by_id = {
                str(k): list(v) for k, v in samples.items() if isinstance(v, list)
            }
        self._render_top_zones()

    def _on_pinned(self, player: dict[str, Any]) -> None:
        if not isinstance(player, dict):
            return
        self._pinned = dict(player)
        self._render()

    def _on_unpinned(self) -> None:
        self._pinned = None
        self._render()

    def _on_tick_changed(self, frame: dict[str, Any]) -> None:
        if self._pinned is None or not isinstance(frame, dict):
            return
        steam_id = _as_text(self._pinned.get("steam_id"))
        current = _player_by_id(frame, steam_id)
        if current is None:
            return
        self._pinned = dict(current)
        self._render()

    def _compute_top_zones(self, steam_id: str) -> list[tuple[str, float]]:
        samples = self._samples_by_id.get(steam_id, [])
        if not samples:
            return []
        counts: dict[str, int] = {}
        total = 0
        for sample in samples:
            if not isinstance(sample, dict):
                continue
            callout = _as_text(sample.get("callout") or sample.get("node_id"), "UNKNOWN")
            counts[callout] = counts.get(callout, 0) + 1
            total += 1
        if total <= 0:
            return []
        ranked = list(counts.items())
        for i in range(1, len(ranked)):
            cur = ranked[i]
            j = i - 1
            while j >= 0 and ranked[j][1] < cur[1]:
                ranked[j + 1] = ranked[j]
                j -= 1
            ranked[j + 1] = cur
        return [(zone, round((cnt / total) * 100.0, 1)) for zone, cnt in ranked[:3]]

    def _render_top_zones(self) -> None:
        if self._pinned is None:
            self.lbl_top_zones.setText("Pin a player to rank positional zones.")
            return
        sid = _as_text(self._pinned.get("steam_id"))
        top3 = self._compute_top_zones(sid)
        if not top3:
            callout = _as_text(self._pinned.get("node_id"), "UNKNOWN")
            self.lbl_top_zones.setText(f"1. {callout:<14} 100.0%")
            return
        lines: list[str] = []
        for rank, (zone, pct) in enumerate(top3, start=1):
            bars = max(1, int(round(pct / 10.0)))
            meter = "#" * bars + "-" * max(0, 10 - bars)
            lines.append(f"{rank}. {zone:<12} [{meter}] {pct:5.1f}%")
        self.lbl_top_zones.setText("\n".join(lines))

    def _render(self) -> None:
        if self._pinned is None:
            self.lbl_header.setText("NO PLAYER PINNED")
            self.lbl_header.setStyleSheet(
                f"color: {COLOR_CYAN}; background: transparent; border: none;"
            )
            self.lbl_alive_badge.setText("IDLE")
            self.lbl_hint.setText(
                "Left-click any alive player on the map to inspect telemetry."
            )
            self.hp_bar.set_vitals(0, 0, False)
            self.lbl_stats.setText("")
            self.lbl_util_score.setText("SCORE --/100")
            self.lbl_util_details.setText(
                "Enemy Blind: 0.0s | Friendly Flash: 0 | Util Dmg: 0"
            )
            self.btn_player_sound.setEnabled(False)
            self.btn_player_sound.setChecked(False)
            self.btn_unpin.setEnabled(False)
            self._render_top_zones()
            return

        player = self._pinned
        steam_id = _as_text(player.get("steam_id"))
        side = _as_text(player.get("side"), "T").upper()
        accent = _side_color(side)
        name = _as_text(player.get("name"), "Player")
        hp = _as_int(player.get("hp"))
        armor = _as_int(player.get("armor"))
        has_helmet = bool(player.get("has_helmet", False))
        alive = bool(player.get("is_alive", hp > 0))

        self.lbl_header.setText(f"{name} [{side}]")
        self.lbl_header.setStyleSheet(
            f"color: {accent}; background: transparent; border: none;"
        )
        badge_color = COLOR_GREEN if alive else COLOR_RED
        self.lbl_alive_badge.setText("ALIVE" if alive else "DEAD")
        self.lbl_alive_badge.setStyleSheet(
            f"background-color: {COLOR_BG}; color: {badge_color}; "
            f"border: 1px solid {badge_color}; border-radius: 4px; padding: 2px 6px;"
        )
        callout = _as_text(player.get("node_id"), "UNKNOWN")
        self.lbl_hint.setText(f"Callout: {callout} | SteamID: {steam_id}")
        self.hp_bar.set_vitals(hp, armor, has_helmet)

        inventory = player.get("inventory", [])
        inventory_text = (
            ", ".join(str(item) for item in inventory)
            if isinstance(inventory, list) and inventory
            else "None"
        )
        weapon = _as_text(player.get("active_weapon"), "Knife")
        stats_text = (
            f"HP / Armor   : {hp} / {armor}\n"
            f"Money        : ${_as_int(player.get('money'))}\n"
            f"Active Weapon: {weapon}\n"
            f"K / D / A    : {_as_int(player.get('kills'))} / "
            f"{_as_int(player.get('deaths'))} / {_as_int(player.get('assists'))}\n"
            f"ADR / HS%    : {_as_float(player.get('adr')):.1f} / "
            f"{_as_float(player.get('hs_pct')):.1f}%\n"
            f"Inventory    : {inventory_text}"
        )
        self.lbl_stats.setText(stats_text)

        util_score = _compute_utility_score(player)
        score_color = COLOR_GREEN if util_score >= 70 else (COLOR_AMBER if util_score >= 45 else COLOR_RED)
        self.lbl_util_score.setText(f"SCORE {util_score}/100")
        self.lbl_util_score.setStyleSheet(
            f"color: {score_color}; background: transparent; border: none;"
        )
        self.lbl_util_details.setText(
            f"Enemy Blind: {_as_float(player.get('enemy_blind_sec_total')):.1f}s | "
            f"Friendly Flash: {_as_int(player.get('friendly_flashes_total'))} | "
            f"Util Dmg: {_as_int(player.get('utility_dmg_total'))}"
        )

        self.btn_player_sound.setEnabled(True)
        self.btn_player_sound.setChecked(steam_id in self._sound_ids)
        self.btn_unpin.setEnabled(True)
        self._render_top_zones()

    def _toggle_pinned_sound(self) -> None:
        if self._pinned is None:
            return
        steam_id = _as_text(self._pinned.get("steam_id"))
        if not steam_id:
            return
        enabled = steam_id not in self._sound_ids
        if enabled:
            self._sound_ids.add(steam_id)
        else:
            self._sound_ids.discard(steam_id)
        self.btn_player_sound.setChecked(enabled)
        self._bus.sig_sound_radius_toggled.emit(steam_id, enabled)

    def _unpin(self) -> None:
        self._bus.sig_player_unpinned.emit()

    def _request_heatmap(self, mode: str) -> None:
        target = "ALL"
        if self._pinned is not None:
            target = _as_text(self._pinned.get("steam_id"), "ALL")
        self._bus.sig_heatmap_requested.emit(target, str(mode))

    def header_text(self) -> str:
        return self.lbl_header.text()

    def stats_text(self) -> str:
        return self.lbl_stats.text()

    def pinned_player(self) -> dict[str, Any] | None:
        return None if self._pinned is None else dict(self._pinned)

    def heatmap_modes(self) -> list[str]:
        return list(self._heatmap_buttons.keys())


# ---------------------------------------------------------------------------
# KillMarkerSlider & EconomyLineChartWidget (for TimelineBar)
# ---------------------------------------------------------------------------


class KillMarkerSlider(QSlider):
    """Custom QSlider painting green kill triangles and red death crosses."""

    def __init__(self, orientation: Qt.Orientation = Qt.Orientation.Horizontal, parent: QWidget | None = None) -> None:
        super().__init__(orientation, parent)
        self._kill_ticks: list[int] = []
        self._death_ticks: list[int] = []

    def set_markers(self, kill_ticks: Sequence[int], death_ticks: Sequence[int]) -> None:
        self._kill_ticks = [int(t) for t in kill_ticks]
        self._death_ticks = [int(t) for t in death_ticks]
        self.update()

    def marker_counts(self) -> tuple[int, int]:
        return (len(self._kill_ticks), len(self._death_ticks))

    def paintEvent(self, event: Any) -> None:
        super().paintEvent(event)
        span = self.maximum() - self.minimum()
        if span <= 0 or (not self._kill_ticks and not self._death_ticks):
            return

        opt = QStyleOptionSlider()
        self.initStyleOption(opt)
        groove = self.style().subControlRect(
            QStyle.ComplexControl.CC_Slider,
            opt,
            QStyle.SubControl.SC_SliderGroove,
            self,
        )
        left = float(groove.left() + 6)
        width = max(1.0, float(groove.width() - 12))
        cy = float(groove.center().y())

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # Green upward triangles for kills
        painter.setBrush(QBrush(QColor(COLOR_GREEN)))
        painter.setPen(Qt.PenStyle.NoPen)
        for tick in self._kill_ticks:
            if tick < self.minimum() or tick > self.maximum():
                continue
            x = left + ((tick - self.minimum()) / float(span)) * width
            tri = QPolygonF(
                [
                    QPointF(x, cy - 9.0),
                    QPointF(x - 4.0, cy - 2.0),
                    QPointF(x + 4.0, cy - 2.0),
                ]
            )
            painter.drawPolygon(tri)

        # Red downward crosses for deaths
        painter.setPen(QPen(QColor(COLOR_RED), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for tick in self._death_ticks:
            if tick < self.minimum() or tick > self.maximum():
                continue
            x = left + ((tick - self.minimum()) / float(span)) * width
            path = QPainterPath()
            path.moveTo(x - 3.5, cy + 2.5)
            path.lineTo(x + 3.5, cy + 9.5)
            path.moveTo(x + 3.5, cy + 2.5)
            path.lineTo(x - 3.5, cy + 9.5)
            painter.drawPath(path)

        painter.end()


class EconomyLineChartWidget(QWidget):
    """24-round dual-line economy chart (T vs CT) with Double-Eco Reset markers."""

    sig_round_selected = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(110)
        self._series: list[dict[str, Any]] = []
        self._hit_points: list[tuple[int, QPointF]] = []

    def set_economy_series(self, series: Sequence[dict[str, Any]]) -> None:
        self._series = [dict(item) for item in series if isinstance(item, dict)]
        self.update()

    def round_count(self) -> int:
        return len(self._series)

    def paintEvent(self, _event: Any) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(0.0, 0.0, float(self.width()), float(self.height()))
        painter.fillRect(rect, QColor(COLOR_BG))
        painter.setPen(QPen(QColor(COLOR_BORDER), 1.0))
        painter.drawRoundedRect(rect.adjusted(1.0, 1.0, -1.0, -1.0), 6.0, 6.0)

        self._hit_points = []
        if not self._series:
            painter.setFont(_mono(9))
            painter.setPen(QPen(QColor(COLOR_MUTED)))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "LOAD A MATCH TO VIEW 24-ROUND ECONOMY GRAPH")
            painter.end()
            return

        pad_l, pad_r, pad_t, pad_b = 44.0, 16.0, 18.0, 22.0
        plot_w = max(10.0, self.width() - pad_l - pad_r)
        plot_h = max(10.0, self.height() - pad_t - pad_b)

        max_val = 25000.0
        for row in self._series:
            max_val = max(max_val, _as_float(row.get("t_equip")), _as_float(row.get("ct_equip")))

        # Horizontal grid lines
        painter.setPen(QPen(QColor("#1F2630"), 1.0, Qt.PenStyle.DashLine))
        painter.setFont(_mono(7))
        for step in (0.0, 0.5, 1.0):
            gy = pad_t + plot_h * (1.0 - step)
            painter.drawLine(QPointF(pad_l, gy), QPointF(pad_l + plot_w, gy))
            painter.setPen(QPen(QColor(COLOR_MUTED)))
            painter.drawText(QRectF(2.0, gy - 6.0, pad_l - 6.0, 12.0), Qt.AlignmentFlag.AlignRight, f"${int(max_val * step // 1000)}k")
            painter.setPen(QPen(QColor("#1F2630"), 1.0, Qt.PenStyle.DashLine))

        count = len(self._series)
        t_path = QPainterPath()
        ct_path = QPainterPath()

        for idx, row in enumerate(self._series):
            rnum = _as_int(row.get("round_num"), idx + 1)
            x = pad_l + (plot_w * idx / max(1, count - 1)) if count > 1 else pad_l + plot_w * 0.5
            ty = pad_t + plot_h * (1.0 - min(1.0, _as_float(row.get("t_equip")) / max_val))
            cy = pad_t + plot_h * (1.0 - min(1.0, _as_float(row.get("ct_equip")) / max_val))

            if idx == 0:
                t_path.moveTo(x, ty)
                ct_path.moveTo(x, cy)
            else:
                t_path.lineTo(x, ty)
                ct_path.lineTo(x, cy)

            self._hit_points.append((rnum, QPointF(x, (ty + cy) * 0.5)))

        painter.setPen(QPen(QColor(COLOR_T_SIDE), 2.0))
        painter.drawPath(t_path)
        painter.setPen(QPen(QColor(COLOR_CT_SIDE), 2.0))
        painter.drawPath(ct_path)

        # Nodes and Double-Eco Reset markers
        for idx, row in enumerate(self._series):
            rnum = _as_int(row.get("round_num"), idx + 1)
            x = pad_l + (plot_w * idx / max(1, count - 1)) if count > 1 else pad_l + plot_w * 0.5
            t_eq = _as_float(row.get("t_equip"))
            ct_eq = _as_float(row.get("ct_equip"))
            ty = pad_t + plot_h * (1.0 - min(1.0, t_eq / max_val))
            cy = pad_t + plot_h * (1.0 - min(1.0, ct_eq / max_val))

            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(QColor(COLOR_T_SIDE)))
            painter.drawEllipse(QPointF(x, ty), 3.0, 3.0)
            painter.setBrush(QBrush(QColor(COLOR_CT_SIDE)))
            painter.drawEllipse(QPointF(x, cy), 3.0, 3.0)

            if bool(row.get("double_eco_warning", False)):
                tri = QPolygonF(
                    [
                        QPointF(x, pad_t - 2.0),
                        QPointF(x - 4.5, pad_t + 6.0),
                        QPointF(x + 4.5, pad_t + 6.0),
                    ]
                )
                painter.setBrush(QBrush(QColor(COLOR_RED)))
                painter.drawPolygon(tri)

            if count <= 12 or idx % 2 == 0 or idx == count - 1:
                painter.setPen(QPen(QColor(COLOR_MUTED)))
                painter.drawText(
                    QRectF(x - 12.0, pad_t + plot_h + 3.0, 24.0, 14.0),
                    Qt.AlignmentFlag.AlignCenter,
                    f"R{rnum}",
                )

        # Legend
        painter.setFont(_mono(7, True))
        painter.setPen(QPen(QColor(COLOR_T_SIDE)))
        painter.drawText(QRectF(pad_l + 4.0, 2.0, 70.0, 14.0), Qt.AlignmentFlag.AlignLeft, "T EQUIP")
        painter.setPen(QPen(QColor(COLOR_CT_SIDE)))
        painter.drawText(QRectF(pad_l + 76.0, 2.0, 80.0, 14.0), Qt.AlignmentFlag.AlignLeft, "CT EQUIP")
        painter.setPen(QPen(QColor(COLOR_RED)))
        painter.drawText(QRectF(pad_l + 160.0, 2.0, 130.0, 14.0), Qt.AlignmentFlag.AlignLeft, "DOUBLE-ECO WARN")
        painter.end()

    def mousePressEvent(self, event: Any) -> None:
        if not self._hit_points:
            return
        click_x = float(event.position().x())
        best_round = self._hit_points[0][0]
        best_dist = abs(click_x - self._hit_points[0][1].x())
        for rnum, pt in self._hit_points[1:]:
            dist = abs(click_x - pt.x())
            if dist < best_dist:
                best_dist = dist
                best_round = rnum
        self.sig_round_selected.emit(best_round)


# ---------------------------------------------------------------------------
# Timeline transport bar (with KillMarkerSlider + EconomyLineChartWidget)
# ---------------------------------------------------------------------------


class TimelineBar(QFrame):
    """Playback transport with kill/death slider, step buttons, and economy chart."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TimelineBar")
        self.setFixedHeight(58)
        self._bus = EventBus.instance()
        self._window = parent
        self._ticks: list[int] = []
        self._frames: list[dict[str, Any]] = []
        self._pinned_steam_id: str | None = None
        self._round_buttons: list[QPushButton] = []
        self._updating = False
        self._build_ui()
        self._wire_bus()
        self._state_timer = QTimer(self)
        self._state_timer.setInterval(150)
        self._state_timer.timeout.connect(self._sync_play_state)
        self._state_timer.start()
        self._adopt_window_state()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 6, 10, 6)
        root.setSpacing(6)

        controls = QHBoxLayout()
        controls.setSpacing(6)

        self.btn_step_back = _make_button("", icon_kind="step_prev", icon_color=COLOR_TEXT)
        self.btn_step_back.setFixedWidth(28)
        self.btn_step_back.setToolTip("Step -1 tick")
        self.btn_step_back.clicked.connect(lambda: self._step_frame(-1))
        controls.addWidget(self.btn_step_back)

        self.btn_play = _make_button("Play", icon_kind="play", icon_color=COLOR_CYAN)
        self.btn_play.setFixedWidth(78)
        self.btn_play.clicked.connect(self._on_play_clicked)
        controls.addWidget(self.btn_play)

        self.btn_step_fwd = _make_button("", icon_kind="step_next", icon_color=COLOR_TEXT)
        self.btn_step_fwd.setFixedWidth(28)
        self.btn_step_fwd.setToolTip("Step +1 tick")
        self.btn_step_fwd.clicked.connect(lambda: self._step_frame(1))
        controls.addWidget(self.btn_step_fwd)

        self.combo_speed = QComboBox()
        self.combo_speed.setFont(_mono(9, True))
        self.combo_speed.addItems(["0.5x", "1.0x", "2.0x", "4.0x"])
        self.combo_speed.setCurrentText("1.0x")
        self.combo_speed.currentTextChanged.connect(self._on_speed_changed)
        controls.addWidget(self.combo_speed)

        self.slider_tick = KillMarkerSlider(Qt.Orientation.Horizontal)
        self.slider_tick.setMinimum(0)
        self.slider_tick.setMaximum(0)
        self.slider_tick.valueChanged.connect(self._on_scrubber_changed)
        controls.addWidget(self.slider_tick, stretch=1)

        self.lbl_readout = _make_label("TICK 0 | 00:00 | R1", COLOR_TEXT, 9, True)
        controls.addWidget(self.lbl_readout)

        self.btn_economy_view = _make_button("Econ Graph", checkable=True, icon_kind="chart", icon_color=COLOR_AMBER)
        self.btn_economy_view.clicked.connect(self._toggle_economy_chart)
        controls.addWidget(self.btn_economy_view)

        self.round_container = QWidget()
        self.round_layout = QHBoxLayout(self.round_container)
        self.round_layout.setContentsMargins(0, 0, 0, 0)
        self.round_layout.setSpacing(3)
        controls.addWidget(self.round_container)

        root.addLayout(controls)

        self.economy_chart = EconomyLineChartWidget()
        self.economy_chart.sig_round_selected.connect(self._jump_to_round)
        self.economy_chart.hide()
        root.addWidget(self.economy_chart)

    def _wire_bus(self) -> None:
        _connect(self._bus.sig_demo_loaded, self, TimelineBar._on_demo_loaded)
        _connect(self._bus.sig_tick_changed, self, TimelineBar._on_tick_changed)
        _connect(self._bus.sig_player_pinned, self, TimelineBar._on_player_pinned)
        _connect(self._bus.sig_player_unpinned, self, TimelineBar._on_player_unpinned)

    def _adopt_window_state(self) -> None:
        payload = getattr(self._window, "match_payload", None) if self._window else None
        if isinstance(payload, dict) and payload.get("frames"):
            self._on_demo_loaded(payload)

    def _toggle_economy_chart(self) -> None:
        visible = self.btn_economy_view.isChecked()
        self.economy_chart.setVisible(visible)
        self.setFixedHeight(176 if visible else 58)

    def _on_demo_loaded(self, payload: dict[str, Any]) -> None:
        if not isinstance(payload, dict):
            return
        frames = payload.get("frames", [])
        self._frames = [f for f in frames if isinstance(f, dict)] if isinstance(frames, list) else []

        ticks = payload.get("sorted_ticks", [])
        self._ticks = []
        if isinstance(ticks, list):
            for value in ticks:
                number = _as_int(value, -1)
                if number >= 0:
                    self._ticks.append(number)
        if not self._ticks:
            for frame in self._frames:
                self._ticks.append(_as_int(frame.get("tick")))
        self._ticks = _sorted_int_keys(self._ticks)

        self._updating = True
        if self._ticks:
            self.slider_tick.setMinimum(self._ticks[0])
            self.slider_tick.setMaximum(self._ticks[-1])
            self.slider_tick.setValue(self._ticks[0])
        else:
            self.slider_tick.setMinimum(0)
            self.slider_tick.setMaximum(0)
            self.slider_tick.setValue(0)
        self._updating = False

        self.lbl_readout.setText("TICK 0 | 00:00 | R1")
        self._rebuild_round_buttons(payload)
        self._rebuild_economy_series(payload)
        self._refresh_kill_markers()
        self._sync_play_state()

    def _rebuild_economy_series(self, payload: dict[str, Any]) -> None:
        snapshots = payload.get("round_snapshots", {})
        if not isinstance(snapshots, dict) or not self._frames:
            self.economy_chart.set_economy_series([])
            return
        series: list[dict[str, Any]] = []
        prev_t_low = False
        prev_ct_low = False
        for rnum in _sorted_int_keys(snapshots.keys())[:24]:
            fidx = _as_int(snapshots.get(rnum))
            if not (0 <= fidx < len(self._frames)):
                continue
            frame = self._frames[fidx]
            t_eq = 0
            ct_eq = 0
            for p in _frame_players(frame):
                val = _estimate_player_equip_value(p)
                if _as_text(p.get("side"), "T").upper() == "CT":
                    ct_eq += val
                else:
                    t_eq += val
            t_low = t_eq < 10000
            ct_low = ct_eq < 10000
            double_eco = (t_low and prev_t_low) or (ct_low and prev_ct_low)
            prev_t_low = t_low
            prev_ct_low = ct_low
            series.append(
                {
                    "round_num": rnum,
                    "t_equip": t_eq,
                    "ct_equip": ct_eq,
                    "double_eco_warning": double_eco,
                }
            )
        self.economy_chart.set_economy_series(series)

    def _on_player_pinned(self, player: dict[str, Any]) -> None:
        if not isinstance(player, dict):
            return
        self._pinned_steam_id = _as_text(player.get("steam_id")) or None
        self._refresh_kill_markers()

    def _on_player_unpinned(self) -> None:
        self._pinned_steam_id = None
        self.slider_tick.set_markers([], [])

    def _refresh_kill_markers(self) -> None:
        if not self._pinned_steam_id or not self._frames:
            self.slider_tick.set_markers([], [])
            return
        kills: list[int] = []
        deaths: list[int] = []
        for frame in self._frames:
            tick = _as_int(frame.get("tick"))
            for event in frame.get("combat_events", []):
                if not isinstance(event, dict) or _as_text(event.get("type")) != "player_death":
                    continue
                if _as_text(event.get("attacker_id")) == self._pinned_steam_id:
                    kills.append(tick)
                if _as_text(event.get("victim_id")) == self._pinned_steam_id:
                    deaths.append(tick)
        self.slider_tick.set_markers(kills, deaths)

    def _on_tick_changed(self, frame: dict[str, Any]) -> None:
        if not isinstance(frame, dict):
            return
        tick = _as_int(frame.get("tick"))
        round_num = _as_int(frame.get("round_num"), 1)
        remaining = _as_float(frame.get("time_remaining_sec"))
        self.lbl_readout.setText(
            f"TICK {tick} | {_format_clock(remaining)} | R{round_num}"
        )
        if not self._updating and self._ticks:
            if tick < self._ticks[0] or tick > self._ticks[-1]:
                return
            self._updating = True
            self.slider_tick.setValue(tick)
            self._updating = False
        self._sync_play_state()

    def _rebuild_round_buttons(self, payload: dict[str, Any]) -> None:
        self._clear_round_buttons()
        snapshots = payload.get("round_snapshots", {})
        if not isinstance(snapshots, dict):
            return
        for round_num in _sorted_int_keys(snapshots.keys())[:24]:
            button = _make_button(f"R{round_num}")
            button.setFixedWidth(36)
            button.clicked.connect(
                lambda _checked=False, target=round_num: self._jump_to_round(target)
            )
            self.round_layout.addWidget(button)
            self._round_buttons.append(button)

    def _clear_round_buttons(self) -> None:
        while self.round_layout.count() > 0:
            item = self.round_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._round_buttons = []

    def _jump_to_round(self, round_num: int) -> None:
        self._bus.sig_round_changed.emit(int(round_num))

    def _step_frame(self, delta: int) -> None:
        if self._window is not None:
            cur_idx = _as_int(getattr(self._window, "current_frame_idx", 0))
            frames = getattr(self._window, "frames", [])
            if isinstance(frames, list) and frames:
                target = max(0, min(len(frames) - 1, cur_idx + delta))
                _call_parent(self._window, "seek_to_frame_index", target)
                return
        if self._ticks:
            cur_idx = _binary_search_index(self._ticks, self.slider_tick.value())
            target = max(0, min(len(self._ticks) - 1, cur_idx + delta))
            self.slider_tick.setValue(self._ticks[target])

    def _on_play_clicked(self) -> None:
        _call_parent(self._window, "toggle_playback")
        self._sync_play_state()

    def _sync_play_state(self) -> None:
        playing = bool(getattr(self._window, "is_playing", False)) if self._window else False
        self.btn_play.setText("Pause" if playing else "Play")
        self.btn_play.setIcon(
            make_vector_icon("pause" if playing else "play", COLOR_CYAN, 14)
        )

    def _on_speed_changed(self, text: str) -> None:
        if _call_parent(self._window, "_on_speed_changed", text):
            return
        try:
            speed = float(str(text).replace("x", "").strip())
        except ValueError:
            speed = 1.0
        if self._window is not None:
            setattr(self._window, "playback_speed", speed)

    def _on_scrubber_changed(self, tick_value: int) -> None:
        if self._updating:
            return
        ticks = self._ticks
        window_ticks = getattr(self._window, "sorted_ticks", None) if self._window else None
        if isinstance(window_ticks, list) and window_ticks:
            ticks = [_as_int(value) for value in window_ticks]
        if not ticks:
            return

        index = -1
        bridge = getattr(self._window, "bridge", None) if self._window else None
        searcher = getattr(bridge, "binary_search_tick", None) if bridge is not None else None
        if callable(searcher):
            try:
                index = int(searcher(ticks, int(tick_value)))
            except Exception:
                index = -1
        if index < 0 or index >= len(ticks):
            index = _binary_search_index(ticks, int(tick_value))
        _call_parent(self._window, "seek_to_frame_index", index)

    def round_button_count(self) -> int:
        return len(self._round_buttons)

    def round_buttons(self) -> list[QPushButton]:
        return list(self._round_buttons)

    def tracked_ticks(self) -> list[int]:
        return list(self._ticks)

    def readout_text(self) -> str:
        return self.lbl_readout.text()


TimelineControlBar = TimelineBar


# ---------------------------------------------------------------------------
# Toast manager (stacked non-blocking banners with vector severity icons)
# ---------------------------------------------------------------------------


class ToastManager(QFrame):
    """Non-blocking stacked toast overlay with deduplication and bounded history."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setStyleSheet("QFrame { background: transparent; border: none; }")
        self._bus = EventBus.instance()
        self._history: list[tuple[float, str, str]] = []
        self._active: list[tuple[float, str, str]] = []
        self._last_message = ""
        self._last_stamp = 0.0
        self._build_ui()
        _connect(self._bus.sig_toast_message, self, ToastManager._on_toast_message)
        self._silence_fallback_banner()
        if parent is not None:
            parent.installEventFilter(self)
        self.hide()

    def _build_ui(self) -> None:
        self._stack_layout = QVBoxLayout(self)
        self._stack_layout.setContentsMargins(0, 0, 0, 0)
        self._stack_layout.setSpacing(6)

        self._expire_timer = QTimer(self)
        self._expire_timer.setInterval(250)
        self._expire_timer.timeout.connect(self._prune_expired)

    def _silence_fallback_banner(self) -> None:
        window = self.parentWidget()
        if window is None:
            return
        banner = getattr(window, "_toast_banner", None)
        if isinstance(banner, QWidget):
            banner.hide()
        handler = getattr(window, "_on_toast_message", None)
        if callable(handler):
            try:
                self._bus.sig_toast_message.disconnect(handler)
            except (TypeError, RuntimeError):
                return

    def _on_toast_message(self, level: str, message: str) -> None:
        self.show_toast(level, message)

    def show_toast(self, level: str, message: str) -> None:
        text = _clamp_text(message)
        if not text:
            return
        severity = _as_text(level, "INFO").upper()
        if severity not in ("INFO", "WARNING", "ERROR"):
            severity = "INFO"
        now = time.monotonic()
        if text == self._last_message and now - self._last_stamp < TOAST_DEDUPE_SEC:
            return
        self._last_message = text
        self._last_stamp = now
        self._history.append((now, severity, text))
        if len(self._history) > 200:
            self._history.pop(0)

        self._active.append((now + TOAST_VISIBLE_MS / 1000.0, severity, text))
        if len(self._active) > TOAST_MAX_STACK:
            self._active.pop(0)

        self._rebuild_stack()
        if not self._expire_timer.isActive():
            self._expire_timer.start()

        window = self.parentWidget()
        fallback = getattr(window, "_toast_banner", None) if window is not None else None
        if isinstance(fallback, QWidget) and fallback.isVisible():
            fallback.hide()

    def _prune_expired(self) -> None:
        now = time.monotonic()
        kept = [item for item in self._active if item[0] > now]
        if len(kept) != len(self._active):
            self._active = kept
            self._rebuild_stack()
        if not self._active:
            self._expire_timer.stop()
            self.hide()

    def _rebuild_stack(self) -> None:
        while self._stack_layout.count() > 0:
            item = self._stack_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

        if not self._active:
            self.hide()
            return

        for _expires, severity, text in self._active:
            accent = {
                "ERROR": COLOR_RED,
                "WARNING": COLOR_AMBER,
                "INFO": COLOR_CYAN,
            }.get(severity, COLOR_CYAN)
            icon_kind = severity.lower()
            card = QFrame()
            card.setStyleSheet(
                "QFrame { background-color: rgba(22, 27, 34, 240); "
                f"border: 1px solid {accent}; border-radius: 8px; }}"
            )
            row = QHBoxLayout(card)
            row.setContentsMargins(10, 7, 12, 7)
            row.setSpacing(8)

            icon_lbl = QLabel()
            icon_lbl.setPixmap(make_vector_icon(icon_kind, accent, 14).pixmap(14, 14))
            icon_lbl.setStyleSheet("background: transparent; border: none;")
            row.addWidget(icon_lbl)
            row.addWidget(_make_label(f"[{severity}]", accent, 9, True))
            row.addWidget(_make_label(text, COLOR_TEXT, 9))
            self._stack_layout.addWidget(card)

        self.adjustSize()
        self._reposition()
        self.raise_()
        self.show()

    def _reposition(self) -> None:
        window = self.parentWidget()
        if window is None:
            return
        x = max(16, window.width() - self.width() - 22)
        y = max(16, window.height() - self.height() - 80)
        self.move(x, y)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self.parentWidget() and event.type() == QEvent.Type.Resize:
            if self.isVisible():
                self._reposition()
        return super().eventFilter(watched, event)

    def history(self) -> list[tuple[float, str, str]]:
        return list(self._history)

    def current_message(self) -> str:
        return self._active[-1][2] if self._active else ""


# ---------------------------------------------------------------------------
# Authentic CS2 In-Game Tab Scoreboard & TabScoreboardModal
# ---------------------------------------------------------------------------


class _RoundHistoryStrip(QWidget):
    """Authentic CS2 horizontal round history timeline (R1..R12 | HALF | R13..R24+)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(54)
        self._rounds: list[dict[str, Any]] = []
        self._current_round: int = 1

    def set_history(self, rounds_history: list[dict[str, Any]], current_round: int) -> None:
        self._rounds = [dict(r) for r in rounds_history if isinstance(r, dict)]
        self._current_round = max(1, int(current_round))
        self.update()

    def paintEvent(self, _event: Any) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        painter.fillRect(QRectF(0.0, 0.0, w, h), QColor("#0E1118"))
        painter.setPen(QPen(QColor("#242A36"), 1.0))
        painter.drawRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), 5.0, 5.0)

        by_round: dict[int, dict[str, Any]] = {}
        max_r = 24
        for rec in self._rounds:
            rn = _as_int(rec.get("round_num"), 0)
            if rn > 0:
                by_round[rn] = rec
                if rn > max_r:
                    max_r = rn

        total_slots = max(24, max_r)
        pad_x = 12.0
        half_gap = 26.0
        usable_w = max(40.0, w - pad_x * 2.0 - half_gap)
        cell_w = usable_w / float(total_slots)

        mid_y = h * 0.5
        painter.setPen(QPen(QColor("#202633"), 1.0))
        painter.drawLine(QPointF(pad_x, mid_y), QPointF(w - pad_x, mid_y))

        half_x = pad_x + 12.0 * cell_w + half_gap * 0.5
        painter.setPen(QPen(QColor("#364054"), 1.0, Qt.PenStyle.DashLine))
        painter.drawLine(QPointF(half_x, 5.0), QPointF(half_x, h - 5.0))
        painter.setFont(_mono(7, True))
        painter.setPen(QColor("#788396"))
        painter.drawText(
            QRectF(half_x - 14.0, mid_y - 6.0, 28.0, 12.0),
            Qt.AlignmentFlag.AlignCenter,
            "HALF",
        )

        for rnum in range(1, total_slots + 1):
            offset_x = half_gap if rnum > 12 else 0.0
            cx = pad_x + (rnum - 1) * cell_w + offset_x
            cell_rect = QRectF(cx + 1.5, 3.0, max(10.0, cell_w - 3.0), h - 6.0)

            is_cur = rnum == self._current_round
            if is_cur:
                painter.setPen(QPen(QColor("#4C8BF5"), 1.2))
                painter.setBrush(QBrush(QColor(76, 139, 245, 28)))
                painter.drawRoundedRect(cell_rect, 3.0, 3.0)

            rec = by_round.get(rnum)
            winner = _as_text(rec.get("winner"), "").upper() if rec else ""
            code = _as_text(rec.get("win_reason_code"), "") if rec else ""
            if not code and rec:
                low_r = _as_text(rec.get("reason"), "").lower()
                if "bomb" in low_r or "explod" in low_r:
                    code = "B"
                elif "defus" in low_r:
                    code = "D"
                elif "time" in low_r or "sav" in low_r:
                    code = "T"
                else:
                    code = "E"

            if winner == "CT":
                top_box = QRectF(cx + 3.0, 5.0, max(8.0, cell_w - 6.0), 15.0)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(QColor(83, 144, 217, 210)))
                painter.drawRoundedRect(top_box, 2.5, 2.5)
                painter.setFont(_mono(7, True))
                painter.setPen(QColor("#0B0D11"))
                painter.drawText(top_box, Qt.AlignmentFlag.AlignCenter, code or "E")
            elif winner == "T":
                bot_box = QRectF(cx + 3.0, h - 20.0, max(8.0, cell_w - 6.0), 15.0)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(QColor(212, 155, 56, 215)))
                painter.drawRoundedRect(bot_box, 2.5, 2.5)
                painter.setFont(_mono(7, True))
                painter.setPen(QColor("#0B0D11"))
                painter.drawText(bot_box, Qt.AlignmentFlag.AlignCenter, code or "E")

            # Round number in center strip
            painter.setFont(_mono(7, is_cur))
            painter.setPen(QColor("#EDF0F5" if is_cur else "#6B7485"))
            painter.drawText(
                QRectF(cx, mid_y - 6.0, cell_w, 12.0),
                Qt.AlignmentFlag.AlignCenter,
                str(rnum),
            )

        painter.end()


class TabScoreboard(QWidget):
    """Authentic CS2 in-game 5v5 scoreboard with CT/T split tables and round strip."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._bus = EventBus.instance()
        self._payload: dict[str, Any] = {}
        self._last_frame: dict[str, Any] = {}
        self._ct_rows_data: list[dict[str, Any]] = []
        self._t_rows_data: list[dict[str, Any]] = []
        self._build_ui()
        _connect(self._bus.sig_demo_loaded, self, TabScoreboard._on_demo_loaded)
        _connect(self._bus.sig_tick_changed, self, TabScoreboard._on_tick_changed)

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        # Top Match Broadcast Header Bar
        header = QFrame()
        header.setObjectName("ScoreboardHeader")
        header.setStyleSheet(
            "QFrame#ScoreboardHeader { background-color: #12151C; "
            "border: 1px solid #242A36; border-radius: 6px; }"
        )
        hl = QHBoxLayout(header)
        hl.setContentsMargins(14, 8, 14, 8)
        hl.setSpacing(12)

        left_box = QVBoxLayout()
        left_box.setSpacing(1)
        self.lbl_map_title = _make_label("MIRAGE", COLOR_TEXT, 11, True)
        self.lbl_match_meta = _make_label("CounterStrat Match Replay", COLOR_MUTED, 8)
        left_box.addWidget(self.lbl_map_title)
        left_box.addWidget(self.lbl_match_meta)
        hl.addLayout(left_box, stretch=1)

        center_box = QHBoxLayout()
        center_box.setSpacing(14)
        self.lbl_ct_score = _make_label("0", COLOR_CT_SIDE, 22, True)
        mid_meta = QVBoxLayout()
        mid_meta.setSpacing(0)
        self.lbl_round = _make_label("ROUND 1", COLOR_TEXT, 9, True)
        self.lbl_round.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_clock = _make_label("01:55", COLOR_MUTED, 9, True)
        self.lbl_clock.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mid_meta.addWidget(self.lbl_round)
        mid_meta.addWidget(self.lbl_clock)
        self.lbl_t_score = _make_label("0", COLOR_T_SIDE, 22, True)
        center_box.addWidget(self.lbl_ct_score)
        center_box.addLayout(mid_meta)
        center_box.addWidget(self.lbl_t_score)
        hl.addLayout(center_box)

        right_box = QVBoxLayout()
        right_box.setSpacing(1)
        self.lbl_alive_count = _make_label("ALIVE  CT 5 vs 5 T", COLOR_TEXT, 9, True)
        self.lbl_alive_count.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.lbl_bomb = _make_label("BOMB: CARRIED", COLOR_MUTED, 8)
        self.lbl_bomb.setAlignment(Qt.AlignmentFlag.AlignRight)
        right_box.addWidget(self.lbl_alive_count)
        right_box.addWidget(self.lbl_bomb)
        hl.addLayout(right_box, stretch=1)
        layout.addWidget(header)

        # Counter-Terrorists Section (Top)
        ct_hdr = self._make_team_banner("COUNTER-TERRORISTS", COLOR_CT_SIDE)
        self.lbl_ct_equip = ct_hdr[1]
        layout.addWidget(ct_hdr[0])
        self.ct_table = self._create_team_table(COLOR_CT_SIDE)
        self.ct_table.cellClicked.connect(lambda row, _col: self._on_row_clicked("CT", row))
        layout.addWidget(self.ct_table)

        # Center Authentic CS2 Round History Timeline Strip
        self.round_strip = _RoundHistoryStrip(self)
        layout.addWidget(self.round_strip)

        # Terrorists Section (Bottom)
        t_hdr = self._make_team_banner("TERRORISTS", COLOR_T_SIDE)
        self.lbl_t_equip = t_hdr[1]
        layout.addWidget(t_hdr[0])
        self.t_table = self._create_team_table(COLOR_T_SIDE)
        self.t_table.cellClicked.connect(lambda row, _col: self._on_row_clicked("T", row))
        layout.addWidget(self.t_table)

        hint = _make_label("Click any player row to pin in Inspector  |  Release TAB or press ESC to close", COLOR_MUTED, 8)
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(hint)

    def _make_team_banner(self, title: str, accent_hex: str) -> tuple[QFrame, QLabel]:
        bar = QFrame()
        bar.setStyleSheet(
            f"QFrame {{ background-color: #141923; border: 1px solid #242A36; "
            f"border-left: 3px solid {accent_hex}; border-radius: 4px; }}"
        )
        rl = QHBoxLayout(bar)
        rl.setContentsMargins(10, 4, 10, 4)
        lbl_t = _make_label(title, accent_hex, 9, True)
        lbl_eq = _make_label("BANK $0  |  EQUIP $0", COLOR_MUTED, 8, True)
        rl.addWidget(lbl_t)
        rl.addStretch(1)
        rl.addWidget(lbl_eq)
        return (bar, lbl_eq)

    def _create_team_table(self, accent_hex: str) -> QTableWidget:
        tbl = QTableWidget(0, len(SCOREBOARD_COLUMNS))
        tbl.setHorizontalHeaderLabels(list(SCOREBOARD_COLUMNS))
        tbl.verticalHeader().setVisible(False)
        tbl.setShowGrid(False)
        tbl.setAlternatingRowColors(False)
        tbl.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        tbl.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        tbl.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        tbl.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        tbl.setFixedHeight(162)
        tbl.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        tbl.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        tbl.setStyleSheet(
            "QTableWidget { background-color: #0E1118; color: #EDF0F5; "
            "border: 1px solid #242A36; border-radius: 5px; font-family: \"JetBrains Mono\", \"Cascadia Mono\", Consolas, monospace; font-size: 10px; }"
            "QTableWidget::item { padding: 2px 6px; border-bottom: 1px solid #171C26; }"
            "QTableWidget::item:selected { background-color: #1C273A; color: #EDF0F5; }"
            "QHeaderView::section { background-color: #12151C; color: #7C8799; "
            f"border: none; border-bottom: 1px solid #242A36; padding: 4px 6px; font-family: \"JetBrains Mono\", \"Cascadia Mono\", Consolas, monospace; font-size: 9px; font-weight: bold; }}"
        )
        hv = tbl.horizontalHeader()
        widths = (70, 0, 74, 44, 44, 44, 54, 58, 58)
        for col_idx, col_w in enumerate(widths):
            if col_idx == 1:
                hv.setSectionResizeMode(col_idx, QHeaderView.ResizeMode.Stretch)
            else:
                hv.setSectionResizeMode(col_idx, QHeaderView.ResizeMode.Fixed)
                tbl.setColumnWidth(col_idx, col_w)
        return tbl

    def _on_row_clicked(self, side: str, row: int) -> None:
        rows_data = self._ct_rows_data if side == "CT" else self._t_rows_data
        if 0 <= row < len(rows_data):
            self._bus.sig_player_pinned.emit(dict(rows_data[row]))

    @staticmethod
    def _pretty_map_name(map_raw: str) -> str:
        low = map_raw.strip().lower()
        if low == "de_dust2":
            return "DUST II"
        return low.replace("de_", "").replace("_", " ").upper()

    def _on_demo_loaded(self, payload: dict[str, Any]) -> None:
        if not isinstance(payload, dict):
            return
        self._payload = payload
        map_raw = _as_text(payload.get("map_name"), "de_mirage")
        pretty = self._pretty_map_name(map_raw)
        self.lbl_map_title.setText(f"{pretty}  ({map_raw})")
        demo_path = _as_text(payload.get("demo_path"), "")
        if demo_path:
            self.lbl_match_meta.setText(Path(demo_path).name)
        else:
            self.lbl_match_meta.setText("Offline Tactical Sandbox")

        frames = payload.get("frames", [])
        if isinstance(frames, list) and frames and isinstance(frames[0], dict):
            self._render(frames[0])
            return
        self.ct_table.setRowCount(0)
        self.t_table.setRowCount(0)

    def _on_tick_changed(self, frame: dict[str, Any]) -> None:
        if isinstance(frame, dict):
            self._last_frame = frame
            self._render(frame)

    def sync_frame(self, frame: dict[str, Any], payload: dict[str, Any] | None = None) -> None:
        """Explicitly refresh scoreboard for the given frame and match payload."""
        if payload is not None and isinstance(payload, dict):
            self._payload = payload
            map_raw = _as_text(payload.get("map_name"), "de_mirage")
            pretty = self._pretty_map_name(map_raw)
            self.lbl_map_title.setText(f"{pretty}  ({map_raw})")
            demo_path = _as_text(payload.get("demo_path"), "")
            self.lbl_match_meta.setText(Path(demo_path).name if demo_path else "Offline Tactical Sandbox")
        if isinstance(frame, dict):
            self._last_frame = frame
            self._render(frame)

    @staticmethod
    def _sort_team_players(team_players: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Sort players descending by DMG then K using core.ds_library.quick_sort."""
        wrapped: list[dict[str, Any]] = []
        for p in team_players:
            dmg = _as_int(p.get("damage_total"), int(round(_as_float(p.get("adr"), 0.0))))
            kills = _as_int(p.get("kills"), 0)
            wrapped.append({"_rank": dmg * 1000 + kills, "_p": p})
        ordered = _quick_sort_dicts(wrapped, key_name="_rank", descending=True)
        return [entry["_p"] for entry in ordered]

    def _populate_table(self, table: QTableWidget, team_players: list[dict[str, Any]], side: str) -> None:
        table.setRowCount(len(team_players))
        side_color = COLOR_CT_SIDE if side == "CT" else COLOR_T_SIDE
        for row_idx, player in enumerate(team_players):
            hp = _as_int(player.get("hp"), 0)
            alive = bool(player.get("is_alive", hp > 0))
            armor = _as_int(player.get("armor"), 0)
            has_helmet = bool(player.get("has_helmet", False))
            has_defuser = bool(player.get("has_defuser", False))
            has_c4 = bool(player.get("has_c4", False))

            if not alive:
                status_txt = "X"
            else:
                tags: list[str] = []
                if has_helmet:
                    tags.append("K+H")
                elif armor > 0:
                    tags.append("KEV")
                if side == "CT" and has_defuser:
                    tags.append("DEF")
                if side == "T" and has_c4:
                    tags.append("C4")
                status_txt = " ".join(tags) if tags else f"{hp}HP"

            slot_num = _as_int(player.get("slot_num"), 0)
            base_name = _as_text(player.get("name"), "Unknown")
            name_txt = f"[{slot_num}] {base_name}" if slot_num > 0 else base_name
            if side == "T" and has_c4 and alive:
                name_txt = f"{name_txt}  [C4]"

            money = _as_int(player.get("money"), 0)
            kills = _as_int(player.get("kills"), 0)
            deaths = _as_int(player.get("deaths"), 0)
            assists = _as_int(player.get("assists"), 0)
            hs_pct = _as_float(player.get("hs_pct"), 0.0)
            adr = _as_float(player.get("adr"), 0.0)
            dmg = _as_int(player.get("damage_total"), 0)
            if dmg == 0 and adr > 0.0:
                dmg = int(round(adr * max(1, _as_int(self._last_frame.get("round_num"), 1))))

            values = (
                status_txt,
                name_txt,
                f"${money:,}",
                str(kills),
                str(deaths),
                str(assists),
                f"{hs_pct:.0f}%",
                str(dmg),
                f"{adr:.1f}",
            )
            for col_idx, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                if col_idx == 1:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                else:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

                if not alive:
                    item.setForeground(QBrush(QColor("#6B7485")))
                elif col_idx == 0:
                    if "C4" in status_txt:
                        item.setForeground(QBrush(QColor(COLOR_RED)))
                    elif "DEF" in status_txt:
                        item.setForeground(QBrush(QColor(COLOR_CT_SIDE)))
                    else:
                        item.setForeground(QBrush(QColor(COLOR_GREEN)))
                elif col_idx == 1:
                    item.setForeground(QBrush(QColor("#EDF0F5")))
                elif col_idx == 2:
                    item.setForeground(QBrush(QColor(COLOR_GREEN)))
                elif col_idx in (3, 7, 8):
                    item.setForeground(QBrush(QColor(side_color if col_idx == 7 else "#EDF0F5")))
                else:
                    item.setForeground(QBrush(QColor("#B8C2D1")))
                table.setItem(row_idx, col_idx, item)
            table.setRowHeight(row_idx, 25)

    def _render(self, frame: dict[str, Any]) -> None:
        t_score = _as_int(frame.get("t_score"), 0)
        ct_score = _as_int(frame.get("ct_score"), 0)
        round_num = _as_int(frame.get("round_num"), 1)
        self.lbl_ct_score.setText(str(ct_score))
        self.lbl_t_score.setText(str(t_score))
        self.lbl_round.setText(f"ROUND {round_num}")

        bomb_state = _as_text(frame.get("bomb_state"), "carried").upper()
        if bomb_state == "PLANTED":
            b_rem = _as_float(frame.get("bomb_time_left"), _as_float(frame.get("time_remaining_sec"), 0.0))
            self.lbl_clock.setText(f"C4 {b_rem:.1f}s")
            self.lbl_clock.setStyleSheet(f"color: {COLOR_RED}; background: transparent; border: none;")
        else:
            self.lbl_clock.setText(_format_clock(_as_float(frame.get("time_remaining_sec"), 0.0)))
            self.lbl_clock.setStyleSheet(f"color: {COLOR_MUTED}; background: transparent; border: none;")

        bomb_color = COLOR_RED if bomb_state in ("PLANTED", "EXPLODED") else (COLOR_GREEN if bomb_state == "DEFUSED" else COLOR_MUTED)
        self.lbl_bomb.setText(f"BOMB: {bomb_state}")
        self.lbl_bomb.setStyleSheet(f"color: {bomb_color}; background: transparent; border: none;")

        raw_players = [p for p in frame.get("players", []) if isinstance(p, dict)]
        ct_players = self._sort_team_players([p for p in raw_players if _as_text(p.get("side"), "").upper() == "CT"])
        t_players = self._sort_team_players([p for p in raw_players if _as_text(p.get("side"), "").upper() == "T"])
        self._ct_rows_data = ct_players
        self._t_rows_data = t_players

        ct_alive = sum(1 for p in ct_players if bool(p.get("is_alive", _as_int(p.get("hp")) > 0)))
        t_alive = sum(1 for p in t_players if bool(p.get("is_alive", _as_int(p.get("hp")) > 0)))
        self.lbl_alive_count.setText(f"ALIVE  CT {ct_alive} vs {t_alive} T")

        ct_bank = sum(_as_int(p.get("money"), 0) for p in ct_players)
        t_bank = sum(_as_int(p.get("money"), 0) for p in t_players)
        ct_equip = sum(_estimate_player_equip_value(p) for p in ct_players)
        t_equip = sum(_estimate_player_equip_value(p) for p in t_players)
        self.lbl_ct_equip.setText(f"BANK ${ct_bank:,}  |  EQUIP ${ct_equip:,}")
        self.lbl_t_equip.setText(f"BANK ${t_bank:,}  |  EQUIP ${t_equip:,}")

        self._populate_table(self.ct_table, ct_players, "CT")
        self._populate_table(self.t_table, t_players, "T")

        history = self._payload.get("rounds_history", []) if isinstance(self._payload, dict) else []
        self.round_strip.set_history(history if isinstance(history, list) else [], round_num)

    def row_count(self) -> int:
        return self.ct_table.rowCount() + self.t_table.rowCount()

    def score_text(self) -> str:
        return f"{self.lbl_t_score.text()} - {self.lbl_ct_score.text()}"


class TabScoreboardModal(QDialog):
    """Authentic translucent CS2 TAB scoreboard overlay (supports hold or tap toggle)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.resize(840, 576)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        container = QFrame()
        container.setStyleSheet(
            "QFrame { background-color: rgba(11, 13, 18, 238); "
            "border: 1px solid #2A3140; border-radius: 10px; }"
        )
        inner = QVBoxLayout(container)
        inner.setContentsMargins(4, 4, 4, 4)
        self.scoreboard = TabScoreboard(container)
        inner.addWidget(self.scoreboard)
        layout.addWidget(container)

    def _center_on_parent(self) -> None:
        if self.parentWidget() is not None:
            geo = self.parentWidget().geometry()
            self.move(
                geo.center().x() - self.width() // 2,
                geo.center().y() - self.height() // 2,
            )

    def open_modal(self, frame: dict[str, Any] | None = None, payload: dict[str, Any] | None = None) -> None:
        if frame is not None:
            self.scoreboard.sync_frame(frame, payload)
        self._center_on_parent()
        self.show()
        self.raise_()

    def close_modal(self) -> None:
        if self.isVisible():
            self.hide()

    def toggle_modal(self) -> None:
        if self.isVisible():
            self.close_modal()
        else:
            self.open_modal()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.close_modal()
            return
        super().keyPressEvent(event)


# ---------------------------------------------------------------------------
# Tick-Synchronized CS2 Broadcast KillfeedWidget
# ---------------------------------------------------------------------------


class KillfeedWidget(QWidget):
    """True CS2-accurate direct-QPainter killfeed overlay (zero widget churn, zero clipping)."""

    WINDOW_SEC: float = 5.5
    FADE_SEC: float = 0.5
    ROW_HEIGHT: int = 28
    ROW_GAP: int = 5
    ROW_PAD_X: int = 10
    ITEM_GAP: int = 6

    def __init__(
        self,
        parent: QWidget | None = None,
        max_rows: int = 10,
        auto_expire_sec: float = 5.5,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("KillfeedWidget")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._bus = EventBus.instance()
        self._max_rows = max(1, int(max_rows))
        self._window_sec = max(1.0, float(auto_expire_sec) if auto_expire_sec > 0.0 else self.WINDOW_SEC)
        self._all_kills: list[dict[str, Any]] = []
        self._kill_ticks: list[int] = []
        self._round_start_ticks: list[int] = []
        self._kills_cache_id: int = -1
        self._kills_cache_len: int = -1
        self._tick_rate: float = 64.0
        self._current_tick: int = 0
        self._pinned_player_id: str = ""
        self._active_kills: list[dict[str, Any]] = []
        self._active_entries: list[dict[str, Any]] = self._active_kills
        self._row_layouts: list[dict[str, Any]] = []
        self._rendered_signature: tuple[Any, ...] = ()
        self._font_bold = _mono(9, True)
        self._font_sub = _mono(8, False)
        self.hide()
        _connect(self._bus.sig_demo_loaded, self, KillfeedWidget._on_demo_loaded)
        _connect(self._bus.sig_tick_changed, self, KillfeedWidget._on_tick_changed)
        _connect(self._bus.sig_player_pinned, self, KillfeedWidget._on_player_pinned)
        _connect(self._bus.sig_player_unpinned, self, KillfeedWidget._on_player_unpinned)

    def _on_player_pinned(self, player: dict[str, Any]) -> None:
        if isinstance(player, dict):
            self._pinned_player_id = _as_text(player.get("steam_id"), "")
            self.update()

    def _on_player_unpinned(self) -> None:
        self._pinned_player_id = ""
        self.update()

    def clear(self) -> None:
        """Clear killfeed entries and cached demo kills."""
        self._all_kills = []
        self._kill_ticks = []
        self._round_start_ticks = []
        self._kills_cache_id = -1
        self._kills_cache_len = -1
        self._active_kills = []
        self._active_entries = self._active_kills
        self._row_layouts = []
        self._rendered_signature = ()
        self.hide()

    def _sync_kill_ticks_index(self, all_kills: list[dict[str, Any]]) -> None:
        if id(all_kills) == self._kills_cache_id and len(all_kills) == self._kills_cache_len:
            return
        self._kill_ticks = [_as_int(k.get("tick"), 0) for k in all_kills if isinstance(k, dict)]
        self._kills_cache_id = id(all_kills)
        self._kills_cache_len = len(all_kills)

    def update_for_tick(
        self,
        current_tick: int,
        current_round: int,
        all_kills: list[dict[str, Any]],
        tick_rate: float = 64.0,
        round_start_ticks: list[int] | None = None,
    ) -> list[dict[str, Any]]:
        """Deterministically compute active kills for (current_tick, current_round) and paint."""
        self._current_tick = int(current_tick)
        self._tick_rate = max(1.0, float(tick_rate))
        if not all_kills:
            if self._active_kills:
                self._active_kills = []
                self._active_entries = self._active_kills
                self._row_layouts = []
                self._rendered_signature = ()
                self.hide()
            return []

        self._sync_kill_ticks_index(all_kills)
        if not self._kill_ticks:
            self._active_kills = []
            self._active_entries = self._active_kills
            self._row_layouts = []
            self._rendered_signature = ()
            self.hide()
            return []

        window_ticks = int(round(self._window_sec * self._tick_rate))
        max_tick = int(current_tick)
        min_tick = max_tick - window_ticks

        r_starts = round_start_ticks if isinstance(round_start_ticks, list) else self._round_start_ticks
        active_round_start = 0
        has_round_starts = isinstance(r_starts, list) and len(r_starts) > 0
        if has_round_starts:
            r_idx = _binary_search_index(r_starts, max_tick)
            while r_idx + 1 < len(r_starts) and int(r_starts[r_idx + 1]) <= max_tick:
                r_idx += 1
            while r_idx >= 0 and int(r_starts[r_idx]) > max_tick:
                r_idx -= 1
            if r_idx >= 0:
                active_round_start = int(r_starts[r_idx])

        # Binary search + advance rightward to true rightmost upper bound <= max_tick
        pivot = _binary_search_index(self._kill_ticks, max_tick)
        end_idx = pivot
        total_k = len(all_kills)
        while end_idx + 1 < total_k and self._kill_ticks[end_idx + 1] <= max_tick:
            end_idx += 1
        while end_idx >= 0 and self._kill_ticks[end_idx] > max_tick:
            end_idx -= 1

        effective_min = max(min_tick, active_round_start) if has_round_starts else min_tick
        matched: list[dict[str, Any]] = []
        idx = end_idx
        cur_r = int(current_round)
        while idx >= 0 and self._kill_ticks[idx] >= effective_min:
            rec = all_kills[idx]
            if isinstance(rec, dict):
                if has_round_starts:
                    matched.append(rec)
                else:
                    rec_r = _as_int(rec.get("round_num"), -1)
                    if cur_r <= 0 or rec_r <= 0 or rec_r == cur_r or abs(rec_r - cur_r) <= 1:
                        matched.append(rec)
            idx -= 1

        # Chronological order: oldest active at top, newest active at bottom (cap at last max_rows)
        matched.reverse()
        if len(matched) > self._max_rows:
            matched = matched[-self._max_rows :]

        self._active_kills = matched
        self._active_entries = self._active_kills

        sig = tuple(
            (
                rec.get("kill_id") if rec.get("kill_id") is not None else (
                    _as_int(rec.get("tick"), 0),
                    _as_text(rec.get("attacker_name"), ""),
                    _as_text(rec.get("victim_name"), ""),
                    _as_text(rec.get("weapon"), ""),
                )
            )
            for rec in matched
        )
        if sig != self._rendered_signature:
            self._rendered_signature = sig
            self._recompute_geometry()
        elif matched:
            if not self.isVisible():
                self.reposition_top_right()
                self.show()
                self.raise_()
            self.update()
        return list(matched)

    def _on_demo_loaded(self, payload: dict[str, Any]) -> None:
        if not isinstance(payload, dict):
            return
        self.clear()
        kills = payload.get("kills", [])
        if isinstance(kills, list):
            self._all_kills = [dict(k) for k in kills if isinstance(k, dict)]
            self._sync_kill_ticks_index(self._all_kills)
        r_starts = payload.get("round_start_ticks", [])
        if isinstance(r_starts, list):
            self._round_start_ticks = [int(t) for t in r_starts]
        self._tick_rate = max(1.0, _as_float(payload.get("tickrate"), 64.0))

    def _on_tick_changed(self, frame: dict[str, Any]) -> None:
        if not isinstance(frame, dict):
            return
        tick = _as_int(frame.get("tick"), 0)
        round_num = _as_int(frame.get("round_num"), 1)
        if self._all_kills:
            self.update_for_tick(
                tick,
                round_num,
                self._all_kills,
                self._tick_rate,
                round_start_ticks=self._round_start_ticks,
            )

    def _recompute_geometry(self) -> None:
        """Measure all active kill rows and resize the overlay cleanly with zero clipping."""
        if not self._active_kills:
            self._row_layouts = []
            self.hide()
            return

        from PySide6.QtGui import QFontMetrics

        try:
            from ui.weapon_icons import get_modifier_icon_pixmap, get_weapon_silhouette_pixmap
        except Exception:
            get_modifier_icon_pixmap = None
            get_weapon_silhouette_pixmap = None

        fm_bold = QFontMetrics(self._font_bold)
        fm_sub = QFontMetrics(self._font_sub)

        layouts: list[dict[str, Any]] = []
        max_w = 120

        for entry in self._active_kills:
            a_side = _as_text(entry.get("attacker_side"), "").upper()
            v_side = _as_text(entry.get("victim_side"), "").upper()
            a_col = COLOR_T_SIDE if a_side == "T" else (COLOR_CT_SIDE if a_side == "CT" else COLOR_TEXT)
            v_col = COLOR_T_SIDE if v_side == "T" else (COLOR_CT_SIDE if v_side == "CT" else COLOR_TEXT)

            attacker_name = _as_text(entry.get("attacker_name"), "World")
            assister_name = _as_text(entry.get("assister_name"), "")
            victim_name = _as_text(entry.get("victim_name"), "Unknown")
            weapon_raw = _as_text(entry.get("weapon"), "WEAPON")

            parts: list[tuple[str, Any, int, int, str]] = []
            parts.append(("text_bold", attacker_name, fm_bold.horizontalAdvance(attacker_name), self.ROW_HEIGHT, a_col))

            if assister_name:
                parts.append(("text_sub", "+", fm_sub.horizontalAdvance("+"), self.ROW_HEIGHT, COLOR_MUTED))
                if bool(entry.get("assisted_flash", False)) and get_modifier_icon_pixmap is not None:
                    fl_pm = get_modifier_icon_pixmap("assisted_flash", size=14, color_hex="#EDF0F5")
                    dpr = fl_pm.devicePixelRatio() or 1.0
                    parts.append(("pixmap", fl_pm, int(round(fl_pm.width() / dpr)), int(round(fl_pm.height() / dpr)), ""))
                parts.append(("text_sub", assister_name, fm_sub.horizontalAdvance(assister_name), self.ROW_HEIGHT, a_col))

            if get_weapon_silhouette_pixmap is not None:
                wp_pm = get_weapon_silhouette_pixmap(weapon_raw, height=16, color_hex="#EDF0F5")
                dpr = wp_pm.devicePixelRatio() or 1.0
                parts.append(("pixmap", wp_pm, int(round(wp_pm.width() / dpr)), int(round(wp_pm.height() / dpr)), ""))
            else:
                parts.append(("text_sub", weapon_raw.upper(), fm_sub.horizontalAdvance(weapon_raw.upper()), self.ROW_HEIGHT, "#C7D0DF"))

            if get_modifier_icon_pixmap is not None:
                for flag_key in ("attacker_blind", "noscope", "thru_smoke", "penetrated", "headshot"):
                    if bool(entry.get(flag_key, False)):
                        m_pm = get_modifier_icon_pixmap(flag_key, size=15, color_hex="#EDF0F5")
                        dpr = m_pm.devicePixelRatio() or 1.0
                        parts.append(("pixmap", m_pm, int(round(m_pm.width() / dpr)), int(round(m_pm.height() / dpr)), ""))

            parts.append(("text_bold", victim_name, fm_bold.horizontalAdvance(victim_name), self.ROW_HEIGHT, v_col))

            row_w = self.ROW_PAD_X * 2 + sum(p[2] for p in parts) + self.ITEM_GAP * max(0, len(parts) - 1)
            if row_w > max_w:
                max_w = row_w

            is_pinned_involved = bool(
                self._pinned_player_id
                and (
                    _as_text(entry.get("attacker_id"), "") == self._pinned_player_id
                    or _as_text(entry.get("victim_id"), "") == self._pinned_player_id
                )
            )
            layouts.append(
                {
                    "entry": entry,
                    "parts": parts,
                    "width": row_w,
                    "tick": _as_int(entry.get("tick"), 0),
                    "pinned": is_pinned_involved,
                }
            )

        self._row_layouts = layouts
        num_rows = len(layouts)
        total_w = max_w + 8
        total_h = num_rows * self.ROW_HEIGHT + max(0, num_rows - 1) * self.ROW_GAP + 8
        self.setFixedSize(total_w, total_h)
        self.reposition_top_right()
        self.show()
        self.raise_()
        self.update()

    def paintEvent(self, _event: Any) -> None:
        """Render all active CS2 killfeed pills right-aligned with smooth 0.5s fade-out."""
        if not self._row_layouts:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        y = 4
        right_edge = self.width() - 4
        fade_start = max(0.5, self._window_sec - self.FADE_SEC)

        for row in self._row_layouts:
            age_sec = max(0.0, (self._current_tick - int(row["tick"])) / max(1.0, self._tick_rate))
            alpha_f = 1.0
            if age_sec > fade_start:
                alpha_f = max(0.0, min(1.0, (self._window_sec - age_sec) / max(0.05, self.FADE_SEC)))

            row_w = int(row["width"])
            x0 = right_edge - row_w
            rect = QRectF(float(x0), float(y), float(row_w), float(self.ROW_HEIGHT))

            painter.save()
            painter.setOpacity(alpha_f)

            # CS2 dark translucent pill + optional pinned-player crimson highlight border
            painter.setBrush(QBrush(QColor(12, 15, 22, 218)))
            if row["pinned"]:
                painter.setPen(QPen(QColor(217, 75, 75, 235), 1.8))
            else:
                painter.setPen(QPen(QColor(52, 62, 82, 210), 1.0))
            painter.drawRoundedRect(rect, 4.0, 4.0)

            cx = float(x0 + self.ROW_PAD_X)
            for kind, payload, pw, ph, col_hex in row["parts"]:
                if kind == "text_bold":
                    painter.setFont(self._font_bold)
                    painter.setPen(QColor(col_hex))
                    painter.drawText(
                        QRectF(cx, float(y), float(pw + 2), float(self.ROW_HEIGHT)),
                        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                        str(payload),
                    )
                elif kind == "text_sub":
                    painter.setFont(self._font_sub)
                    painter.setPen(QColor(col_hex))
                    painter.drawText(
                        QRectF(cx, float(y), float(pw + 2), float(self.ROW_HEIGHT)),
                        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                        str(payload),
                    )
                elif kind == "pixmap":
                    py = float(y) + (float(self.ROW_HEIGHT) - float(ph)) * 0.5
                    painter.drawPixmap(QPointF(cx, py), payload)
                cx += float(pw + self.ITEM_GAP)

            painter.restore()
            y += self.ROW_HEIGHT + self.ROW_GAP

        painter.end()

    def reposition_top_right(self) -> None:
        parent = self.parentWidget()
        if parent is not None:
            x = max(12, parent.width() - self.width() - 16)
            self.move(x, 14)

    def entry_count(self) -> int:
        return len(self._active_kills)

    def entries(self) -> list[dict[str, Any]]:
        return [dict(item) for item in self._active_kills]


KillfeedOverlay = KillfeedWidget


# ---------------------------------------------------------------------------
# Public surface
# ---------------------------------------------------------------------------

__all__ = [
    "make_vector_icon",
    "TopCommandBar",
    "PinInspectorDrawer",
    "KillMarkerSlider",
    "EconomyLineChartWidget",
    "TimelineBar",
    "TimelineControlBar",
    "ToastManager",
    "TabScoreboard",
    "TabScoreboardModal",
    "KillfeedWidget",
    "KillfeedOverlay",
]


# ---------------------------------------------------------------------------
# Standalone verification harness
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import importlib
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication(sys.argv)
    failures: list[str] = []
    totals = {"checks": 0}

    def check(condition: bool, label: str) -> None:
        totals["checks"] += 1
        if bool(condition):
            print(f"[PASS] {label}")
            return
        failures.append(label)
        print(f"[FAIL] {label}")

    print("[INFO] CS2 StratLab Phase 2 verification started")

    import main
    from core.io_and_structures import DemoIngestService

    window = main.CS2StratLabWindow()
    window.resize(1480, 900)
    window.show()
    app.processEvents()

    module = importlib.import_module("ui.panels_and_hud")
    bus = EventBus.instance()

    bar = window.findChild(module.TopCommandBar)
    timeline = window.findChild(module.TimelineBar)
    drawer = window.findChild(module.PinInspectorDrawer)
    toast = window._bero_toast_manager
    scoreboard = module.TabScoreboard(window)
    scoreboard_modal = module.TabScoreboardModal(window)
    killfeed = module.KillfeedOverlay(window)
    scoreboard.resize(480, 320)
    killfeed.resize(360, 220)
    scoreboard.show()
    killfeed.show()
    app.processEvents()

    check(bar is not None, "TopCommandBar mounted by the shell")
    check(timeline is not None, "TimelineBar mounted by the shell")
    check(drawer is not None, "PinInspectorDrawer mounted by the shell")
    check(isinstance(toast, module.ToastManager), "ToastManager mounted by the shell")
    check(
        window.bridge.module_status().get("BERO ui.panels_and_hud") is True,
        "Bridge reports the BERO UI module live",
    )
    check(len(bar.action_buttons()) == 8, "Command bar exposes 8 primary actions")
    check("Live" in bar.module_badge_text(), "Module badge refreshed")
    check(len(drawer.heatmap_modes()) == 6, "PinInspector exposes all 6 heatmap modes")
    check(isinstance(timeline.slider_tick, module.KillMarkerSlider), "Timeline uses KillMarkerSlider")

    service = DemoIngestService()
    payload = service.load_builtin_demo(round_count=2)
    app.processEvents()
    ticks = payload["sorted_ticks"]

    check(timeline.slider_tick.minimum() == ticks[0], "Scrubber lower bound")
    check(timeline.slider_tick.maximum() == ticks[-1], "Scrubber upper bound")
    check(timeline.round_button_count() == 2, "Round jump buttons rebuilt")
    check(timeline.economy_chart.round_count() == 2, "EconomyLineChart populated")
    check(scoreboard.row_count() == 10, "Scoreboard renders 10 players")
    check(timeline.readout_text().startswith("TICK "), "Readout tracks the tick")

    # Trie autocomplete check
    hits = bar.search_autocomplete("round")
    check(len(hits) >= 2, "Trie autocomplete returns round matches")

    # Toggle economy chart view
    timeline.btn_economy_view.click()
    app.processEvents()
    check(timeline.economy_chart.isVisible(), "Economy chart expands on toggle")
    timeline.btn_economy_view.click()
    app.processEvents()

    # TabScoreboardModal toggle
    scoreboard_modal.toggle_modal()
    app.processEvents()
    check(scoreboard_modal.isVisible(), "TabScoreboardModal opens")
    scoreboard_modal.toggle_modal()
    app.processEvents()
    check(not scoreboard_modal.isVisible(), "TabScoreboardModal closes")

    timeline.btn_play.click()
    app.processEvents()
    check(window.is_playing, "Play button starts playback")
    timeline.btn_play.click()
    app.processEvents()
    check(not window.is_playing, "Play button pauses playback")

    middle_tick = ticks[len(ticks) // 2]
    timeline.slider_tick.setValue(middle_tick)
    app.processEvents()
    check(
        window.frames[window.current_frame_idx]["tick"] == middle_tick,
        "Scrubber seeks through binary search",
    )

    timeline.round_buttons()[-1].click()
    app.processEvents()
    check(
        _as_int(window.map_canvas.current_frame.get("round_num")) == 2,
        "Round jump button seeks to round 2",
    )

    player = payload["frames"][0]["players"][0]
    bus.sig_player_pinned.emit(player)
    app.processEvents()
    check(player["name"] in drawer.header_text(), "Pin populates the inspector")
    check("HP / Armor" in drawer.stats_text(), "Inspector telemetry rendered")
    check("SCORE" in drawer.lbl_util_score.text(), "Utility score rendered")
    bus.sig_player_unpinned.emit()
    app.processEvents()
    check(drawer.header_text() == "NO PLAYER PINNED", "Unpin clears the inspector")

    bus.sig_heatmap_requested.emit("ALL", "T_PRESENCE")
    app.processEvents()
    check(bar.btn_heatmap.isChecked(), "Heatmap toggle follows the bus")
    bus.sig_heatmap_requested.emit("ALL", "CLEAR")
    app.processEvents()
    check(not bar.btn_heatmap.isChecked(), "Heatmap toggle resets on clear")

    bus.sig_tactic_mode_toggled.emit(True)
    app.processEvents()
    check(bar.btn_tactic_mode.isChecked(), "Tactic toggle follows the bus")
    bus.sig_tactic_mode_toggled.emit(False)
    app.processEvents()

    death_frames = [
        frame
        for frame in payload["frames"]
        if any(
            isinstance(event, dict) and event.get("type") == "player_death"
            for event in frame.get("combat_events", [])
        )
    ]
    for frame in death_frames:
        bus.sig_tick_changed.emit(frame)
    app.processEvents()
    check(killfeed.entry_count() > 0, "Killfeed captured eliminations")
    check(killfeed.entry_count() <= KILLFEED_MAX_ROWS, "Killfeed respects the 5-row cap")

    bus.emit_toast("INFO", "PHASE 2 TOAST CHECK")
    app.processEvents()
    history_text = " ".join(message for _stamp, _level, message in toast.history())
    check("PHASE 2 TOAST CHECK" in history_text, "Toast recorded in history")
    check(toast.isVisible(), "Toast overlay is visible")
    check(not window._toast_banner.isVisible(), "Shell fallback banner suppressed")

    window.close()
    app.processEvents()

    if failures:
        print(f"[FAIL] {len(failures)} verification checks failed")
        for label in failures:
            print(f"[FAIL] {label}")
        raise SystemExit(1)
    print(f"[INFO] widgets=9 checks={totals['checks']}")
    print("BERO PHASE 2 VERIFIED SUCCESSFULLY")
