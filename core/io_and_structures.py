"""CS2 StratLab Phase 1: from-scratch data structures and demo ingestion core.

This module provides the academic data-structure layer (stack, queue, LRU cache)
and the DemoIngestService that turns CS2 demos, versioned JSON payloads or CSV
exports into the immutable MatchPayloadDict consumed by the rest of StratLab.

Design notes:
    * No standard-library deque, queue, LRU-cache decorator or ordered-dict
      types are used anywhere. Every structure below is explicit node/link
      manipulation built from scratch.
    * Every payload is deterministic for a fixed input so caches and benchmarks
      stay reproducible.
    * demoparser2 is an optional dependency. When it is missing, unreadable, or
      the user requests the built-in demo, a deterministic de_mirage match is
      generated so the application works out of the box.
"""

from __future__ import annotations

import contextlib
import csv
import hashlib
import json
import math
import os
import random
import re
import sys
import threading
import time
import traceback
import weakref
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

# ---------------------------------------------------------------------------
# Import path hardening: allow "python core/io_and_structures.py" to work.
# ---------------------------------------------------------------------------

_THIS_FILE = Path(__file__).resolve()
_ROOT_DIR = _THIS_FILE.parent.parent
if __package__ in (None, "") and str(_ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(_ROOT_DIR))

def _preload_data_stack() -> None:
    """Safely pre-import pandas/pyarrow/polars/demoparser2 without PySide6 6.12 hook conflict."""
    sl_mod = sys.modules.get("shibokensupport.signature.loader")
    sf_mod = sys.modules.get("shibokensupport.feature")
    orig_sl = getattr(sl_mod, "feature_imported", None) if sl_mod is not None else None
    orig_sf = getattr(sf_mod, "feature_imported", None) if sf_mod is not None else None
    try:
        if sl_mod is not None and orig_sl is not None:
            sl_mod.feature_imported = lambda *_a, **_kw: None
        if sf_mod is not None and orig_sf is not None:
            sf_mod.feature_imported = lambda *_a, **_kw: None
        with contextlib.suppress(Exception):
            import pandas as _preload_pandas  # type: ignore[import-not-found]  # noqa: F401
        with contextlib.suppress(Exception):
            import pyarrow as _preload_pyarrow  # type: ignore[import-not-found]  # noqa: F401
        with contextlib.suppress(Exception):
            import polars as _preload_polars  # type: ignore[import-not-found]  # noqa: F401
            _preload_polars.DataFrame({"a": [1]}).to_pandas()
        with contextlib.suppress(Exception):
            import demoparser2 as _preload_dp2  # type: ignore[import-not-found]  # noqa: F401
    finally:
        if sl_mod is not None and orig_sl is not None:
            sl_mod.feature_imported = orig_sl
        if sf_mod is not None and orig_sf is not None:
            sf_mod.feature_imported = orig_sf


_preload_data_stack()

from PySide6.QtCore import QObject, QRunnable, Qt, QThread, QThreadPool, Signal, Slot  # noqa: E402


def _sort_dicts_by_key_asc(items: list[dict[str, Any]], key_name: str) -> list[dict[str, Any]]:
    """Sort a list of dicts ascending by numeric key_name via core.ds_library.quick_sort."""
    if len(items) <= 1:
        return list(items)
    try:
        from core.ds_library import quick_sort as ds_quick_sort  # noqa: E402
        return ds_quick_sort(list(items), key_name=key_name, descending=False)
    except Exception:
        result = list(items)
        for i in range(1, len(result)):
            current = result[i]
            curr_val = int(current.get(key_name, 0))
            j = i - 1
            while j >= 0 and int(result[j].get(key_name, 0)) > curr_val:
                result[j + 1] = result[j]
                j -= 1
            result[j + 1] = current
        return result


def _insertion_sort_strings(items: list[str]) -> list[str]:
    """Sort a list of strings lexicographically using explicit inline insertion sort."""
    result = list(items)
    for i in range(1, len(result)):
        current = result[i]
        j = i - 1
        while j >= 0 and result[j] > current:
            result[j + 1] = result[j]
            j -= 1
        result[j + 1] = current
    return result

try:  # Pragmatic fallback so the module stays importable in isolation.
    from core.event_bus import EventBus  # noqa: E402
except Exception:  # pragma: no cover - only hit when the bus is absent.

    class _FallbackEmitter:
        """Callback list standing in for a Qt signal when EventBus is missing."""

        def __init__(self) -> None:
            self._callbacks: list[Callable[..., None]] = []

        def connect(self, callback: Callable[..., None]) -> None:
            if callback not in self._callbacks:
                self._callbacks.append(callback)

        def disconnect(self, callback: Callable[..., None]) -> None:
            if callback in self._callbacks:
                self._callbacks.remove(callback)

        def emit(self, *args: Any) -> None:
            for callback in list(self._callbacks):
                with contextlib.suppress(Exception):
                    callback(*args)

    class EventBus(QObject):  # type: ignore[no-redef]
        """Minimal EventBus stand-in mirroring the real singleton surface."""

        _instance: EventBus | None = None

        sig_demo_loaded = _FallbackEmitter()
        sig_tick_changed = _FallbackEmitter()
        sig_round_changed = _FallbackEmitter()
        sig_player_pinned = _FallbackEmitter()
        sig_player_unpinned = _FallbackEmitter()
        sig_sound_radius_toggled = _FallbackEmitter()
        sig_heatmap_requested = _FallbackEmitter()
        sig_ai_analysis_requested = _FallbackEmitter()
        sig_debug_graph_toggled = _FallbackEmitter()
        sig_tactic_mode_toggled = _FallbackEmitter()
        sig_tactic_phase_frame = _FallbackEmitter()
        sig_toast_message = _FallbackEmitter()

        @classmethod
        def instance(cls) -> EventBus:
            if cls._instance is None:
                cls._instance = cls()
            return cls._instance

        @classmethod
        def reset_instance(cls) -> None:
            cls._instance = None

        def emit_toast(self, level: str, message: str) -> None:
            self.sig_toast_message.emit(str(level), str(message))


# ---------------------------------------------------------------------------
# Module constants
# ---------------------------------------------------------------------------

SCHEMA_VERSION: str = "1.0"
DEFAULT_MAX_CAPACITY: int = 12
DEFAULT_MAX_MEMORY_MB: float = 500.0
TICKRATE_DEFAULT: int = 64
SAMPLE_HZ: float = 8.0
ROUND_TIME_SEC: float = 115.0
FREEZE_TIME_SEC: float = 15.0
BUILTIN_SEED: int = 20240516
MAX_TOAST_CHARS: int = 240
TOAST_DEDUPE_SEC: float = 1.5

from core.paths import get_user_data_dir, resource_path

_CONFIG_DIR = resource_path("config")
_CACHE_DIR = get_user_data_dir() / "cache"
_EXPORT_DIR = get_user_data_dir() / "exports"
_MAPS_CONFIG_PATH = _CONFIG_DIR / "maps_config.json"
_CALLOUT_GRAPH_PATH = _CONFIG_DIR / "mir_callout_graph.json"


# ---------------------------------------------------------------------------
# Logging helpers
# ---------------------------------------------------------------------------

_TOAST_LOCK = threading.Lock()
_LAST_TOAST: dict[str, Any] = {"message": "", "monotonic": 0.0}

_DEFAULT_MIRAGE_CONFIG: dict[str, Any] = {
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


def _truncate_message(message: str) -> str:
    """Clamp a toast string to the maximum allowed length."""
    text = " ".join(str(message).split())
    if len(text) <= MAX_TOAST_CHARS:
        return text
    return text[: MAX_TOAST_CHARS - 3] + "..."


def _toast(level: str, message: str) -> None:
    """Emit a deduplicated toast without ever raising into the caller."""
    try:
        text = _truncate_message(message)
        if not text:
            return
        now = time.monotonic()
        with _TOAST_LOCK:
            if (
                text == _LAST_TOAST["message"]
                and now - float(_LAST_TOAST["monotonic"]) < TOAST_DEDUPE_SEC
            ):
                return
            _LAST_TOAST["message"] = text
            _LAST_TOAST["monotonic"] = now
    except Exception:
        return
    with contextlib.suppress(Exception):
        EventBus.instance().emit_toast(level, text)


def _info(message: str) -> None:
    _toast("INFO", message)


def _warn(message: str) -> None:
    _toast("WARNING", message)


def _error(message: str) -> None:
    _toast("ERROR", message)


# ---------------------------------------------------------------------------
# Defensive scalar coercion
# ---------------------------------------------------------------------------


def _safe_int(value: Any, default: int = 0) -> int:
    """Coerce int/float/str values, tolerating "64", "64.0" and None."""
    if value is None:
        return default
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return default
        return int(value)
    try:
        text = str(value).strip()
        if not text or text.lower() in {"nan", "nat", "none", "null", "<na>"}:
            return default
        return int(float(text))
    except (TypeError, ValueError):
        return default


def _safe_float(value: Any, default: float = 0.0) -> float:
    """Coerce int/float/str values to a finite float."""
    if value is None:
        return default
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        result = float(value)
        if math.isnan(result) or math.isinf(result):
            return default
        return result
    try:
        text = str(value).strip()
        if not text or text.lower() in {"nan", "nat", "none", "null", "<na>"}:
            return default
        result = float(text)
        if math.isnan(result) or math.isinf(result):
            return default
        return result
    except (TypeError, ValueError):
        return default


def _safe_bool(value: Any, default: bool = False) -> bool:
    """Coerce common truthy/falsy representations to bool."""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "y", "t"}:
        return True
    if text in {"0", "false", "no", "n", "f", ""}:
        return False
    return default


def _safe_str(value: Any, default: str = "") -> str:
    """Coerce a value to a stripped string, mapping null-ish values to default."""
    if value is None:
        return default
    text = str(value).strip()
    if not text or text.lower() in {"nan", "nat", "none", "null", "<na>"}:
        return default
    return text


def _clean_row(row: dict[str, Any]) -> dict[str, Any]:
    """Convert pandas NaN/NaT sentinels into None for strict JSON output."""
    cleaned: dict[str, Any] = {}
    for key, value in row.items():
        if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
            cleaned[str(key)] = None
            continue
        text = str(value) if value is not None else ""
        if text in {"nan", "NaT", "<NA>"}:
            cleaned[str(key)] = None
            continue
        cleaned[str(key)] = value
    return cleaned


def _first_present(
    row: dict[str, Any],
    candidates: Sequence[str],
    default: Any = None,
) -> Any:
    """Return the first present, non-null value among candidate keys."""
    for key in candidates:
        if key in row:
            value = row[key]
            if value is None:
                continue
            if isinstance(value, str) and not value.strip():
                continue
            return value
    lowered = {str(k).lower(): v for k, v in row.items()}
    for key in candidates:
        value = lowered.get(key.lower())
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        return value
    return default


def _merge_sort_ints(values: Iterable[Any]) -> list[int]:
    """Bottom-up merge sort for integers, then ascending duplicate removal."""
    items = [_safe_int(value, 0) for value in values]
    count = len(items)
    if count <= 1:
        return items

    width = 1
    result = items
    while width < count:
        merged: list[int] = []
        for start in range(0, count, width * 2):
            left = result[start : start + width]
            right = result[start + width : start + width * 2]
            left_index = 0
            right_index = 0
            while left_index < len(left) and right_index < len(right):
                if left[left_index] <= right[right_index]:
                    merged.append(left[left_index])
                    left_index += 1
                else:
                    merged.append(right[right_index])
                    right_index += 1
            if left_index < len(left):
                merged.extend(left[left_index:])
            if right_index < len(right):
                merged.extend(right[right_index:])
        result = merged
        width *= 2

    unique: list[int] = []
    previous: int | None = None
    for value in result:
        if previous is None or value != previous:
            unique.append(value)
            previous = value
    return unique


def _clamp(value: float, low: float, high: float) -> float:
    """Clamp a float into the inclusive range [low, high]."""
    if value < low:
        return low
    if value > high:
        return high
    return value


def _lerp(start: float, end: float, factor: float) -> float:
    """Linear interpolation between start and end."""
    return start + (end - start) * factor


# ---------------------------------------------------------------------------
# Section 1: explicit-pointer data structures
# ---------------------------------------------------------------------------


class StackNode:
    """Singly linked stack node."""

    __slots__ = ("value", "next")

    def __init__(self, value: Any, next_node: StackNode | None = None) -> None:
        self.value: Any = value
        self.next: StackNode | None = next_node


class ActionStack:
    """LIFO stack implemented as an explicit singly linked list.

    Used by the Phase 3 tactic engine for undo and redo history. All primary
    operations are O(1); the optional ``max_size`` trim walks to the bottom node
    in O(n) only when the cap is exceeded.
    """

    def __init__(self, max_size: int | None = None) -> None:
        self._top: StackNode | None = None
        self._size: int = 0
        self._max_size: int | None = None if max_size is None else max(0, int(max_size))

    def push(self, item: Any) -> None:
        """Push ``item`` on top; O(1), drops the oldest entry when capped."""
        node = StackNode(item, self._top)
        self._top = node
        self._size += 1
        if self._max_size is not None and self._size > self._max_size:
            self._trim_bottom()

    def _trim_bottom(self) -> None:
        """Remove the deepest node; O(n) and only used for capped stacks."""
        if self._top is None or self._top.next is None:
            self._top = None
            self._size = 0
            return
        previous = self._top
        current = self._top.next
        while current.next is not None:
            previous = current
            current = current.next
        previous.next = None
        self._size -= 1

    def pop(self) -> Any | None:
        """Pop the top value; O(1), returns None when empty."""
        node = self._top
        if node is None:
            return None
        self._top = node.next
        node.next = None
        self._size -= 1
        return node.value

    def peek(self) -> Any | None:
        """Return the top value without removing it; O(1)."""
        return None if self._top is None else self._top.value

    def is_empty(self) -> bool:
        """Return True when the stack holds no nodes."""
        return self._top is None

    def clear(self) -> None:
        """Drop every node iteratively; O(n) and recursion-free."""
        current = self._top
        while current is not None:
            following = current.next
            current.next = None
            current = following
        self._top = None
        self._size = 0

    def size(self) -> int:
        """Return the number of stored values."""
        return self._size

    def to_list(self) -> list[Any]:
        """Return values top-first without mutating the stack; O(n)."""
        values: list[Any] = []
        current = self._top
        while current is not None:
            values.append(current.value)
            current = current.next
        return values

    def __len__(self) -> int:
        return self._size

    def __contains__(self, item: object) -> bool:
        current = self._top
        while current is not None:
            if current.value == item:
                return True
            current = current.next
        return False


class QueueNode:
    """Singly linked queue node."""

    __slots__ = ("value", "next")

    def __init__(self, value: Any, next_node: QueueNode | None = None) -> None:
        self.value: Any = value
        self.next: QueueNode | None = next_node


class TaskQueue:
    """FIFO queue with explicit head and tail pointers for O(1) operations.

    ``max_items`` enables a drop-oldest policy used by the Phase 2 killfeed.
    """

    def __init__(self, max_items: int | None = None) -> None:
        self._head: QueueNode | None = None
        self._tail: QueueNode | None = None
        self._size: int = 0
        self._max_items: int | None = None if max_items is None else max(0, int(max_items))

    def enqueue(self, item: Any) -> None:
        """Append ``item`` at the tail; O(1)."""
        if self._max_items is not None and self._max_items <= 0:
            return
        if self._max_items is not None and self._size >= self._max_items:
            self.dequeue()
        node = QueueNode(item)
        if self._tail is None:
            self._head = node
            self._tail = node
        else:
            self._tail.next = node
            self._tail = node
        self._size += 1

    def dequeue(self) -> Any | None:
        """Remove and return the head value; O(1), None when empty."""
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
        """Return the head value without removing it; O(1)."""
        return None if self._head is None else self._head.value

    def is_empty(self) -> bool:
        """Return True when the queue holds no nodes."""
        return self._head is None

    def clear(self) -> None:
        """Drop every node and reset both pointers; O(n)."""
        current = self._head
        while current is not None:
            following = current.next
            current.next = None
            current = following
        self._head = None
        self._tail = None
        self._size = 0

    def size(self) -> int:
        """Return the number of stored values."""
        return self._size

    def to_list(self) -> list[Any]:
        """Return values front-first without mutating the queue; O(n)."""
        values: list[Any] = []
        current = self._head
        while current is not None:
            values.append(current.value)
            current = current.next
        return values

    def __len__(self) -> int:
        return self._size

    def __iter__(self) -> Iterable[Any]:
        current = self._head
        while current is not None:
            yield current.value
            current = current.next


class DLinkedNode:
    """Doubly linked list node used by LRUCache."""

    __slots__ = ("key", "value", "size_bytes", "prev", "next")

    def __init__(self, key: str = "", value: Any = None, size_bytes: int = 0) -> None:
        self.key: str = key
        self.value: Any = value
        self.size_bytes: int = max(0, int(size_bytes))
        self.prev: DLinkedNode | None = None
        self.next: DLinkedNode | None = None


class LRUCache:
    """LRU cache with sentinel nodes enforcing count and byte budgets.

    The map provides O(1) lookup while the doubly linked list maintains MRU
    ordering: the node after ``_head`` is most recent, the node before ``_tail``
    is the eviction candidate.
    """

    def __init__(
        self,
        max_capacity: int = DEFAULT_MAX_CAPACITY,
        max_memory_mb: float = DEFAULT_MAX_MEMORY_MB,
    ) -> None:
        self._max_capacity: int = max(1, int(max_capacity))
        self._max_memory_mb: float = max(0.0, float(max_memory_mb))
        self._map: dict[str, DLinkedNode] = {}
        self._total_bytes: int = 0
        self._head = DLinkedNode("__head__", None, 0)
        self._tail = DLinkedNode("__tail__", None, 0)
        self._head.next = self._tail
        self._tail.prev = self._head
        self._lock = threading.RLock()

    def _unlink(self, node: DLinkedNode) -> None:
        """Detach a node from the list; O(1)."""
        previous = node.prev
        following = node.next
        if previous is not None:
            previous.next = following
        if following is not None:
            following.prev = previous
        node.prev = None
        node.next = None

    def _push_front(self, node: DLinkedNode) -> None:
        """Insert a detached node directly after the head sentinel; O(1)."""
        first = self._head.next
        node.prev = self._head
        node.next = first
        self._head.next = node
        if first is not None:
            first.prev = node

    def get(self, key: str) -> Any | None:
        """Return a cached value and mark it most recently used; O(1)."""
        with self._lock:
            node = self._map.get(key)
            if node is None:
                return None
            self._unlink(node)
            self._push_front(node)
            return node.value

    def put(self, key: str, value: Any, size_bytes: int = 0) -> list[str]:
        """Insert or update ``key`` and return evicted keys in eviction order."""
        payload_size = max(0, int(size_bytes))
        with self._lock:
            node = self._map.get(key)
            if node is not None:
                self._total_bytes -= node.size_bytes
                node.value = value
                node.size_bytes = payload_size
                self._total_bytes += payload_size
                self._unlink(node)
                self._push_front(node)
            else:
                node = DLinkedNode(key, value, payload_size)
                self._map[key] = node
                self._push_front(node)
                self._total_bytes += payload_size

            budget = int(self._max_memory_mb * 1024 * 1024)
            evicted: list[str] = []
            while len(self._map) > self._max_capacity or self._total_bytes > budget:
                victim = self._tail.prev
                if victim is None or victim is self._head or victim is node:
                    break
                self._unlink(victim)
                self._map.pop(victim.key, None)
                self._total_bytes -= victim.size_bytes
                evicted.append(victim.key)
            return evicted

    def remove(self, key: str) -> bool:
        """Remove a key; O(1), returns False when absent."""
        with self._lock:
            node = self._map.pop(key, None)
            if node is None:
                return False
            self._unlink(node)
            self._total_bytes -= node.size_bytes
            return True

    def clear(self) -> None:
        """Drop all entries and reset the sentinel ring; O(n)."""
        with self._lock:
            current = self._head.next
            while current is not None and current is not self._tail:
                following = current.next
                current.prev = None
                current.next = None
                current = following
            self._map.clear()
            self._total_bytes = 0
            self._head.next = self._tail
            self._tail.prev = self._head

    def size(self) -> int:
        """Return the number of cached entries."""
        with self._lock:
            return len(self._map)

    def total_bytes(self) -> int:
        """Return the tracked payload byte total."""
        with self._lock:
            return self._total_bytes

    def keys(self) -> list[str]:
        """Return keys MRU-first without mutating ordering; O(n)."""
        with self._lock:
            result: list[str] = []
            current = self._head.next
            while current is not None and current is not self._tail:
                result.append(current.key)
                current = current.next
            return result

    @property
    def max_capacity(self) -> int:
        return self._max_capacity

    @property
    def max_memory_mb(self) -> float:
        return self._max_memory_mb

    def __contains__(self, key: object) -> bool:
        return isinstance(key, str) and key in self._map

    def __len__(self) -> int:
        return self.size()


# ---------------------------------------------------------------------------
# Section 2: schema validation
# ---------------------------------------------------------------------------

BOMB_STATES: frozenset[str] = frozenset(
    {"carried", "planted", "dropped", "defused", "exploded"}
)
UTILITY_TYPES: frozenset[str] = frozenset({"smoke", "molotov", "flash", "he"})
UTILITY_STATES: frozenset[str] = frozenset({"airborne", "detonated"})
COMBAT_EVENT_TYPES: frozenset[str] = frozenset(
    {"weapon_fire", "player_hurt", "player_death"}
)
SAMPLE_EVENTS: frozenset[str] = frozenset(
    {"presence", "kill", "death", "utility", "damage"}
)

FRAME_REQUIRED_KEYS: tuple[str, ...] = (
    "tick",
    "round_num",
    "time_remaining_sec",
    "bomb_state",
    "t_score",
    "ct_score",
    "players",
    "active_utilities",
    "combat_events",
)

PLAYER_REQUIRED_KEYS: tuple[str, ...] = (
    "steam_id",
    "name",
    "side",
    "x",
    "y",
    "z",
    "yaw",
    "velocity",
    "hp",
    "armor",
    "has_helmet",
    "has_defuser",
    "has_c4",
    "money",
    "active_weapon",
    "inventory",
    "flash_duration_left",
    "is_alive",
    "kills",
    "deaths",
    "assists",
    "adr",
    "hs_pct",
    "enemy_blind_sec_total",
    "friendly_flashes_total",
    "utility_dmg_total",
    "node_id",
)

UTILITY_REQUIRED_KEYS: tuple[str, ...] = (
    "id",
    "type",
    "thrower_id",
    "x",
    "y",
    "z",
    "time_left_sec",
    "state",
)

COMBAT_REQUIRED_KEYS: tuple[str, ...] = (
    "type",
    "attacker_id",
    "victim_id",
    "x1",
    "y1",
    "x2",
    "y2",
    "weapon",
    "headshot",
    "dmg",
)

SAMPLE_REQUIRED_KEYS: tuple[str, ...] = (
    "px",
    "py",
    "side",
    "callout",
    "event",
    "throw_px",
    "throw_py",
    "round_time_sec",
)

PAYLOAD_REQUIRED_KEYS: tuple[str, ...] = (
    "schema_version",
    "map_name",
    "frames",
    "sorted_ticks",
    "round_snapshots",
    "rounds_history",
    "player_samples_by_id",
)


def validate_tick_frame(frame: object) -> bool:
    """Return True when ``frame`` satisfies the TickFrameDict contract."""
    if not isinstance(frame, dict):
        return False
    for key in FRAME_REQUIRED_KEYS:
        if key not in frame:
            return False
    if frame.get("bomb_state") not in BOMB_STATES:
        return False
    if not isinstance(frame.get("players"), list):
        return False
    if not isinstance(frame.get("active_utilities"), list):
        return False
    if not isinstance(frame.get("combat_events"), list):
        return False
    if _safe_int(frame.get("tick"), -1) < 0:
        return False
    if _safe_int(frame.get("round_num"), 0) < 1:
        return False
    _safe_float(frame.get("time_remaining_sec"), -1.0)
    if not isinstance(frame.get("t_score"), int) or not isinstance(frame.get("ct_score"), int):
        return False

    for player in frame["players"]:
        if not isinstance(player, dict):
            return False
        for key in PLAYER_REQUIRED_KEYS:
            if key not in player:
                return False
        if player.get("side") not in ("T", "CT"):
            return False
        if not isinstance(player.get("inventory"), list):
            return False
        if not isinstance(player.get("steam_id"), str):
            return False
        if not isinstance(player.get("is_alive"), bool):
            return False

    for utility in frame["active_utilities"]:
        if not isinstance(utility, dict):
            return False
        for key in UTILITY_REQUIRED_KEYS:
            if key not in utility:
                return False
        if utility.get("type") not in UTILITY_TYPES:
            return False
        if utility.get("state") not in UTILITY_STATES:
            return False

    for event in frame["combat_events"]:
        if not isinstance(event, dict):
            return False
        for key in COMBAT_REQUIRED_KEYS:
            if key not in event:
                return False
        if event.get("type") not in COMBAT_EVENT_TYPES:
            return False
    return True


