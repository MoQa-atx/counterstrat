"""CS2 StratLab Phase 2: BERO command bar, inspector, timeline and HUD panels.

This module is the presentation layer delivered by BERO. Every widget is a
self-contained QWidget that talks to the shared EventBus, so the LEAD shell can
mount it with a single constructor call and never has to re-implement internal
state handling.

Design notes:
    * No icon fonts, image assets or emoji. Any visual marker is drawn from
      plain text or geometry at runtime.
    * Widgets never reach into the shell's private widgets. They call the public
      window behaviours when present and otherwise degrade into a standalone
      panel driven purely by EventBus signals.
    * EventBus subscriptions use weak forwarders, so a destroyed panel can never
      receive a queued signal from a previous window.
"""

from __future__ import annotations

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

from PySide6.QtCore import QEvent, QObject, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QBrush, QColor, QFont  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QAbstractItemView,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSlider,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.event_bus import EventBus  # noqa: E402
from core.io_and_structures import TaskQueue  # noqa: E402

# ---------------------------------------------------------------------------
# Palette and typography
# ---------------------------------------------------------------------------

COLOR_BG: str = "#0D1117"
COLOR_PANEL: str = "#161B22"
COLOR_SURFACE: str = "#0D1117"
COLOR_BORDER: str = "#21262D"
COLOR_TEXT: str = "#E6EDF3"
COLOR_MUTED: str = "#8B949E"
COLOR_CYAN: str = "#00E5FF"
COLOR_AMBER: str = "#FFB300"
COLOR_GREEN: str = "#00E676"
COLOR_RED: str = "#FF1744"
COLOR_T_SIDE: str = "#FFB300"
COLOR_CT_SIDE: str = "#00E5FF"

TOAST_VISIBLE_MS: int = 3500
TOAST_DEDUPE_SEC: float = 1.5
TOAST_MAX_CHARS: int = 240
KILLFEED_MAX_ROWS: int = 8
SCOREBOARD_COLUMNS: tuple[str, ...] = (
    "PLAYER",
    "SIDE",
    "K",
    "D",
    "A",
    "ADR",
    "HS%",
    "HP",
)


def _mono(size: int, bold: bool = False) -> QFont:
    """Return the monospace UI font used across every panel."""
    weight = QFont.Weight.Bold if bold else QFont.Weight.Normal
    return QFont("Consolas", size, weight)


def _make_label(text: str, color: str, size: int, bold: bool = False) -> QLabel:
    """Create a transparent monospace label with a fixed colour."""
    label = QLabel(text)
    label.setFont(_mono(size, bold))
    label.setStyleSheet(f"color: {color}; background: transparent; border: none;")
    return label


def _make_button(text: str, checkable: bool = False, accent: bool = False) -> QPushButton:
    """Create a compact command button styled like the LEAD shell."""
    button = QPushButton(text)
    button.setFont(_mono(9, True))
    if checkable:
        button.setCheckable(True)
    if accent:
        button.setObjectName("AccentT")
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
    """Subscribe a widget to a signal through a weak forwarder.

    Qt keeps Python callbacks alive for the lifetime of the connection, so a
    bound method would pin the widget in memory. Forwarding through a weak
    reference keeps the connection harmless after the widget is destroyed.
    """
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


def _binary_search_index(values: Sequence[int], target: int) -> int:
    """Return the index of the frame tick closest to ``target``."""
    if not values:
        return 0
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


def _ordered_players(players: Iterable[Any]) -> list[dict[str, Any]]:
    """Return T-then-CT players ordered by name via stable insertion sort."""
    rows = [dict(player) for player in players if isinstance(player, dict)]
    for index in range(1, len(rows)):
        current = rows[index]
        current_key = (_side_rank(current.get("side", "T")), _as_text(current.get("name")).lower())
        cursor = index - 1
        while cursor >= 0:
            other = rows[cursor]
            other_key = (_side_rank(other.get("side", "T")), _as_text(other.get("name")).lower())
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


# ---------------------------------------------------------------------------
# Top command bar
# ---------------------------------------------------------------------------


