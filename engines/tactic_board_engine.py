"""CS2 StratLab Phase 3: Phased Tactic Board Engine.

Implements the Command-pattern Undo/Redo engine (ActionStack), Match Freeze
Bridge, 60Hz Queue-driven Phased Keyframe Playback (TaskQueue), JSON
persistence, zlib+base64 Share Codes ("STRAT-V1-..."), and high-DPI PNG
snapshot export.

Design guarantees:
    * Zero text emojis anywhere in code, comments, or strings.
    * Zero standard-library deque, queue.Queue, lru_cache, or OrderedDict.
    * All undo/redo and playback queues use BERO's explicit-pointer ActionStack
      and TaskQueue from core.io_and_structures.
    * Exports both PhasedTacticEngine and TacticBoardEngine (alias for LEAD's
      SafeModuleBridge).
"""

from __future__ import annotations

import base64
import contextlib
import copy
import json
import math
import sys
import uuid
import zlib
from pathlib import Path
from typing import Any, Callable

# ---------------------------------------------------------------------------
# Import path hardening: allow "python engines/tactic_board_engine.py" to work.
# ---------------------------------------------------------------------------

_THIS_FILE = Path(__file__).resolve()
_ROOT_DIR = _THIS_FILE.parent.parent
if __package__ in (None, "") and str(_ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(_ROOT_DIR))

from PySide6.QtCore import QObject, Qt, QTimer, Signal  # noqa: E402
from PySide6.QtGui import QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QWidget  # noqa: E402

# ---------------------------------------------------------------------------
# Defensive fallback imports (standalone safety)
# ---------------------------------------------------------------------------

try:
    from core.event_bus import EventBus  # noqa: E402
except Exception:  # pragma: no cover - standalone fallback

    class _FallbackSignal:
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
    from core.io_and_structures import ActionStack, TaskQueue  # noqa: E402
except Exception:  # pragma: no cover - standalone fallback

    class _Node:
        __slots__ = ("value", "next")

        def __init__(self, value: Any, nxt: _Node | None = None) -> None:
            self.value = value
            self.next: _Node | None = nxt

    class ActionStack:  # type: ignore[no-redef]
        def __init__(self, max_size: int | None = None) -> None:
            self._top: _Node | None = None
            self._size: int = 0
            self._max_size: int | None = max_size

        def push(self, item: Any) -> None:
            self._top = _Node(item, self._top)
            self._size += 1

        def pop(self) -> Any | None:
            if self._top is None:
                return None
            node = self._top
            self._top = node.next
            node.next = None
            self._size -= 1
            return node.value

        def peek(self) -> Any | None:
            return None if self._top is None else self._top.value

        def is_empty(self) -> bool:
            return self._top is None

        def clear(self) -> None:
            self._top = None
            self._size = 0

        def size(self) -> int:
            return self._size

        def to_list(self) -> list[Any]:
            out: list[Any] = []
            cur = self._top
            while cur is not None:
                out.append(cur.value)
                cur = cur.next
            return out

    class TaskQueue:  # type: ignore[no-redef]
        def __init__(self, max_items: int | None = None) -> None:
            self._head: _Node | None = None
            self._tail: _Node | None = None
            self._size: int = 0
            self._max_items: int | None = max_items

        def enqueue(self, item: Any) -> None:
            node = _Node(item)
            if self._tail is None:
                self._head = node
                self._tail = node
            else:
                self._tail.next = node
                self._tail = node
            self._size += 1

        def dequeue(self) -> Any | None:
            if self._head is None:
                return None
            node = self._head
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


# ---------------------------------------------------------------------------
# Constants and defaults
# ---------------------------------------------------------------------------

TACTIC_SCHEMA_VERSION: str = "1.0"
SHARE_CODE_PREFIX: str = "STRAT-V1-"
PLAYBACK_HZ: int = 60
PLAYBACK_INTERVAL_MS: int = 16  # ~60Hz
DEFAULT_UNDO_LIMIT: int = 256

VALID_COMMAND_ACTIONS: frozenset[str] = frozenset(
    {"ADD_TOKEN", "MOVE_TOKEN", "ADD_UTILITY", "DRAW_ARROW", "DELETE_ITEM"}
)
VALID_UTILITY_TYPES: frozenset[str] = frozenset({"smoke", "molotov", "flash", "he"})

DEFAULT_PHASE_TEMPLATES: tuple[dict[str, Any], ...] = (
    {
        "phase_id": 1,
        "name": "Phase 1: 1:55-1:30 Setup",
        "start_time_sec": 115.0,
        "end_time_sec": 90.0,
        "duration_sec": 2.5,
    },
    {
        "phase_id": 2,
        "name": "Phase 2: 1:30-1:10 Mid Control",
        "start_time_sec": 90.0,
        "end_time_sec": 70.0,
        "duration_sec": 2.5,
    },
    {
        "phase_id": 3,
        "name": "Phase 3: 1:10-0:45 Site Execute",
        "start_time_sec": 70.0,
        "end_time_sec": 45.0,
        "duration_sec": 2.5,
    },
)


def _safe_float(value: Any, default: float = 0.0) -> float:
    if value is None:
        return default
    try:
        out = float(value)
        if math.isnan(out) or math.isinf(out):
            return default
        return out
    except (TypeError, ValueError):
        return default


def _safe_int(value: Any, default: int = 0) -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        return int(value)
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _lerp_angle_deg(a: float, b: float, t: float) -> float:
    diff = ((b - a + 180.0) % 360.0) - 180.0
    return (a + diff * t) % 360.0