def validate_match_payload(payload: object) -> bool:
    """Return True when ``payload`` satisfies the MatchPayloadDict contract."""
    if not isinstance(payload, dict):
        return False
    for key in PAYLOAD_REQUIRED_KEYS:
        if key not in payload:
            return False
    if payload.get("schema_version") != SCHEMA_VERSION:
        return False
    map_name = payload.get("map_name")
    if not isinstance(map_name, str) or not map_name:
        return False

    frames = payload.get("frames")
    if not isinstance(frames, list):
        return False
    for frame in frames:
        if not validate_tick_frame(frame):
            return False

    sorted_ticks = payload.get("sorted_ticks")
    if not isinstance(sorted_ticks, list):
        return False
    previous_tick: int | None = None
    for value in sorted_ticks:
        if not isinstance(value, int):
            return False
        if previous_tick is not None and value <= previous_tick:
            return False
        previous_tick = value
    if frames and len(sorted_ticks) != len(frames):
        return False

    snapshots = payload.get("round_snapshots")
    if not isinstance(snapshots, dict):
        return False
    frame_count = len(frames)
    for key, index in snapshots.items():
        if _safe_int(key, 0) < 1:
            return False
        if not isinstance(index, int) or index < 0 or index >= frame_count:
            return False

    history = payload.get("rounds_history")
    if not isinstance(history, list):
        return False
    for entry in history:
        if not isinstance(entry, dict) or "round_num" not in entry:
            return False
        if "winner" not in entry or entry["winner"] not in ("T", "CT"):
            return False

    samples = payload.get("player_samples_by_id")
    if not isinstance(samples, dict):
        return False
    for steam_id, entries in samples.items():
        if not isinstance(steam_id, str) or not isinstance(entries, list):
            return False
        for entry in entries:
            if not isinstance(entry, dict):
                return False
            for key in SAMPLE_REQUIRED_KEYS:
                if key not in entry:
                    return False
            if entry.get("event") not in SAMPLE_EVENTS:
                return False
            px = _safe_float(entry.get("px"), -1.0)
            py = _safe_float(entry.get("py"), -1.0)
            if px < 0.0 or px > 1030.0 or py < 0.0 or py > 1030.0:
                return False
    return True


# ---------------------------------------------------------------------------
# Section 3: map calibration, projection and callout resolution
# ---------------------------------------------------------------------------

_MAP_CONFIG_LOCK = threading.RLock()
_MAPS_CONFIG_CACHE: dict[str, dict[str, Any]] | None = None
_PROJECTOR_LOCK = threading.RLock()
_PROJECTOR_CACHE: dict[str, "_RadarProjector"] = {}
_CALLOUT_LOCK = threading.RLock()
_CALLOUT_GRAPH_CACHE: dict[str, Any] | None = None
_CALLOUT_RESOLVER_CACHE: dict[str, "_CalloutResolver"] = {}


def load_maps_config() -> dict[str, dict[str, Any]]:
    """Load config/maps_config.json once, with a safe de_mirage fallback."""
    global _MAPS_CONFIG_CACHE
    with _MAP_CONFIG_LOCK:
        if _MAPS_CONFIG_CACHE is not None:
            return _MAPS_CONFIG_CACHE
        config: dict[str, dict[str, Any]] = {}
        try:
            with _MAPS_CONFIG_PATH.open("r", encoding="utf-8") as handle:
                raw = json.load(handle)
            if isinstance(raw, dict):
                for map_name, entry in raw.items():
                    if isinstance(entry, dict):
                        config[str(map_name)] = dict(entry)
        except Exception as exc:
            _warn(f"Radar config unavailable, using de_mirage fallback: {exc}")
        if "de_mirage" not in config:
            config["de_mirage"] = dict(_DEFAULT_MIRAGE_CONFIG)
        _MAPS_CONFIG_CACHE = config
        return config


class _RadarProjector:
    """Project CS2 world units into 1024x1024 Valve radar pixels."""

    __slots__ = (
        "map_name",
        "pos_x",
        "pos_y",
        "scale",
        "radar_size",
        "has_z_split",
        "z_split_threshold",
    )

    def __init__(self, map_name: str, config: dict[str, Any]) -> None:
        self.map_name = str(map_name)
        self.pos_x = _safe_float(config.get("pos_x"), -3230.0)
        self.pos_y = _safe_float(config.get("pos_y"), 1713.0)
        self.scale = _safe_float(config.get("scale"), 5.0)
        if self.scale == 0.0:
            self.scale = 1.0
        self.radar_size = _safe_int(config.get("radar_size"), 1024)
        self.has_z_split = _safe_bool(config.get("has_z_split"), False)
        threshold = config.get("z_split_threshold")
        self.z_split_threshold = None if threshold is None else _safe_float(threshold, 0.0)

    def px(self, world_x: float) -> float:
        """World X to radar X, clamped to the radar bitmap bounds."""
        return _clamp((float(world_x) - self.pos_x) / self.scale, 0.0, 1023.999)

    def py(self, world_y: float) -> float:
        """World Y to radar Y, clamped to the radar bitmap bounds."""
        return _clamp((self.pos_y - float(world_y)) / self.scale, 0.0, 1023.999)

    def project(self, world_x: float, world_y: float) -> tuple[float, float]:
        """Project a world point into radar space."""
        return (self.px(world_x), self.py(world_y))

    def floor_for_z(self, world_z: float) -> str:
        """Return UPPER or LOWER based on the map z split threshold."""
        if not self.has_z_split or self.z_split_threshold is None:
            return "UPPER"
        return "LOWER" if float(world_z) < float(self.z_split_threshold) else "UPPER"

    def world_center(self) -> tuple[float, float]:
        """Return the world coordinate at the center of the radar bitmap."""
        half = self.radar_size * 0.5 * self.scale
        return (self.pos_x + half, self.pos_y - half)


def get_projector(map_name: str) -> _RadarProjector:
    """Return a cached _RadarProjector for ``map_name``."""
    configs = load_maps_config()
    key = str(map_name or "de_mirage")
    with _PROJECTOR_LOCK:
        cached = _PROJECTOR_CACHE.get(key)
        if cached is not None:
            return cached
    config = configs.get(key)
    if config is None:
        _warn(f"No radar calibration for {key}; using de_mirage calibration.")
        config = configs.get("de_mirage", dict(_DEFAULT_MIRAGE_CONFIG))
    projector = _RadarProjector(key, config)
    with _PROJECTOR_LOCK:
        _PROJECTOR_CACHE[key] = projector
    return projector


_CALLOUT_SANITIZE_RE = re.compile(r"[^A-Z0-9]+")


def _normalize_callout(text: str) -> str:
    """Normalize arbitrary place text into an upper snake case node id."""
    cleaned = _CALLOUT_SANITIZE_RE.sub("_", str(text).strip().upper()).strip("_")
    if not cleaned:
        return ""
    if cleaned[0].isdigit():
        cleaned = "ZONE_" + cleaned
    return cleaned


def _load_callout_graph() -> dict[str, Any]:
    """Load config/mir_callout_graph.json once, tolerating absence."""
    global _CALLOUT_GRAPH_CACHE
    with _CALLOUT_LOCK:
        if _CALLOUT_GRAPH_CACHE is not None:
            return _CALLOUT_GRAPH_CACHE
        graph: dict[str, Any] = {"map_name": "", "nodes": [], "edges": []}
        try:
            with _CALLOUT_GRAPH_PATH.open("r", encoding="utf-8") as handle:
                raw = json.load(handle)
            if isinstance(raw, dict):
                graph = {
                    "map_name": _safe_str(raw.get("map_name"), ""),
                    "nodes": raw.get("nodes") if isinstance(raw.get("nodes"), list) else [],
                    "edges": raw.get("edges") if isinstance(raw.get("edges"), list) else [],
                }
        except Exception as exc:
            _warn(f"Callout graph unavailable, using quadrant fallback: {exc}")
        _CALLOUT_GRAPH_CACHE = graph
        return graph


class _CalloutResolver:
    """Resolve world coordinates to a callout node id."""

    __slots__ = ("map_name", "graph_map_name", "nodes", "positions", "center_x", "center_y")

    def __init__(self, map_name: str, projector: _RadarProjector) -> None:
        graph = _load_callout_graph()
        self.map_name = str(map_name)
        self.graph_map_name = _safe_str(graph.get("map_name"), "")
        nodes: list[tuple[str, float, float, float]] = []
        positions: dict[str, tuple[float, float]] = {}
        for entry in graph.get("nodes", []):
            if not isinstance(entry, dict):
                continue
            node_id = _normalize_callout(_safe_str(entry.get("node_id"), ""))
            if not node_id:
                continue
            x = _safe_float(entry.get("x"), 0.0)
            y = _safe_float(entry.get("y"), 0.0)
            radius = max(1.0, _safe_float(entry.get("radius_units"), 150.0))
            nodes.append((node_id, x, y, radius))
            positions[node_id] = (x, y)
        self.nodes = tuple(nodes)
        self.positions = positions
        self.center_x, self.center_y = projector.world_center()

    def resolve(
        self,
        map_name: str,
        world_x: float,
        world_y: float,
        place_name: str = "",
    ) -> str:
        """Resolve a world position to a stable callout node id."""
        normalized_place = _normalize_callout(place_name)
        if len(normalized_place) >= 2:
            return normalized_place
        if self.nodes and (not self.map_name or self.map_name == self.graph_map_name):
            best_id = ""
            best_distance = float("inf")
            best_radius = 0.0
            for node_id, node_x, node_y, radius in self.nodes:
                dx = world_x - node_x
                dy = world_y - node_y
                distance = dx * dx + dy * dy
                if distance < best_distance:
                    best_distance = distance
                    best_id = node_id
                    best_radius = radius
            if best_id and best_distance <= best_radius * best_radius:
                return best_id
        if world_x >= self.center_x and world_y >= self.center_y:
            return "Q1_NORTH_EAST"
        if world_x < self.center_x and world_y >= self.center_y:
            return "Q2_NORTH_WEST"
        if world_x < self.center_x and world_y < self.center_y:
            return "Q3_SOUTH_WEST"
        return "Q4_SOUTH_EAST"

    def position_of(self, node_id: str, default: tuple[float, float] = (0.0, 0.0)) -> tuple[float, float]:
        """Return the recorded world position for a callout node id."""
        return self.positions.get(node_id, default)


def get_callout_resolver(map_name: str) -> _CalloutResolver:
    """Return a cached _CalloutResolver for ``map_name``."""
    key = str(map_name or "de_mirage")
    with _CALLOUT_LOCK:
        cached = _CALLOUT_RESOLVER_CACHE.get(key)
        if cached is not None:
            return cached
    resolver = _CalloutResolver(key, get_projector(key))
    with _CALLOUT_LOCK:
        _CALLOUT_RESOLVER_CACHE[key] = resolver
    return resolver


# ---------------------------------------------------------------------------
# Section 4: deterministic built-in de_mirage match generator
# ---------------------------------------------------------------------------

_BUILTIN_ROSTER: tuple[tuple[str, str, str], ...] = (
    ("76561198000001001", "kyro", "T"),
    ("76561198000001002", "vekto", "T"),
    ("76561198000001003", "nylo", "T"),
    ("76561198000001004", "brim", "T"),
    ("76561198000001005", "sable", "T"),
    ("76561198000001006", "orrin", "CT"),
    ("76561198000001007", "dax", "CT"),
    ("76561198000001008", "kestrel", "CT"),
    ("76561198000001009", "mako", "CT"),
    ("76561198000001010", "quill", "CT"),
)

_T_A_ROUTES: tuple[tuple[str, ...], ...] = (
    ("T_SPAWN", "TOP_MID", "CATWALK", "A_SITE"),
    ("T_SPAWN", "T_RAMP", "TETRIS", "A_SITE"),
    ("T_SPAWN", "PALACE_INTERIOR", "PALACE_EXIT", "A_SITE"),
    ("T_SPAWN", "T_RAMP", "SANDWICH", "STAIRS", "A_SITE"),
    ("T_SPAWN", "T_RAMP", "TETRIS", "A_DEFAULT", "A_SITE"),
)

_T_B_ROUTES: tuple[tuple[str, ...], ...] = (
    ("T_SPAWN", "B_APARTMENTS", "B_VAN", "B_SITE"),
    ("T_SPAWN", "TOP_MID", "CATWALK", "UNDERPASS", "B_APARTMENTS", "B_SITE"),
    ("T_SPAWN", "B_APARTMENTS", "B_SITE"),
    ("T_SPAWN", "TOP_MID", "MID_BOXES", "CONNECTOR", "MARKET_DOOR", "B_SITE"),
    ("T_SPAWN", "T_RAMP", "TETRIS", "A_SITE"),
)

_CT_A_ROUTES: tuple[tuple[str, ...], ...] = (
    ("CT_SPAWN", "JUNGLE", "A_SITE"),
    ("CT_SPAWN", "STAIRS", "A_SITE"),
    ("CT_SPAWN", "CONNECTOR", "A_SITE"),
    ("CT_SPAWN", "TICKET_BOOTH", "A_DEFAULT", "A_SITE"),
    ("CT_SPAWN", "MID_WINDOW", "JUNGLE", "A_SITE"),
)

_CT_B_ROUTES: tuple[tuple[str, ...], ...] = (
    ("CT_SPAWN", "MARKET_DOOR", "MARKET_WINDOW", "B_SITE"),
    ("CT_SPAWN", "MARKET_DOOR", "B_SITE"),
    ("CT_SPAWN", "SHORT_B", "B_SITE"),
    ("CT_SPAWN", "MARKET_DOOR", "B_BENCH", "B_SITE"),
    ("CT_SPAWN", "MID_WINDOW", "SHORT_B", "B_SITE"),
)

_ROUTE_LIBRARY: dict[str, dict[str, tuple[tuple[str, ...], ...]]] = {
    "T": {"A": _T_A_ROUTES, "B": _T_B_ROUTES},
    "CT": {"A": _CT_A_ROUTES, "B": _CT_B_ROUTES},
}

_UTILITY_PROFILE: dict[str, tuple[float, float]] = {
    # type -> (airborne seconds, active seconds after detonation)
    "smoke": (1.0, 18.0),
    "molotov": (0.8, 7.0),
    "flash": (0.5, 0.4),
    "he": (0.4, 0.1),
}

_UTILITY_DAMAGE: dict[str, int] = {"molotov": 28, "he": 34, "smoke": 0, "flash": 0}

_EQUIP_BASE: dict[str, tuple[int, int]] = {
    "FULL": (5000, 600),
    "FORCE": (2700, 300),
    "ECO": (850, 200),
}


def _polyline_position(
    points: Sequence[tuple[float, float]],
    elapsed_sec: float,
    speed_units_per_sec: float = 250.0,
) -> tuple[float, float, float]:
    """Walk a polyline at a constant speed and return (x, y, yaw_degrees)."""
    if not points:
        return (0.0, 0.0, 0.0)
    if len(points) == 1:
        return (float(points[0][0]), float(points[0][1]), 0.0)

    target = max(0.0, float(elapsed_sec)) * speed_units_per_sec
    travelled = 0.0
    for index in range(len(points) - 1):
        start_x, start_y = points[index]
        end_x, end_y = points[index + 1]
        delta_x = end_x - start_x
        delta_y = end_y - start_y
        segment = math.hypot(delta_x, delta_y)
        if segment <= 1e-6:
            continue
        if travelled + segment >= target:
            factor = (target - travelled) / segment
            yaw = math.degrees(math.atan2(delta_y, delta_x)) % 360.0
            return (
                start_x + delta_x * factor,
                start_y + delta_y * factor,
                yaw,
            )
        travelled += segment

    last_x, last_y = points[-1]
    previous_x, previous_y = points[-2]
    delta_x = last_x - previous_x
    delta_y = last_y - previous_y
    yaw = math.degrees(math.atan2(delta_y, delta_x)) % 360.0
    return (float(last_x), float(last_y), yaw)


@dataclass
class _RoundScript:
    """Fully resolved plan for one generated round."""

    round_num: int
    freeze_start_tick: int
    freeze_end_tick: int
    end_tick: int
    buy_tier: dict[str, str]
    equip_value: dict[str, int]
    round_money: dict[str, int]
    winner: str
    reason: str
    site: str
    planted: bool
    plant_tick: int
    defused: bool
    defuse_tick: int
    exploded: bool
    explode_tick: int
    routes: dict[str, list[tuple[float, float]]]
    kills: list[dict[str, Any]] = field(default_factory=list)
    hurts: list[dict[str, Any]] = field(default_factory=list)
    utilities: list[dict[str, Any]] = field(default_factory=list)
    scores_before: dict[str, int] = field(default_factory=dict)