class TopCommandBar(QFrame):
    """Command strip with demo loading, coach tools and map overlay toggles.

    The bar owns its own buttons and keeps their checked state in sync through
    EventBus, so it behaves identically whether or not the shell exposes its
    fallback widgets.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TopBar")
        self.setFixedHeight(48)
        self._bus = EventBus.instance()
        self._window = parent
        self._build_ui()
        self._wire_actions()
        self._wire_state_signals()
        self.refresh_module_badge()

    # -- construction ----------------------------------------------------

    def _build_ui(self) -> None:
        """Assemble the brand, action buttons and live-module badge."""
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 6, 12, 6)
        layout.setSpacing(8)

        brand = _make_label("CS2 STRATLAB", COLOR_CYAN, 11, True)
        brand.setContentsMargins(0, 0, 8, 0)
        layout.addWidget(brand)

        self.btn_open_demo = _make_button("Open .dem")
        self.btn_load_sim = _make_button("Load Mirage Sim")
        self.btn_ai_coach = _make_button("AI Coach", accent=True)
        self.btn_scan_mistakes = _make_button("Scan Mistakes")
        self.btn_sound_radius = _make_button("Sound Radius", checkable=True)
        self.btn_heatmap = _make_button("Heatmap", checkable=True)
        self.btn_graph_xray = _make_button("Graph X-Ray", checkable=True)
        self.btn_tactic_mode = _make_button("Tactic Mode", checkable=True)

        for button in self.action_buttons():
            layout.addWidget(button)

        layout.addStretch(1)

        self.lbl_module_badge = QLabel("Modules: --/-- Live")
        self.lbl_module_badge.setFont(_mono(9, True))
        self.lbl_module_badge.setStyleSheet(
            "background-color: #112A36; color: #00E5FF; border: 1px solid #00E5FF; "
            "border-radius: 5px; padding: 4px 8px;"
        )
        layout.addWidget(self.lbl_module_badge)

    def action_buttons(self) -> list[QPushButton]:
        """Return every command button in display order."""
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

    # -- action wiring ---------------------------------------------------

    def _wire_actions(self) -> None:
        """Route each button to the matching window behaviour."""
        self.btn_open_demo.clicked.connect(self._open_demo)
        self.btn_load_sim.clicked.connect(self._load_simulation)
        self.btn_ai_coach.clicked.connect(self._request_ai_analysis)
        self.btn_scan_mistakes.clicked.connect(self._scan_mistakes)
        self.btn_sound_radius.clicked.connect(self._toggle_sound_radius)
        self.btn_heatmap.clicked.connect(self._toggle_heatmap)
        self.btn_graph_xray.clicked.connect(self._toggle_graph_xray)
        self.btn_tactic_mode.clicked.connect(self._toggle_tactic_mode)

    def _open_demo(self) -> None:
        """Open the shell's demo file dialog."""
        _call_parent(self._window, "_on_open_demo_clicked")

    def _load_simulation(self) -> None:
        """Load the LEAD built-in simulation, or request a BERO demo fallback."""
        if not _call_parent(self._window, "_load_mirage_simulation"):
            self._bus.emit_toast("INFO", "No simulation loader is attached to this window.")

    def _request_ai_analysis(self) -> None:
        """Ask the macro AI coach to analyse the active tick."""
        self._bus.sig_ai_analysis_requested.emit()

    def _scan_mistakes(self) -> None:
        """Run the smart mistake scanner through the shell."""
        _call_parent(self._window, "_run_mistake_scan")

    def _toggle_sound_radius(self) -> None:
        """Toggle global sound rings, falling back to a direct bus request."""
        if not _call_parent(self._window, "_toggle_global_sound_radius"):
            self._bus.sig_sound_radius_toggled.emit(
                "ALL", self.btn_sound_radius.isChecked()
            )

    def _toggle_heatmap(self) -> None:
        """Toggle the team presence heatmap through the shell."""
        if not _call_parent(self._window, "_toggle_heatmap_quick"):
            mode = "T_PRESENCE" if self.btn_heatmap.isChecked() else "CLEAR"
            self._bus.sig_heatmap_requested.emit("ALL", mode)

    def _toggle_graph_xray(self) -> None:
        """Toggle the debug graph X-Ray overlay."""
        if not _call_parent(self._window, "_toggle_debug_graph"):
            self._bus.sig_debug_graph_toggled.emit(self.btn_graph_xray.isChecked())

    def _toggle_tactic_mode(self) -> None:
        """Toggle the phased tactic board mode."""
        if not _call_parent(self._window, "_toggle_tactic_mode"):
            self._bus.sig_tactic_mode_toggled.emit(self.btn_tactic_mode.isChecked())

    # -- state synchronisation -------------------------------------------

    def _wire_state_signals(self) -> None:
        """Mirror overlay states emitted anywhere in the application."""
        _connect(self._bus.sig_sound_radius_toggled, self, TopCommandBar._on_sound_state)
        _connect(self._bus.sig_heatmap_requested, self, TopCommandBar._on_heatmap_state)
        _connect(self._bus.sig_debug_graph_toggled, self, TopCommandBar._on_graph_state)
        _connect(self._bus.sig_tactic_mode_toggled, self, TopCommandBar._on_tactic_state)

    def _on_sound_state(self, target_id: str, enabled: bool) -> None:
        """Reflect global sound-ring state without echoing a click."""
        if _as_text(target_id).upper() == "ALL":
            self.btn_sound_radius.setChecked(bool(enabled))

    def _on_heatmap_state(self, steam_id: str, mode: str) -> None:
        """Reflect whether any heatmap layer is currently visible."""
        self.btn_heatmap.setChecked(_as_text(mode).upper() != "CLEAR")

    def _on_graph_state(self, enabled: bool) -> None:
        """Reflect the debug graph overlay state."""
        self.btn_graph_xray.setChecked(bool(enabled))

    def _on_tactic_state(self, enabled: bool) -> None:
        """Reflect the tactic board state."""
        self.btn_tactic_mode.setChecked(bool(enabled))

    # -- module badge ----------------------------------------------------

    def refresh_module_badge(self) -> None:
        """Recompute the live module counter from the shell bridge."""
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
        """Return the badge caption for verification and tooling."""
        return self.lbl_module_badge.text()

    def showEvent(self, event: Any) -> None:
        """Refresh the module counter whenever the bar becomes visible."""
        super().showEvent(event)
        self.refresh_module_badge()