def _make_empty_phase(
    phase_id: int,
    name: str,
    start_time_sec: float = 115.0,
    end_time_sec: float = 90.0,
    duration_sec: float = 2.5,
) -> dict[str, Any]:
    return {
        "phase_id": int(phase_id),
        "name": str(name),
        "start_time_sec": float(start_time_sec),
        "end_time_sec": float(end_time_sec),
        "duration_sec": max(0.2, float(duration_sec)),
        "tokens": [],
        "utilities": [],
        "arrows": [],
    }


def _find_phase(state: dict[str, Any], phase_id: int) -> dict[str, Any]:
    phases = state.setdefault("phases", [])
    for phase in phases:
        if isinstance(phase, dict) and _safe_int(phase.get("phase_id")) == int(phase_id):
            return phase
    created = _make_empty_phase(phase_id, f"Phase {phase_id}")
    phases.append(created)
    return created


def _normalize_token(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize a tactic player token into a full TickFrameDict-compatible player dict."""
    sid = str(raw.get("steam_id") or raw.get("id") or f"token_{uuid.uuid4().hex[:8]}")
    side = str(raw.get("side", "T")).strip().upper()
    if side not in ("T", "CT"):
        side = "T"
    return {
        "steam_id": sid,
        "name": str(raw.get("name") or sid),
        "side": side,
        "x": round(_safe_float(raw.get("x")), 2),
        "y": round(_safe_float(raw.get("y")), 2),
        "z": round(_safe_float(raw.get("z", -160.0)), 2),
        "yaw": round(_safe_float(raw.get("yaw")), 1),
        "velocity": round(_safe_float(raw.get("velocity", 0.0)), 1),
        "hp": max(0, min(100, _safe_int(raw.get("hp", 100)))),
        "armor": max(0, min(100, _safe_int(raw.get("armor", 100)))),
        "has_helmet": bool(raw.get("has_helmet", True)),
        "has_defuser": bool(raw.get("has_defuser", side == "CT")),
        "has_c4": bool(raw.get("has_c4", False)),
        "money": max(0, _safe_int(raw.get("money", 4000))),
        "active_weapon": str(raw.get("active_weapon") or ("AK-47" if side == "T" else "M4A1-S")),
        "inventory": list(raw.get("inventory", [])) if isinstance(raw.get("inventory"), list) else [],
        "flash_duration_left": round(_safe_float(raw.get("flash_duration_left", 0.0)), 2),
        "is_alive": bool(raw.get("is_alive", True)),
        "kills": _safe_int(raw.get("kills", 0)),
        "deaths": _safe_int(raw.get("deaths", 0)),
        "assists": _safe_int(raw.get("assists", 0)),
        "adr": round(_safe_float(raw.get("adr", 0.0)), 1),
        "hs_pct": round(_safe_float(raw.get("hs_pct", 0.0)), 1),
        "enemy_blind_sec_total": round(_safe_float(raw.get("enemy_blind_sec_total", 0.0)), 2),
        "friendly_flashes_total": _safe_int(raw.get("friendly_flashes_total", 0)),
        "utility_dmg_total": _safe_int(raw.get("utility_dmg_total", 0)),
        "node_id": str(raw.get("node_id") or "TACTIC"),
    }


def _normalize_utility(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize a scheduled utility dict to match TickFrameDict.active_utilities."""
    utype = str(raw.get("type", "smoke")).strip().lower()
    if utype not in VALID_UTILITY_TYPES:
        utype = "smoke"
    state = str(raw.get("state", "detonated")).strip().lower()
    if state not in ("airborne", "detonated"):
        state = "detonated"
    return {
        "id": str(raw.get("id") or f"util_{uuid.uuid4().hex[:8]}"),
        "type": utype,
        "thrower_id": str(raw.get("thrower_id") or "tactic"),
        "x": round(_safe_float(raw.get("x")), 2),
        "y": round(_safe_float(raw.get("y")), 2),
        "z": round(_safe_float(raw.get("z", -140.0)), 2),
        "time_left_sec": round(max(0.1, _safe_float(raw.get("time_left_sec", 15.0))), 1),
        "state": state,
        "trigger_progress": max(0.0, min(1.0, _safe_float(raw.get("trigger_progress", 0.0)))),
    }


def _normalize_arrow(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize a tactical drawing arrow."""
    return {
        "id": str(raw.get("id") or f"arrow_{uuid.uuid4().hex[:8]}"),
        "x1": round(_safe_float(raw.get("x1")), 2),
        "y1": round(_safe_float(raw.get("y1")), 2),
        "x2": round(_safe_float(raw.get("x2")), 2),
        "y2": round(_safe_float(raw.get("y2")), 2),
        "color": str(raw.get("color") or "#FFB300"),
        "label": str(raw.get("label") or ""),
        "style": str(raw.get("style") or "solid"),
    }


# ---------------------------------------------------------------------------
# 1. Command Pattern: TacticCommand
# ---------------------------------------------------------------------------


class TacticCommand:
    """Reversible Command object for all tactic board state mutations.

    Supported actions:
        * "ADD_TOKEN"   : payload={"token": dict}
        * "MOVE_TOKEN"  : payload={"steam_id": str, "new_x": float, "new_y": float,
                                   "new_yaw": float | None, "old_x": ..., "old_y": ..., "old_yaw": ...}
        * "ADD_UTILITY" : payload={"utility": dict}
        * "DRAW_ARROW"  : payload={"arrow": dict}
        * "DELETE_ITEM" : payload={"category": "tokens"|"utilities"|"arrows", "item_id": str}
    """

    def __init__(
        self,
        action: str,
        phase_id: int = 1,
        payload: dict[str, Any] | None = None,
    ) -> None:
        normalized = str(action).strip().upper()
        if normalized not in VALID_COMMAND_ACTIONS:
            raise ValueError(f"Unsupported TacticCommand action: {action!r}")
        self.action: str = normalized
        self.phase_id: int = int(phase_id)
        self.payload: dict[str, Any] = copy.deepcopy(payload or {})
        self._deleted_snapshot: dict[str, Any] | None = None
        self._deleted_index: int = -1
        self._previous_token_snapshot: dict[str, Any] | None = None

    def apply(self, state: dict[str, Any]) -> None:
        """Apply this command to the mutable tactic board state dict."""
        phase = _find_phase(state, self.phase_id)

        if self.action == "ADD_TOKEN":
            token = _normalize_token(self.payload.get("token", self.payload))
            self.payload["token"] = copy.deepcopy(token)
            tokens: list[dict[str, Any]] = phase.setdefault("tokens", [])
            for idx, existing in enumerate(tokens):
                if existing.get("steam_id") == token["steam_id"]:
                    self._previous_token_snapshot = copy.deepcopy(existing)
                    tokens[idx] = copy.deepcopy(token)
                    return
            self._previous_token_snapshot = None
            tokens.append(copy.deepcopy(token))

        elif self.action == "MOVE_TOKEN":
            sid = str(self.payload.get("steam_id") or "")
            tokens = phase.setdefault("tokens", [])
            for token in tokens:
                if token.get("steam_id") == sid:
                    if "old_x" not in self.payload:
                        self.payload["old_x"] = _safe_float(token.get("x"))
                    if "old_y" not in self.payload:
                        self.payload["old_y"] = _safe_float(token.get("y"))
                    if "old_yaw" not in self.payload:
                        self.payload["old_yaw"] = _safe_float(token.get("yaw"))
                    token["x"] = round(_safe_float(self.payload.get("new_x", token["x"])), 2)
                    token["y"] = round(_safe_float(self.payload.get("new_y", token["y"])), 2)
                    if self.payload.get("new_yaw") is not None:
                        token["yaw"] = round(_safe_float(self.payload["new_yaw"]), 1)
                    return

        elif self.action == "ADD_UTILITY":
            util = _normalize_utility(self.payload.get("utility", self.payload))
            self.payload["utility"] = copy.deepcopy(util)
            utilities: list[dict[str, Any]] = phase.setdefault("utilities", [])
            utilities.append(copy.deepcopy(util))

        elif self.action == "DRAW_ARROW":
            arrow = _normalize_arrow(self.payload.get("arrow", self.payload))
            self.payload["arrow"] = copy.deepcopy(arrow)
            arrows: list[dict[str, Any]] = phase.setdefault("arrows", [])
            arrows.append(copy.deepcopy(arrow))

        elif self.action == "DELETE_ITEM":
            category = str(self.payload.get("category", "tokens")).strip().lower()
            if category not in ("tokens", "utilities", "arrows"):
                return
            item_id = str(self.payload.get("item_id") or "")
            key_field = "steam_id" if category == "tokens" else "id"
            bucket: list[dict[str, Any]] = phase.setdefault(category, [])
            for idx, item in enumerate(bucket):
                if str(item.get(key_field, "")) == item_id:
                    self._deleted_snapshot = copy.deepcopy(item)
                    self._deleted_index = idx
                    bucket.pop(idx)
                    return

    def revert(self, state: dict[str, Any]) -> None:
        """Revert this command on the mutable tactic board state dict."""
        phase = _find_phase(state, self.phase_id)

        if self.action == "ADD_TOKEN":
            token = self.payload.get("token", {})
            sid = str(token.get("steam_id") or "")
            tokens: list[dict[str, Any]] = phase.setdefault("tokens", [])
            for idx, existing in enumerate(tokens):
                if existing.get("steam_id") == sid:
                    if self._previous_token_snapshot is not None:
                        tokens[idx] = copy.deepcopy(self._previous_token_snapshot)
                    else:
                        tokens.pop(idx)
                    return

        elif self.action == "MOVE_TOKEN":
            sid = str(self.payload.get("steam_id") or "")
            tokens = phase.setdefault("tokens", [])
            for token in tokens:
                if token.get("steam_id") == sid:
                    token["x"] = round(_safe_float(self.payload.get("old_x", token["x"])), 2)
                    token["y"] = round(_safe_float(self.payload.get("old_y", token["y"])), 2)
                    if "old_yaw" in self.payload:
                        token["yaw"] = round(_safe_float(self.payload["old_yaw"]), 1)
                    return

        elif self.action == "ADD_UTILITY":
            util_id = str(self.payload.get("utility", {}).get("id") or "")
            utilities: list[dict[str, Any]] = phase.setdefault("utilities", [])
            for idx in range(len(utilities) - 1, -1, -1):
                if str(utilities[idx].get("id", "")) == util_id:
                    utilities.pop(idx)
                    return

        elif self.action == "DRAW_ARROW":
            arrow_id = str(self.payload.get("arrow", {}).get("id") or "")
            arrows: list[dict[str, Any]] = phase.setdefault("arrows", [])
            for idx in range(len(arrows) - 1, -1, -1):
                if str(arrows[idx].get("id", "")) == arrow_id:
                    arrows.pop(idx)
                    return

        elif self.action == "DELETE_ITEM":
            if self._deleted_snapshot is None:
                return
            category = str(self.payload.get("category", "tokens")).strip().lower()
            if category not in ("tokens", "utilities", "arrows"):
                return
            bucket: list[dict[str, Any]] = phase.setdefault(category, [])
            insert_at = max(0, min(len(bucket), self._deleted_index))
            bucket.insert(insert_at, copy.deepcopy(self._deleted_snapshot))


# ---------------------------------------------------------------------------
# 2. PhasedTacticEngine (Undo/Redo, Freeze Bridge, 60Hz Queue Playback, ShareCode, PNG)
# ---------------------------------------------------------------------------


class PhasedTacticEngine(QObject):
    """Phased Tactic Board controller for CS2 StratLab."""

    sig_state_changed = Signal(dict)
    sig_playback_finished = Signal()

    def __init__(
        self,
        map_name: str = "de_mirage",
        tactic_name: str = "Untitled Strat",
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._bus = EventBus.instance()
        self.undo_stack: ActionStack = ActionStack(max_size=DEFAULT_UNDO_LIMIT)
        self.redo_stack: ActionStack = ActionStack(max_size=DEFAULT_UNDO_LIMIT)
        self.playback_queue: TaskQueue = TaskQueue()

        self.state: dict[str, Any] = self._build_initial_state(map_name, tactic_name)
        self.active_phase_id: int = 1

        # 60Hz playback runtime state
        self._playback_timer = QTimer(self)
        self._playback_timer.setInterval(PLAYBACK_INTERVAL_MS)
        self._playback_timer.timeout.connect(self._on_playback_timer)
        self._is_playing: bool = False
        self._playback_speed: float = 1.0
        self._override_phase_duration: float | None = None
        self._prev_phase: dict[str, Any] | None = None
        self._curr_phase: dict[str, Any] | None = None
        self._phase_elapsed_sec: float = 0.0
        self._emitted_frame_count: int = 0
        self._last_emitted_frame: dict[str, Any] | None = None

    @staticmethod
    def _build_initial_state(map_name: str, tactic_name: str) -> dict[str, Any]:
        phases = [
            _make_empty_phase(
                phase_id=t["phase_id"],
                name=t["name"],
                start_time_sec=t["start_time_sec"],
                end_time_sec=t["end_time_sec"],
                duration_sec=t["duration_sec"],
            )
            for t in DEFAULT_PHASE_TEMPLATES
        ]
        return {
            "schema_version": TACTIC_SCHEMA_VERSION,
            "map_name": str(map_name or "de_mirage"),
            "tactic_name": str(tactic_name or "Untitled Strat"),
            "round_num": 1,
            "t_score": 0,
            "ct_score": 0,
            "phases": phases,
        }

    # -- phase management ------------------------------------------------

    def list_phases(self) -> list[dict[str, Any]]:
        return [copy.deepcopy(p) for p in self.state.get("phases", [])]

    def get_phase(self, phase_id: int) -> dict[str, Any]:
        return _find_phase(self.state, int(phase_id))

    def set_active_phase(self, phase_id: int) -> dict[str, Any]:
        phase = _find_phase(self.state, int(phase_id))
        self.active_phase_id = int(phase["phase_id"])
        return phase

    def add_phase(
        self,
        name: str,
        start_time_sec: float = 45.0,
        end_time_sec: float = 20.0,
        duration_sec: float = 2.5,
        clone_previous_tokens: bool = True,
    ) -> dict[str, Any]:
        phases = self.state.setdefault("phases", [])
        next_id = max((_safe_int(p.get("phase_id")) for p in phases), default=0) + 1
        phase = _make_empty_phase(next_id, name, start_time_sec, end_time_sec, duration_sec)
        if clone_previous_tokens and phases:
            phase["tokens"] = copy.deepcopy(phases[-1].get("tokens", []))
        phases.append(phase)
        self.sig_state_changed.emit(self.snapshot_state())
        return phase

    def snapshot_state(self) -> dict[str, Any]:
        return copy.deepcopy(self.state)

    # -- command pattern (ActionStack undo/redo) -------------------------

    def execute_command(self, command: TacticCommand) -> None:
        """Apply a TacticCommand, push onto undo_stack, and clear redo_stack."""
        command.apply(self.state)
        self.undo_stack.push(command)
        self.redo_stack.clear()
        self.sig_state_changed.emit(self.snapshot_state())

    def undo(self) -> bool:
        """Undo the most recent command using ActionStack."""
        cmd = self.undo_stack.pop()
        if cmd is None:
            return False
        cmd.revert(self.state)
        self.redo_stack.push(cmd)
        self.sig_state_changed.emit(self.snapshot_state())
        return True

    def redo(self) -> bool:
        """Re-apply the most recently undone command using ActionStack."""
        cmd = self.redo_stack.pop()
        if cmd is None:
            return False
        cmd.apply(self.state)
        self.undo_stack.push(cmd)
        self.sig_state_changed.emit(self.snapshot_state())
        return True

    def add_token(self, token: dict[str, Any], phase_id: int | None = None) -> TacticCommand:
        cmd = TacticCommand("ADD_TOKEN", phase_id or self.active_phase_id, {"token": token})
        self.execute_command(cmd)
        return cmd

    def move_token(
        self,
        steam_id: str,
        new_x: float,
        new_y: float,
        new_yaw: float | None = None,
        phase_id: int | None = None,
    ) -> TacticCommand:
        cmd = TacticCommand(
            "MOVE_TOKEN",
            phase_id or self.active_phase_id,
            {"steam_id": steam_id, "new_x": new_x, "new_y": new_y, "new_yaw": new_yaw},
        )
        self.execute_command(cmd)
        return cmd

    def add_utility(self, utility: dict[str, Any], phase_id: int | None = None) -> TacticCommand:
        cmd = TacticCommand("ADD_UTILITY", phase_id or self.active_phase_id, {"utility": utility})
        self.execute_command(cmd)
        return cmd

    def draw_arrow(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        color: str = "#FFB300",
        label: str = "",
        phase_id: int | None = None,
    ) -> TacticCommand:
        cmd = TacticCommand(
            "DRAW_ARROW",
            phase_id or self.active_phase_id,
            {"arrow": {"x1": x1, "y1": y1, "x2": x2, "y2": y2, "color": color, "label": label}},
        )
        self.execute_command(cmd)
        return cmd

    def delete_item(
        self,
        category: str,
        item_id: str,
        phase_id: int | None = None,
    ) -> TacticCommand:
        cmd = TacticCommand(
            "DELETE_ITEM",
            phase_id or self.active_phase_id,
            {"category": category, "item_id": item_id},
        )
        self.execute_command(cmd)
        return cmd

    # -- Match Freeze Bridge ---------------------------------------------

    def load_from_match_tick(
        self,
        frame_dict: dict[str, Any],
        map_name: str | None = None,
        propagate_to_all_phases: bool = True,
    ) -> dict[str, Any]:
        """Import all players and active utilities from a paused match tick into Phase 1."""
        if not isinstance(frame_dict, dict):
            raise ValueError("frame_dict must be a dictionary")

        if map_name:
            self.state["map_name"] = str(map_name)
        self.state["round_num"] = _safe_int(frame_dict.get("round_num"), 1)
        self.state["t_score"] = _safe_int(frame_dict.get("t_score"), 0)
        self.state["ct_score"] = _safe_int(frame_dict.get("ct_score"), 0)

        players_raw = frame_dict.get("players", [])
        tokens = [
            _normalize_token(p)
            for p in players_raw
            if isinstance(p, dict)
        ]
        utils_raw = frame_dict.get("active_utilities", [])
        utilities = [
            _normalize_utility(u)
            for u in utils_raw
            if isinstance(u, dict)
        ]

        phase1 = _find_phase(self.state, 1)
        phase1["tokens"] = copy.deepcopy(tokens)
        phase1["utilities"] = copy.deepcopy(utilities)
        phase1["arrows"] = []
        time_rem = _safe_float(frame_dict.get("time_remaining_sec"), 115.0)
        phase1["start_time_sec"] = time_rem

        if propagate_to_all_phases:
            for phase in self.state.get("phases", []):
                if _safe_int(phase.get("phase_id")) != 1 and not phase.get("tokens"):
                    phase["tokens"] = copy.deepcopy(tokens)

        self.undo_stack.clear()
        self.redo_stack.clear()
        self.active_phase_id = 1
        self.sig_state_changed.emit(self.snapshot_state())
        self._bus.emit_toast(
            "INFO",
            f"Loaded {len(tokens)} players and {len(utilities)} utilities into Phase 1.",
        )
        return copy.deepcopy(phase1)

    # -- 60Hz Queue-Driven Phased Keyframe Playback ----------------------

    def start_phased_playback(
        self,
        playback_speed: float = 1.0,
        phase_duration_sec: float | None = None,
    ) -> bool:
        """Enqueue all phases into TaskQueue and begin 60Hz interpolated playback."""
        phases = self.state.get("phases", [])
        if not phases:
            self._bus.emit_toast("WARNING", "No tactic phases available to play.")
            return False

        self.stop_playback()
        self._playback_speed = max(0.1, float(playback_speed))
        self._override_phase_duration = (
            max(0.05, float(phase_duration_sec)) if phase_duration_sec is not None else None
        )
        self._emitted_frame_count = 0

        self.playback_queue.clear()
        for phase in phases:
            self.playback_queue.enqueue(copy.deepcopy(phase))

        first = self.playback_queue.dequeue()
        if first is None:
            return False
        self._prev_phase = first
        self._curr_phase = self.playback_queue.dequeue() or first
        self._phase_elapsed_sec = 0.0
        self._is_playing = True

        # Emit initial keyframe immediately so canvas updates without waiting 16ms
        self._emit_interpolated_frame(0.0)
        self._playback_timer.start()
        return True

    def pause_playback(self) -> None:
        if self._is_playing:
            self._playback_timer.stop()
            self._is_playing = False

    def resume_playback(self) -> None:
        if not self._is_playing and self._curr_phase is not None:
            self._is_playing = True
            self._playback_timer.start()

    def stop_playback(self) -> None:
        self._playback_timer.stop()
        self._is_playing = False
        self.playback_queue.clear()
        self._prev_phase = None
        self._curr_phase = None
        self._phase_elapsed_sec = 0.0

    def is_playing(self) -> bool:
        return self._is_playing

    def emitted_frame_count(self) -> int:
        return self._emitted_frame_count

    def last_emitted_frame(self) -> dict[str, Any] | None:
        return copy.deepcopy(self._last_emitted_frame) if self._last_emitted_frame else None

    def _on_playback_timer(self) -> None:
        self.step_playback_tick(PLAYBACK_INTERVAL_MS / 1000.0)

    def step_playback_tick(self, dt_sec: float) -> dict[str, Any] | None:
        """Advance phased playback by ``dt_sec`` seconds and emit an interpolated frame."""
        if not self._is_playing or self._curr_phase is None or self._prev_phase is None:
            return None

        duration = (
            self._override_phase_duration
            if self._override_phase_duration is not None
            else max(0.1, _safe_float(self._curr_phase.get("duration_sec"), 2.5))
        )
        self._phase_elapsed_sec += max(0.0, float(dt_sec)) * self._playback_speed
        progress = min(1.0, self._phase_elapsed_sec / duration)
        frame = self._emit_interpolated_frame(progress)

        if self._phase_elapsed_sec >= duration:
            next_phase = self.playback_queue.dequeue()
            if next_phase is None:
                self._playback_timer.stop()
                self._is_playing = False
                self.sig_playback_finished.emit()
            else:
                self._prev_phase = self._curr_phase
                self._curr_phase = next_phase
                self._phase_elapsed_sec = 0.0
        return frame

    def _emit_interpolated_frame(self, progress: float) -> dict[str, Any]:
        """Linearly interpolate tokens and utilities between prev_phase and curr_phase."""
        assert self._prev_phase is not None and self._curr_phase is not None
        t = max(0.0, min(1.0, float(progress)))

        prev_by_id: dict[str, dict[str, Any]] = {
            str(tok.get("steam_id")): tok
            for tok in self._prev_phase.get("tokens", [])
            if isinstance(tok, dict)
        }
        curr_tokens = [
            tok for tok in self._curr_phase.get("tokens", []) if isinstance(tok, dict)
        ]

        interpolated_players: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for target in curr_tokens:
            sid = str(target.get("steam_id"))
            seen_ids.add(sid)
            start = prev_by_id.get(sid, target)
            player = copy.deepcopy(target)
            x0, y0, z0 = _safe_float(start.get("x")), _safe_float(start.get("y")), _safe_float(start.get("z", -160.0))
            x1, y1, z1 = _safe_float(target.get("x")), _safe_float(target.get("y")), _safe_float(target.get("z", -160.0))
            yaw0, yaw1 = _safe_float(start.get("yaw")), _safe_float(target.get("yaw"))
            player["x"] = round(_lerp(x0, x1, t), 2)
            player["y"] = round(_lerp(y0, y1, t), 2)
            player["z"] = round(_lerp(z0, z1, t), 2)
            player["yaw"] = round(_lerp_angle_deg(yaw0, yaw1, t), 1)
            dist = math.hypot(x1 - x0, y1 - y0)
            player["velocity"] = round(min(250.0, dist * 0.4), 1) if dist > 1.0 and t < 1.0 else 0.0
            interpolated_players.append(player)

        for sid, leftover in prev_by_id.items():
            if sid not in seen_ids:
                interpolated_players.append(copy.deepcopy(leftover))

        active_utilities: list[dict[str, Any]] = []
        for util in self._curr_phase.get("utilities", []):
            if not isinstance(util, dict):
                continue
            trigger = _safe_float(util.get("trigger_progress", 0.0))
            if t >= trigger:
                u_copy = copy.deepcopy(util)
                u_copy["state"] = "airborne" if (t - trigger) < 0.15 else "detonated"
                active_utilities.append(u_copy)

        start_sec = _safe_float(self._curr_phase.get("start_time_sec"), 115.0)
        end_sec = _safe_float(self._curr_phase.get("end_time_sec"), 90.0)
        time_rem = round(_lerp(start_sec, end_sec, t), 1)

        self._emitted_frame_count += 1
        frame_dict: dict[str, Any] = {
            "tick": self._emitted_frame_count,
            "round_num": _safe_int(self.state.get("round_num"), 1),
            "time_remaining_sec": time_rem,
            "bomb_state": "carried",
            "t_score": _safe_int(self.state.get("t_score"), 0),
            "ct_score": _safe_int(self.state.get("ct_score"), 0),
            "players": interpolated_players,
            "active_utilities": active_utilities,
            "combat_events": [],
            "tactic_phase_id": _safe_int(self._curr_phase.get("phase_id"), 1),
            "tactic_phase_name": str(self._curr_phase.get("name", "")),
            "tactic_progress": round(t, 3),
            "tactic_arrows": copy.deepcopy(self._curr_phase.get("arrows", [])),
        }
        self._last_emitted_frame = frame_dict
        self._bus.sig_tactic_phase_frame.emit(frame_dict)
        return frame_dict

    # -- Persistence, Share Code & High-DPI PNG Export -------------------

    def save_tactic_to_json(self, file_path: str | Path) -> bool:
        """Persist the full tactic board state to a formatted JSON file."""
        try:
            target = Path(file_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            payload = self.snapshot_state()
            payload["schema_version"] = TACTIC_SCHEMA_VERSION
            target.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
            self._bus.emit_toast("INFO", f"Saved tactic to {target.name}.")
            return True
        except Exception as exc:
            self._bus.emit_toast("ERROR", f"Failed to save tactic JSON: {exc}")
            return False

    def load_tactic_from_json(self, file_path: str | Path) -> dict[str, Any] | None:
        """Load and validate a tactic JSON file into engine state."""
        try:
            source = Path(file_path)
            if not source.is_file():
                self._bus.emit_toast("ERROR", f"Tactic file not found: {source.name}")
                return None
            raw = json.loads(source.read_text(encoding="utf-8"))
            if not isinstance(raw, dict) or not isinstance(raw.get("phases"), list):
                self._bus.emit_toast("ERROR", "Invalid tactic JSON schema.")
                return None
            self.state = copy.deepcopy(raw)
            self.undo_stack.clear()
            self.redo_stack.clear()
            self.active_phase_id = (
                _safe_int(self.state["phases"][0].get("phase_id"), 1)
                if self.state["phases"]
                else 1
            )
            self.sig_state_changed.emit(self.snapshot_state())
            self._bus.emit_toast("INFO", f"Loaded tactic: {self.state.get('tactic_name', source.name)}")
            return self.snapshot_state()
        except Exception as exc:
            self._bus.emit_toast("ERROR", f"Failed to load tactic JSON: {exc}")
            return None

    def export_share_code(self) -> str:
        """Compress tactic JSON via zlib + URL-safe base64 prefixed with 'STRAT-V1-'."""
        compact = json.dumps(self.snapshot_state(), separators=(",", ":"), sort_keys=True).encode("utf-8")
        compressed = zlib.compress(compact, level=9)
        encoded = base64.urlsafe_b64encode(compressed).decode("ascii")
        return f"{SHARE_CODE_PREFIX}{encoded}"

    def import_share_code(self, code: str) -> dict[str, Any] | None:
        """Validate 'STRAT-V1-' prefix, decompress, and load into tactic state."""
        try:
            if not isinstance(code, str) or not code.strip().startswith(SHARE_CODE_PREFIX):
                raise ValueError("Missing STRAT-V1- prefix")
            body = code.strip()[len(SHARE_CODE_PREFIX) :]
            if not body:
                raise ValueError("Empty share code body")
            compressed = base64.urlsafe_b64decode(body.encode("ascii"))
            raw_bytes = zlib.decompress(compressed)
            parsed = json.loads(raw_bytes.decode("utf-8"))
            if not isinstance(parsed, dict) or not isinstance(parsed.get("phases"), list):
                raise ValueError("Decoded payload missing phases list")
            self.state = copy.deepcopy(parsed)
            self.undo_stack.clear()
            self.redo_stack.clear()
            self.active_phase_id = (
                _safe_int(self.state["phases"][0].get("phase_id"), 1)
                if self.state["phases"]
                else 1
            )
            self.sig_state_changed.emit(self.snapshot_state())
            self._bus.emit_toast("INFO", f"Imported tactic share code ({len(self.state['phases'])} phases).")
            return self.snapshot_state()
        except Exception:
            self._bus.emit_toast("ERROR", "Invalid tactic share code.")
            return None

    def export_to_png(
        self,
        canvas_widget: QWidget,
        file_path: str | Path,
        scale: float = 2.0,
    ) -> bool:
        """Capture a high-DPI PNG snapshot of ``canvas_widget``."""
        try:
            if not isinstance(canvas_widget, QWidget):
                self._bus.emit_toast("ERROR", "Cannot export PNG: invalid canvas widget.")
                return False
            target = Path(file_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            dpr = max(1.0, float(scale))
            w = max(1, canvas_widget.width())
            h = max(1, canvas_widget.height())
            image = QImage(
                int(round(w * dpr)),
                int(round(h * dpr)),
                QImage.Format.Format_ARGB32,
            )
            image.fill(Qt.GlobalColor.transparent)
            image.setDevicePixelRatio(dpr)
            canvas_widget.render(image)
            saved = bool(image.save(str(target), "PNG"))
            if saved:
                self._bus.emit_toast("INFO", f"Exported tactic PNG snapshot to {target.name}.")
            else:
                self._bus.emit_toast("ERROR", f"Failed to write PNG file: {target.name}")
            return saved
        except Exception as exc:
            self._bus.emit_toast("ERROR", f"PNG export failed: {exc}")
            return False


# Alias expected by LEAD's SafeModuleBridge in main.py
TacticBoardEngine = PhasedTacticEngine

__all__ = [
    "SHARE_CODE_PREFIX",
    "TACTIC_SCHEMA_VERSION",
    "TacticCommand",
    "PhasedTacticEngine",
    "TacticBoardEngine",
]


# ---------------------------------------------------------------------------
# Standalone verification harness
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import os
    import tempfile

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

    print("[INFO] CS2 StratLab Phase 3 verification started")

    bus = EventBus.instance()
    received_frames: list[dict[str, Any]] = []
    received_toasts: list[tuple[str, str]] = []
    bus.sig_tactic_phase_frame.connect(lambda f: received_frames.append(dict(f)))
    bus.sig_toast_message.connect(lambda lvl, msg: received_toasts.append((str(lvl), str(msg))))

    engine = PhasedTacticEngine(map_name="de_mirage", tactic_name="Mirage A-Split")
    check(len(engine.list_phases()) == 3, "Initializes 3 default timed phases")
    check(TacticBoardEngine is PhasedTacticEngine, "TacticBoardEngine alias matches PhasedTacticEngine")

    # 1. Command pattern + ActionStack Undo/Redo
    engine.add_token({"steam_id": "p1", "name": "karrigan", "side": "T", "x": 100.0, "y": -500.0, "yaw": 90.0}, phase_id=1)
    engine.move_token("p1", 400.0, -900.0, new_yaw=180.0, phase_id=1)
    engine.add_utility({"id": "u1", "type": "smoke", "thrower_id": "p1", "x": -1310.0, "y": -960.0}, phase_id=1)
    engine.draw_arrow(100.0, -500.0, 400.0, -900.0, color="#FFB300", label="Entry", phase_id=1)

    p1_phase = engine.get_phase(1)
    check(len(p1_phase["tokens"]) == 1 and p1_phase["tokens"][0]["x"] == 400.0, "ADD_TOKEN and MOVE_TOKEN applied")
    check(len(p1_phase["utilities"]) == 1, "ADD_UTILITY applied")
    check(len(p1_phase["arrows"]) == 1, "DRAW_ARROW applied")
    check(engine.undo_stack.size() == 4, "ActionStack tracks 4 executed commands")

    # Delete & Undo/Redo
    arrow_id = p1_phase["arrows"][0]["id"]
    engine.delete_item("arrows", arrow_id, phase_id=1)
    check(len(engine.get_phase(1)["arrows"]) == 0, "DELETE_ITEM removes arrow")
    check(engine.undo() is True, "Undo reverts DELETE_ITEM")
    check(len(engine.get_phase(1)["arrows"]) == 1, "Arrow restored after undo")
    check(engine.redo() is True, "Redo re-applies DELETE_ITEM")
    check(len(engine.get_phase(1)["arrows"]) == 0, "Arrow removed after redo")

    # Undo back to before MOVE_TOKEN
    engine.undo()  # undo DELETE_ITEM
    engine.undo()  # undo DRAW_ARROW
    engine.undo()  # undo ADD_UTILITY
    engine.undo()  # undo MOVE_TOKEN
    check(engine.get_phase(1)["tokens"][0]["x"] == 100.0, "Undo restores previous token coordinates")
    check(engine.redo() is True and engine.get_phase(1)["tokens"][0]["x"] == 400.0, "Redo restores moved coordinates")

    # 2. Match Freeze Bridge
    from core.io_and_structures import DemoIngestService

    service = DemoIngestService()
    payload = service.load_builtin_demo(round_count=1)
    sample_frame = payload["frames"][10]
    imported_phase1 = engine.load_from_match_tick(sample_frame, map_name="de_mirage")
    check(len(imported_phase1["tokens"]) == 10, "Match Freeze Bridge imports all 10 players")

    # Create movement in Phase 2 & Phase 3 so lerp interpolation moves tokens
    first_sid = imported_phase1["tokens"][0]["steam_id"]
    orig_x = imported_phase1["tokens"][0]["x"]
    orig_y = imported_phase1["tokens"][0]["y"]
    engine.move_token(first_sid, orig_x + 300.0, orig_y - 200.0, phase_id=2)
    engine.move_token(first_sid, orig_x + 600.0, orig_y - 400.0, phase_id=3)
    engine.add_utility({"id": "exec_smoke", "type": "smoke", "x": -1050.0, "y": -1550.0}, phase_id=3)

    # 3. Queue-Driven 60Hz Phased Playback
    received_frames.clear()
    started = engine.start_phased_playback(playback_speed=1.0, phase_duration_sec=0.1)
    check(started is True, "Phased playback enqueues phases and starts")
    for _ in range(25):
        if not engine.is_playing():
            break
        engine.step_playback_tick(0.016)
    app.processEvents()
    check(len(received_frames) >= 10, "60Hz playback emitted interpolated frames on EventBus")
    check(not engine.is_playing(), "Playback stops cleanly after TaskQueue drains")
    mid_frame = received_frames[len(received_frames) // 2]
    check(len(mid_frame["players"]) == 10, "Interpolated tactic frame retains 10 players")

    # 4. Share Code round-trip + invalid code error toast
    code = engine.export_share_code()
    check(code.startswith(SHARE_CODE_PREFIX), "Share code starts with STRAT-V1-")
    engine2 = PhasedTacticEngine()
    restored = engine2.import_share_code(code)
    check(restored is not None and len(restored["phases"]) == 3, "Share code round-trip restores 3 phases")

    received_toasts.clear()
    bad_result = engine2.import_share_code("INVALID-CODE-123")
    app.processEvents()
    check(bad_result is None, "Invalid share code returns None")
    check(
        any(lvl == "ERROR" and "Invalid tactic share code" in msg for lvl, msg in received_toasts),
        "Invalid share code emits ERROR toast",
    )

    # 5. JSON persistence & High-DPI PNG export
    with tempfile.TemporaryDirectory() as tmpdir:
        json_path = Path(tmpdir) / "mirage_a_split.json"
        png_path = Path(tmpdir) / "mirage_a_split.png"

        check(engine.save_tactic_to_json(json_path), "Saves tactic to JSON")
        loaded = engine2.load_tactic_from_json(json_path)
        check(loaded is not None and loaded["tactic_name"] == "Mirage A-Split", "Loads tactic from JSON")

        dummy_canvas = QWidget()
        dummy_canvas.resize(320, 240)
        dummy_canvas.show()
        app.processEvents()
        check(engine.export_to_png(dummy_canvas, png_path, scale=2.0), "Exports high-DPI PNG snapshot")
        check(png_path.is_file() and png_path.stat().st_size > 100, "PNG file exists and is non-empty")
        dummy_canvas.close()

    # 6. Static compliance check: no forbidden stdlib structures imported
    import ast as _ast

    tree = _ast.parse(Path(__file__).read_text(encoding="utf-8"))
    forbidden_names = {"deque", "Queue", "lru_cache", "OrderedDict"}
    imported_names: set[str] = set()
    for node in _ast.walk(tree):
        if isinstance(node, _ast.ImportFrom):
            for alias in node.names:
                imported_names.add(alias.name)
        elif isinstance(node, _ast.Import):
            for alias in node.names:
                imported_names.add(alias.name)
    check(not (imported_names & forbidden_names), "No forbidden stdlib structures")

    if failures:
        print(f"[FAIL] {len(failures)} verification checks failed")
        for label in failures:
            print(f"[FAIL] {label}")
        raise SystemExit(1)
    print(f"[INFO] checks={totals['checks']} emitted_frames={len(received_frames)}")
    print("BERO PHASE 3 VERIFIED SUCCESSFULLY")