class _BuiltinMatchBuilder:
    """Deterministic de_mirage match builder shared by the public generator."""

    def __init__(
        self,
        round_count: int,
        tick_step: int,
        tickrate: int,
        seed: int,
    ) -> None:
        self._round_count = max(1, int(round_count))
        self._tickrate = max(1, int(tickrate))
        self._tick_step = max(1, int(tick_step))
        self._rng = random.Random(int(seed))
        self._map_name = "de_mirage"
        self._projector = get_projector(self._map_name)
        self._resolver = get_callout_resolver(self._map_name)
        self._spawn: dict[str, tuple[float, float]] = {
            "T": self._resolver.position_of("T_SPAWN", (1280.0, -110.0)),
            "CT": self._resolver.position_of("CT_SPAWN", (-1760.0, -1880.0)),
        }
        self._site_position: dict[str, tuple[float, float]] = {
            "A": self._resolver.position_of("A_SITE", (-540.0, -1820.0)),
            "B": self._resolver.position_of("B_SITE", (-2040.0, 290.0)),
        }
        self._mid_position: tuple[float, float] = self._resolver.position_of(
            "TOP_MID", (290.0, -490.0)
        )
        self._money: dict[str, int] = {sid: 800 for sid, _name, _side in _BUILTIN_ROSTER}
        self._loss_bonus: dict[str, int] = {"T": 1400, "CT": 1400}
        self._scores: dict[str, int] = {"T": 0, "CT": 0}
        self._rounds_completed: int = 0
        self._stats: dict[str, dict[str, float]] = {
            sid: {
                "kills": 0,
                "deaths": 0,
                "assists": 0,
                "damage": 0.0,
                "hs_kills": 0,
                "blind_sec": 0.0,
                "friendly_flashes": 0,
                "utility_dmg": 0,
            }
            for sid, _name, _side in _BUILTIN_ROSTER
        }
        self._frames: list[dict[str, Any]] = []
        self._sorted_ticks: list[int] = []
        self._round_snapshots: dict[int, int] = {}
        self._rounds_history: list[dict[str, Any]] = []
        self._samples: dict[str, list[dict[str, Any]]] = {
            sid: [] for sid, _name, _side in _BUILTIN_ROSTER
        }

    # -- basic lookups ---------------------------------------------------

    def _side_of(self, steam_id: str) -> str:
        for sid, _name, side in _BUILTIN_ROSTER:
            if sid == steam_id:
                return side
        return "T"

    def _name_of(self, steam_id: str) -> str:
        for sid, name, _side in _BUILTIN_ROSTER:
            if sid == steam_id:
                return name
        return "unknown"

    def _players_on(self, side: str) -> list[tuple[str, str]]:
        return [(sid, name) for sid, name, player_side in _BUILTIN_ROSTER if player_side == side]

    def _index_on_side(self, steam_id: str) -> int:
        side = self._side_of(steam_id)
        for index, (sid, _name) in enumerate(self._players_on(side)):
            if sid == steam_id:
                return index
        return 0

    def _weapon_for(self, steam_id: str, tier: str) -> str:
        side = self._side_of(steam_id)
        index = self._index_on_side(steam_id)
        if tier == "FULL":
            if index == 1:
                return "AWP"
            return "AK-47" if side == "T" else "M4A1-S"
        if tier == "FORCE":
            if index == 4:
                return "Desert Eagle"
            return "Galil AR" if side == "T" else "FAMAS"
        if index == 3:
            return "P250"
        return "Glock-18" if side == "T" else "USP-S"

    def _inventory_for(self, steam_id: str, tier: str) -> list[str]:
        side = self._side_of(steam_id)
        rifle = self._weapon_for(steam_id, tier)
        pistol = "Glock-18" if side == "T" else "USP-S"
        inventory = [rifle]
        if pistol != rifle:
            inventory.append(pistol)
        if tier == "FULL":
            inventory.extend(["smoke", "flashbang"])
            if side == "T":
                inventory.append("molotov")
        elif tier == "FORCE":
            inventory.append("flashbang")
        return inventory

    def _decide_buy_tier(self, average_money: float) -> str:
        """Pick a buy tier from the team's average bank balance."""
        if average_money >= 4200.0:
            return "FULL"
        if average_money >= 2600.0:
            return "FORCE"
        return "ECO"

    def _equip_cost(self, tier: str) -> int:
        base, spread = _EQUIP_BASE[tier]
        return base + self._rng.randint(-spread, spread)

    def _route_points(
        self,
        side: str,
        index: int,
        site: str,
    ) -> list[tuple[float, float]]:
        templates = _ROUTE_LIBRARY[side][site]
        template = templates[index % len(templates)]
        points: list[tuple[float, float]] = []
        fallback = self._spawn[side]
        for node_id in template:
            points.append(self._resolver.position_of(node_id, fallback))
        jitter_x = self._rng.uniform(-35.0, 35.0)
        jitter_y = self._rng.uniform(-35.0, 35.0)
        last_x, last_y = points[-1]
        points[-1] = (last_x + jitter_x, last_y + jitter_y)
        return points

    # -- round planning --------------------------------------------------

    def _build_round_script(self, round_num: int) -> _RoundScript:
        rng = self._rng
        tickrate = self._tickrate
        freeze_start = round_num * 100000
        freeze_end = freeze_start + int(FREEZE_TIME_SEC * tickrate)
        end_tick = freeze_end + int(ROUND_TIME_SEC * tickrate)

        buy_tier: dict[str, str] = {}
        equip_value: dict[str, int] = {}
        round_money: dict[str, int] = {}
        for side in ("T", "CT"):
            roster = self._players_on(side)
            average = sum(self._money[sid] for sid, _name in roster) / max(1, len(roster))
            tier = self._decide_buy_tier(average)
            buy_tier[side] = tier
            for sid, _name in roster:
                cost = max(400, self._equip_cost(tier))
                spent = min(self._money[sid], cost)
                self._money[sid] = max(0, self._money[sid] - spent)
                round_money[sid] = self._money[sid]
                equip_value[sid] = cost

        t_equip = sum(equip_value[sid] for sid, _name in self._players_on("T"))
        ct_equip = sum(equip_value[sid] for sid, _name in self._players_on("CT"))
        probability_t = _clamp(0.5 + (t_equip - ct_equip) / 24000.0, 0.2, 0.8)
        winner = "T" if rng.random() < probability_t else "CT"

        if self._scores["T"] >= 12 and self._scores["CT"] < 12:
            if winner == "T":
                winner = "CT"
        elif self._scores["CT"] >= 12 and self._scores["T"] < 12:
            if winner == "CT":
                winner = "T"
        if self._scores["T"] == 0 and self._scores["CT"] >= 12:
            winner = "T"
        elif self._scores["CT"] == 0 and self._scores["T"] >= 12:
            winner = "CT"

        site = "A" if rng.random() < 0.56 else "B"
        planted = rng.random() < 0.52
        plant_tick = 0
        if planted:
            plant_offset = int(rng.uniform(42.0, 86.0) * tickrate)
            plant_tick = min(end_tick - int(6.0 * tickrate), freeze_end + plant_offset)

        defused = False
        defuse_tick = 0
        exploded = False
        explode_tick = 0
        if planted:
            if winner == "CT" and rng.random() < 0.55:
                defused = True
                defuse_tick = min(
                    end_tick - int(2.0 * tickrate),
                    plant_tick + int(rng.uniform(9.0, 28.0) * tickrate),
                )
            elif winner == "T" and rng.random() < 0.5:
                exploded = True
                explode_tick = min(end_tick, plant_tick + int(40.0 * tickrate))

        routes: dict[str, list[tuple[float, float]]] = {}
        for side in ("T", "CT"):
            for index, (sid, _name) in enumerate(self._players_on(side)):
                routes[sid] = self._route_points(side, index, site)

        reason = self._build_reason(winner, site, planted, defused, buy_tier)
        script = _RoundScript(
            round_num=round_num,
            freeze_start_tick=freeze_start,
            freeze_end_tick=freeze_end,
            end_tick=end_tick,
            buy_tier=buy_tier,
            equip_value=equip_value,
            round_money=round_money,
            winner=winner,
            reason=reason,
            site=site,
            planted=planted,
            plant_tick=plant_tick,
            defused=defused,
            defuse_tick=defuse_tick,
            exploded=exploded,
            explode_tick=explode_tick,
            routes=routes,
            scores_before=dict(self._scores),
        )
        script.kills = self._build_kills(script)
        script.hurts = self._build_hurts(script)
        script.utilities = self._build_utilities(script)
        return script

    def _build_reason(
        self,
        winner: str,
        site: str,
        planted: bool,
        defused: bool,
        buy_tier: dict[str, str],
    ) -> str:
        """Produce a short ASCII round summary."""
        label = f"{site}-Site"
        if planted and winner == "T":
            return f"{label} Post-Plant Hold"
        if planted and defused:
            return f"{label} Retake Defuse"
        if planted and winner == "CT":
            return f"{label} Retake"
        if winner == "T":
            return f"{label} Execute"
        if buy_tier.get("CT") == "ECO":
            return "CT Eco Round Upset"
        if buy_tier.get("T") == "ECO":
            return "T Eco Round Denied"
        return "Mid Control Collapse"

    def _position_at(self, script: _RoundScript, steam_id: str, tick: int) -> tuple[float, float, float]:
        """Return the route position for a player at an absolute tick."""
        elapsed = (int(tick) - script.freeze_end_tick) / max(1, self._tickrate)
        return _polyline_position(script.routes.get(steam_id, []), max(0.0, elapsed))

    def _build_kills(self, script: _RoundScript) -> list[dict[str, Any]]:
        rng = self._rng
        tickrate = self._tickrate
        alive: list[str] = [sid for sid, _name, _side in _BUILTIN_ROSTER]
        planned: list[dict[str, Any]] = []
        window_start = script.freeze_end_tick + int(8.0 * tickrate)
        window_end = script.end_tick - int(4.0 * tickrate)
        span = max(1, window_end - window_start)
        kill_total = rng.randint(2, 8)

        for index in range(kill_total):
            base = window_start + int(span * (index + 0.5) / kill_total)
            jitter = rng.randint(-int(2.5 * tickrate), int(2.5 * tickrate))
            kill_tick = int(_clamp(base + jitter, window_start, window_end))
            attacker_side = script.winner if rng.random() < 0.62 else self._other_side(script.winner)
            victim_side = self._other_side(attacker_side)
            attackers = [
                sid for sid in alive if self._side_of(sid) == attacker_side
            ]
            victims = [
                sid for sid in alive if self._side_of(sid) == victim_side
            ]
            victim_stock = len(victims)
            if not attackers or not victims or victim_stock <= 1:
                continue
            attacker = rng.choice(attackers)
            victim = rng.choice(victims)
            tier = script.buy_tier.get(attacker_side, "ECO")
            weapon = self._weapon_for(attacker, tier)
            headshot = rng.random() < (0.2 if weapon == "AWP" else 0.42)
            attacker_pos = self._position_at(script, attacker, kill_tick)
            victim_pos = self._position_at(script, victim, kill_tick)
            assist_id: str | None = None
            if rng.random() < 0.25:
                helpers = [sid for sid in attackers if sid != attacker]
                if helpers:
                    assist_id = rng.choice(helpers)
            planned.append(
                {
                    "tick": kill_tick,
                    "attacker_id": attacker,
                    "victim_id": victim,
                    "assist_id": assist_id,
                    "weapon": weapon,
                    "headshot": bool(headshot),
                    "dmg": 100,
                    "x1": round(attacker_pos[0], 2),
                    "y1": round(attacker_pos[1], 2),
                    "x2": round(victim_pos[0], 2),
                    "y2": round(victim_pos[1], 2),
                }
            )
            alive.remove(victim)

        planned = _sort_dicts_by_key_asc(planned, "tick")
        return planned

    def _build_hurts(self, script: _RoundScript) -> list[dict[str, Any]]:
        rng = self._rng
        tickrate = self._tickrate
        death_tick: dict[str, int] = {}
        for kill in script.kills:
            death_tick.setdefault(str(kill["victim_id"]), int(kill["tick"]))
        hurts: list[dict[str, Any]] = []
        for _index in range(rng.randint(2, 5)):
            victim_side = "T" if rng.random() < 0.5 else "CT"
            attackers = [sid for sid, _n in self._players_on(self._other_side(victim_side))]
            victims = [sid for sid, _n in self._players_on(victim_side)]
            if not attackers or not victims:
                continue
            attacker = rng.choice(attackers)
            victim = rng.choice(victims)
            hurt_tick = rng.randint(
                script.freeze_end_tick + int(6.0 * tickrate),
                script.end_tick - int(3.0 * tickrate),
            )
            scheduled_death = death_tick.get(victim)
            if scheduled_death is not None and hurt_tick >= scheduled_death:
                continue
            attacker_pos = self._position_at(script, attacker, hurt_tick)
            victim_pos = self._position_at(script, victim, hurt_tick)
            hurts.append(
                {
                    "tick": hurt_tick,
                    "attacker_id": attacker,
                    "victim_id": victim,
                    "weapon": self._weapon_for(attacker, script.buy_tier.get(self._side_of(attacker), "ECO")),
                    "dmg": rng.randint(18, 62),
                    "x1": round(attacker_pos[0], 2),
                    "y1": round(attacker_pos[1], 2),
                    "x2": round(victim_pos[0], 2),
                    "y2": round(victim_pos[1], 2),
                }
            )
        hurts = _sort_dicts_by_key_asc(hurts, "tick")
        return hurts

    def _build_utilities(self, script: _RoundScript) -> list[dict[str, Any]]:
        rng = self._rng
        tickrate = self._tickrate
        site_x, site_y = self._site_position[script.site]
        mid_x, mid_y = self._mid_position
        utilities: list[dict[str, Any]] = []
        sequence = 0

        def add_utility(
            steam_id: str,
            utility_type: str,
            throw_tick: int,
            target_x: float,
            target_y: float,
        ) -> None:
            nonlocal sequence
            sequence += 1
            clamped_tick = int(
                _clamp(
                    throw_tick,
                    script.freeze_end_tick + tickrate,
                    script.end_tick - tickrate,
                )
            )
            utilities.append(
                {
                    "id": f"util_{script.round_num}_{sequence}",
                    "type": utility_type,
                    "thrower_id": steam_id,
                    "throw_tick": clamped_tick,
                    "x": round(target_x, 2),
                    "y": round(target_y, 2),
                    "z": 0.0,
                }
            )

        t_players = [sid for sid, _name in self._players_on("T")]
        ct_players = [sid for sid, _name in self._players_on("CT")]
        for _index in range(rng.randint(2, 3)):
            thrower = rng.choice(t_players)
            add_utility(
                thrower,
                "smoke",
                script.freeze_end_tick + rng.randint(int(12.0 * tickrate), int(48.0 * tickrate)),
                site_x + rng.uniform(-170.0, 170.0),
                site_y + rng.uniform(-170.0, 170.0),
            )
        for _index in range(rng.randint(1, 2)):
            thrower = rng.choice(t_players)
            add_utility(
                thrower,
                "molotov",
                script.freeze_end_tick + rng.randint(int(18.0 * tickrate), int(55.0 * tickrate)),
                site_x + rng.uniform(-120.0, 120.0),
                site_y + rng.uniform(-120.0, 120.0),
            )
        for _index in range(rng.randint(1, 2)):
            thrower = rng.choice(t_players)
            add_utility(
                thrower,
                "flash",
                script.freeze_end_tick + rng.randint(int(10.0 * tickrate), int(40.0 * tickrate)),
                mid_x + rng.uniform(-140.0, 140.0),
                mid_y + rng.uniform(-140.0, 140.0),
            )
        thrower = rng.choice(ct_players)
        add_utility(
            thrower,
            "smoke",
            script.freeze_end_tick + rng.randint(int(4.0 * tickrate), int(20.0 * tickrate)),
            site_x + rng.uniform(-150.0, 150.0),
            site_y + rng.uniform(-150.0, 150.0),
        )
        for _index in range(rng.randint(1, 2)):
            thrower = rng.choice(ct_players)
            add_utility(
                thrower,
                "flash",
                script.freeze_end_tick + rng.randint(int(8.0 * tickrate), int(34.0 * tickrate)),
                site_x + rng.uniform(-260.0, 260.0),
                site_y + rng.uniform(-260.0, 260.0),
            )
        utilities = _sort_dicts_by_key_asc(utilities, "throw_tick")
        return utilities

    @staticmethod
    def _other_side(side: str) -> str:
        return "CT" if side == "T" else "T"

    # -- round emission --------------------------------------------------

    def build(self) -> dict[str, Any]:
        """Run every round and return the assembled payload."""
        for round_num in range(1, self._round_count + 1):
            script = self._build_round_script(round_num)
            self._emit_round(script)
            self._finalize_round(script)
        return self._payload()

    def _tick_grid(self, script: _RoundScript) -> list[int]:
        """Build an ascending unique tick grid: movement samples plus events."""
        ticks: list[int] = []
        tick = script.freeze_start_tick
        while tick <= script.end_tick:
            ticks.append(tick)
            tick += self._tick_step
        if not ticks or ticks[-1] != script.end_tick:
            ticks.append(script.end_tick)
        for kill in script.kills:
            ticks.append(int(kill["tick"]))
        for hurt in script.hurts:
            ticks.append(int(hurt["tick"]))
        for utility in script.utilities:
            ticks.append(int(utility["throw_tick"]))
        if script.planted:
            ticks.append(script.plant_tick)
        if script.defused:
            ticks.append(script.defuse_tick)
        if script.exploded:
            ticks.append(script.explode_tick)
        grid = _merge_sort_ints(ticks)
        return [value for value in grid if script.freeze_start_tick <= value <= script.end_tick]

    def _emit_round(self, script: _RoundScript) -> None:
        """Emit every sampled frame for one round, applying events in order."""
        self._round_snapshots[script.round_num] = len(self._frames)
        hp: dict[str, int] = {sid: 100 for sid, _name, _side in _BUILTIN_ROSTER}
        alive: dict[str, bool] = {sid: True for sid, _name, _side in _BUILTIN_ROSTER}
        death_position: dict[str, tuple[float, float, float]] = {}
        kill_index = 0
        hurt_index = 0
        kills = script.kills
        hurts = script.hurts

        for tick in self._tick_grid(script):
            while kill_index < len(kills) and int(kills[kill_index]["tick"]) <= tick:
                kill = kills[kill_index]
                kill_index += 1
                attacker = str(kill["attacker_id"])
                victim = str(kill["victim_id"])
                if not alive.get(victim, False):
                    continue
                position = self._position_at(script, victim, int(kill["tick"]))
                death_position[victim] = (position[0], position[1], position[2])
                alive[victim] = False
                hp[victim] = 0
                self._stats[victim]["deaths"] = float(self._stats[victim]["deaths"]) + 1.0
                if attacker in self._stats:
                    self._stats[attacker]["kills"] = float(self._stats[attacker]["kills"]) + 1.0
                    self._stats[attacker]["damage"] = (
                        float(self._stats[attacker]["damage"]) + float(kill["dmg"])
                    )
                    if bool(kill["headshot"]):
                        self._stats[attacker]["hs_kills"] = (
                            float(self._stats[attacker]["hs_kills"]) + 1.0
                        )
                assist = kill.get("assist_id")
                if isinstance(assist, str) and assist in self._stats:
                    self._stats[assist]["assists"] = float(self._stats[assist]["assists"]) + 1.0

            while hurt_index < len(hurts) and int(hurts[hurt_index]["tick"]) <= tick:
                hurt = hurts[hurt_index]
                hurt_index += 1
                attacker = str(hurt["attacker_id"])
                victim = str(hurt["victim_id"])
                if not alive.get(victim, True):
                    continue
                damage = _safe_int(hurt.get("dmg"), 0)
                hp[victim] = max(8, hp[victim] - damage)
                if attacker in self._stats:
                    self._stats[attacker]["damage"] = (
                        float(self._stats[attacker]["damage"]) + float(damage)
                    )

            frame = self._build_frame(script, tick, hp, alive, death_position)
            self._frames.append(frame)
            self._sorted_ticks.append(tick)
            self._record_samples(script, frame, tick)

    def _build_frame(
        self,
        script: _RoundScript,
        tick: int,
        hp: dict[str, int],
        alive: dict[str, bool],
        death_position: dict[str, tuple[float, float, float]],
    ) -> dict[str, Any]:
        """Assemble a single TickFrameDict from the live generator state."""
        tickrate = self._tickrate
        elapsed = max(0.0, (tick - script.freeze_end_tick) / tickrate)
        step_seconds = self._tick_step / tickrate
        carrier_id = self._players_on("T")[0][0]
        bomb_planted_live = script.planted and tick >= script.plant_tick
        if script.exploded and tick >= script.explode_tick:
            bomb_state = "exploded"
        elif script.defused and tick >= script.defuse_tick:
            bomb_state = "defused"
        elif bomb_planted_live:
            bomb_state = "planted"
        elif not alive.get(carrier_id, True):
            bomb_state = "dropped"
        else:
            bomb_state = "carried"

        time_remaining = ROUND_TIME_SEC
        if tick > script.freeze_end_tick:
            time_remaining = _clamp(
                ROUND_TIME_SEC - (tick - script.freeze_end_tick) / tickrate,
                0.0,
                ROUND_TIME_SEC,
            )

        players: list[dict[str, Any]] = []
        for steam_id, name, side in _BUILTIN_ROSTER:
            is_alive = alive.get(steam_id, True)
            if is_alive:
                world_x, world_y, yaw = _polyline_position(
                    script.routes.get(steam_id, []), elapsed
                )
                previous_x, previous_y, _previous_yaw = _polyline_position(
                    script.routes.get(steam_id, []), max(0.0, elapsed - step_seconds)
                )
                velocity = (
                    math.hypot(world_x - previous_x, world_y - previous_y) / step_seconds
                    if step_seconds > 0.0 and elapsed > 0.0
                    else 0.0
                )
            else:
                fallback = self._spawn[side]
                world_x, world_y, yaw = death_position.get(
                    steam_id, (fallback[0], fallback[1], 0.0)
                )
                velocity = 0.0

            tier = script.buy_tier.get(side, "ECO")
            weapon = self._weapon_for(steam_id, tier)
            stats = self._stats[steam_id]
            completed_rounds = max(1, self._rounds_completed)
            kills = int(stats["kills"])
            headshot_kills = int(stats["hs_kills"])
            adr = round(float(stats["damage"]) / completed_rounds, 2)
            hs_pct = round(100.0 * headshot_kills / kills, 2) if kills > 0 else 0.0
            is_carrier = (
                side == "T"
                and steam_id == carrier_id
                and is_alive
                and not bomb_planted_live
            )
            node_id = self._resolver.resolve(self._map_name, world_x, world_y)
            players.append(
                {
                    "steam_id": steam_id,
                    "name": name,
                    "side": side,
                    "x": round(float(world_x), 2),
                    "y": round(float(world_y), 2),
                    "z": 0.0,
                    "yaw": round(float(yaw), 2),
                    "velocity": round(float(velocity), 2),
                    "hp": int(hp.get(steam_id, 100)) if is_alive else 0,
                    "armor": 100 if tier in ("FULL", "FORCE") else 0,
                    "has_helmet": tier == "FULL",
                    "has_defuser": side == "CT" and tier in ("FULL", "FORCE"),
                    "has_c4": bool(is_carrier),
                    "money": int(script.round_money.get(steam_id, 0)),
                    "active_weapon": weapon,
                    "inventory": self._inventory_for(steam_id, tier),
                    "flash_duration_left": round(
                        self._flash_remaining(script, steam_id, side, world_x, world_y, tick),
                        2,
                    ),
                    "is_alive": bool(is_alive),
                    "kills": kills,
                    "deaths": int(stats["deaths"]),
                    "assists": int(stats["assists"]),
                    "adr": adr,
                    "hs_pct": hs_pct,
                    "enemy_blind_sec_total": round(float(stats["blind_sec"]), 2),
                    "friendly_flashes_total": int(stats["friendly_flashes"]),
                    "utility_dmg_total": int(stats["utility_dmg"]),
                    "node_id": node_id,
                }
            )

        return {
            "tick": int(tick),
            "round_num": int(script.round_num),
            "time_remaining_sec": round(float(time_remaining), 2),
            "bomb_state": bomb_state,
            "t_score": int(script.scores_before.get("T", 0)),
            "ct_score": int(script.scores_before.get("CT", 0)),
            "players": players,
            "active_utilities": self._utilities_at(script, tick),
            "combat_events": self._combat_at(script, tick),
        }

    # -- per-frame utility, blind, combat and sampling -------------------

    def _utilities_at(self, script: _RoundScript, tick: int) -> list[dict[str, Any]]:
        """Materialize active utilities with their remaining lifetime."""
        tickrate = self._tickrate
        active: list[dict[str, Any]] = []
        for utility in script.utilities:
            utility_type = str(utility["type"])
            air_seconds, life_seconds = _UTILITY_PROFILE[utility_type]
            start = int(utility["throw_tick"])
            detonate_tick = start + int(air_seconds * tickrate)
            end_tick = detonate_tick + int(life_seconds * tickrate)
            if start <= tick <= end_tick:
                active.append(
                    {
                        "id": str(utility["id"]),
                        "type": utility_type,
                        "thrower_id": str(utility["thrower_id"]),
                        "x": float(utility["x"]),
                        "y": float(utility["y"]),
                        "z": float(utility.get("z", 0.0)),
                        "time_left_sec": round(
                            max(0.0, (end_tick - tick) / tickrate), 2
                        ),
                        "state": "airborne" if tick < detonate_tick else "detonated",
                    }
                )
        return active

    def _flash_remaining(
        self,
        script: _RoundScript,
        steam_id: str,
        side: str,
        world_x: float,
        world_y: float,
        tick: int,
    ) -> float:
        """Approximate remaining blind time from enemy flashes near a player."""
        tickrate = self._tickrate
        remaining = 0.0
        for utility in script.utilities:
            if str(utility["type"]) != "flash":
                continue
            if self._side_of(str(utility["thrower_id"])) == side:
                continue
            air_seconds, _life = _UTILITY_PROFILE["flash"]
            detonate_tick = int(utility["throw_tick"]) + int(air_seconds * tickrate)
            blind_window = int(2.0 * tickrate)
            if detonate_tick <= tick <= detonate_tick + blind_window:
                distance = math.hypot(
                    world_x - float(utility["x"]), world_y - float(utility["y"])
                )
                if distance <= 900.0:
                    remaining = max(
                        remaining,
                        2.0 - (tick - detonate_tick) / max(1, tickrate),
                    )
        return max(0.0, remaining)

    def _combat_at(self, script: _RoundScript, tick: int) -> list[dict[str, Any]]:
        """Return combat events that occur exactly on ``tick``."""
        events: list[dict[str, Any]] = []
        for kill in script.kills:
            if int(kill["tick"]) != tick:
                continue
            attacker = str(kill["attacker_id"])
            victim = str(kill["victim_id"])
            weapon = str(kill["weapon"])
            headshot = bool(kill["headshot"])
            damage = _safe_int(kill.get("dmg"), 100)
            coordinates = (
                float(kill["x1"]),
                float(kill["y1"]),
                float(kill["x2"]),
                float(kill["y2"]),
            )
            events.append(
                {
                    "type": "weapon_fire",
                    "attacker_id": attacker,
                    "victim_id": victim,
                    "x1": coordinates[0],
                    "y1": coordinates[1],
                    "x2": coordinates[2],
                    "y2": coordinates[3],
                    "weapon": weapon,
                    "headshot": False,
                    "dmg": 0,
                }
            )
            events.append(
                {
                    "type": "player_hurt",
                    "attacker_id": attacker,
                    "victim_id": victim,
                    "x1": coordinates[0],
                    "y1": coordinates[1],
                    "x2": coordinates[2],
                    "y2": coordinates[3],
                    "weapon": weapon,
                    "headshot": headshot,
                    "dmg": damage,
                }
            )
            events.append(
                {
                    "type": "player_death",
                    "attacker_id": attacker,
                    "victim_id": victim,
                    "x1": coordinates[0],
                    "y1": coordinates[1],
                    "x2": coordinates[2],
                    "y2": coordinates[3],
                    "weapon": weapon,
                    "headshot": headshot,
                    "dmg": damage,
                }
            )
        for hurt in script.hurts:
            if int(hurt["tick"]) != tick:
                continue
            events.append(
                {
                    "type": "player_hurt",
                    "attacker_id": str(hurt["attacker_id"]),
                    "victim_id": str(hurt["victim_id"]),
                    "x1": float(hurt["x1"]),
                    "y1": float(hurt["y1"]),
                    "x2": float(hurt["x2"]),
                    "y2": float(hurt["y2"]),
                    "weapon": str(hurt["weapon"]),
                    "headshot": False,
                    "dmg": _safe_int(hurt.get("dmg"), 0),
                }
            )
        return events

    @staticmethod
    def _find_player(frame: dict[str, Any], steam_id: str) -> dict[str, Any] | None:
        """Return the player dict for ``steam_id`` inside a frame."""
        for player in frame.get("players", []):
            if player.get("steam_id") == steam_id:
                return player
        return None

    def _make_sample(
        self,
        player: dict[str, Any],
        event: str,
        time_remaining: float,
        throw_x: float | None = None,
        throw_y: float | None = None,
    ) -> dict[str, Any]:
        """Build one normalized heatmap sample from a frame player."""
        world_x = _safe_float(player.get("x"), 0.0)
        world_y = _safe_float(player.get("y"), 0.0)
        px, py = self._projector.project(world_x, world_y)
        throw_px = 0.0
        throw_py = 0.0
        if throw_x is not None and throw_y is not None:
            throw_px, throw_py = self._projector.project(throw_x, throw_y)
        return {
            "px": round(px, 3),
            "py": round(py, 3),
            "side": str(player.get("side", "T")),
            "callout": str(player.get("node_id", "UNKNOWN")),
            "event": event,
            "throw_px": round(throw_px, 3),
            "throw_py": round(throw_py, 3),
            "round_time_sec": round(float(time_remaining), 2),
        }

    def _record_samples(
        self,
        script: _RoundScript,
        frame: dict[str, Any],
        tick: int,
    ) -> None:
        """Append presence and event samples for the current tick."""
        time_remaining = _safe_float(frame.get("time_remaining_sec"), 0.0)
        if tick % max(1, self._tickrate) == 0:
            for player in frame.get("players", []):
                steam_id = str(player.get("steam_id", ""))
                if steam_id in self._samples:
                    self._samples[steam_id].append(
                        self._make_sample(player, "presence", time_remaining)
                    )

        for kill in script.kills:
            if int(kill["tick"]) != tick:
                continue
            attacker = self._find_player(frame, str(kill["attacker_id"]))
            victim = self._find_player(frame, str(kill["victim_id"]))
            if attacker is not None:
                self._samples[str(attacker["steam_id"])].append(
                    self._make_sample(attacker, "kill", time_remaining)
                )
            if victim is not None:
                self._samples[str(victim["steam_id"])].append(
                    self._make_sample(victim, "death", time_remaining)
                )

        for hurt in script.hurts:
            if int(hurt["tick"]) != tick:
                continue
            victim = self._find_player(frame, str(hurt["victim_id"]))
            if victim is not None:
                self._samples[str(victim["steam_id"])].append(
                    self._make_sample(victim, "damage", time_remaining)
                )

        for utility in script.utilities:
            if int(utility["throw_tick"]) != tick:
                continue
            thrower = self._find_player(frame, str(utility["thrower_id"]))
            if thrower is None:
                continue
            self._samples[str(thrower["steam_id"])].append(
                self._make_sample(
                    thrower,
                    "utility",
                    time_remaining,
                    float(utility["x"]),
                    float(utility["y"]),
                )
            )

    # -- round end -------------------------------------------------------

    def _finalize_round(self, script: _RoundScript) -> None:
        """Apply scores, economy rewards, utility stats and match history."""
        winner = script.winner
        loser = self._other_side(winner)
        loser_bonus = int(self._loss_bonus[loser])

        for side in ("T", "CT"):
            for steam_id, _name in self._players_on(side):
                if side == winner:
                    reward = 3250
                    if side == "T" and script.planted:
                        reward += 800
                else:
                    reward = loser_bonus
                self._money[steam_id] = min(16000, self._money[steam_id] + reward)

        self._loss_bonus[loser] = min(3400, loser_bonus + 500)
        self._loss_bonus[winner] = 1400
        self._scores[winner] = self._scores.get(winner, 0) + 1

        for utility in script.utilities:
            thrower_side = self._side_of(str(utility["thrower_id"]))
            enemies = self._players_on(self._other_side(thrower_side))
            if not enemies:
                continue
            utility_type = str(utility["type"])
            if utility_type == "flash":
                thrower_stats = self._stats[str(utility["thrower_id"])]
                thrower_stats["blind_sec"] = float(thrower_stats["blind_sec"]) + 1.5
                if self._rng.random() < 0.12:
                    thrower_stats["friendly_flashes"] = (
                        float(thrower_stats["friendly_flashes"]) + 1.0
                    )
            elif utility_type in _UTILITY_DAMAGE:
                damage = _UTILITY_DAMAGE[utility_type]
                if damage > 0:
                    thrower_stats = self._stats[str(utility["thrower_id"])]
                    thrower_stats["utility_dmg"] = (
                        float(thrower_stats["utility_dmg"]) + float(damage)
                    )

        first_blood: dict[str, Any] | None = None
        if script.kills:
            first = script.kills[0]
            first_blood = {
                "tick": int(first["tick"]),
                "attacker_id": str(first["attacker_id"]),
                "attacker_name": self._name_of(str(first["attacker_id"])),
                "victim_id": str(first["victim_id"]),
                "victim_name": self._name_of(str(first["victim_id"])),
                "weapon": str(first["weapon"]),
                "headshot": bool(first["headshot"]),
            }

        t_equip = sum(
            script.equip_value.get(steam_id, 0) for steam_id, _name in self._players_on("T")
        )
        ct_equip = sum(
            script.equip_value.get(steam_id, 0) for steam_id, _name in self._players_on("CT")
        )
        self._rounds_history.append(
            {
                "round_num": int(script.round_num),
                "start_tick": int(script.freeze_start_tick),
                "end_tick": int(script.end_tick),
                "freeze_end_tick": int(script.freeze_end_tick),
                "winner": winner,
                "reason": script.reason,
                "t_score": int(self._scores.get("T", 0)),
                "ct_score": int(self._scores.get("CT", 0)),
                "t_equip_value": int(t_equip),
                "ct_equip_value": int(ct_equip),
                "t_loss_bonus": int(self._loss_bonus["T"]),
                "ct_loss_bonus": int(self._loss_bonus["CT"]),
                "bomb_planted": bool(script.planted),
                "first_blood": first_blood,
            }
        )
        self._rounds_completed += 1

    def _payload(self) -> dict[str, Any]:
        """Assemble the final MatchPayloadDict including tick-sorted kills."""
        kills: list[dict[str, Any]] = []
        seen: set[tuple[int, str, str]] = set()
        for fr in self._frames:
            t_val = int(fr.get("tick", 0))
            r_num = int(fr.get("round_num", 1))
            roster = {str(p.get("steam_id", "")): p for p in fr.get("players", [])}
            for ev in fr.get("combat_events", []):
                if ev.get("type") != "player_death":
                    continue
                a_id = str(ev.get("attacker_id", ""))
                v_id = str(ev.get("victim_id", ""))
                key = (r_num, a_id, v_id)
                if key in seen:
                    continue
                seen.add(key)
                ap = roster.get(a_id, {})
                vp = roster.get(v_id, {})
                kills.append(
                    {
                        "tick": t_val,
                        "round_num": r_num,
                        "attacker_id": a_id,
                        "attacker_name": str(ap.get("name", a_id or "World")),
                        "attacker_side": str(ap.get("side", "")).upper(),
                        "assister_id": "",
                        "assister_name": "",
                        "assisted_flash": False,
                        "victim_id": v_id,
                        "victim_name": str(vp.get("name", v_id or "Unknown")),
                        "victim_side": str(vp.get("side", "")).upper(),
                        "weapon": _clean_weapon_label(str(ev.get("weapon", ""))),
                        "headshot": bool(ev.get("headshot", False)),
                        "penetrated": False,
                        "thru_smoke": False,
                        "noscope": False,
                        "attacker_blind": False,
                    }
                )
        kills = _sort_dicts_by_key_asc(kills, "tick")
        return {
            "schema_version": SCHEMA_VERSION,
            "map_name": self._map_name,
            "tickrate": int(self._tickrate),
            "frames": self._frames,
            "sorted_ticks": self._sorted_ticks,
            "kills": kills,
            "round_snapshots": dict(self._round_snapshots),
            "rounds_history": self._rounds_history,
            "player_samples_by_id": self._samples,
        }