# ---------------------------------------------------------------------------
# Pin inspector drawer
# ---------------------------------------------------------------------------


class PinInspectorDrawer(QWidget):
    """Right-drawer inspector for the currently pinned player.

    The drawer maintains its own pinned snapshot, refreshed from every tick and
    from explicit pin/unpin events, so it works even when the shell's fallback
    inspector widgets are absent.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._bus = EventBus.instance()
        self._pinned: dict[str, Any] | None = None
        self._sound_ids: set[str] = set()
        self._build_ui()
        self._wire_bus()
        self._render()

    # -- construction ----------------------------------------------------

    def _build_ui(self) -> None:
        """Assemble header, telemetry block, actions and heatmap controls."""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        self.lbl_header = _make_label("NO PLAYER PINNED", COLOR_CYAN, 11, True)
        layout.addWidget(self.lbl_header)

        self.lbl_hint = _make_label(
            "Left-click any alive player on the map to inspect telemetry.",
            COLOR_MUTED,
            9,
        )
        self.lbl_hint.setWordWrap(True)
        layout.addWidget(self.lbl_hint)

        self.lbl_stats = QLabel("")
        self.lbl_stats.setFont(_mono(10))
        self.lbl_stats.setWordWrap(True)
        self.lbl_stats.setStyleSheet(
            "background-color: #0D1117; border: 1px solid #21262D; "
            "border-radius: 6px; padding: 10px; color: #E6EDF3;"
        )
        self.lbl_stats.setMinimumHeight(150)
        self.lbl_stats.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.lbl_stats)

        action_row = QHBoxLayout()
        self.btn_player_sound = _make_button("Player Sound Ring", checkable=True)
        self.btn_player_sound.clicked.connect(self._toggle_pinned_sound)
        self.btn_unpin = _make_button("Unpin")
        self.btn_unpin.clicked.connect(self._unpin)
        action_row.addWidget(self.btn_player_sound)
        action_row.addWidget(self.btn_unpin)
        layout.addLayout(action_row)

        heatmap_title = _make_label("PERSONAL HEATMAP MODES", COLOR_MUTED, 9, True)
        heatmap_title.setContentsMargins(0, 6, 0, 0)
        layout.addWidget(heatmap_title)

        first_row = QHBoxLayout()
        second_row = QHBoxLayout()
        for mode, row in (
            ("T_PRESENCE", first_row),
            ("CT_PRESENCE", first_row),
            ("COMBAT", second_row),
            ("CLEAR", second_row),
        ):
            button = _make_button(mode)
            button.clicked.connect(
                lambda _checked=False, requested=mode: self._request_heatmap(requested)
            )
            row.addWidget(button)
        layout.addLayout(first_row)
        layout.addLayout(second_row)
        layout.addStretch(1)

    def _wire_bus(self) -> None:
        """Subscribe to pin, unpin and tick broadcasts."""
        _connect(self._bus.sig_player_pinned, self, PinInspectorDrawer._on_pinned)
        _connect(self._bus.sig_player_unpinned, self, PinInspectorDrawer._on_unpinned)
        _connect(self._bus.sig_tick_changed, self, PinInspectorDrawer._on_tick_changed)

    # -- state -----------------------------------------------------------

    def _on_pinned(self, player: dict[str, Any]) -> None:
        """Adopt the pinned player snapshot."""
        if not isinstance(player, dict):
            return
        self._pinned = dict(player)
        self._render()

    def _on_unpinned(self) -> None:
        """Drop the pinned player and reset the telemetry block."""
        self._pinned = None
        self._render()

    def _on_tick_changed(self, frame: dict[str, Any]) -> None:
        """Refresh telemetry from the active frame while a player is pinned."""
        if self._pinned is None or not isinstance(frame, dict):
            return
        steam_id = _as_text(self._pinned.get("steam_id"))
        current = _player_by_id(frame, steam_id)
        if current is None:
            return
        self._pinned = dict(current)
        self._render()

    def _render(self) -> None:
        """Paint the inspector from the current pinned snapshot."""
        if self._pinned is None:
            self.lbl_header.setText("NO PLAYER PINNED")
            self.lbl_header.setStyleSheet(
                f"color: {COLOR_CYAN}; background: transparent; border: none;"
            )
            self.lbl_hint.setText(
                "Left-click any alive player on the map to inspect telemetry."
            )
            self.lbl_stats.setText("")
            self.btn_player_sound.setEnabled(False)
            self.btn_player_sound.setChecked(False)
            self.btn_unpin.setEnabled(False)
            return

        player = self._pinned
        steam_id = _as_text(player.get("steam_id"))
        side = _as_text(player.get("side"), "T").upper()
        accent = _side_color(side)
        name = _as_text(player.get("name"), "Player")
        self.lbl_header.setText(f"{name} [{side}]")
        self.lbl_header.setStyleSheet(
            f"color: {accent}; background: transparent; border: none;"
        )
        callout = _as_text(player.get("node_id"), "UNKNOWN")
        self.lbl_hint.setText(f"Callout: {callout} | SteamID: {steam_id}")

        inventory = player.get("inventory", [])
        if isinstance(inventory, list) and inventory:
            inventory_text = ", ".join(str(item) for item in inventory)
        else:
            inventory_text = "None"
        weapon = _as_text(player.get("active_weapon"), "Knife")
        stats_text = (
            f"HP / Armor   : {_as_int(player.get('hp'))} / {_as_int(player.get('armor'))}\n"
            f"Money        : ${_as_int(player.get('money'))}\n"
            f"Active Weapon: {weapon}\n"
            f"K / D / A    : {_as_int(player.get('kills'))} / "
            f"{_as_int(player.get('deaths'))} / {_as_int(player.get('assists'))}\n"
            f"ADR / HS%    : {_as_float(player.get('adr')):.1f} / "
            f"{_as_float(player.get('hs_pct')):.1f}%\n"
            f"Utility Dmg  : {_as_int(player.get('utility_dmg_total'))}\n"
            f"Enemy Blind  : {_as_float(player.get('enemy_blind_sec_total')):.1f}s\n"
            f"Inventory    : {inventory_text}"
        )
        self.lbl_stats.setText(stats_text)
        self.btn_player_sound.setEnabled(True)
        self.btn_player_sound.setChecked(steam_id in self._sound_ids)
        self.btn_unpin.setEnabled(True)

    # -- actions ---------------------------------------------------------

    def _toggle_pinned_sound(self) -> None:
        """Toggle a sound ring for the pinned player only."""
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
        """Broadcast an unpin request."""
        self._bus.sig_player_unpinned.emit()

    def _request_heatmap(self, mode: str) -> None:
        """Request a personal heatmap for the pinned player, or the whole team."""
        target = "ALL"
        if self._pinned is not None:
            target = _as_text(self._pinned.get("steam_id"), "ALL")
        self._bus.sig_heatmap_requested.emit(target, str(mode))

    # -- introspection ---------------------------------------------------

    def header_text(self) -> str:
        """Return the inspector header caption."""
        return self.lbl_header.text()

    def stats_text(self) -> str:
        """Return the raw telemetry block contents."""
        return self.lbl_stats.text()

    def pinned_player(self) -> dict[str, Any] | None:
        """Return a copy of the pinned snapshot, if any."""
        return None if self._pinned is None else dict(self._pinned)


# ---------------------------------------------------------------------------
# Timeline transport bar
# ---------------------------------------------------------------------------


class TimelineBar(QFrame):
    """Playback transport with scrubber, speed selector and round jump buttons.

    The bar drives the shell through its public seek and playback methods and
    falls back to local state when no window is attached.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TimelineBar")
        self.setFixedHeight(58)
        self._bus = EventBus.instance()
        self._window = parent
        self._ticks: list[int] = []
        self._round_buttons: list[QPushButton] = []
        self._updating = False
        self._build_ui()
        self._wire_bus()
        self._state_timer = QTimer(self)
        self._state_timer.setInterval(150)
        self._state_timer.timeout.connect(self._sync_play_state)
        self._state_timer.start()
        self._adopt_window_state()

    # -- construction ----------------------------------------------------

    def _build_ui(self) -> None:
        """Assemble play control, speed selector, scrubber and round jumps."""
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(10)

        self.btn_play = _make_button("Play")
        self.btn_play.setFixedWidth(74)
        self.btn_play.clicked.connect(self._on_play_clicked)
        layout.addWidget(self.btn_play)

        self.combo_speed = QComboBox()
        self.combo_speed.setFont(_mono(9, True))
        self.combo_speed.addItems(["0.5x", "1.0x", "2.0x"])
        self.combo_speed.setCurrentText("1.0x")
        self.combo_speed.currentTextChanged.connect(self._on_speed_changed)
        layout.addWidget(self.combo_speed)

        self.slider_tick = QSlider(Qt.Orientation.Horizontal)
        self.slider_tick.setMinimum(0)
        self.slider_tick.setMaximum(0)
        self.slider_tick.valueChanged.connect(self._on_scrubber_changed)
        layout.addWidget(self.slider_tick, stretch=1)

        self.lbl_readout = _make_label("TICK 0 | 00:00 | R1", COLOR_TEXT, 10, True)
        layout.addWidget(self.lbl_readout)

        self.round_container = QWidget()
        self.round_layout = QHBoxLayout(self.round_container)
        self.round_layout.setContentsMargins(0, 0, 0, 0)
        self.round_layout.setSpacing(4)
        layout.addWidget(self.round_container)

    def _wire_bus(self) -> None:
        """Subscribe to demo and tick broadcasts."""
        _connect(self._bus.sig_demo_loaded, self, TimelineBar._on_demo_loaded)
        _connect(self._bus.sig_tick_changed, self, TimelineBar._on_tick_changed)

    def _adopt_window_state(self) -> None:
        """Seed the bar from an already loaded match, if any."""
        payload = getattr(self._window, "match_payload", None) if self._window else None
        if isinstance(payload, dict) and payload.get("frames"):
            self._on_demo_loaded(payload)

    # -- bus handlers ----------------------------------------------------

    def _on_demo_loaded(self, payload: dict[str, Any]) -> None:
        """Rebuild the tick range and round jump buttons for a new match."""
        if not isinstance(payload, dict):
            return
        ticks = payload.get("sorted_ticks", [])
        self._ticks = []
        if isinstance(ticks, list):
            for value in ticks:
                number = _as_int(value, -1)
                if number >= 0:
                    self._ticks.append(number)
        if not self._ticks:
            frames = payload.get("frames", [])
            if isinstance(frames, list):
                for frame in frames:
                    if isinstance(frame, dict):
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
        self._sync_play_state()

    def _on_tick_changed(self, frame: dict[str, Any]) -> None:
        """Track the active tick on the scrubber and readout."""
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

    # -- round jumps -----------------------------------------------------

    def _rebuild_round_buttons(self, payload: dict[str, Any]) -> None:
        """Replace round jump buttons with the rounds of the loaded match."""
        self._clear_round_buttons()
        snapshots = payload.get("round_snapshots", {})
        if not isinstance(snapshots, dict):
            return
        for round_num in _sorted_int_keys(snapshots.keys())[:12]:
            button = _make_button(f"R{round_num}")
            button.setFixedWidth(40)
            button.clicked.connect(
                lambda _checked=False, target=round_num: self._jump_to_round(target)
            )
            self.round_layout.addWidget(button)
            self._round_buttons.append(button)

    def _clear_round_buttons(self) -> None:
        """Delete every round jump button from the layout."""
        while self.round_layout.count() > 0:
            item = self.round_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._round_buttons = []

    def _jump_to_round(self, round_num: int) -> None:
        """Broadcast a round jump request."""
        self._bus.sig_round_changed.emit(int(round_num))

    # -- transport -------------------------------------------------------

    def _on_play_clicked(self) -> None:
        """Toggle replay playback on the shell."""
        _call_parent(self._window, "toggle_playback")
        self._sync_play_state()

    def _sync_play_state(self) -> None:
        """Mirror the shell's playback flag on the play button caption."""
        playing = bool(getattr(self._window, "is_playing", False)) if self._window else False
        self.btn_play.setText("Pause" if playing else "Play")

    def _on_speed_changed(self, text: str) -> None:
        """Apply the chosen playback multiplier."""
        if _call_parent(self._window, "_on_speed_changed", text):
            return
        try:
            speed = float(str(text).replace("x", "").strip())
        except ValueError:
            speed = 1.0
        if self._window is not None:
            setattr(self._window, "playback_speed", speed)

    def _on_scrubber_changed(self, tick_value: int) -> None:
        """Seek to the frame nearest the requested tick."""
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

    # -- introspection ---------------------------------------------------

    def round_button_count(self) -> int:
        """Return the number of round jump buttons currently mounted."""
        return len(self._round_buttons)

    def round_buttons(self) -> list[QPushButton]:
        """Return the mounted round jump buttons, ascending by round."""
        return list(self._round_buttons)

    def tracked_ticks(self) -> list[int]:
        """Return the tick range currently tracked by the scrubber."""
        return list(self._ticks)

    def readout_text(self) -> str:
        """Return the readout caption."""
        return self.lbl_readout.text()


