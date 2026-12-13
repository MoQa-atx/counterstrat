"""Global thread-safe Singleton Qt Signal Bus for CS2 StratLab.

Decouples all render layers, analytical engines, and UI panels via strictly
typed Qt signals so modules can be added, disabled, or replaced independently.
"""

from __future__ import annotations

import threading
from typing import ClassVar

from PySide6.QtCore import QObject, Signal


_VALID_TOAST_LEVELS: frozenset[str] = frozenset({"INFO", "WARNING", "ERROR"})


class EventBus(QObject):
    """Thread-safe Singleton Qt signal dispatcher shared across all modules."""

    _instance: ClassVar[EventBus | None] = None
    _lock: ClassVar[threading.RLock] = threading.RLock()

    # Shared inter-module signals (immutable contract across LEAD, BERO, ZOULLES)
    sig_demo_loaded = Signal(object)              # MatchPayloadDict (object avoids QVariantMap deep-copy stall)
    sig_tick_changed = Signal(dict)               # TickFrameDict
    sig_round_changed = Signal(int)               # round_num (1-24)
    sig_player_pinned = Signal(dict)              # player_dict
    sig_player_unpinned = Signal()                # clears pinned state
    sig_sound_radius_toggled = Signal(str, bool)  # steam_id or "ALL", enabled
    sig_heatmap_requested = Signal(str, str)      # steam_id, mode
    sig_ai_analysis_requested = Signal()          # triggers Macro AI Coach
    sig_debug_graph_toggled = Signal(bool)        # toggles Graph X-Ray overlay
    sig_tactic_mode_toggled = Signal(bool)        # switches Replay <-> Tactic Board
    sig_tactic_phase_frame = Signal(dict)         # interpolated 60Hz tactic frame
    sig_toast_message = Signal(str, str)          # level ("INFO"|"WARNING"|"ERROR"), message

    def __new__(cls) -> EventBus:
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    instance = super().__new__(cls)
                    instance._initialized = False
                    cls._instance = instance
        return cls._instance

    def __init__(self) -> None:
        if getattr(self, "_initialized", False):
            return
        with self._lock:
            if getattr(self, "_initialized", False):
                return
            super().__init__()
            self._initialized = True

    @classmethod
    def instance(cls) -> EventBus:
        """Return the lazily initialized thread-safe Singleton EventBus."""
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls()
        assert cls._instance is not None
        return cls._instance

    @classmethod
    def reset_instance(cls) -> None:
        """Reset the Singleton instance for isolated unit testing."""
        with cls._lock:
            cls._instance = None

    def emit_toast(self, level: str, message: str) -> None:
        """Normalize toast severity level and broadcast via sig_toast_message."""
        normalized = level.strip().upper() if isinstance(level, str) else "INFO"
        if normalized not in _VALID_TOAST_LEVELS:
            normalized = "INFO"
        self.sig_toast_message.emit(normalized, str(message))