def generate_builtin_match(
    round_count: int = 24,
    tick_step: int = 32,
    tickrate: int = TICKRATE_DEFAULT,
    seed: int = BUILTIN_SEED,
) -> dict[str, Any]:
    """Generate a deterministic de_mirage MatchPayloadDict.

    ``tick_step`` defaults to 32 (2 Hz) so a 24 round match stays compact while
    every combat, plant and utility tick is still captured exactly.
    """
    builder = _BuiltinMatchBuilder(round_count, tick_step, tickrate, seed)
    payload = builder.build()
    if not validate_match_payload(payload):
        raise ValueError("Generated match payload failed schema validation.")
    return payload


# ---------------------------------------------------------------------------
# Section 5: demoparser2 ingestion pipeline
# ---------------------------------------------------------------------------

_WANTED_EVENTS: tuple[str, ...] = (
    "player_death",
    "player_hurt",
    "weapon_fire",
    "bomb_planted",
    "bomb_defused",
    "bomb_exploded",
    "round_start",
    "round_freeze_end",
    "round_end",
    "smokegrenade_detonate",
    "molotov_detonate",
    "inferno_startburn",
    "flashbang_detonate",
    "hegrenade_detonate",
)

_UTILITY_EVENT_TYPES: dict[str, str] = {
    "smokegrenade_detonate": "smoke",
    "molotov_detonate": "molotov",
    "inferno_startburn": "molotov",
    "flashbang_detonate": "flash",
    "hegrenade_detonate": "he",
}

_WANTED_FIELDS: tuple[str, ...] = (
    "X",
    "Y",
    "Z",
    "yaw",
    "velocity",
    "health",
    "armor_value",
    "has_helmet",
    "has_defuser",
    "balance",
    "active_weapon_name",
    "inventory",
    "is_alive",
    "flash_duration",
    "player_name",
    "player_steamid",
    "team_num",
    "total_rounds_played",
    "is_bomb_planted",
    "is_bomb_dropped",
    "kills_total",
    "deaths_total",
    "assists_total",
    "damage_total",
    "headshot_kills_total",
    "utility_damage_total",
    "enemies_flashed_total",
    "last_place_name",
    "team_rounds_total",
)

_MAX_INGEST_TICKS: int = 250000
_TICK_CHUNK_SIZE: int = 4096
_CACHE_MAX_AGE_SEC: float = 30.0 * 24.0 * 3600.0


class DemoIngestError(ValueError):
    """User-facing ingestion failure carrying a display message."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message: str = str(message)


_DEMOPARSER_IMPORT_LOCK = threading.Lock()


def _import_demoparser() -> Any | None:
    """Return DemoParser after pre-importing pandas/polars safely on one thread."""
    with _DEMOPARSER_IMPORT_LOCK:
        _preload_data_stack()
        try:
            from demoparser2 import DemoParser  # type: ignore[import-not-found]

            return DemoParser
        except Exception:
            return None


def _discover_events(parser: Any) -> list[str]:
    """Return the parser's game event list, or an empty list when unsupported."""
    if not hasattr(parser, "list_game_events"):
        return []
    try:
        discovered = parser.list_game_events()
        return [str(name) for name in discovered]
    except Exception:
        return []


def _select_fields(parser: Any) -> list[str]:
    """Intersect the wanted property list with the parser's supported fields."""
    supported: list[str] = []
    if hasattr(parser, "list_updated_fields"):
        try:
            supported = [str(name) for name in parser.list_updated_fields()]
        except Exception:
            supported = []
    if not supported:
        return list(_WANTED_FIELDS)
    selected = [name for name in _WANTED_FIELDS if name in supported]
    if "X" not in selected or "Y" not in selected:
        raise DemoIngestError("Demo parser does not expose player X/Y coordinates.")
    return selected


def _dataframe_records(frame: Any) -> list[dict[str, Any]]:
    """Convert a pandas DataFrame into cleaned dictionaries without importing pandas."""
    if frame is None:
        return []
    rows: list[dict[str, Any]] = []
    try:
        raw_rows = frame.to_dict("records")
    except TypeError:
        try:
            raw_rows = frame.to_dict(orient="records")
        except Exception:
            return rows
    except Exception:
        return rows
    for row in raw_rows:
        if isinstance(row, dict):
            rows.append(_clean_row(row))
    return rows


def _parse_events(parser: Any, event_names: Sequence[str]) -> dict[str, list[dict[str, Any]]]:
    """Parse the requested game events in one batch, falling back per event."""
    parsed: dict[str, list[dict[str, Any]]] = {}
    names = [str(name) for name in event_names]
    if not names:
        return parsed

    batch: Any = None
    if hasattr(parser, "parse_events"):
        try:
            batch = parser.parse_events(
                names, player=["X", "Y", "Z"], other=["total_rounds_played"]
            )
        except TypeError:
            try:
                batch = parser.parse_events(names)
            except Exception:
                batch = None
        except Exception:
            batch = None

    if isinstance(batch, list) and batch:
        for entry in batch:
            if not isinstance(entry, (tuple, list)) or len(entry) != 2:
                continue
            name, frame = entry
            parsed[str(name)] = _dataframe_records(frame)
        if parsed:
            return parsed

    for name in names:
        rows: list[dict[str, Any]] = []
        try:
            frame = parser.parse_event(
                name, player=["X", "Y", "Z"], other=["total_rounds_played"]
            )
            rows = _dataframe_records(frame)
        except TypeError:
            try:
                rows = _dataframe_records(parser.parse_event(name))
            except Exception:
                rows = []
        except Exception:
            rows = []
        parsed[name] = rows
    return parsed


def _normalize_inventory(value: Any) -> list[str]:
    """Normalize a demoparser2 inventory cell into a list of item names."""
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value if item is not None and str(item).strip()]
    if isinstance(value, str):
        if not value.strip():
            return []
        parts = re.split(r"[;,|]", value)
        return [part.strip() for part in parts if part.strip()]
    return []


def _velocity_from_row(row: dict[str, Any]) -> float:
    """Extract a scalar horizontal speed from the parser row."""
    value = _first_present(row, ("velocity", "speed"), None)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return _safe_float(value, 0.0)
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        return math.hypot(_safe_float(value[0], 0.0), _safe_float(value[1], 0.0))
    velocity_x = _safe_float(_first_present(row, ("velocity_X", "velocity_x"), 0.0), 0.0)
    velocity_y = _safe_float(_first_present(row, ("velocity_Y", "velocity_y"), 0.0), 0.0)
    return math.hypot(velocity_x, velocity_y)


def _parse_tick_chunks(
    parser: Any,
    fields: Sequence[str],
    tick_list: Sequence[int],
    progress: Callable[[int, str], None],
) -> tuple[list[dict[str, Any]], bool]:
    """Parse player ticks in chunks; return rows and whether a full fallback ran."""
    rows: list[dict[str, Any]] = []
    allowed = set(int(tick) for tick in tick_list)
    total = len(tick_list)
    if total == 0:
        return rows, False

    start = 0
    while start < total:
        chunk = [int(tick) for tick in tick_list[start : start + _TICK_CHUNK_SIZE]]
        try:
            frame = parser.parse_ticks(list(fields), ticks=chunk)
        except TypeError:
            try:
                frame = parser.parse_ticks(list(fields))
            except Exception as exc:
                raise DemoIngestError(f"parse_ticks failed: {exc}") from exc
            full_rows = _dataframe_records(frame)
            rows.extend(
                row
                for row in full_rows
                if _safe_int(_first_present(row, ("tick",), -1), -1) in allowed
            )
            progress(65, "Parsed full tick table")
            return rows, True
        except Exception as exc:
            raise DemoIngestError(f"parse_ticks failed: {exc}") from exc
        rows.extend(_dataframe_records(frame))
        start += _TICK_CHUNK_SIZE
        percentage = 25 + int(40 * min(1.0, start / total))
        progress(min(64, percentage), f"Parsed {min(start, total)} / {total} ticks")
    return rows, False


_GRENADE_PROJ_MAP: dict[str, str] = {
    "csmokegrenadeprojectile": "smoke",
    "cflashbangprojectile": "flash",
    "cmolotovprojectile": "molotov",
    "cincendiarygrenadeprojectile": "molotov",
    "chegrenadeprojectile": "he",
    "cdecoyprojectile": "decoy",
}

_NON_FIREARM_TOKENS: tuple[str, ...] = (
    "knife",
    "bayonet",
    "c4",
    "smoke",
    "flash",
    "molotov",
    "incgrenade",
    "incendiary",
    "hegrenade",
    "decoy",
    "fists",
)

_TICK_PROPS_REQUIRED: list[str] = ["X", "Y", "Z", "yaw", "health", "team_num", "is_alive"]
_TICK_PROPS_OPTIONAL: list[str] = [
    "armor_value",
    "balance",
    "active_weapon_name",
    "has_defuser",
    "has_helmet",
    "flash_duration",
    "kills_total",
    "deaths_total",
    "assists_total",
    "damage_total",
    "headshot_kills_total",
    "utility_damage_total",
    "enemies_flashed_total",
    "inventory",
    "total_rounds_played",
    "team_rounds_total",
    "is_bomb_planted",
    "game_time",
    "last_place_name",
    "velocity_X",
    "velocity_Y",
]

_HLTV_EVENTS: tuple[str, ...] = (
    "round_announce_match_start",
    "round_prestart",
    "round_start",
    "round_freeze_end",
    "round_end",
    "round_officially_ended",
    "weapon_fire",
    "player_hurt",
    "player_death",
    "bomb_planted",
    "bomb_defused",
    "bomb_exploded",
    "bomb_begindefuse",
    "bomb_abortdefuse",
    "bomb_dropped",
    "bomb_pickup",
    "smokegrenade_detonate",
    "smokegrenade_expired",
    "inferno_startburn",
    "inferno_expire",
    "flashbang_detonate",
    "hegrenade_detonate",
)


def _normalize_map_name(raw_name: str) -> str:
    """Normalize CS2 demo header map_name (workshop paths, .bsp, classic/FACEIT aliases)."""
    from core.paths import normalize_map_name
    return normalize_map_name(raw_name)


def _is_firearm_weapon(weapon_name: str) -> bool:
    """Return True if a weapon_fire string represents a firearm (not knife/grenade/C4)."""
    low = weapon_name.strip().lower()
    if not low:
        return False
    for tok in _NON_FIREARM_TOKENS:
        if tok in low:
            return False
    return True


_WEAPON_DISPLAY_MAP: dict[str, str] = {
    "ak47": "AK-47",
    "m4a1": "M4A4",
    "m4a4": "M4A4",
    "m4a1_silencer": "M4A1-S",
    "m4a1_s": "M4A1-S",
    "m4a1s": "M4A1-S",
    "awp": "AWP",
    "deagle": "DEAGLE",
    "usp_silencer": "USP-S",
    "usps": "USP-S",
    "hkp2000": "P2000",
    "glock": "GLOCK-18",
    "p250": "P250",
    "tec9": "TEC-9",
    "fiveseven": "FIVE-SEVEN",
    "cz75a": "CZ75-AUTO",
    "elite": "DUALIES",
    "revolver": "R8",
    "mac10": "MAC-10",
    "mp9": "MP9",
    "mp7": "MP7",
    "mp5sd": "MP5-SD",
    "ump45": "UMP-45",
    "p90": "P90",
    "bizon": "PP-BIZON",
    "galilar": "GALIL AR",
    "famas": "FAMAS",
    "ssg08": "SSG 08",
    "aug": "AUG",
    "sg556": "SG 553",
    "scar20": "SCAR-20",
    "g3sg1": "G3SG1",
    "nova": "NOVA",
    "xm1014": "XM1014",
    "mag7": "MAG-7",
    "sawedoff": "SAWED-OFF",
    "negev": "NEGEV",
    "m249": "M249",
    "hegrenade": "HE",
    "inferno": "MOLOTOV",
    "molotov": "MOLOTOV",
    "incgrenade": "INCENDIARY",
    "flashbang": "FLASH",
    "smokegrenade": "SMOKE",
    "decoy": "DECOY",
    "taser": "ZEUS",
    "c4": "C4",
    "planted_c4": "C4",
    "world": "WORLD",
    "worldspawn": "WORLD",
}

_EQUIP_COSTS_FAST: dict[str, int] = {
    "ak-47": 2700, "m4a4": 3100, "m4a1-s": 2900, "awp": 4750, "deagle": 700,
    "p250": 300, "tec-9": 500, "five-seven": 500, "cz75-auto": 500, "dualies": 300,
    "mac-10": 1050, "mp9": 1250, "mp7": 1500, "mp5-sd": 1500, "ump-45": 1200,
    "p90": 2350, "galil ar": 1800, "famas": 2050, "ssg 08": 1700, "aug": 3300,
    "sg 553": 3000, "xm1014": 2000, "mag-7": 1300, "nova": 1050, "he": 300,
    "molotov": 400, "incendiary": 500, "flash": 200, "smoke": 300, "decoy": 50,
    "zeus": 200,
}


def _clean_weapon_label(weapon_name: str) -> str:
    """Normalize demoparser2 weapon strings into crisp CS2 broadcast labels."""
    text = str(weapon_name or "").strip()
    low = text.lower()
    if low.startswith("weapon_"):
        low = low[7:]
        text = text[7:]
    if "knife" in low or "bayonet" in low or "karambit" in low or "dagger" in low:
        return "KNIFE"
    mapped = _WEAPON_DISPLAY_MAP.get(low)
    if mapped is not None:
        return mapped
    return text.upper() if text else ""


def _binary_search_nearest_tick(sorted_ticks: list[int], target_tick: int) -> int:
    """Iterative O(log N) binary search returning index of tick nearest to target_tick."""
    n = len(sorted_ticks)
    if n == 0:
        return -1
    if target_tick <= sorted_ticks[0]:
        return 0
    if target_tick >= sorted_ticks[n - 1]:
        return n - 1
    lo, hi = 0, n - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        val = sorted_ticks[mid]
        if val == target_tick:
            return mid
        if val < target_tick:
            lo = mid + 1
        else:
            hi = mid - 1
    return lo if abs(sorted_ticks[lo] - target_tick) < abs(sorted_ticks[hi] - target_tick) else hi


def _normalize_win_reason(raw_reason: str, bomb_state_last: str) -> tuple[str, str]:
    """Map CS2 round_end reason to (compact_code, human_label)."""
    low = str(raw_reason or "").strip().lower()
    if "bombed" in low or "exploded" in low or bomb_state_last == "exploded":
        return ("B", "Bomb Exploded")
    if "defused" in low or bomb_state_last == "defused":
        return ("D", "Bomb Defused")
    if "saved" in low or "time" in low:
        return ("T", "Time Expired")
    if "killed" in low or "win" in low:
        return ("E", "Elimination")
    return ("E", "Elimination")


def _estimate_frame_equip(players: list[dict[str, Any]]) -> tuple[int, int, int, int]:
    """Return (t_equip, ct_equip, t_money, ct_money) for a frame's players."""
    t_eq = ct_eq = t_mon = ct_mon = 0
    for p in players:
        eq = 0
        seen: set[str] = set()
        for item in p.get("inventory", []):
            norm = _clean_weapon_label(str(item)).lower()
            if norm and norm not in seen:
                seen.add(norm)
                eq += _EQUIP_COSTS_FAST.get(norm, 0)
        act = _clean_weapon_label(str(p.get("active_weapon", ""))).lower()
        if act and act not in seen:
            eq += _EQUIP_COSTS_FAST.get(act, 0)
        if p.get("has_helmet"):
            eq += 1000
        elif int(p.get("armor", 0)) > 0:
            eq += 650
        if p.get("has_defuser"):
            eq += 400
        mon = max(0, int(p.get("money", 0)))
        if str(p.get("side", "")).upper() == "T":
            t_eq += eq
            t_mon += mon
        else:
            ct_eq += eq
            ct_mon += mon
    return (t_eq, ct_eq, t_mon, ct_mon)


def _df_col_list(df: Any, col: str, length: int, default: Any) -> list[Any]:
    """Extract a DataFrame column as a Python list, or a default-filled list if missing."""
    if df is not None and col in df.columns:
        return df[col].tolist()
    return [default] * length


def _parse_ticks_single_pass(parser: Any, tick_list: list[int]) -> Any:
    """Parse all wanted tick properties in one Rust pass, dropping any unsupported optional prop."""
    props = list(_TICK_PROPS_REQUIRED) + list(_TICK_PROPS_OPTIONAL)
    try:
        return parser.parse_ticks(props, ticks=tick_list)
    except Exception:
        # Probe optional properties cleanly on a tiny tick sample so one unsupported prop never crashes
        probe_ticks = tick_list[:2] if len(tick_list) >= 2 else tick_list
        valid_props = list(_TICK_PROPS_REQUIRED)
        for opt in _TICK_PROPS_OPTIONAL:
            try:
                parser.parse_ticks([opt], ticks=probe_ticks)
                valid_props.append(opt)
            except Exception:
                continue
        return parser.parse_ticks(valid_props, ticks=tick_list)


class _DemoIngestCancelled(Exception):
    """Internal sentinel raised when a background DemoLoadWorker is cooperatively cancelled."""