# ---------------------------------------------------------------------------
# Toast manager
# ---------------------------------------------------------------------------


class ToastManager(QFrame):
    """Non-blocking toast overlay with de-duplication and bounded history.

    When the LEAD shell mounts this manager it also owns a fallback banner. The
    manager takes over the toast route so the user sees exactly one banner: it
    detaches the shell handler when possible and hides the fallback regardless.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._bus = EventBus.instance()
        self._history: list[tuple[float, str, str]] = []
        self._last_message = ""
        self._last_stamp = 0.0
        self._build_ui()
        _connect(self._bus.sig_toast_message, self, ToastManager._on_toast_message)
        self._silence_fallback_banner()
        if parent is not None:
            parent.installEventFilter(self)
        self.hide()

    # -- construction ----------------------------------------------------

    def _build_ui(self) -> None:
        """Create the level badge and message label inside the glass frame."""
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(8)

        self.lbl_level = _make_label("INFO", COLOR_CYAN, 9, True)
        self.lbl_message = _make_label("", COLOR_TEXT, 9)
        layout.addWidget(self.lbl_level)
        layout.addWidget(self.lbl_message)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)

    def _silence_fallback_banner(self) -> None:
        """Detach the shell's fallback banner so toasts are not duplicated."""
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

    # -- toast lifecycle -------------------------------------------------

    def _on_toast_message(self, level: str, message: str) -> None:
        """Receive a toast broadcast from any subsystem."""
        self.show_toast(level, message)

    def show_toast(self, level: str, message: str) -> None:
        """Display a severity-styled toast for a few seconds."""
        text = _clamp_text(message)
        if not text:
            return
        severity = _as_text(level, "INFO").upper()
        now = time.monotonic()
        if text == self._last_message and now - self._last_stamp < TOAST_DEDUPE_SEC:
            return
        self._last_message = text
        self._last_stamp = now
        self._history.append((now, severity, text))
        if len(self._history) > 200:
            self._history.pop(0)

        accent = {
            "ERROR": COLOR_RED,
            "WARNING": COLOR_AMBER,
            "INFO": COLOR_CYAN,
        }.get(severity, COLOR_CYAN)
        self.lbl_level.setText(f"[{severity}]")
        self.lbl_level.setStyleSheet(
            f"color: {accent}; border: none; background: transparent;"
        )
        self.lbl_message.setText(text)
        self.setStyleSheet(
            "QFrame { background-color: rgba(22, 27, 34, 240); "
            f"border: 1px solid {accent}; border-radius: 8px; }}"
        )
        self.adjustSize()
        self._reposition()
        self.raise_()
        self.show()
        self._hide_timer.start(TOAST_VISIBLE_MS)

        window = self.parentWidget()
        fallback = getattr(window, "_toast_banner", None) if window is not None else None
        if isinstance(fallback, QWidget) and fallback.isVisible():
            fallback.hide()

    def _reposition(self) -> None:
        """Anchor the toast above the timeline in the bottom-right corner."""
        window = self.parentWidget()
        if window is None:
            return
        x = max(16, window.width() - self.width() - 22)
        y = max(16, window.height() - self.height() - 80)
        self.move(x, y)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Reposition the overlay whenever the host window is resized."""
        if watched is self.parentWidget() and event.type() == QEvent.Type.Resize:
            if self.isVisible():
                self._reposition()
        return super().eventFilter(watched, event)

    # -- introspection ---------------------------------------------------

    def history(self) -> list[tuple[float, str, str]]:
        """Return the bounded toast history as (timestamp, level, message)."""
        return list(self._history)

    def current_message(self) -> str:
        """Return the message currently displayed on the overlay."""
        return self.lbl_message.text()


# ---------------------------------------------------------------------------
# Tab scoreboard
# ---------------------------------------------------------------------------


class TabScoreboard(QWidget):
    """Scoreboard table for both teams, refreshed from the active tick frame."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._bus = EventBus.instance()
        self._payload: dict[str, Any] = {}
        self._build_ui()
        _connect(self._bus.sig_demo_loaded, self, TabScoreboard._on_demo_loaded)
        _connect(self._bus.sig_tick_changed, self, TabScoreboard._on_tick_changed)

    # -- construction ----------------------------------------------------

    def _build_ui(self) -> None:
        """Assemble the match header and the per-player table."""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        header = QFrame()
        header.setObjectName("ScoreboardHeader")
        header.setStyleSheet(
            "QFrame#ScoreboardHeader { background-color: #0D1117; "
            "border: 1px solid #21262D; border-radius: 6px; }"
        )
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(14, 10, 14, 10)
        header_layout.setSpacing(12)

        t_block = QVBoxLayout()
        t_block.setSpacing(0)
        self.lbl_t_name = _make_label("TERRORISTS", COLOR_T_SIDE, 9, True)
        self.lbl_t_score = _make_label("0", COLOR_T_SIDE, 20, True)
        t_block.addWidget(self.lbl_t_name)
        t_block.addWidget(self.lbl_t_score)
        header_layout.addLayout(t_block)

        header_layout.addStretch(1)

        center_block = QVBoxLayout()
        center_block.setSpacing(0)
        self.lbl_round = _make_label("ROUND 1", COLOR_TEXT, 10, True)
        self.lbl_round.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_clock = _make_label("01:55", COLOR_MUTED, 9)
        self.lbl_clock.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_bomb = _make_label("BOMB: CARRIED", COLOR_MUTED, 8)
        self.lbl_bomb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        center_block.addWidget(self.lbl_round)
        center_block.addWidget(self.lbl_clock)
        center_block.addWidget(self.lbl_bomb)
        header_layout.addLayout(center_block)

        header_layout.addStretch(1)

        ct_block = QVBoxLayout()
        ct_block.setSpacing(0)
        self.lbl_ct_name = _make_label("COUNTER-TERRORISTS", COLOR_CT_SIDE, 9, True)
        self.lbl_ct_name.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.lbl_ct_score = _make_label("0", COLOR_CT_SIDE, 20, True)
        self.lbl_ct_score.setAlignment(Qt.AlignmentFlag.AlignRight)
        ct_block.addWidget(self.lbl_ct_name)
        ct_block.addWidget(self.lbl_ct_score)
        header_layout.addLayout(ct_block)

        layout.addWidget(header)

        self.table = QTableWidget(0, len(SCOREBOARD_COLUMNS))
        self.table.setHorizontalHeaderLabels(list(SCOREBOARD_COLUMNS))
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.table.setStyleSheet(
            "QTableWidget { background-color: #0D1117; color: #E6EDF3; "
            "border: 1px solid #21262D; border-radius: 6px; gridline-color: #21262D; }"
            "QHeaderView::section { background-color: #161B22; color: #8B949E; "
            "border: none; padding: 4px; font-family: Consolas; font-size: 9px; }"
        )
        header_view = self.table.horizontalHeader()
        header_view.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in range(1, len(SCOREBOARD_COLUMNS)):
            header_view.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.table, stretch=1)

    # -- bus handlers ----------------------------------------------------

    def _on_demo_loaded(self, payload: dict[str, Any]) -> None:
        """Adopt a newly loaded match and render its first frame."""
        if not isinstance(payload, dict):
            return
        self._payload = payload
        frames = payload.get("frames", [])
        if isinstance(frames, list) and frames and isinstance(frames[0], dict):
            self._render(frames[0])
            return
        self.table.setRowCount(0)

    def _on_tick_changed(self, frame: dict[str, Any]) -> None:
        """Redraw scores and statistics for the active frame."""
        if isinstance(frame, dict):
            self._render(frame)

    # -- rendering -------------------------------------------------------

    def _render(self, frame: dict[str, Any]) -> None:
        """Fill the header labels and table rows from one frame."""
        self.lbl_t_score.setText(str(_as_int(frame.get("t_score"))))
        self.lbl_ct_score.setText(str(_as_int(frame.get("ct_score"))))
        self.lbl_round.setText(f"ROUND {_as_int(frame.get('round_num'), 1)}")
        self.lbl_clock.setText(_format_clock(_as_float(frame.get("time_remaining_sec"))))
        bomb_state = _as_text(frame.get("bomb_state"), "carried").upper()
        bomb_color = COLOR_RED if bomb_state in ("PLANTED", "EXPLODED") else COLOR_MUTED
        if bomb_state == "DEFUSED":
            bomb_color = COLOR_GREEN
        self.lbl_bomb.setText(f"BOMB: {bomb_state}")
        self.lbl_bomb.setStyleSheet(
            f"color: {bomb_color}; background: transparent; border: none;"
        )

        players = _ordered_players(frame.get("players", []))
        self.table.setRowCount(len(players))
        for row, player in enumerate(players):
            side = _as_text(player.get("side"), "T").upper()
            color = _side_color(side)
            hp = _as_int(player.get("hp"))
            alive = bool(player.get("is_alive", hp > 0))
            values = (
                _as_text(player.get("name"), "unknown"),
                side,
                str(_as_int(player.get("kills"))),
                str(_as_int(player.get("deaths"))),
                str(_as_int(player.get("assists"))),
                f"{_as_float(player.get('adr')):.1f}",
                f"{_as_float(player.get('hs_pct')):.0f}",
                str(hp) if alive else "-",
            )
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                if column in (0,):
                    item.setTextAlignment(
                        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
                    )
                else:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if column == 1:
                    item.setForeground(QBrush(QColor(color)))
                elif column == 7 and alive:
                    item.setForeground(QBrush(QColor(self._hp_color(hp))))
                elif not alive:
                    item.setForeground(QBrush(QColor(COLOR_MUTED)))
                self.table.setItem(row, column, item)
            self.table.setRowHeight(row, 22)

    @staticmethod
    def _hp_color(hp: int) -> str:
        """Return a traffic-light colour for a health value."""
        if hp >= 60:
            return COLOR_GREEN
        if hp >= 25:
            return COLOR_AMBER
        return COLOR_RED

    # -- introspection ---------------------------------------------------

    def row_count(self) -> int:
        """Return the number of player rows currently shown."""
        return self.table.rowCount()

    def score_text(self) -> str:
        """Return a compact score caption for verification."""
        return f"{self.lbl_t_score.text()} - {self.lbl_ct_score.text()}"


# ---------------------------------------------------------------------------
# Killfeed
# ---------------------------------------------------------------------------


class KillfeedWidget(QFrame):
    """Bounded elimination feed driven by the Phase 1 TaskQueue."""

    def __init__(self, parent: QWidget | None = None, max_rows: int = KILLFEED_MAX_ROWS) -> None:
        super().__init__(parent)
        self.setObjectName("KillfeedWidget")
        self._bus = EventBus.instance()
        self._queue: TaskQueue = TaskQueue(max_items=max(1, int(max_rows)))
        self._seen: set[tuple[int, str, str, str]] = set()
        self._build_ui()
        _connect(self._bus.sig_demo_loaded, self, KillfeedWidget._on_demo_loaded)
        _connect(self._bus.sig_tick_changed, self, KillfeedWidget._on_tick_changed)

    def _build_ui(self) -> None:
        """Assemble the feed title and the rolling row container."""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(4)
        title = _make_label("KILLFEED", COLOR_MUTED, 9, True)
        layout.addWidget(title)
        self._rows = QVBoxLayout()
        self._rows.setSpacing(2)
        layout.addLayout(self._rows)
        self._refresh_rows()

    # -- bus handlers ----------------------------------------------------

    def _on_demo_loaded(self, payload: dict[str, Any]) -> None:
        """Reset the feed for a new match."""
        if not isinstance(payload, dict):
            return
        self._queue.clear()
        self._seen.clear()
        self._refresh_rows()

    def _on_tick_changed(self, frame: dict[str, Any]) -> None:
        """Enqueue each new elimination exactly once."""
        if not isinstance(frame, dict):
            return
        tick = _as_int(frame.get("tick"))
        round_num = _as_int(frame.get("round_num"), 1)
        events = frame.get("combat_events", [])
        if not isinstance(events, list):
            return
        names = _names_by_id(frame)
        sides = _sides_by_id(frame)
        added = False
        for event in events:
            if not isinstance(event, dict):
                continue
            if _as_text(event.get("type")) != "player_death":
                continue
            attacker_id = _as_text(event.get("attacker_id"), "world")
            victim_id = _as_text(event.get("victim_id"), "world")
            weapon = _as_text(event.get("weapon"), "unknown")
            key = (tick, attacker_id, victim_id, weapon)
            if key in self._seen:
                continue
            self._seen.add(key)
            self._queue.enqueue(
                {
                    "tick": tick,
                    "round_num": round_num,
                    "attacker": names.get(attacker_id, attacker_id or "world"),
                    "victim": names.get(victim_id, victim_id or "world"),
                    "weapon": weapon,
                    "headshot": bool(event.get("headshot", False)),
                    "color": _side_color(sides.get(attacker_id, "T")),
                }
            )
            added = True
        if added:
            self._refresh_rows()

    # -- rendering -------------------------------------------------------

    def _refresh_rows(self) -> None:
        """Rebuild the visible rows, newest elimination first."""
        while self._rows.count() > 0:
            item = self._rows.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

        entries = self._queue.to_list()
        if not entries:
            self._rows.addWidget(_make_label("WAITING FOR COMBAT EVENTS", COLOR_MUTED, 9))
            return
        for entry in entries[::-1]:
            marker = " / HS" if bool(entry.get("headshot")) else ""
            text = (
                f"R{entry.get('round_num')}  {entry.get('attacker')}  >  "
                f"{entry.get('victim')}  ({entry.get('weapon')}{marker})"
            )
            label = _make_label(text, str(entry.get("color", COLOR_TEXT)), 9)
            label.setWordWrap(False)
            self._rows.addWidget(label)

    # -- introspection ---------------------------------------------------

    def entry_count(self) -> int:
        """Return the number of eliminations currently retained."""
        return self._queue.size()

    def entries(self) -> list[dict[str, Any]]:
        """Return retained eliminations, oldest first."""
        return [dict(item) for item in self._queue.to_list() if isinstance(item, dict)]