def _parse_demo_file(
    file_path: str,
    progress: Callable[[int, str], None],
    is_cancelled: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Parse a real CS2 .dem file into an HLTV-grade MatchPayloadDict using demoparser2."""
    def _check_cancel() -> None:
        if is_cancelled is not None and is_cancelled():
            raise _DemoIngestCancelled()

    demo_parser_cls = _import_demoparser()
    if demo_parser_cls is None:
        raise DemoIngestError("demoparser2 is not installed. Run: pip install demoparser2")

    path = Path(file_path)
    _check_cancel()
    progress(10, f"Reading map header: {path.name}...")
    try:
        parser = demo_parser_cls(str(path))
        header = parser.parse_header() or {}
    except Exception as exc:
        raise DemoIngestError(f"Could not read demo header: {exc}") from exc
    _check_cancel()

    raw_map = _safe_str(_first_present(header, ("map_name", "map", "mapname"), ""), "")
    map_name = _normalize_map_name(raw_map)
    tickrate = _safe_int(
        _first_present(header, ("tickrate", "tick_rate", "ticks_per_second"), TICKRATE_DEFAULT),
        TICKRATE_DEFAULT,
    )
    if tickrate <= 0:
        tickrate = TICKRATE_DEFAULT

    # Authoritative player roster from demo header / player info
    known_names: dict[str, str] = {}
    known_sides: dict[str, str] = {}
    if hasattr(parser, "parse_player_info"):
        try:
            pinfo_df = parser.parse_player_info()
            if pinfo_df is not None and len(pinfo_df) > 0:
                p_len = len(pinfo_df)
                sids = _df_col_list(pinfo_df, "steamid", p_len, "")
                names = _df_col_list(pinfo_df, "name", p_len, "")
                teams = _df_col_list(pinfo_df, "team_number", p_len, 0)
                for sid_v, name_v, team_v in zip(sids, names, teams):
                    sid_s = _safe_str(sid_v, "")
                    name_s = _safe_str(name_v, "")
                    if sid_s and name_s:
                        known_names[sid_s] = name_s
                    t_int = _safe_int(team_v, 0)
                    if sid_s and t_int in (2, 3):
                        known_sides[sid_s] = "T" if t_int == 2 else "CT"
        except Exception:
            pass

    progress(14, f"Parsing match events ({map_name})")
    available_set = set(_discover_events(parser))
    wanted_events = (
        [e for e in _HLTV_EVENTS if e in available_set]
        if available_set
        else list(_HLTV_EVENTS)
    )
    raw_events: dict[str, Any] = {}
    try:
        batch = parser.parse_events(
            wanted_events,
            player=["X", "Y", "Z", "yaw", "team_num"],
            other=["total_rounds_played", "game_time"],
        )
        if isinstance(batch, list):
            for entry in batch:
                if isinstance(entry, (tuple, list)) and len(entry) == 2:
                    raw_events[str(entry[0])] = entry[1]
    except Exception:
        for ev_name in wanted_events:
            try:
                raw_events[ev_name] = parser.parse_event(
                    ev_name,
                    player=["X", "Y", "Z", "yaw", "team_num"],
                    other=["total_rounds_played", "game_time"],
                )
            except Exception:
                raw_events[ev_name] = None

    def _ev_records(name: str) -> list[dict[str, Any]]:
        return _dataframe_records(raw_events.get(name))

    match_start_rows = _ev_records("round_announce_match_start")
    freeze_end_rows = _ev_records("round_freeze_end")
    prestart_rows = _ev_records("round_prestart") or _ev_records("round_start")
    round_end_rows = _ev_records("round_officially_ended") or _ev_records("round_end")
    death_rows = _ev_records("player_death")
    hurt_rows = _ev_records("player_hurt")
    fire_rows = _ev_records("weapon_fire")
    plant_rows = _ev_records("bomb_planted")
    defuse_rows = _ev_records("bomb_defused")
    explode_rows = _ev_records("bomb_exploded")
    begin_defuse_rows = _ev_records("bomb_begindefuse")
    abort_defuse_rows = _ev_records("bomb_abortdefuse")
    drop_rows = _ev_records("bomb_dropped")
    pickup_rows = _ev_records("bomb_pickup")
    smoke_det_rows = _ev_records("smokegrenade_detonate")
    smoke_exp_rows = _ev_records("smokegrenade_expired")
    inferno_start_rows = _ev_records("inferno_startburn")
    inferno_exp_rows = _ev_records("inferno_expire")
    flash_det_rows = _ev_records("flashbang_detonate")
    he_det_rows = _ev_records("hegrenade_detonate")

    # Determine live match tick boundaries (skipping warmup & knife rounds)
    match_live_tick = 0
    for row in match_start_rows:
        t_val = _safe_int(row.get("tick"), -1)
        if t_val > match_live_tick:
            match_live_tick = t_val

    all_event_ticks: list[int] = []
    for group in (
        freeze_end_rows,
        prestart_rows,
        round_end_rows,
        death_rows,
        fire_rows,
        plant_rows,
    ):
        for row in group:
            t_val = _safe_int(row.get("tick"), -1)
            if t_val >= 0:
                all_event_ticks.append(t_val)

    if not all_event_ticks:
        raise DemoIngestError("Demo contains no valid match events or ticks.")

    max_event_tick = max(all_event_ticks)
    freeze_after_live = [
        _safe_int(r.get("tick"), -1)
        for r in freeze_end_rows
        if _safe_int(r.get("tick"), -1) >= max(0, match_live_tick - tickrate * 5)
    ]
    if freeze_after_live:
        min_match_tick = max(0, min(freeze_after_live) - tickrate * 2)
    elif match_live_tick > 0:
        min_match_tick = match_live_tick
    else:
        min_match_tick = min(all_event_ticks)

    end_match_tick = max_event_tick + tickrate
    span_ticks = max(1, end_match_tick - min_match_tick)

    # Downsample smoothly: 16Hz (every 4 ticks) for <= 75k ticks, 8Hz (every 8 ticks) for full matches
    sample_step = 4 if span_ticks <= 75000 else 8
    while span_ticks // sample_step > 18000:
        sample_step *= 2

    tick_set: set[int] = set(range(min_match_tick, end_match_tick + 1, sample_step))
    # Guarantee exact ticks of round freeze ends, bomb plants, and kills are included
    for row in freeze_end_rows:
        t_val = _safe_int(row.get("tick"), -1)
        if min_match_tick <= t_val <= end_match_tick:
            tick_set.add(t_val)
    for row in death_rows:
        t_val = _safe_int(row.get("tick"), -1)
        if min_match_tick <= t_val <= end_match_tick:
            tick_set.add(t_val)
    for row in plant_rows:
        t_val = _safe_int(row.get("tick"), -1)
        if min_match_tick <= t_val <= end_match_tick:
            tick_set.add(t_val)

    tick_list = _merge_sort_ints(tick_set)
    if not tick_list:
        raise DemoIngestError("No usable ticks extracted from demo.")

    progress(32, f"Parsing player telemetry ({len(tick_list)} frames)")
    try:
        ticks_df = _parse_ticks_single_pass(parser, tick_list)
    except Exception as exc:
        raise DemoIngestError(f"demoparser2.parse_ticks failed: {exc}") from exc

    if ticks_df is None or len(ticks_df) == 0:
        raise DemoIngestError("demoparser2.parse_ticks returned zero player rows.")

    # Parse real in-flight grenade trajectories via parser.parse_grenades()
    progress(56, "Extracting in-flight grenade trajectories")
    detonate_tick_by_entity: dict[int, int] = {}
    for det_group in (smoke_det_rows, inferno_start_rows, flash_det_rows, he_det_rows):
        for row in det_group:
            eid = _safe_int(_first_present(row, ("entityid", "entity_id"), -1), -1)
            dt = _safe_int(row.get("tick"), -1)
            if eid >= 0 and dt >= 0:
                prev_dt = detonate_tick_by_entity.get(eid)
                if prev_dt is None or dt < prev_dt:
                    detonate_tick_by_entity[eid] = dt

    flying_entities: list[dict[str, Any]] = []
    if hasattr(parser, "parse_grenades"):
        try:
            gren_df = parser.parse_grenades()
            if gren_df is not None and len(gren_df) > 0 and "grenade_type" in gren_df.columns:
                proj_mask = (
                    gren_df["grenade_type"].astype(str).str.endswith("Projectile")
                    & gren_df["x"].notna()
                    & gren_df["y"].notna()
                )
                proj_df = gren_df[proj_mask]
                if len(proj_df) > 0:
                    n_proj = len(proj_df)
                    g_types = _df_col_list(proj_df, "grenade_type", n_proj, "")
                    g_eids = _df_col_list(proj_df, "grenade_entity_id", n_proj, -1)
                    g_xs = _df_col_list(proj_df, "x", n_proj, 0.0)
                    g_ys = _df_col_list(proj_df, "y", n_proj, 0.0)
                    g_zs = _df_col_list(proj_df, "z", n_proj, 0.0)
                    g_ticks = _df_col_list(proj_df, "tick", n_proj, -1)
                    g_sids = _df_col_list(proj_df, "steamid", n_proj, "")
                    g_names = _df_col_list(proj_df, "name", n_proj, "")

                    # Group per (entity_id, grenade_type) and split if entity_id is reused >3s later
                    raw_tracks: dict[int, list[tuple[int, float, float, float, str, str, str]]] = {}
                    for gt, eid, gx, gy, gz, gtick, gsid, gname in zip(
                        g_types, g_eids, g_xs, g_ys, g_zs, g_ticks, g_sids, g_names
                    ):
                        t_int = _safe_int(gtick, -1)
                        if t_int < min_match_tick or t_int > end_match_tick:
                            continue
                        norm_type = _GRENADE_PROJ_MAP.get(str(gt).strip().lower(), "")
                        if not norm_type:
                            continue
                        eid_int = _safe_int(eid, -1)
                        if eid_int < 0:
                            continue
                        fx = _safe_float(gx, math.nan)
                        fy = _safe_float(gy, math.nan)
                        if not (math.isfinite(fx) and math.isfinite(fy)):
                            continue
                        fz = _safe_float(gz, 0.0)
                        raw_tracks.setdefault(eid_int, []).append(
                            (t_int, fx, fy, fz, norm_type, _safe_str(gsid, ""), _safe_str(gname, ""))
                        )

                    for eid_int, pts in raw_tracks.items():
                        # Split segments when tick gap > 3 seconds (entity ID reuse across rounds)
                        segments: list[list[tuple[int, float, float, float, str, str, str]]] = []
                        current_seg: list[tuple[int, float, float, float, str, str, str]] = []
                        prev_t = -999999
                        for pt in pts:
                            if current_seg and (pt[0] - prev_t) > tickrate * 3:
                                segments.append(current_seg)
                                current_seg = []
                            current_seg.append(pt)
                            prev_t = pt[0]
                        if current_seg:
                            segments.append(current_seg)

                        for seg in segments:
                            if len(seg) < 2:
                                continue
                            start_t = seg[0][0]
                            end_t = seg[-1][0]
                            det_t = detonate_tick_by_entity.get(eid_int)
                            if det_t is not None and start_t <= det_t <= end_t:
                                end_t = det_t
                            # Subsample every 2nd tick for compact, smooth trail playback
                            sampled_pts: list[tuple[int, float, float, float]] = []
                            last_kept = -999999
                            for pt in seg:
                                if pt[0] > end_t:
                                    break
                                if pt[0] - last_kept >= 2 or pt[0] == end_t:
                                    sampled_pts.append((pt[0], round(pt[1], 1), round(pt[2], 1), round(pt[3], 1)))
                                    last_kept = pt[0]
                            if len(sampled_pts) < 2:
                                continue
                            thrower_sid = seg[0][5]
                            thrower_name = seg[0][6] or known_names.get(thrower_sid, "")
                            flying_entities.append(
                                {
                                    "entity_id": eid_int,
                                    "type": seg[0][4],
                                    "thrower_id": thrower_sid,
                                    "thrower": thrower_name,
                                    "side": known_sides.get(thrower_sid, "T"),
                                    "start_tick": sampled_pts[0][0],
                                    "end_tick": sampled_pts[-1][0],
                                    "points": sampled_pts,
                                }
                            )
                    flying_entities = _sort_dicts_by_key_asc(flying_entities, "start_tick")
        except Exception as exc:
            _warn(f"parse_grenades notice (continuing without trails): {exc}")

    # Build detonated/lingering utilities timeline (handle recycled CS2 entityids across rounds)
    smoke_expires_by_eid: dict[int, list[int]] = {}
    for row in smoke_exp_rows:
        eid = _safe_int(_first_present(row, ("entityid", "entity_id"), -1), -1)
        et = _safe_int(row.get("tick"), -1)
        if eid >= 0 and et >= 0:
            smoke_expires_by_eid.setdefault(eid, []).append(et)

    inferno_expires_by_eid: dict[int, list[int]] = {}
    for row in inferno_exp_rows:
        eid = _safe_int(_first_present(row, ("entityid", "entity_id"), -1), -1)
        et = _safe_int(row.get("tick"), -1)
        if eid >= 0 and et >= 0:
            inferno_expires_by_eid.setdefault(eid, []).append(et)

    round_reset_ticks: list[int] = []
    for row in prestart_rows:
        rt = _safe_int(row.get("tick"), -1)
        if rt >= min_match_tick:
            round_reset_ticks.append(rt)
    for row in freeze_end_rows:
        rt = _safe_int(row.get("tick"), -1)
        if rt >= min_match_tick:
            round_reset_ticks.append(rt)

    def _resolve_utility_expire(
        expires_map: dict[int, list[int]],
        eid: int,
        start_t: int,
        default_sec: float,
        max_sec: float,
    ) -> int:
        max_end = start_t + int(max_sec * tickrate)
        best_et: int | None = None
        for cand_t in expires_map.get(eid, ()):
            if start_t < cand_t <= max_end:
                if best_et is None or cand_t < best_et:
                    best_et = cand_t
        exp_tick = best_et if best_et is not None else (start_t + int(default_sec * tickrate))
        # Clamp before next round reset so smokes/molotovs never bleed across rounds
        for rt in round_reset_ticks:
            if start_t + tickrate < rt < exp_tick:
                exp_tick = rt - 1
        return max(start_t + 1, exp_tick)

    utility_spans: list[dict[str, Any]] = []
    for idx, row in enumerate(smoke_det_rows):
        t_val = _safe_int(row.get("tick"), -1)
        if t_val < min_match_tick:
            continue
        eid = _safe_int(_first_present(row, ("entityid", "entity_id"), -1), -1)
        exp_t = _resolve_utility_expire(smoke_expires_by_eid, eid, t_val, default_sec=18.0, max_sec=22.0)
        utility_spans.append(
            {
                "id": f"smoke_{eid}_{t_val}_{idx}",
                "type": "smoke",
                "thrower_id": _safe_str(row.get("user_steamid"), ""),
                "start_tick": t_val,
                "end_tick": exp_t,
                "x": round(_safe_float(_first_present(row, ("x", "X"), 0.0), 0.0), 1),
                "y": round(_safe_float(_first_present(row, ("y", "Y"), 0.0), 0.0), 1),
                "z": round(_safe_float(_first_present(row, ("z", "Z"), 0.0), 0.0), 1),
            }
        )
    for idx, row in enumerate(inferno_start_rows):
        t_val = _safe_int(row.get("tick"), -1)
        if t_val < min_match_tick:
            continue
        eid = _safe_int(_first_present(row, ("entityid", "entity_id"), -1), -1)
        exp_t = _resolve_utility_expire(inferno_expires_by_eid, eid, t_val, default_sec=7.0, max_sec=8.5)
        utility_spans.append(
            {
                "id": f"molly_{eid}_{t_val}_{idx}",
                "type": "molotov",
                "thrower_id": _safe_str(row.get("user_steamid"), ""),
                "start_tick": t_val,
                "end_tick": exp_t,
                "x": round(_safe_float(_first_present(row, ("x", "X"), 0.0), 0.0), 1),
                "y": round(_safe_float(_first_present(row, ("y", "Y"), 0.0), 0.0), 1),
                "z": round(_safe_float(_first_present(row, ("z", "Z"), 0.0), 0.0), 1),
            }
        )
    for idx, row in enumerate(flash_det_rows):
        t_val = _safe_int(row.get("tick"), -1)
        if t_val < min_match_tick:
            continue
        utility_spans.append(
            {
                "id": f"flash_{t_val}_{idx}",
                "type": "flash",
                "thrower_id": _safe_str(row.get("user_steamid"), ""),
                "start_tick": t_val,
                "end_tick": t_val + int(1.0 * tickrate),
                "x": round(_safe_float(_first_present(row, ("x", "X"), 0.0), 0.0), 1),
                "y": round(_safe_float(_first_present(row, ("y", "Y"), 0.0), 0.0), 1),
                "z": round(_safe_float(_first_present(row, ("z", "Z"), 0.0), 0.0), 1),
            }
        )
    for idx, row in enumerate(he_det_rows):
        t_val = _safe_int(row.get("tick"), -1)
        if t_val < min_match_tick:
            continue
        utility_spans.append(
            {
                "id": f"he_{t_val}_{idx}",
                "type": "he",
                "thrower_id": _safe_str(row.get("user_steamid"), ""),
                "start_tick": t_val,
                "end_tick": t_val + int(1.2 * tickrate),
                "x": round(_safe_float(_first_present(row, ("x", "X"), 0.0), 0.0), 1),
                "y": round(_safe_float(_first_present(row, ("y", "Y"), 0.0), 0.0), 1),
                "z": round(_safe_float(_first_present(row, ("z", "Z"), 0.0), 0.0), 1),
            }
        )
    utility_spans = _sort_dicts_by_key_asc(utility_spans, "start_tick")

    # Build chronological combat spans (gunfire tracers, hits, deaths)
    combat_spans: list[dict[str, Any]] = []
    for row in fire_rows:
        t_val = _safe_int(row.get("tick"), -1)
        if t_val < min_match_tick:
            continue
        wpn = _clean_weapon_label(_safe_str(row.get("weapon"), ""))
        if not _is_firearm_weapon(wpn):
            continue
        x1 = _safe_float(_first_present(row, ("user_X", "X"), math.nan), math.nan)
        y1 = _safe_float(_first_present(row, ("user_Y", "Y"), math.nan), math.nan)
        if not (math.isfinite(x1) and math.isfinite(y1)):
            continue
        yaw_deg = _safe_float(_first_present(row, ("user_yaw", "yaw"), 0.0), 0.0)
        rad = math.radians(yaw_deg)
        ray_len = 850.0
        x2 = x1 + math.cos(rad) * ray_len
        y2 = y1 + math.sin(rad) * ray_len
        combat_spans.append(
            {
                "start_tick": t_val,
                "end_tick": t_val + max(sample_step, 10),
                "type": "weapon_fire",
                "attacker_id": _safe_str(row.get("user_steamid"), ""),
                "attacker_name": _safe_str(row.get("user_name"), ""),
                "victim_id": None,
                "victim_name": "",
                "x1": round(x1, 1),
                "y1": round(y1, 1),
                "x2": round(x2, 1),
                "y2": round(y2, 1),
                "weapon": wpn,
                "headshot": False,
                "dmg": 0,
                "kill_emitted": False,
            }
        )

    for row in hurt_rows:
        t_val = _safe_int(row.get("tick"), -1)
        if t_val < min_match_tick:
            continue
        x1 = _safe_float(_first_present(row, ("attacker_X", "user_X"), math.nan), math.nan)
        y1 = _safe_float(_first_present(row, ("attacker_Y", "user_Y"), math.nan), math.nan)
        x2 = _safe_float(_first_present(row, ("user_X", "attacker_X"), math.nan), math.nan)
        y2 = _safe_float(_first_present(row, ("user_Y", "attacker_Y"), math.nan), math.nan)
        if not (math.isfinite(x1) and math.isfinite(y1) and math.isfinite(x2) and math.isfinite(y2)):
            continue
        combat_spans.append(
            {
                "start_tick": t_val,
                "end_tick": t_val + max(sample_step, 14),
                "type": "player_hurt",
                "attacker_id": _safe_str(row.get("attacker_steamid"), ""),
                "attacker_name": _safe_str(row.get("attacker_name"), ""),
                "victim_id": _safe_str(row.get("user_steamid"), ""),
                "victim_name": _safe_str(row.get("user_name"), ""),
                "x1": round(x1, 1),
                "y1": round(y1, 1),
                "x2": round(x2, 1),
                "y2": round(y2, 1),
                "weapon": _clean_weapon_label(_safe_str(row.get("weapon"), "")),
                "headshot": False,
                "dmg": _safe_int(_first_present(row, ("dmg_health", "dmg"), 0), 0),
                "kill_emitted": False,
            }
        )

    for row in death_rows:
        t_val = _safe_int(row.get("tick"), -1)
        if t_val < min_match_tick:
            continue
        x2 = _safe_float(_first_present(row, ("user_X", "X"), math.nan), math.nan)
        y2 = _safe_float(_first_present(row, ("user_Y", "Y"), math.nan), math.nan)
        x1 = _safe_float(_first_present(row, ("attacker_X", "user_X"), x2), x2)
        y1 = _safe_float(_first_present(row, ("attacker_Y", "user_Y"), y2), y2)
        if not (math.isfinite(x2) and math.isfinite(y2)):
            continue
        a_sid = _safe_str(row.get("attacker_steamid"), "world")
        v_sid = _safe_str(row.get("user_steamid"), "")
        combat_spans.append(
            {
                "start_tick": t_val,
                "end_tick": t_val + max(sample_step, 24),
                "type": "player_death",
                "attacker_id": a_sid,
                "attacker_name": _safe_str(row.get("attacker_name"), known_names.get(a_sid, a_sid)),
                "victim_id": v_sid,
                "victim_name": _safe_str(row.get("user_name"), known_names.get(v_sid, v_sid)),
                "x1": round(x1, 1),
                "y1": round(y1, 1),
                "x2": round(x2, 1),
                "y2": round(y2, 1),
                "weapon": _clean_weapon_label(_safe_str(row.get("weapon"), "")),
                "headshot": _safe_bool(row.get("headshot"), False),
                "dmg": _safe_int(_first_present(row, ("dmg_health", "dmg"), 100), 100),
                "kill_emitted": False,
            }
        )
    combat_spans = _sort_dicts_by_key_asc(combat_spans, "start_tick")

    # Build chronological bomb timeline events
    bomb_events: list[dict[str, Any]] = []
    for ev_kind, rows in (
        ("planted", plant_rows),
        ("defused", defuse_rows),
        ("exploded", explode_rows),
        ("begin_defuse", begin_defuse_rows),
        ("abort_defuse", abort_defuse_rows),
        ("dropped", drop_rows),
        ("pickup", pickup_rows),
    ):
        for row in rows:
            t_val = _safe_int(row.get("tick"), -1)
            if t_val < min_match_tick:
                continue
            bomb_events.append(
                {
                    "tick": t_val,
                    "kind": ev_kind,
                    "steam_id": _safe_str(row.get("user_steamid"), ""),
                    "name": _safe_str(row.get("user_name"), ""),
                    "x": _safe_float(_first_present(row, ("user_X", "X"), math.nan), math.nan),
                    "y": _safe_float(_first_present(row, ("user_Y", "Y"), math.nan), math.nan),
                    "haskit": _safe_bool(row.get("haskit"), False),
                }
            )
    bomb_events = _sort_dicts_by_key_asc(bomb_events, "tick")

    # Round freeze_end lookup by round_num (1-based)
    freeze_by_round: dict[int, int] = {}
    for row in freeze_end_rows:
        t_val = _safe_int(row.get("tick"), -1)
        if t_val < min_match_tick:
            continue
        r_idx = _safe_int(row.get("total_rounds_played"), -1)
        if r_idx >= 0:
            r_num = r_idx + 1
            # Keep the latest freeze_end for Round 1 if warmup preceded live match
            if r_num not in freeze_by_round or t_val > freeze_by_round[r_num]:
                freeze_by_round[r_num] = t_val

    progress(68, "Assembling HLTV tick frames")
    resolver = get_callout_resolver(map_name)
    projector = get_projector(map_name)

    # Fast columnar extraction from ticks_df (20x faster than to_dict("records"))
    n_rows = len(ticks_df)
    c_tick = _df_col_list(ticks_df, "tick", n_rows, -1)
    c_sid = _df_col_list(ticks_df, "steamid", n_rows, "")
    c_name = _df_col_list(ticks_df, "name", n_rows, "")
    c_team = _df_col_list(ticks_df, "team_num", n_rows, 0)
    c_x = _df_col_list(ticks_df, "X", n_rows, 0.0)
    c_y = _df_col_list(ticks_df, "Y", n_rows, 0.0)
    c_z = _df_col_list(ticks_df, "Z", n_rows, 0.0)
    c_yaw = _df_col_list(ticks_df, "yaw", n_rows, 0.0)
    c_hp = _df_col_list(ticks_df, "health", n_rows, 0)
    c_armor = _df_col_list(ticks_df, "armor_value", n_rows, 0)
    c_helmet = _df_col_list(ticks_df, "has_helmet", n_rows, False)
    c_defuser = _df_col_list(ticks_df, "has_defuser", n_rows, False)
    c_money = _df_col_list(ticks_df, "balance", n_rows, 0)
    c_weapon = _df_col_list(ticks_df, "active_weapon_name", n_rows, "")
    c_inv = _df_col_list(ticks_df, "inventory", n_rows, None)
    c_flash = _df_col_list(ticks_df, "flash_duration", n_rows, 0.0)
    c_alive = _df_col_list(ticks_df, "is_alive", n_rows, False)
    c_kills = _df_col_list(ticks_df, "kills_total", n_rows, 0)
    c_deaths = _df_col_list(ticks_df, "deaths_total", n_rows, 0)
    c_assists = _df_col_list(ticks_df, "assists_total", n_rows, 0)
    c_dmg = _df_col_list(ticks_df, "damage_total", n_rows, 0.0)
    c_hs = _df_col_list(ticks_df, "headshot_kills_total", n_rows, 0)
    c_udmg = _df_col_list(ticks_df, "utility_damage_total", n_rows, 0)
    c_eflash = _df_col_list(ticks_df, "enemies_flashed_total", n_rows, 0)
    c_rounds = _df_col_list(ticks_df, "total_rounds_played", n_rows, 0)
    c_score = _df_col_list(ticks_df, "team_rounds_total", n_rows, 0)
    c_bplant = _df_col_list(ticks_df, "is_bomb_planted", n_rows, False)
    c_place = _df_col_list(ticks_df, "last_place_name", n_rows, "")
    c_vx = _df_col_list(ticks_df, "velocity_X", n_rows, 0.0)
    c_vy = _df_col_list(ticks_df, "velocity_Y", n_rows, 0.0)

    # Group row indices by tick (already in order per tick)
    rows_by_tick: dict[int, list[int]] = {}
    for idx in range(n_rows):
        t_int = _safe_int(c_tick[idx], -1)
        if t_int >= 0:
            rows_by_tick.setdefault(t_int, []).append(idx)

    ordered_ticks = _merge_sort_ints(rows_by_tick.keys())

    # Pre-sort player_hurt events for live per-tick damage accumulation (even mid-Round 1)
    hurt_dmg_events: list[dict[str, Any]] = []
    for row in hurt_rows:
        t_val = _safe_int(row.get("tick"), -1)
        if t_val < min_match_tick:
            continue
        a_sid = _safe_str(row.get("attacker_steamid"), "")
        v_sid = _safe_str(row.get("user_steamid"), "")
        dmg_h = _safe_int(_first_present(row, ("dmg_health", "dmg"), 0), 0)
        if a_sid and a_sid != v_sid and dmg_h > 0:
            hurt_dmg_events.append({"tick": t_val, "attacker_id": a_sid, "dmg": min(100, dmg_h)})
    hurt_dmg_events = _sort_dicts_by_key_asc(hurt_dmg_events, "tick")
    hurt_dmg_ptr = 0
    running_dmg_by_sid: dict[str, int] = {}

    # Sweep pointers for O(N) amortized active windows
    fly_ptr = 0
    active_fly: list[dict[str, Any]] = []
    util_ptr = 0
    active_utils: list[dict[str, Any]] = []
    combat_ptr = 0
    active_combat: list[dict[str, Any]] = []
    bomb_ptr = 0

    # Per-round live bomb state
    prev_round_num = -1
    cur_bomb_state = "carried"
    cur_bomb_x: float | None = None
    cur_bomb_y: float | None = None
    cur_bomb_carrier = ""
    cur_bomb_planted_tick: int | None = None
    cur_defuse_start_tick: int | None = None
    cur_defuse_duration = 10.0
    cur_defuser_name = ""

    frames: list[dict[str, Any]] = []
    sorted_ticks: list[int] = []
    snapshots: dict[int, int] = {}
    round_order: list[int] = []
    samples: dict[str, list[dict[str, Any]]] = {}

    # Assign stable CS2 spectator slot numbers (1..5 CT, 6..10 T) across all frames
    slot_by_sid: dict[str, int] = {}
    ct_slot_next = 1
    t_slot_next = 6
    extra_slot_next = 11

    total_ord_ticks = max(1, len(ordered_ticks))
    for t_idx, tick in enumerate(ordered_ticks):
        if t_idx > 0 and t_idx % 400 == 0:
            _check_cancel()
            time.sleep(0.001)  # Release Python GIL briefly so main Qt GUI stays 60 FPS responsive
        if t_idx > 0 and t_idx % 2000 == 0:
            pct = 68 + int(20 * (t_idx / total_ord_ticks))
            progress(min(88, pct), f"Building replay index ({t_idx}/{total_ord_ticks})...")
        row_indices = rows_by_tick[tick]
        while hurt_dmg_ptr < len(hurt_dmg_events) and hurt_dmg_events[hurt_dmg_ptr]["tick"] <= tick:
            hd = hurt_dmg_events[hurt_dmg_ptr]
            hurt_dmg_ptr += 1
            running_dmg_by_sid[hd["attacker_id"]] = running_dmg_by_sid.get(hd["attacker_id"], 0) + hd["dmg"]
        players: list[dict[str, Any]] = []
        round_played = 0
        t_score = 0
        ct_score = 0
        tick_bomb_planted_flag = False
        seen_sids: set[str] = set()

        for r_i in row_indices:
            team = _safe_int(c_team[r_i], 0)
            if team not in (2, 3):
                continue
            sid = _safe_str(c_sid[r_i], "")
            if not sid or sid in seen_sids:
                continue
            seen_sids.add(sid)

            side = "T" if team == 2 else "CT"
            known_sides[sid] = side
            p_name = _safe_str(c_name[r_i], "") or known_names.get(sid, f"Player_{sid[-4:]}")
            known_names[sid] = p_name
            slot_num = slot_by_sid.get(sid)
            if slot_num is None:
                if side == "CT" and ct_slot_next <= 5:
                    slot_num = ct_slot_next
                    ct_slot_next += 1
                elif side == "T" and t_slot_next <= 10:
                    slot_num = t_slot_next
                    t_slot_next += 1
                else:
                    slot_num = extra_slot_next
                    extra_slot_next += 1
                slot_by_sid[sid] = slot_num

            rp = _safe_int(c_rounds[r_i], round_played)
            if rp > round_played:
                round_played = rp
            sc = _safe_int(c_score[r_i], 0)
            if side == "T":
                if sc > t_score:
                    t_score = sc
            else:
                if sc > ct_score:
                    ct_score = sc

            if _safe_bool(c_bplant[r_i], False):
                tick_bomb_planted_flag = True

            wx = _safe_float(c_x[r_i], 0.0)
            wy = _safe_float(c_y[r_i], 0.0)
            wz = _safe_float(c_z[r_i], 0.0)
            hp = _safe_int(c_hp[r_i], 0)
            alive = _safe_bool(c_alive[r_i], False) and hp > 0
            inv = _normalize_inventory(c_inv[r_i])
            has_c4_inv = any("c4" in item.lower() for item in inv)

            kills_t = _safe_int(c_kills[r_i], 0)
            deaths_t = _safe_int(c_deaths[r_i], 0)
            assists_t = _safe_int(c_assists[r_i], 0)
            dmg_t = max(_safe_float(c_dmg[r_i], 0.0), float(running_dmg_by_sid.get(sid, 0)))
            hs_t = _safe_int(c_hs[r_i], 0)
            comp_r = max(1, round_played + 1)
            vel = math.hypot(_safe_float(c_vx[r_i], 0.0), _safe_float(c_vy[r_i], 0.0))
            place_str = _safe_str(c_place[r_i], "")
            node_id = resolver.resolve(map_name, wx, wy, place_str)

            players.append(
                {
                    "steam_id": sid,
                    "slot_num": int(slot_num),
                    "name": p_name,
                    "side": side,
                    "x": round(wx, 1),
                    "y": round(wy, 1),
                    "z": round(wz, 1),
                    "yaw": round(_safe_float(c_yaw[r_i], 0.0), 1),
                    "velocity": round(vel, 1),
                    "hp": hp,
                    "armor": _safe_int(c_armor[r_i], 0),
                    "has_helmet": _safe_bool(c_helmet[r_i], False),
                    "has_defuser": _safe_bool(c_defuser[r_i], False),
                    "has_c4": has_c4_inv,
                    "money": _safe_int(c_money[r_i], 0),
                    "active_weapon": _clean_weapon_label(_safe_str(c_weapon[r_i], "")),
                    "inventory": inv,
                    "flash_duration_left": round(_safe_float(c_flash[r_i], 0.0), 2),
                    "is_alive": alive,
                    "kills": kills_t,
                    "deaths": deaths_t,
                    "assists": assists_t,
                    "damage_total": int(round(dmg_t)),
                    "headshots": int(hs_t),
                    "adr": round(dmg_t / comp_r, 1),
                    "hs_pct": round(100.0 * hs_t / kills_t, 1) if kills_t > 0 else 0.0,
                    "enemy_blind_sec_total": round(1.5 * _safe_float(c_eflash[r_i], 0.0), 1),
                    "friendly_flashes_total": 0,
                    "utility_dmg_total": _safe_int(c_udmg[r_i], 0),
                    "node_id": node_id,
                }
            )

        if not players:
            continue

        round_num = round_played + 1
        if round_num != prev_round_num:
            prev_round_num = round_num
            cur_bomb_state = "carried"
            cur_bomb_x = None
            cur_bomb_y = None
            cur_bomb_carrier = ""
            cur_bomb_planted_tick = None
            cur_defuse_start_tick = None
            cur_defuse_duration = 10.0
            cur_defuser_name = ""

        # Advance bomb events up to current tick
        while bomb_ptr < len(bomb_events) and bomb_events[bomb_ptr]["tick"] <= tick:
            bev = bomb_events[bomb_ptr]
            bomb_ptr += 1
            kind = bev["kind"]
            if kind == "planted":
                cur_bomb_state = "planted"
                cur_bomb_planted_tick = bev["tick"]
                cur_bomb_carrier = ""
                if math.isfinite(bev["x"]) and math.isfinite(bev["y"]):
                    cur_bomb_x = round(bev["x"], 1)
                    cur_bomb_y = round(bev["y"], 1)
            elif kind == "defused":
                cur_bomb_state = "defused"
                cur_defuse_start_tick = None
            elif kind == "exploded":
                cur_bomb_state = "exploded"
                cur_defuse_start_tick = None
            elif kind == "begin_defuse":
                cur_defuse_start_tick = bev["tick"]
                cur_defuse_duration = 5.0 if bev["haskit"] else 10.0
                cur_defuser_name = bev["name"] or known_names.get(bev["steam_id"], "")
            elif kind == "abort_defuse":
                cur_defuse_start_tick = None
                cur_defuser_name = ""
            elif kind == "dropped":
                if cur_bomb_state == "carried":
                    cur_bomb_state = "dropped"
                    cur_bomb_carrier = ""
                    if math.isfinite(bev["x"]) and math.isfinite(bev["y"]):
                        cur_bomb_x = round(bev["x"], 1)
                        cur_bomb_y = round(bev["y"], 1)
            elif kind == "pickup":
                if cur_bomb_state in ("carried", "dropped"):
                    cur_bomb_state = "carried"
                    cur_bomb_carrier = bev["steam_id"]

        # Sync has_c4 flag with tracked carrier
        if cur_bomb_state == "carried" and cur_bomb_carrier:
            for p in players:
                if p["steam_id"] == cur_bomb_carrier:
                    p["has_c4"] = True
                    cur_bomb_x = p["x"]
                    cur_bomb_y = p["y"]
        elif cur_bomb_state == "carried":
            for p in players:
                if p["has_c4"]:
                    cur_bomb_x = p["x"]
                    cur_bomb_y = p["y"]
                    break
        elif cur_bomb_state == "planted":
            for p in players:
                p["has_c4"] = False

        freeze_tick = freeze_by_round.get(round_num, tick)
        # Clear stale post-round planted flag once the new round's freeze time starts
        if cur_bomb_state == "planted" and (not tick_bomb_planted_flag) and cur_bomb_planted_tick is not None:
            if cur_bomb_planted_tick < freeze_tick:
                cur_bomb_state = "carried"
                cur_bomb_planted_tick = None
                cur_defuse_start_tick = None

        if tick_bomb_planted_flag and cur_bomb_state == "carried" and tick >= freeze_tick:
            cur_bomb_state = "planted"
            cur_bomb_planted_tick = cur_bomb_planted_tick or tick

        bomb_time_left = 0.0
        if cur_bomb_state == "planted" and cur_bomb_planted_tick is not None:
            bomb_time_left = _clamp(40.0 - (tick - cur_bomb_planted_tick) / tickrate, 0.0, 40.0)
            time_remaining = bomb_time_left
        elif tick > freeze_tick:
            time_remaining = _clamp(ROUND_TIME_SEC - (tick - freeze_tick) / tickrate, 0.0, ROUND_TIME_SEC)
        else:
            time_remaining = ROUND_TIME_SEC

        defuse_active = cur_bomb_state == "planted" and cur_defuse_start_tick is not None
        defuse_progress = 0.0
        if defuse_active and cur_defuse_start_tick is not None:
            defuse_progress = _clamp(
                (tick - cur_defuse_start_tick) / (cur_defuse_duration * tickrate), 0.0, 1.0
            )

        # Sweep active flying grenades
        while fly_ptr < len(flying_entities) and flying_entities[fly_ptr]["start_tick"] <= tick:
            active_fly.append(flying_entities[fly_ptr])
            fly_ptr += 1
        active_fly = [fe for fe in active_fly if fe["end_tick"] >= tick]

        frame_flying: list[dict[str, Any]] = []
        for fe in active_fly:
            pts = fe["points"]
            # Collect up to last 20 trail coordinates with pt_tick <= tick
            trail_pts: list[tuple[float, float]] = []
            cur_pt: tuple[int, float, float, float] | None = None
            for pt in pts:
                if pt[0] <= tick:
                    cur_pt = pt
                    trail_pts.append((pt[1], pt[2]))
                else:
                    break
            if cur_pt is None:
                continue
            if len(trail_pts) > 20:
                trail_pts = trail_pts[-20:]
            frame_flying.append(
                {
                    "entity_id": fe["entity_id"],
                    "type": fe["type"],
                    "x": cur_pt[1],
                    "y": cur_pt[2],
                    "z": cur_pt[3],
                    "thrower": fe["thrower"],
                    "thrower_id": fe["thrower_id"],
                    "side": known_sides.get(fe["thrower_id"], fe["side"]),
                    "trail": trail_pts,
                }
            )

        # Sweep active detonated utilities
        while util_ptr < len(utility_spans) and utility_spans[util_ptr]["start_tick"] <= tick:
            active_utils.append(utility_spans[util_ptr])
            util_ptr += 1
        active_utils = [u for u in active_utils if u["end_tick"] >= tick]

        frame_utils: list[dict[str, Any]] = []
        for u in active_utils:
            frame_utils.append(
                {
                    "id": u["id"],
                    "type": u["type"],
                    "thrower_id": u["thrower_id"],
                    "x": u["x"],
                    "y": u["y"],
                    "z": u["z"],
                    "time_left_sec": round(max(0.0, (u["end_tick"] - tick) / tickrate), 1),
                    "state": "detonated",
                }
            )

        # Sweep active combat events & tracers
        while combat_ptr < len(combat_spans) and combat_spans[combat_ptr]["start_tick"] <= tick:
            active_combat.append(combat_spans[combat_ptr])
            combat_ptr += 1
        active_combat = [c for c in active_combat if c["end_tick"] >= tick]

        frame_combat: list[dict[str, Any]] = []
        frame_tracers: list[dict[str, Any]] = []
        for c in active_combat:
            is_new_kill = False
            if c["type"] == "player_death" and not c["kill_emitted"]:
                c["kill_emitted"] = True
                is_new_kill = True
            entry = {
                "type": c["type"],
                "attacker_id": c["attacker_id"],
                "attacker_name": c["attacker_name"],
                "victim_id": c["victim_id"],
                "victim_name": c["victim_name"],
                "x1": c["x1"],
                "y1": c["y1"],
                "x2": c["x2"],
                "y2": c["y2"],
                "weapon": c["weapon"],
                "headshot": c["headshot"],
                "dmg": c["dmg"],
                "is_new_kill": is_new_kill,
            }
            frame_combat.append(entry)
            if c["type"] == "weapon_fire":
                frame_tracers.append(entry)

        frame_dict: dict[str, Any] = {
            "tick": int(tick),
            "round_num": int(round_num),
            "time_remaining_sec": round(float(time_remaining), 1),
            "bomb_state": cur_bomb_state,
            "bomb_time_left": round(float(bomb_time_left), 1),
            "bomb_defuse_active": defuse_active,
            "bomb_defuse_progress": round(float(defuse_progress), 3),
            "bomb_defuser_name": cur_defuser_name,
            "t_score": int(t_score),
            "ct_score": int(ct_score),
            "players": players,
            "active_utilities": frame_utils,
            "utilities": frame_utils,
            "flying_grenades": frame_flying,
            "combat_events": frame_combat,
            "tracers": frame_tracers,
        }
        if cur_bomb_x is not None and cur_bomb_y is not None:
            frame_dict["bomb_x"] = cur_bomb_x
            frame_dict["bomb_y"] = cur_bomb_y

        frames.append(frame_dict)
        sorted_ticks.append(int(tick))

        # Anchor round_snapshots to the first frame at or after round freeze_end
        f_pos = len(frames) - 1
        if round_num not in snapshots:
            snapshots[round_num] = f_pos
            round_order.append(round_num)
        elif tick >= freeze_tick and frames[snapshots[round_num]]["tick"] < freeze_tick:
            snapshots[round_num] = f_pos

        # Record real heatmap samples every ~1 second + every death
        if t_idx % max(1, int(round(tickrate / sample_step))) == 0:
            for p in players:
                if not p["is_alive"]:
                    continue
                sid = p["steam_id"]
                px, py = projector.project(p["x"], p["y"])
                px_c = _clamp(px, 0.0, 1024.0)
                py_c = _clamp(py, 0.0, 1024.0)
                samples.setdefault(sid, []).append(
                    {
                        "x": p["x"],
                        "y": p["y"],
                        "px": round(px_c, 2),
                        "py": round(py_c, 2),
                        "tick": int(tick),
                        "is_alive": True,
                        "side": p["side"],
                        "callout": p["node_id"],
                        "event": "presence",
                        "throw_px": 0.0,
                        "throw_py": 0.0,
                        "round_time_sec": round(float(time_remaining), 1),
                    }
                )
        for ev in frame_combat:
            if ev["type"] == "player_death" and ev["is_new_kill"]:
                v_sid = str(ev.get("victim_id") or "")
                a_sid = str(ev.get("attacker_id") or "")
                if v_sid:
                    px, py = projector.project(ev["x2"], ev["y2"])
                    samples.setdefault(v_sid, []).append(
                        {
                            "x": ev["x2"],
                            "y": ev["y2"],
                            "px": round(_clamp(px, 0.0, 1024.0), 2),
                            "py": round(_clamp(py, 0.0, 1024.0), 2),
                            "tick": int(tick),
                            "is_alive": False,
                            "is_death": True,
                            "side": known_sides.get(v_sid, "T"),
                            "callout": resolver.resolve(map_name, ev["x2"], ev["y2"]),
                            "event": "death",
                            "throw_px": 0.0,
                            "throw_py": 0.0,
                            "round_time_sec": round(float(time_remaining), 1),
                        }
                    )
                if a_sid and a_sid != "world":
                    px, py = projector.project(ev["x1"], ev["y1"])
                    samples.setdefault(a_sid, []).append(
                        {
                            "x": ev["x1"],
                            "y": ev["y1"],
                            "px": round(_clamp(px, 0.0, 1024.0), 2),
                            "py": round(_clamp(py, 0.0, 1024.0), 2),
                            "tick": int(tick),
                            "is_alive": True,
                            "is_kill": True,
                            "side": known_sides.get(a_sid, "CT"),
                            "callout": resolver.resolve(map_name, ev["x1"], ev["y1"]),
                            "event": "kill",
                            "throw_px": 0.0,
                            "throw_py": 0.0,
                            "round_time_sec": round(float(time_remaining), 1),
                        }
                    )

    if not frames:
        raise DemoIngestError("Demo produced zero playable frames after parsing.")

    progress(90, "Building killfeed timeline and round history")
    # Build deterministic tick-sorted MatchPayloadDict["kills"] with halftime-accurate sides
    payload_kills: list[dict[str, Any]] = []
    for row in death_rows:
        t_val = _safe_int(row.get("tick"), -1)
        if t_val < min_match_tick:
            continue
        near_idx = _binary_search_nearest_tick(sorted_ticks, t_val)
        near_frame = frames[near_idx] if 0 <= near_idx < len(frames) else frames[0]
        r_num_k = int(near_frame.get("round_num", 1))
        side_by_sid: dict[str, str] = {}
        name_by_sid: dict[str, str] = {}
        side_by_name: dict[str, str] = {}
        for pl in near_frame.get("players", []):
            p_sid = str(pl.get("steam_id", ""))
            p_nm = str(pl.get("name", ""))
            p_sd = str(pl.get("side", "")).upper()
            if p_sid:
                side_by_sid[p_sid] = p_sd
                name_by_sid[p_sid] = p_nm
            if p_nm:
                side_by_name[p_nm] = p_sd

        a_sid = _safe_str(row.get("attacker_steamid"), "")
        v_sid = _safe_str(row.get("user_steamid"), "")
        as_sid = _safe_str(row.get("assister_steamid"), "")
        a_name = _safe_str(row.get("attacker_name"), "") or name_by_sid.get(a_sid) or known_names.get(a_sid, "World")
        v_name = _safe_str(row.get("user_name"), "") or name_by_sid.get(v_sid) or known_names.get(v_sid, "Unknown")
        as_name = _safe_str(row.get("assister_name"), "") or name_by_sid.get(as_sid, "")
        a_side = side_by_sid.get(a_sid) or side_by_name.get(a_name) or known_sides.get(a_sid, "")
        v_side = side_by_sid.get(v_sid) or side_by_name.get(v_name) or known_sides.get(v_sid, "")

        pen_raw = row.get("penetrated", 0)
        try:
            penetrated_flag = bool(int(pen_raw) > 0) if not isinstance(pen_raw, bool) else pen_raw
        except (TypeError, ValueError):
            penetrated_flag = _safe_bool(pen_raw, False)

        payload_kills.append(
            {
                "tick": int(t_val),
                "round_num": int(r_num_k),
                "attacker_id": a_sid,
                "attacker_name": a_name,
                "attacker_side": a_side if a_side in ("T", "CT") else "",
                "assister_id": as_sid,
                "assister_name": as_name,
                "assisted_flash": _safe_bool(_first_present(row, ("assistedflash", "assisted_flash"), False), False),
                "victim_id": v_sid,
                "victim_name": v_name,
                "victim_side": v_side if v_side in ("T", "CT") else "",
                "weapon": _clean_weapon_label(_safe_str(row.get("weapon"), "")),
                "headshot": _safe_bool(row.get("headshot"), False),
                "penetrated": penetrated_flag,
                "thru_smoke": _safe_bool(_first_present(row, ("thrusmoke", "thru_smoke"), False), False),
                "noscope": _safe_bool(row.get("noscope"), False),
                "attacker_blind": _safe_bool(_first_present(row, ("attackerblind", "attacker_blind"), False), False),
            }
        )
    payload_kills = _sort_dicts_by_key_asc(payload_kills, "tick")

    # Index real round_end events for exact winner & win reason codes
    parsed_round_ends: list[dict[str, Any]] = []
    for row in round_end_rows:
        et = _safe_int(row.get("tick"), -1)
        if et < min_match_tick:
            continue
        w_raw = _safe_str(row.get("winner"), "").upper()
        if w_raw in ("2", "T", "TERRORIST"):
            w_side = "T"
        elif w_raw in ("3", "CT", "COUNTER-TERRORIST"):
            w_side = "CT"
        else:
            w_side = ""
        parsed_round_ends.append(
            {
                "tick": et,
                "winner": w_side,
                "reason": _safe_str(row.get("reason"), ""),
            }
        )
    parsed_round_ends = _sort_dicts_by_key_asc(parsed_round_ends, "tick")

    rounds_history: list[dict[str, Any]] = []
    frames_by_round: dict[int, list[dict[str, Any]]] = {}
    for frame in frames:
        frames_by_round.setdefault(int(frame["round_num"]), []).append(frame)

    prev_t_sc = 0
    prev_ct_sc = 0
    t_loss_streak = 0
    ct_loss_streak = 0
    for r_idx, r_num in enumerate(round_order):
        r_frames = frames_by_round.get(r_num, [])
        if not r_frames:
            continue
        # Reset loss streaks at MR12 halftime (Round 13)
        if r_num in (1, 13):
            t_loss_streak = 0
            ct_loss_streak = 0

        r_start_t = int(r_frames[0]["tick"])
        r_end_t = int(r_frames[-1]["tick"])
        nxt_start_t = (
            int(frames_by_round[round_order[r_idx + 1]][0]["tick"])
            if (r_idx + 1 < len(round_order) and frames_by_round.get(round_order[r_idx + 1]))
            else r_end_t + tickrate * 15
        )

        matched_end: dict[str, Any] | None = None
        for re_ev in parsed_round_ends:
            if r_start_t <= re_ev["tick"] <= nxt_start_t:
                matched_end = re_ev
                break

        t_fin = max(int(f["t_score"]) for f in r_frames)
        ct_fin = max(int(f["ct_score"]) for f in r_frames)

        if matched_end is not None and matched_end["winner"] in ("T", "CT"):
            winner = matched_end["winner"]
        elif r_idx + 1 < len(round_order):
            nxt_frames = frames_by_round.get(round_order[r_idx + 1], [])
            if nxt_frames:
                nxt_t = int(nxt_frames[0]["t_score"])
                nxt_ct = int(nxt_frames[0]["ct_score"])
                if nxt_t > t_fin:
                    winner = "T"
                elif nxt_ct > ct_fin:
                    winner = "CT"
                else:
                    winner = "T" if t_fin > prev_t_sc else "CT"
            else:
                winner = "T" if t_fin > prev_t_sc else "CT"
        else:
            winner = "T" if t_fin >= ct_fin else "CT"

        last_bomb_state = str(r_frames[-1].get("bomb_state", "carried"))
        raw_reason = matched_end["reason"] if matched_end is not None else ""
        reason_code, reason_label = _normalize_win_reason(raw_reason, last_bomb_state)

        snap_idx = snapshots.get(r_num, 0)
        snap_frame = frames[snap_idx] if 0 <= snap_idx < len(frames) else r_frames[0]
        t_eq, ct_eq, t_mon, ct_mon = _estimate_frame_equip(snap_frame.get("players", []))

        cur_t_bonus = 1400 + 500 * min(4, max(0, t_loss_streak))
        cur_ct_bonus = 1400 + 500 * min(4, max(0, ct_loss_streak))

        rounds_history.append(
            {
                "round_num": int(r_num),
                "start_tick": r_start_t,
                "end_tick": r_end_t,
                "freeze_end_tick": int(freeze_by_round.get(r_num, r_start_t)),
                "winner": winner,
                "reason": reason_label,
                "win_reason_code": reason_code,
                "t_score": int(t_fin),
                "ct_score": int(ct_fin),
                "t_equip_value": int(t_eq),
                "ct_equip_value": int(ct_eq),
                "t_team_money": int(t_mon),
                "ct_team_money": int(ct_mon),
                "t_loss_streak": int(t_loss_streak),
                "ct_loss_streak": int(ct_loss_streak),
                "t_loss_bonus": int(cur_t_bonus),
                "ct_loss_bonus": int(cur_ct_bonus),
                "bomb_planted": any(
                    f["bomb_state"] in ("planted", "defused", "exploded") for f in r_frames
                ),
                "first_blood": None,
            }
        )
        # Update CS2 MR12 loss bonus streaks for next round
        if winner == "T":
            t_loss_streak = max(0, t_loss_streak - 1)
            ct_loss_streak = min(4, ct_loss_streak + 1)
        else:
            ct_loss_streak = max(0, ct_loss_streak - 1)
            t_loss_streak = min(4, t_loss_streak + 1)
        prev_t_sc = t_fin
        prev_ct_sc = ct_fin

    # Assign unique sequential kill_id to every kill so simultaneous same-tick kills never collide
    for k_seq, k_rec in enumerate(payload_kills):
        if isinstance(k_rec, dict):
            k_rec["kill_id"] = k_seq

    round_start_ticks: list[int] = []
    for rh in rounds_history:
        st_tick = _safe_int(rh.get("start_tick"), -1)
        if st_tick >= 0:
            round_start_ticks.append(st_tick)

    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "map_name": map_name,
        "demo_path": str(path.resolve()),
        "source": "demoparser2",
        "tickrate": tickrate,
        "sample_step": sample_step,
        "frames": frames,
        "sorted_ticks": sorted_ticks,
        "kills": payload_kills,
        "round_start_ticks": round_start_ticks,
        "round_snapshots": snapshots,
        "rounds_history": rounds_history,
        "player_samples_by_id": samples,
    }
    progress(96, "Validating parsed match payload")
    if not validate_match_payload(payload):
        raise DemoIngestError("Parsed demo payload failed schema validation.")
    return payload


# ---------------------------------------------------------------------------
# Section 6: file validation, JSON/CSV round-trip and exports
# ---------------------------------------------------------------------------

CSV_HEADER: tuple[str, ...] = (
    "tick",
    "round_num",
    "time_remaining_sec",
    "bomb_state",
    "t_score",
    "ct_score",
    "steam_id",
    "name",
    "side",
    "x",
    "y",
    "z",
    "px",
    "py",
    "yaw",
    "velocity",
    "hp",
    "armor",
    "has_helmet",
    "has_defuser",
    "has_c4",
    "money",
    "active_weapon",
    "inventory",
    "is_alive",
    "flash_duration_left",
    "kills",
    "deaths",
    "assists",
    "adr",
    "hs_pct",
    "enemy_blind_sec_total",
    "friendly_flashes_total",
    "utility_dmg_total",
    "node_id",
)

_CACHE_KEY_RE = re.compile(r"^[0-9a-f]{64}$")


def _validate_input_path(file_path: str | os.PathLike[str]) -> Path:
    """Validate a demo/JSON/CSV path and return a resolved Path."""
    try:
        path = Path(file_path).expanduser()
    except Exception as exc:
        raise DemoIngestError(f"Invalid path: {file_path}") from exc
    if not path.exists():
        raise DemoIngestError(f"Demo file not found: {path}")
    if not path.is_file():
        raise DemoIngestError(f"Path is not a file: {path}")
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise DemoIngestError(f"Cannot stat file: {path}") from exc
    if size <= 0:
        raise DemoIngestError(f"File is empty: {path.name}")
    if path.suffix.lower() not in {".dem", ".json", ".csv"}:
        raise DemoIngestError(
            f"Unsupported file type '{path.suffix}' for {path.name}; use .dem, .json or .csv."
        )
    try:
        with path.open("rb") as handle:
            handle.read(4)
    except OSError as exc:
        raise DemoIngestError(f"File is not readable: {path.name}") from exc
    return path.resolve()


def _sha256_file(path: Path) -> str:
    """Hash a file in 1 MiB blocks to keep memory flat."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            block = handle.read(1024 * 1024)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def _load_json_payload(path: Path) -> dict[str, Any]:
    """Load and validate a previously exported MatchPayloadDict."""
    try:
        with path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except Exception as exc:
        raise DemoIngestError(f"Corrupt match cache or JSON payload: {exc}") from exc
    if not isinstance(payload, dict):
        raise DemoIngestError("JSON payload is not an object.")
    if payload.get("schema_version") != SCHEMA_VERSION:
        raise DemoIngestError(
            f"Unsupported schema_version '{payload.get('schema_version')}'; expected {SCHEMA_VERSION}."
        )
    if not validate_match_payload(payload):
        raise DemoIngestError("JSON payload failed schema validation.")
    return payload


def _load_csv_payload(path: Path) -> dict[str, Any]:
    """Reconstruct a MatchPayloadDict from exports/match_ticks.csv."""
    projector = get_projector("de_mirage")
    frames_by_tick: dict[int, dict[str, Any]] = {}
    round_order: list[int] = []
    map_name = "de_mirage"
    try:
        with path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames is None:
                raise DemoIngestError("CSV file has no header row.")
            missing = [name for name in CSV_HEADER if name not in reader.fieldnames]
            if missing:
                raise DemoIngestError(
                    f"CSV is missing required columns: {', '.join(missing[:6])}"
                )
            for row in reader:
                tick = _safe_int(row.get("tick"), -1)
                if tick < 0:
                    continue
                frame = frames_by_tick.get(tick)
                if frame is None:
                    round_num = _safe_int(row.get("round_num"), 1)
                    frame = {
                        "tick": tick,
                        "round_num": round_num,
                        "time_remaining_sec": _safe_float(row.get("time_remaining_sec"), 0.0),
                        "bomb_state": _safe_str(row.get("bomb_state"), "carried"),
                        "t_score": _safe_int(row.get("t_score"), 0),
                        "ct_score": _safe_int(row.get("ct_score"), 0),
                        "players": [],
                        "active_utilities": [],
                        "combat_events": [],
                    }
                    frames_by_tick[tick] = frame
                    if round_num not in round_order:
                        round_order.append(round_num)
                if frame["bomb_state"] not in BOMB_STATES:
                    frame["bomb_state"] = "carried"
                inventory_raw = _safe_str(row.get("inventory"), "")
                frame["players"].append(
                    {
                        "steam_id": _safe_str(row.get("steam_id"), ""),
                        "name": _safe_str(row.get("name"), ""),
                        "side": "CT" if _safe_str(row.get("side"), "T").upper() == "CT" else "T",
                        "x": _safe_float(row.get("x"), 0.0),
                        "y": _safe_float(row.get("y"), 0.0),
                        "z": _safe_float(row.get("z"), 0.0),
                        "yaw": _safe_float(row.get("yaw"), 0.0),
                        "velocity": _safe_float(row.get("velocity"), 0.0),
                        "hp": _safe_int(row.get("hp"), 0),
                        "armor": _safe_int(row.get("armor"), 0),
                        "has_helmet": _safe_bool(row.get("has_helmet"), False),
                        "has_defuser": _safe_bool(row.get("has_defuser"), False),
                        "has_c4": _safe_bool(row.get("has_c4"), False),
                        "money": _safe_int(row.get("money"), 0),
                        "active_weapon": _safe_str(row.get("active_weapon"), ""),
                        "inventory": [part for part in inventory_raw.split("|") if part],
                        "flash_duration_left": _safe_float(
                            row.get("flash_duration_left"), 0.0
                        ),
                        "is_alive": _safe_bool(row.get("is_alive"), False),
                        "kills": _safe_int(row.get("kills"), 0),
                        "deaths": _safe_int(row.get("deaths"), 0),
                        "assists": _safe_int(row.get("assists"), 0),
                        "adr": _safe_float(row.get("adr"), 0.0),
                        "hs_pct": _safe_float(row.get("hs_pct"), 0.0),
                        "enemy_blind_sec_total": _safe_float(
                            row.get("enemy_blind_sec_total"), 0.0
                        ),
                        "friendly_flashes_total": _safe_int(
                            row.get("friendly_flashes_total"), 0
                        ),
                        "utility_dmg_total": _safe_int(
                            row.get("utility_dmg_total"), 0
                        ),
                        "node_id": _normalize_callout(
                            _safe_str(row.get("node_id"), "UNKNOWN")
                        )
                        or "UNKNOWN",
                    }
                )
    except DemoIngestError:
        raise
    except Exception as exc:
        raise DemoIngestError(f"Could not read CSV export: {exc}") from exc

    if not frames_by_tick:
        raise DemoIngestError("CSV export contained no frames.")

    sorted_ticks = _merge_sort_ints(frames_by_tick.keys())
    frames = [frames_by_tick[tick] for tick in sorted_ticks]
    round_snapshots: dict[int, int] = {}
    for index, frame in enumerate(frames):
        round_num = int(frame["round_num"])
        if round_num not in round_snapshots:
            round_snapshots[round_num] = index

    samples: dict[str, list[dict[str, Any]]] = {}
    for frame in frames:
        if int(frame["tick"]) % 64 != 0:
            continue
        for player in frame["players"]:
            steam_id = str(player["steam_id"])
            if not steam_id:
                continue
            if steam_id not in samples:
                samples[steam_id] = []
            px, py = projector.project(float(player["x"]), float(player["y"]))
            samples[steam_id].append(
                {
                    "px": round(px, 3),
                    "py": round(py, 3),
                    "side": player["side"],
                    "callout": player["node_id"],
                    "event": "presence",
                    "throw_px": 0.0,
                    "throw_py": 0.0,
                    "round_time_sec": float(frame["time_remaining_sec"]),
                }
            )

    rounds_history: list[dict[str, Any]] = []
    previous_t = 0
    previous_ct = 0
    for round_num in round_order:
        round_frames = [frame for frame in frames if int(frame["round_num"]) == round_num]
        if not round_frames:
            continue
        t_final = max(int(frame["t_score"]) for frame in round_frames)
        ct_final = max(int(frame["ct_score"]) for frame in round_frames)
        if t_final > previous_t:
            winner = "T"
        elif ct_final > previous_ct:
            winner = "CT"
        else:
            winner = "CT"
        rounds_history.append(
            {
                "round_num": int(round_num),
                "start_tick": int(round_frames[0]["tick"]),
                "end_tick": int(round_frames[-1]["tick"]),
                "freeze_end_tick": int(round_frames[0]["tick"]),
                "winner": winner,
                "reason": "Reconstructed from CSV export",
                "t_score": int(t_final),
                "ct_score": int(ct_final),
                "t_equip_value": 0,
                "ct_equip_value": 0,
                "t_loss_bonus": 0,
                "ct_loss_bonus": 0,
                "bomb_planted": any(
                    frame["bomb_state"] in ("planted", "defused", "exploded")
                    for frame in round_frames
                ),
                "first_blood": None,
            }
        )
        previous_t = t_final
        previous_ct = ct_final

    payload = {
        "schema_version": SCHEMA_VERSION,
        "map_name": map_name,
        "frames": frames,
        "sorted_ticks": sorted_ticks,
        "round_snapshots": round_snapshots,
        "rounds_history": rounds_history,
        "player_samples_by_id": samples,
    }
    if not validate_match_payload(payload):
        raise DemoIngestError("Reconstructed CSV payload failed schema validation.")
    return payload


def export_match_csv(
    payload: dict[str, Any],
    file_path: str | os.PathLike[str] | None = None,
) -> str:
    """Write exports/match_ticks.csv with one row per player per frame."""
    target = (
        Path(file_path)
        if file_path is not None
        else _EXPORT_DIR / "match_ticks.csv"
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    projector = get_projector(_safe_str(payload.get("map_name"), "de_mirage"))
    with target.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(CSV_HEADER)
        for frame in payload.get("frames", []):
            tick = int(frame.get("tick", 0))
            round_num = int(frame.get("round_num", 0))
            time_remaining = float(frame.get("time_remaining_sec", 0.0))
            bomb_state = str(frame.get("bomb_state", "carried"))
            t_score = int(frame.get("t_score", 0))
            ct_score = int(frame.get("ct_score", 0))
            for player in frame.get("players", []):
                world_x = _safe_float(player.get("x"), 0.0)
                world_y = _safe_float(player.get("y"), 0.0)
                px, py = projector.project(world_x, world_y)
                writer.writerow(
                    (
                        tick,
                        round_num,
                        f"{time_remaining:.2f}",
                        bomb_state,
                        t_score,
                        ct_score,
                        str(player.get("steam_id", "")),
                        str(player.get("name", "")),
                        str(player.get("side", "T")),
                        f"{world_x:.2f}",
                        f"{world_y:.2f}",
                        f"{_safe_float(player.get('z'), 0.0):.2f}",
                        f"{px:.2f}",
                        f"{py:.2f}",
                        f"{_safe_float(player.get('yaw'), 0.0):.2f}",
                        f"{_safe_float(player.get('velocity'), 0.0):.2f}",
                        int(_safe_int(player.get("hp"), 0)),
                        int(_safe_int(player.get("armor"), 0)),
                        int(1 if _safe_bool(player.get("has_helmet"), False) else 0),
                        int(1 if _safe_bool(player.get("has_defuser"), False) else 0),
                        int(1 if _safe_bool(player.get("has_c4"), False) else 0),
                        int(_safe_int(player.get("money"), 0)),
                        str(player.get("active_weapon", "")),
                        "|".join(str(item) for item in player.get("inventory", [])),
                        int(1 if _safe_bool(player.get("is_alive"), False) else 0),
                        f"{_safe_float(player.get('flash_duration_left'), 0.0):.2f}",
                        int(_safe_int(player.get("kills"), 0)),
                        int(_safe_int(player.get("deaths"), 0)),
                        int(_safe_int(player.get("assists"), 0)),
                        f"{_safe_float(player.get('adr'), 0.0):.2f}",
                        f"{_safe_float(player.get('hs_pct'), 0.0):.2f}",
                        f"{_safe_float(player.get('enemy_blind_sec_total'), 0.0):.2f}",
                        int(_safe_int(player.get("friendly_flashes_total"), 0)),
                        int(_safe_int(player.get("utility_dmg_total"), 0)),
                        str(player.get("node_id", "UNKNOWN")),
                    )
                )
    return str(target.resolve())


def export_match_meta(
    payload: dict[str, Any],
    file_path: str | os.PathLike[str] | None = None,
) -> str:
    """Write exports/match_meta.json with round history and payload summary."""
    target = (
        Path(file_path)
        if file_path is not None
        else _EXPORT_DIR / "match_meta.json"
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    frames = payload.get("frames", [])
    sorted_ticks = payload.get("sorted_ticks", [])
    raw_player_ids = list(
        {
            str(player.get("steam_id", ""))
            for frame in frames
            for player in frame.get("players", [])
            if player.get("steam_id")
        }
    )
    player_ids = _insertion_sort_strings(raw_player_ids)
    meta = {
        "schema_version": SCHEMA_VERSION,
        "map_name": str(payload.get("map_name", "")),
        "generated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "frame_count": len(frames),
        "round_count": len(payload.get("round_snapshots", {})),
        "tick_first": int(sorted_ticks[0]) if sorted_ticks else 0,
        "tick_last": int(sorted_ticks[-1]) if sorted_ticks else 0,
        "sorted_ticks_count": len(sorted_ticks),
        "round_snapshots": {
            str(key): int(value)
            for key, value in dict(payload.get("round_snapshots", {})).items()
        },
        "rounds_history": list(payload.get("rounds_history", [])),
        "player_ids": player_ids,
        "source": "builtin_demo",
    }
    with target.open("w", encoding="utf-8") as handle:
        json.dump(meta, handle, ensure_ascii=False, indent=2)
    return str(target.resolve())


def _ingest_file(
    file_path: str,
    progress: Callable[[int, str], None],
    is_cancelled: Callable[[], bool] | None = None,
) -> tuple[dict[str, Any], str]:
    """Ingest any supported file, returning (payload, source label)."""
    path = _validate_input_path(file_path)
    suffix = path.suffix.lower()
    if suffix == ".json":
        progress(40, "Reading JSON payload...")
        return _load_json_payload(path), "json"
    if suffix == ".csv":
        progress(40, "Reconstructing frames from CSV...")
        return _load_csv_payload(path), "csv"

    try:
        payload = _parse_demo_file(str(path), progress, is_cancelled=is_cancelled)
        return payload, "demoparser2"
    except _DemoIngestCancelled:
        raise
    except DemoIngestError:
        traceback.print_exc()
        raise
    except Exception as exc:
        traceback.print_exc()
        raise DemoIngestError(f"Real .dem parsing failed for {path.name}: {exc}") from exc


# ---------------------------------------------------------------------------
# Section 7: background QThread DemoLoadWorker and DemoIngestService
# ---------------------------------------------------------------------------


class WorkerSignals(QObject):
    """Qt signals exposed by DemoLoadWorker for compatibility."""

    sig_progress = Signal(int, str)
    sig_finished = Signal(object)
    sig_error = Signal(str)


def _multiprocess_parse_entry(file_path: str, out_pkl_path: str, send_conn: Any) -> None:
    """Top-level child-process entry point so demoparser2 Rust calls never hold the GUI GIL."""
    import pickle
    try:
        def _on_progress(percentage: int, message: str) -> None:
            with contextlib.suppress(Exception):
                send_conn.send(("progress", int(percentage), str(message)))

        payload, source = _ingest_file(file_path, _on_progress, is_cancelled=None)
        _on_progress(94, "Transferring parsed match data...")
        out_path = Path(out_pkl_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        frames = payload.get("frames", [])
        meta = {k: v for k, v in payload.items() if k != "frames"}
        chunk_size = 400
        num_chunks = (len(frames) + chunk_size - 1) // chunk_size if frames else 0
        with out_path.open("wb") as handle:
            pickle.dump((meta, str(source), num_chunks), handle, protocol=pickle.HIGHEST_PROTOCOL)
            for idx in range(0, len(frames), chunk_size):
                pickle.dump(frames[idx : idx + chunk_size], handle, protocol=pickle.HIGHEST_PROTOCOL)
        send_conn.send(("done", str(out_path), str(source)))
    except Exception as exc:
        with contextlib.suppress(Exception):
            send_conn.send(("error", f"{exc.__class__.__name__}: {exc}"))
    finally:
        with contextlib.suppress(Exception):
            send_conn.close()


class DemoLoadWorker(QThread):
    """Dedicated background QThread that supervises an isolated OS parser process."""

    sig_progress = Signal(int, str)
    sig_finished = Signal(object)
    sig_error = Signal(str)

    def __init__(
        self,
        file_path: str,
        service_ref: weakref.ReferenceType["DemoIngestService"] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._file_path = str(file_path)
        self._service_ref = service_ref
        self._cancelled = threading.Event()
        self.signals = self  # Backward-compatible attribute alias

    def cancel(self) -> None:
        """Request cooperative cancellation and suppress all future signals."""
        self._cancelled.set()

    def is_cancelled(self) -> bool:
        return self._cancelled.is_set()

    def _run_isolated_dem_parse(self) -> tuple[dict[str, Any], str]:
        """Run .dem parsing in a separate OS process so the main Qt GUI thread never loses the GIL."""
        import multiprocessing
        import pickle
        import uuid

        ctx = multiprocessing.get_context("spawn")
        recv_conn, send_conn = ctx.Pipe(duplex=False)
        tmp_pkl = _CACHE_DIR / f"_ipc_{uuid.uuid4().hex}.pkl"
        tmp_pkl.parent.mkdir(parents=True, exist_ok=True)

        proc = ctx.Process(
            target=_multiprocess_parse_entry,
            args=(self._file_path, str(tmp_pkl), send_conn),
            daemon=True,
        )
        proc.start()
        send_conn.close()

        done_info: tuple[str, str] | None = None
        err_msg: str | None = None
        try:
            while True:
                if self._cancelled.is_set():
                    with contextlib.suppress(Exception):
                        proc.terminate()
                        proc.join(timeout=1.5)
                    raise _DemoIngestCancelled()

                if recv_conn.poll(0.04):
                    try:
                        msg = recv_conn.recv()
                    except EOFError:
                        break
                    if isinstance(msg, tuple) and msg:
                        tag = msg[0]
                        if tag == "progress" and len(msg) >= 3:
                            if not self._cancelled.is_set():
                                self.sig_progress.emit(int(msg[1]), str(msg[2]))
                        elif tag == "done" and len(msg) >= 3:
                            done_info = (str(msg[1]), str(msg[2]))
                            break
                        elif tag == "error" and len(msg) >= 2:
                            err_msg = str(msg[1])
                            break
                elif not proc.is_alive():
                    break

            proc.join(timeout=2.0)
            if self._cancelled.is_set():
                raise _DemoIngestCancelled()
            if err_msg is not None:
                raise DemoIngestError(err_msg)
            if done_info is None or not Path(done_info[0]).is_file():
                raise DemoIngestError("Background demo parser exited before returning match data.")

            with Path(done_info[0]).open("rb") as handle:
                meta, source, num_chunks = pickle.load(handle)
                time.sleep(0.002)
                frames: list[dict[str, Any]] = []
                for c_idx in range(int(num_chunks)):
                    if self._cancelled.is_set():
                        raise _DemoIngestCancelled()
                    chunk = pickle.load(handle)
                    if isinstance(chunk, list):
                        frames.extend(chunk)
                    if c_idx % 4 == 0:
                        pct = 94 + int(5 * ((c_idx + 1) / max(1, int(num_chunks))))
                        self.sig_progress.emit(min(99, pct), f"Loading frames ({len(frames)})...")
                    time.sleep(0.002)  # Release GIL so GUI pumps at 60 FPS during deserialization
            payload = dict(meta)
            payload["frames"] = frames
            return payload, str(source)
        finally:
            with contextlib.suppress(Exception):
                recv_conn.close()
            if proc.is_alive():
                with contextlib.suppress(Exception):
                    proc.terminate()
            with contextlib.suppress(OSError):
                if tmp_pkl.is_file():
                    tmp_pkl.unlink()

    def run(self) -> None:
        """Execute 100% of parsing, grenade tracking, kill & stat aggregation off the GUI thread."""
        try:
            if self._cancelled.is_set():
                return
            service = self._service_ref() if self._service_ref is not None else None
            cache_key = ""
            if service is not None:
                try:
                    cache_key = service.cache_key_for(self._file_path)
                    cached = service.cached_payload_for_key(cache_key)
                except Exception:
                    cached = None
                if cached is not None:
                    if self._cancelled.is_set():
                        return
                    self.sig_progress.emit(100, "Loaded cached replay")
                    service.note_source("cache")
                    self.sig_finished.emit(cached)
                    return

            if self._file_path.lower().endswith(".dem"):
                payload, source = self._run_isolated_dem_parse()
            else:
                def on_progress(percentage: int, message: str) -> None:
                    if not self._cancelled.is_set():
                        self.sig_progress.emit(int(percentage), str(message))

                payload, source = _ingest_file(
                    self._file_path,
                    on_progress,
                    is_cancelled=self.is_cancelled,
                )

            if self._cancelled.is_set():
                return
            if service is not None and cache_key and self._file_path.lower().endswith(".dem"):
                with contextlib.suppress(Exception):
                    service.store_payload(payload, cache_key)
            if service is not None:
                service.note_source(source)
            self.sig_progress.emit(100, "Ready")
            self.sig_finished.emit(payload)
        except _DemoIngestCancelled:
            return
        except Exception as exc:
            traceback.print_exc()
            if self._cancelled.is_set():
                return
            message = _truncate_message(str(exc) or exc.__class__.__name__)
            self.sig_error.emit(f"Demo ingest failed: {message}")


DemoParseWorker = DemoLoadWorker


class DemoIngestService(QObject):
    """Owns background QThread demo ingestion, fast fingerprinting, and LRU cache."""

    sig_progress = Signal(int, str)
    sig_loaded = Signal(object)
    sig_failed = Signal(str)

    def __init__(
        self,
        parent: QObject | None = None,
        cache: LRUCache | None = None,
    ) -> None:
        super().__init__(parent)
        self._cache: LRUCache = cache if cache is not None else LRUCache()
        self._lock = threading.RLock()
        self._thread_pool = QThreadPool.globalInstance()
        self._active_workers: list[DemoLoadWorker] = []
        self._retired_workers: list[DemoLoadWorker] = []
        self._last_source: str = ""

    # -- cache -----------------------------------------------------------

    def cache_key_for(self, file_path: str | os.PathLike[str]) -> str:
        """Return fast SHA-256 fingerprint using metadata + head/tail chunks (zero full-file stall)."""
        path = Path(file_path).resolve()
        stat = path.stat()
        hasher = hashlib.sha256()
        hasher.update(f"{SCHEMA_VERSION}|v3_slots_kills|{stat.st_size}|{stat.st_mtime_ns}".encode("utf-8"))
        chunk_sz = 262144
        with path.open("rb") as handle:
            hasher.update(handle.read(chunk_sz))
            if stat.st_size > chunk_sz:
                handle.seek(max(0, stat.st_size - chunk_sz))
                hasher.update(handle.read(chunk_sz))
        return hasher.hexdigest()

    def cached_payload_for_key(self, cache_key: str) -> dict[str, Any] | None:
        """Return a cached payload by key, loading and validating from disk."""
        if not _CACHE_KEY_RE.match(str(cache_key)):
            return None
        with self._lock:
            memory_hit = self._cache.get(cache_key)
        if memory_hit is not None:
            return memory_hit

        cache_path = _CACHE_DIR / f"{cache_key}.json"
        if not cache_path.is_file():
            return None
        try:
            if time.time() - cache_path.stat().st_mtime > _CACHE_MAX_AGE_SEC:
                cache_path.unlink(missing_ok=True)
                return None
            with cache_path.open("r", encoding="utf-8") as handle:
                payload = json.load(handle)
            if not validate_match_payload(payload):
                cache_path.unlink(missing_ok=True)
                return None
        except Exception:
            with contextlib.suppress(OSError):
                cache_path.unlink(missing_ok=True)
            return None
        size_bytes = cache_path.stat().st_size
        with self._lock:
            evicted = self._cache.put(cache_key, payload, size_bytes)
        for evicted_key in evicted:
            self._delete_cache_file(evicted_key)
        return payload

    def cached_payload(self, file_path: str | os.PathLike[str]) -> dict[str, Any] | None:
        """Return a cached payload for ``file_path`` when the key is valid."""
        try:
            return self.cached_payload_for_key(self.cache_key_for(file_path))
        except Exception:
            return None

    def store_payload(self, payload: dict[str, Any], cache_key: str) -> bool:
        """Persist a payload in the LRU memory cache (and atomically to disk when compact)."""
        if not _CACHE_KEY_RE.match(str(cache_key)):
            return False
        frame_count = len(payload.get("frames", [])) if isinstance(payload, dict) else 0
        # For large full-match demos (>3000 frames), store in-memory LRU immediately without
        # blocking 15+ seconds serializing >100 MB of JSON to disk.
        if frame_count > 3000:
            est_bytes = frame_count * 4096
            with self._lock:
                self._cache.put(cache_key, payload, est_bytes)
            return True
        try:
            encoded = json.dumps(
                payload, ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")
        except Exception as exc:
            _warn(f"Payload is not JSON serializable: {exc}")
            return False
        budget = int(self._cache.max_memory_mb * 1024 * 1024)
        if len(encoded) > budget:
            _warn(
                f"Payload is {len(encoded) / (1024 * 1024):.1f} MB, above the cache budget; not cached."
            )
            return False
        try:
            _CACHE_DIR.mkdir(parents=True, exist_ok=True)
            cache_path = _CACHE_DIR / f"{cache_key}.json"
            temp_path = _CACHE_DIR / f"{cache_key}.json.tmp"
            temp_path.write_bytes(encoded)
            os.replace(temp_path, cache_path)
        except OSError as exc:
            _warn(f"Could not write demo cache: {exc}")
            return False
        with self._lock:
            evicted = self._cache.put(cache_key, payload, len(encoded))
        for evicted_key in evicted:
            self._delete_cache_file(evicted_key)
        return True

    def _delete_cache_file(self, cache_key: str) -> None:
        """Delete a disk cache entry, guarding against path traversal."""
        if not _CACHE_KEY_RE.match(str(cache_key)):
            return
        target = (_CACHE_DIR / f"{cache_key}.json").resolve()
        try:
            if target.parent != _CACHE_DIR.resolve():
                return
            target.unlink(missing_ok=True)
        except OSError:
            return

    def purge_disk_cache(self) -> int:
        """Delete every cache JSON file and clear the LRU memory cache."""
        removed = 0
        with contextlib.suppress(OSError):
            if _CACHE_DIR.is_dir():
                for entry in _CACHE_DIR.iterdir():
                    if entry.is_file() and entry.suffix in {".json", ".tmp"}:
                        try:
                            entry.unlink()
                            removed += 1
                        except OSError:
                            continue
        with self._lock:
            self._cache.clear()
        return removed

    def cache_stats(self) -> dict[str, Any]:
        """Return LRU capacity, entry count and tracked bytes."""
        with self._lock:
            return {
                "capacity": self._cache.max_capacity,
                "size": self._cache.size(),
                "total_bytes": self._cache.total_bytes(),
                "max_memory_mb": self._cache.max_memory_mb,
            }

    # -- ingestion -------------------------------------------------------

    def note_source(self, source: str) -> None:
        """Record the provenance of the last successfully ingested payload."""
        self._last_source = str(source)

    def cancel_active_workers(self) -> None:
        """Cancel and detach all running QThread workers so stale loads never emit."""
        with self._lock:
            workers = list(self._active_workers)
            self._active_workers.clear()
        for worker in workers:
            worker.cancel()
            with contextlib.suppress(Exception):
                worker.sig_progress.disconnect(self._on_worker_progress)
            with contextlib.suppress(Exception):
                worker.sig_finished.disconnect(self._on_worker_finished)
            with contextlib.suppress(Exception):
                worker.sig_error.disconnect(self._on_worker_error)
            # Keep thread object referenced until finished so Qt never aborts a running QThread
            with self._lock:
                self._retired_workers.append(worker)
            worker.finished.connect(lambda w=worker: self._cleanup_retired_worker(w))

    def _cleanup_retired_worker(self, worker: DemoLoadWorker) -> None:
        with self._lock:
            if worker in self._retired_workers:
                self._retired_workers.remove(worker)
        with contextlib.suppress(Exception):
            worker.deleteLater()

    def is_loading(self) -> bool:
        with self._lock:
            return len(self._active_workers) > 0

    def start_ingest(self, file_path: str) -> None:
        """Start a true non-blocking background QThread ingest."""
        try:
            path = _validate_input_path(file_path)
        except DemoIngestError as exc:
            self._fail(str(exc))
            return
        absolute = str(path)
        with self._lock:
            for worker in self._active_workers:
                if worker._file_path == absolute and not worker.is_cancelled():
                    _warn(f"Ingest already running for {path.name}.")
                    return
        worker = DemoLoadWorker(absolute, weakref.ref(self))
        worker.sig_progress.connect(self._on_worker_progress, Qt.ConnectionType.QueuedConnection)
        worker.sig_finished.connect(self._on_worker_finished, Qt.ConnectionType.QueuedConnection)
        worker.sig_error.connect(self._on_worker_error, Qt.ConnectionType.QueuedConnection)
        worker.finished.connect(lambda w=worker: self._cleanup_retired_worker(w))
        with self._lock:
            self._active_workers.append(worker)
        worker.start()

    def load_demo_sync(self, file_path: str) -> dict[str, Any] | None:
        """Synchronously ingest a file and emit sig_demo_loaded; never raises."""
        try:
            path = _validate_input_path(file_path)
        except DemoIngestError as exc:
            self._fail(str(exc))
            return None

        suffix = path.suffix.lower()
        cache_key = ""
        if suffix == ".dem":
            try:
                cache_key = self.cache_key_for(path)
                cached = self.cached_payload_for_key(cache_key)
            except Exception:
                cached = None
            if cached is not None:
                self._finish_payload(cached, "cache")
                return cached

        try:
            payload, source = _ingest_file(
                str(path),
                lambda percentage, message: self.sig_progress.emit(
                    int(percentage), str(message)
                ),
            )
        except DemoIngestError as exc:
            self._fail(str(exc))
            return None
        except Exception as exc:
            self._fail(f"Demo ingest failed: {exc}")
            return None

        if cache_key and suffix == ".dem":
            self.store_payload(payload, cache_key)
        self._finish_payload(payload, source)
        return payload

    def load_builtin_demo(self, round_count: int = 24) -> dict[str, Any]:
        """Generate, emit and return the deterministic built-in demo."""
        payload = generate_builtin_match(round_count=int(round_count))
        self._finish_payload(payload, "builtin_demo")
        return payload

    # -- internal completion ---------------------------------------------

    def _finish_payload(self, payload: dict[str, Any], source: str) -> None:
        """Broadcast a successful payload on both service and global buses."""
        self._last_source = str(source)
        frame_count = len(payload.get("frames", []))
        self.sig_progress.emit(100, f"Loaded {frame_count} frames from {source}")
        self.sig_loaded.emit(payload)
        try:
            EventBus.instance().sig_demo_loaded.emit(payload)
        except Exception as exc:
            _warn(f"Could not broadcast demo payload: {exc}")

    def _fail(self, message: str) -> None:
        """Emit an ERROR toast and the failure signal."""
        _error(message)
        self.sig_failed.emit(str(message))

    @Slot(int, str)
    def _on_worker_progress(self, percentage: int, message: str) -> None:
        """Forward worker progress to UI listeners unless cancelled."""
        sender = self.sender()
        if isinstance(sender, DemoLoadWorker) and sender.is_cancelled():
            return
        self.sig_progress.emit(int(percentage), str(message))

    @Slot(object)
    def _on_worker_finished(self, payload: dict) -> None:
        """Handle worker success: drop the reference and broadcast unless cancelled."""
        sender = self.sender()
        if isinstance(sender, DemoLoadWorker) and sender.is_cancelled():
            return
        self._drop_sender_worker()
        if isinstance(payload, dict):
            self._finish_payload(payload, self._last_source or "worker")

    @Slot(str)
    def _on_worker_error(self, message: str) -> None:
        """Handle worker failure without raising into the Qt event loop."""
        sender = self.sender()
        if isinstance(sender, DemoLoadWorker) and sender.is_cancelled():
            return
        self._drop_sender_worker()
        self._fail(str(message))

    def _drop_sender_worker(self) -> None:
        """Remove the worker whose signals emitted the current slot."""
        sender = self.sender()
        with self._lock:
            for worker in list(self._active_workers):
                if sender is not None and (worker is sender or worker.signals is sender):
                    self._active_workers.remove(worker)
                    return
            if self._active_workers:
                self._active_workers.pop(0)


# ---------------------------------------------------------------------------
# Section 8: standalone verification harness
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import tempfile

    from PySide6.QtWidgets import QApplication

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    _app = QApplication.instance() or QApplication(sys.argv)
    _failures: list[str] = []

    def check(condition: bool, label: str) -> None:
        """Assert a verification condition and print a compact result line."""
        if bool(condition):
            print(f"[PASS] {label}")
            return
        _failures.append(label)
        print(f"[FAIL] {label}")

    print("[INFO] CS2 StratLab Phase 1 verification started")

    # -- ActionStack -----------------------------------------------------
    stack = ActionStack()
    for value in range(1000):
        stack.push(value)
    check(stack.size() == 1000, "ActionStack push size")
    check(stack.peek() == 999, "ActionStack peek top")
    popped: list[int] = []
    while not stack.is_empty():
        item = stack.pop()
        if item is not None:
            popped.append(int(item))
    check(popped == list(range(999, -1, -1)), "ActionStack LIFO order")
    check(stack.pop() is None and stack.is_empty(), "ActionStack pop on empty")
    check(stack.size() == 0 and stack.to_list() == [], "ActionStack reset state")

    capped_stack = ActionStack(max_size=3)
    for value in range(5):
        capped_stack.push(value)
    check(capped_stack.to_list() == [4, 3, 2], "ActionStack capped drop-oldest")
    capped_stack.clear()
    check(capped_stack.is_empty() and capped_stack.size() == 0, "ActionStack clear")

    # -- TaskQueue -------------------------------------------------------
    queue = TaskQueue()
    for value in range(1000):
        queue.enqueue(value)
    check(queue.size() == 1000 and queue.peek() == 0, "TaskQueue enqueue and peek")
    drained: list[int] = []
    while not queue.is_empty():
        item = queue.dequeue()
        if item is not None:
            drained.append(int(item))
    check(drained == list(range(1000)), "TaskQueue FIFO order")
    check(queue.dequeue() is None, "TaskQueue dequeue on empty")
    check(queue._head is None and queue._tail is None, "TaskQueue pointers reset")

    bounded_queue = TaskQueue(max_items=5)
    for value in range(10):
        bounded_queue.enqueue(value)
    check(bounded_queue.to_list() == [5, 6, 7, 8, 9], "TaskQueue drop-oldest cap")
    check(len(list(bounded_queue)) == 5, "TaskQueue iteration snapshot")

    # -- LRUCache --------------------------------------------------------
    lru = LRUCache(max_capacity=12)
    evicted_all: list[str] = []
    for index in range(15):
        evicted_all.extend(lru.put(f"k{index}", index))
    check(lru.size() == 12, "LRUCache capacity enforced")
    check(evicted_all == ["k0", "k1", "k2"], "LRUCache eviction order")
    check(lru.get("k3") == 3, "LRUCache get returns value")
    check(lru.keys()[0] == "k3", "LRUCache get promotes MRU")
    check(lru.remove("missing") is False, "LRUCache remove unknown key")
    check(lru.remove("k3") is True and lru.size() == 11, "LRUCache remove known key")

    byte_lru = LRUCache(max_capacity=12, max_memory_mb=0.001)
    byte_lru.put("a", "a", 600)
    byte_lru.put("b", "b", 600)
    check("a" not in byte_lru and "b" in byte_lru, "LRUCache byte budget eviction")
    oversized_lru = LRUCache(max_capacity=12, max_memory_mb=0.001)
    oversized_lru.put("big", "x", 5000)
    check(
        oversized_lru.size() == 1 and oversized_lru.total_bytes() == 5000,
        "LRUCache keeps single oversized item",
    )

    # -- projection and callouts ----------------------------------------
    projector = get_projector("de_mirage")
    projected = projector.project(0.0, 0.0)
    check(
        abs(projected[0] - 646.0) < 0.01 and abs(projected[1] - 342.6) < 0.01,
        "RadarProjector de_mirage calibration",
    )
    clamped = projector.project(-99999.0, -99999.0)
    check(clamped == (0.0, 1023.999), "RadarProjector border clamp")

    resolver = get_callout_resolver("de_mirage")
    check(
        resolver.resolve("de_mirage", -540.0, -1820.0) == "A_SITE",
        "CalloutResolver A_SITE nearest node",
    )
    check(
        resolver.resolve("de_anubis", 12000.0, 12000.0) == "Q1_NORTH_EAST",
        "CalloutResolver quadrant fallback",
    )

    # -- deterministic generator ----------------------------------------
    payload_first = generate_builtin_match(round_count=2, tick_step=32)
    payload_second = generate_builtin_match(round_count=2, tick_step=32)
    digest_first = hashlib.sha256(
        json.dumps(payload_first, sort_keys=True).encode("utf-8")
    ).hexdigest()
    digest_second = hashlib.sha256(
        json.dumps(payload_second, sort_keys=True).encode("utf-8")
    ).hexdigest()
    check(digest_first == digest_second, "Builtin demo deterministic payload")
    check(validate_match_payload(payload_first), "Builtin demo schema validation")

    ticks = payload_first["sorted_ticks"]
    frame_ticks = [int(frame["tick"]) for frame in payload_first["frames"]]
    check(ticks == frame_ticks, "sorted_ticks matches frame ticks")
    check(
        all(ticks[index] < ticks[index + 1] for index in range(len(ticks) - 1)),
        "sorted_ticks strictly ascending",
    )
    check(
        all(0 <= index < len(payload_first["frames"]) for index in payload_first["round_snapshots"].values()),
        "round_snapshots index bounds",
    )
    check(len(payload_first["round_snapshots"]) == 2, "round_snapshots round count")

    sample_ok = True
    sample_count = 0
    for steam_id, entries in payload_first["player_samples_by_id"].items():
        if not entries:
            sample_ok = False
        for entry in entries:
            sample_count += 1
            if set(entry.keys()) != set(SAMPLE_REQUIRED_KEYS):
                sample_ok = False
            if not (0.0 <= float(entry["px"]) <= 1030.0):
                sample_ok = False
            if not (0.0 <= float(entry["py"]) <= 1030.0):
                sample_ok = False
    check(sample_ok, "player_samples contract and bounds")
    check(sample_count > 0, "player_samples non-empty")

    player_keys = set(PAYLOAD_REQUIRED_KEYS)
    first_frame = payload_first["frames"][0]
    check(player_keys == set(payload_first.keys()), "payload key set exact")
    check(
        set(PLAYER_REQUIRED_KEYS) == set(first_frame["players"][0].keys()),
        "player key set exact",
    )

    # -- exports and round-trip -----------------------------------------
    with tempfile.TemporaryDirectory() as temp_dir_name:
        temp_dir = Path(temp_dir_name)
        csv_path = export_match_csv(payload_first, temp_dir / "match_ticks.csv")
        meta_path = export_match_meta(payload_first, temp_dir / "match_meta.json")
        check(Path(csv_path).is_file() and Path(meta_path).is_file(), "CSV and meta export")

        with Path(csv_path).open("r", encoding="utf-8", newline="") as handle:
            header = next(csv.reader(handle))
        check(tuple(header) == CSV_HEADER, "CSV header exact")

        csv_payload = _load_csv_payload(Path(csv_path))
        check(
            len(csv_payload["frames"]) == len(payload_first["frames"]),
            "CSV round-trip frame count",
        )
        check(
            csv_payload["sorted_ticks"] == payload_first["sorted_ticks"],
            "CSV round-trip tick range",
        )

        json_path = temp_dir / "payload.json"
        with json_path.open("w", encoding="utf-8") as handle:
            json.dump(payload_first, handle)
        json_payload = _load_json_payload(json_path)
        check(json_payload["sorted_ticks"] == payload_first["sorted_ticks"], "JSON round-trip")

        # -- worker ------------------------------------------------------
        finished_payloads: list[dict[str, Any]] = []
        worker_errors: list[str] = []
        worker = DemoParseWorker(str(json_path))
        worker.signals.sig_finished.connect(
            lambda payload: finished_payloads.append(payload)
        )
        worker.signals.sig_error.connect(lambda message: worker_errors.append(message))
        worker.run()
        check(
            len(finished_payloads) == 1 and not worker_errors,
            "DemoParseWorker finished signal",
        )

        # -- service, toasts, cache -------------------------------------
        toasts: list[tuple[str, str]] = []
        EventBus.instance().sig_toast_message.connect(
            lambda level, message: toasts.append((str(level), str(message)))
        )
        service = DemoIngestService(cache=LRUCache(max_capacity=4, max_memory_mb=256.0))
        loaded_payloads: list[dict[str, Any]] = []
        service.sig_loaded.connect(lambda payload: loaded_payloads.append(payload))

        missing_result = service.load_demo_sync(str(temp_dir / "missing.dem"))
        check(missing_result is None, "Missing file returns None")
        check(any(level == "ERROR" for level, _message in toasts), "Missing file error toast")

        text_path = temp_dir / "notes.txt"
        text_path.write_text("not a demo", encoding="utf-8")
        check(service.load_demo_sync(str(text_path)) is None, "Unsupported extension rejected")

        empty_path = temp_dir / "empty.dem"
        empty_path.write_bytes(b"")
        check(service.load_demo_sync(str(empty_path)) is None, "Empty file rejected")

        loaded = service.load_demo_sync(str(json_path))
        check(loaded is not None and len(loaded_payloads) == 1, "Service emits sig_loaded")

        cache_key = service.cache_key_for(json_path)
        check(len(cache_key) == 64, "Cache key is 64 hex characters")

        original_cache_dir = _CACHE_DIR
        _CACHE_DIR = temp_dir / "cache"
        try:
            check(service.store_payload(payload_first, cache_key), "Cache payload stored")
            check(
                (_CACHE_DIR / f"{cache_key}.json").is_file(),
                "Cache file exists on disk",
            )
            cached = service.cached_payload_for_key(cache_key)
            check(
                cached is not None
                and cached["sorted_ticks"] == payload_first["sorted_ticks"],
                "Cache payload loads and validates",
            )
            check(service.cache_stats()["size"] >= 1, "Cache stats size")
            check(service.purge_disk_cache() >= 1, "Cache purge removes files")
        finally:
            _CACHE_DIR = original_cache_dir

    # -- forbidden construct scan ---------------------------------------
    source_text = _THIS_FILE.read_text(encoding="utf-8")
    forbidden_tokens = [
        "de" + "que(",
        "functools.lru_" + "cache",
        "Ordered" + "Dict",
        "import " + "heapq",
    ]
    check(
        all(token not in source_text for token in forbidden_tokens),
        "No forbidden stdlib structures",
    )

    # -- merge sort ------------------------------------------------------
    unsorted_values = [7, 3, 9, 3, 1, 1, 0, 5]
    check(_merge_sort_ints(unsorted_values) == [0, 1, 3, 5, 7, 9], "Merge sort unique ascending")

    _app.processEvents()
    if _failures:
        print(f"[FAIL] {len(_failures)} verification checks failed")
        for label in _failures:
            print(f"[FAIL] {label}")
        raise SystemExit(1)
    print(
        f"[INFO] frames={len(payload_first['frames'])} ticks={len(payload_first['sorted_ticks'])} "
        f"rounds={len(payload_first['round_snapshots'])} samples={sample_count}"
    )
    print("BERO PHASE 1 VERIFIED SUCCESSFULLY")