# ---------------------------------------------------------------------------
# Public surface
# ---------------------------------------------------------------------------

__all__ = [
    "TopCommandBar",
    "PinInspectorDrawer",
    "TimelineBar",
    "ToastManager",
    "TabScoreboard",
    "KillfeedWidget",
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
        """Assert a verification condition and print a compact result line."""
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
    killfeed = module.KillfeedWidget(window)
    scoreboard.resize(460, 320)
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
    check(len(bar.action_buttons()) == 8, "Command bar exposes 8 actions")
    check("Live" in bar.module_badge_text(), "Module badge refreshed")

    service = DemoIngestService()
    payload = service.load_builtin_demo(round_count=2)
    app.processEvents()
    ticks = payload["sorted_ticks"]

    check(timeline.slider_tick.minimum() == ticks[0], "Scrubber lower bound")
    check(timeline.slider_tick.maximum() == ticks[-1], "Scrubber upper bound")
    check(timeline.round_button_count() == 2, "Round jump buttons rebuilt")
    check(scoreboard.row_count() == 10, "Scoreboard renders 10 players")
    check(timeline.readout_text().startswith("TICK "), "Readout tracks the tick")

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
    check(killfeed.entry_count() <= KILLFEED_MAX_ROWS, "Killfeed respects the row cap")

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
    print(f"[INFO] widgets=6 checks={totals['checks']}")
    print("BERO PHASE 2 VERIFIED SUCCESSFULLY")
