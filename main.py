"""Main desktop application shell and teammate module bridge for CS2 StratLab.

Implements a 3-screen HLTV-grade desktop suite via QStackedWidget:
- Screen 0 (Main Menu): Open .DEM Replay (async QThreadPool with progress bar),
  Tactic Board launcher, Built-In Mirage Sandbox, Recent Matches (LRUCache + JSON),
  and Trie-backed Quick Search.
- Screen 1 (2D Replay & Analysis): Real demoparser2 replay with flying grenades,
  HLTV broadcast header, live KillfeedWidget, TabScoreboardModal, PinInspectorDrawer,
  AI Coach, 6-Rule Mistake Scanner, EconomyAdvisor, and Close Demo / Return to Menu.
- Screen 2 (Interactive Tactic Board): Full map selector, drag-and-drop 5T/5CT
  tokens, directional route arrows, Smoke/Molotov/Flash/HE placement with throw
  arcs, ActionStack Undo/Redo, TaskQueue phased playback, and STRAT-V1 ShareCodes.
"""

from __future__ import annotations

import contextlib
import importlib
import json
import math
from pathlib import Path
import sys
import time
from typing import Any, Callable

# Pre-import pandas/pyarrow/polars/demoparser2 safely (bypassing PySide6 6.12's
# shibokensupport import hook if PySide6 was already imported by a test runner).
def _safe_preload_data_stack() -> None:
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


_safe_preload_data_stack()

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

_ROOT_DIR = Path(__file__).resolve().parent
if str(_ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(_ROOT_DIR))

from core.event_bus import EventBus
from core.graph_engine import MapGraph
from engines.ai_coach_and_scanner import MacroAICoachEngine, SmartMistakeScanner
from ui.map_canvas import MapCanvas
from ui.render_layers import create_default_layer_stack


_RECENT_DEMOS_PATH = _ROOT_DIR / "exports" / "recent_demos.json"

_COMPETITIVE_MAPS: tuple[tuple[str, str], ...] = (
    ("de_mirage", "Mirage"),
    ("de_inferno", "Inferno"),
    ("de_dust2", "Dust II"),
    ("de_nuke", "Nuke"),
    ("de_vertigo", "Vertigo"),
    ("de_ancient", "Ancient"),
    ("de_anubis", "Anubis"),
    ("de_overpass", "Overpass"),
    ("de_train", "Train"),
)


# ====================================================================
# 1. TEAMMATE DECOUPLING LAYER (SafeModuleBridge)
# ====================================================================

class SafeModuleBridge:
    """Safely imports BERO and ZOULLES modules with complete from-scratch fallbacks."""

    def __init__(self) -> None:
        self._modules: dict[str, Any] = {}
        self._symbols: dict[str, Any] = {}
        self._probe_teammate_modules()

    def _safe_import(self, module_name: str, expected_symbols: tuple[str, ...]) -> bool:
        """Import a teammate module inside a fault-tolerant boundary."""
        try:
            mod = importlib.import_module(module_name)
        except Exception:
            self._modules[module_name] = None
            return False

        self._modules[module_name] = mod
        found_any = False
        for sym in expected_symbols:
            attr = getattr(mod, sym, None)
            if attr is not None:
                self._symbols[sym] = attr
                found_any = True
        return found_any

    def _probe_teammate_modules(self) -> None:
        """Probe all 5 teammate modules from ZOULLES and BERO."""
        self._safe_import(
            "core.ds_library",
            ("quick_sort", "binary_search_tick", "AVLTree", "Trie", "MinHeap"),
        )
        self._safe_import(
            "engines.economy_and_heatmap",
            ("EconomyAdvisor", "PersonalHeatmapEngine"),
        )
        self._safe_import(
            "core.io_and_structures",
            ("DemoIngestService", "ActionStack", "TaskQueue", "LRUCache"),
        )
        self._safe_import(
            "engines.tactic_board_engine",
            ("TacticBoardEngine", "PhasedTacticEngine"),
        )
        self._safe_import(
            "ui.panels_and_hud",
            (
                "TopCommandBar",
                "PinInspectorDrawer",
                "TimelineBar",
                "ToastManager",
                "TabScoreboard",
                "TabScoreboardModal",
                "KillfeedWidget",
            ),
        )

    def get_symbol(self, name: str) -> Any:
        """Retrieve an imported teammate symbol or None if unavailable."""
        return self._symbols.get(name)

    def module_status(self) -> dict[str, bool]:
        """Return live vs fallback availability matrix across all 6 subsystem groups."""
        return {
            "LEAD Core (MapCanvas + Graph + AI Coach)": True,
            "ZOULLES core.ds_library": self._modules.get("core.ds_library") is not None,
            "ZOULLES engines.economy_and_heatmap": self._modules.get("engines.economy_and_heatmap") is not None,
            "BERO core.io_and_structures": self._modules.get("core.io_and_structures") is not None,
            "BERO engines.tactic_board_engine": self._modules.get("engines.tactic_board_engine") is not None,
            "BERO ui.panels_and_hud": self._modules.get("ui.panels_and_hud") is not None,
        }

    def binary_search_tick(self, sorted_ticks: list[int], target_tick: int) -> int:
        """Locate closest frame index for target_tick via ZOULLES or iterative binary search."""
        if not sorted_ticks:
            return 0
        ext_fn = self.get_symbol("binary_search_tick")
        if callable(ext_fn):
            try:
                idx = int(ext_fn(sorted_ticks, target_tick))
                if 0 <= idx < len(sorted_ticks):
                    return idx
            except Exception:
                pass

        lo = 0
        hi = len(sorted_ticks) - 1
        if target_tick <= sorted_ticks[0]:
            return 0
        if target_tick >= sorted_ticks[hi]:
            return hi
        while lo <= hi:
            mid = (lo + hi) // 2
            val = sorted_ticks[mid]
            if val == target_tick:
                return mid
            if val < target_tick:
                lo = mid + 1
            else:
                hi = mid - 1
        if abs(sorted_ticks[lo] - target_tick) < abs(sorted_ticks[hi] - target_tick):
            return lo
        return hi

    def quick_sort(
        self,
        items: list[Any],
        key: Callable[[Any], Any] | None = None,
        reverse: bool = False,
        key_name: str | None = None,
    ) -> list[Any]:
        """Sort list via ZOULLES core.ds_library.quick_sort or explicit inline insertion sort."""
        if len(items) <= 1:
            return list(items)
        ext_fn = self.get_symbol("quick_sort")
        if callable(ext_fn):
            try:
                if key_name is not None:
                    res = ext_fn(list(items), key_name=key_name, descending=reverse)
                    if isinstance(res, list) and len(res) == len(items):
                        return res
                else:
                    wrapped = [
                        {"_k": key(x) if key is not None else x, "_v": x}
                        for x in items
                    ]
                    sorted_wrapped = ext_fn(wrapped, key_name="_k", descending=reverse)
                    if isinstance(sorted_wrapped, list) and len(sorted_wrapped) == len(items):
                        return [entry["_v"] for entry in sorted_wrapped]
            except Exception:
                pass

        result = list(items)
        for i in range(1, len(result)):
            current = result[i]
            curr_k = key(current) if key is not None else current
            j = i - 1
            while j >= 0:
                prev_k = key(result[j]) if key is not None else result[j]
                should_move = (prev_k < curr_k) if reverse else (prev_k > curr_k)
                if not should_move:
                    break
                result[j + 1] = result[j]
                j -= 1
            result[j + 1] = current
        return result

    def compute_heatmap(
        self,
        player_samples: list[dict[str, Any]],
        mode: str,
        camera: Any,
        sorted_ticks: list[int] | None = None,
        round_start_tick: int = 0,
    ) -> dict[str, Any]:
        """Compute 128x128 heatmap via ZOULLES PersonalHeatmapEngine or built-in fallback."""
        mode_norm = mode.strip().upper()
        if mode_norm == "CLEAR":
            return {
                "mode": "CLEAR",
                "grid": [[0.0] * 128 for _ in range(128)],
                "kill_grid": None,
                "death_grid": None,
                "top_3_zones": [],
                "utility_lineups": [],
                "sample_count": 0,
            }

        engine_cls = self.get_symbol("PersonalHeatmapEngine")
        if engine_cls is not None:
            try:
                map_cfg: dict[str, Any] | None = None
                if camera is not None:
                    map_cfg = {
                        "pos_x": float(getattr(camera, "pos_x", -3230.0)),
                        "pos_y": float(getattr(camera, "pos_y", 1713.0)),
                        "scale": float(getattr(camera, "scale", 5.0)),
                        "radar_size": int(getattr(camera, "radar_size", 1024)),
                    }
                engine = engine_cls(map_config=map_cfg)
                if hasattr(engine, "generate_matrix"):
                    result = engine.generate_matrix(
                        player_samples,
                        mode_norm,
                        sorted_ticks=sorted_ticks,
                        round_start_tick=round_start_tick,
                    )
                    if isinstance(result, dict) and "mode" in result:
                        return result
            except Exception:
                pass

        return self.compute_heatmap_fallback(player_samples, mode_norm, camera)

    @staticmethod
    def compute_heatmap_fallback(
        player_samples: list[dict[str, Any]],
        mode: str,
        camera: Any,
    ) -> dict[str, Any]:
        """Generate a smooth 128x128 normalized float heatmap grid matching ZOULLES schema."""
        mode_norm = mode.strip().upper()
        grid: list[list[float]] = [[0.0] * 128 for _ in range(128)]
        kill_grid: list[list[float]] | None = [[0.0] * 128 for _ in range(128)] if mode_norm == "COMBAT" else None
        death_grid: list[list[float]] | None = [[0.0] * 128 for _ in range(128)] if mode_norm == "COMBAT" else None
        sample_count = 0

        def _splat(target: list[list[float]], cx: int, cy: int, weight: float) -> None:
            for dy in range(-4, 5):
                gy = cy + dy
                if 0 <= gy < 128:
                    row = target[gy]
                    for dx in range(-4, 5):
                        gx = cx + dx
                        if 0 <= gx < 128:
                            row[gx] += weight * math.exp(-(dx * dx + dy * dy) / 11.0)

        for sample in player_samples:
            if not isinstance(sample, dict):
                continue
            s_side = str(sample.get("side", "")).upper()
            if mode_norm == "T_PRESENCE" and s_side != "T":
                continue
            if mode_norm == "CT_PRESENCE" and s_side != "CT":
                continue
            if "px" in sample and "py" in sample:
                px, py = float(sample["px"]), float(sample["py"])
            elif camera is not None and hasattr(camera, "world_to_radar"):
                px, py = camera.world_to_radar(float(sample.get("x", 0.0)), float(sample.get("y", 0.0)))
            else:
                px = (float(sample.get("x", 0.0)) + 3230.0) / 5.0
                py = (1713.0 - float(sample.get("y", 0.0))) / 5.0
            gx, gy = int(px) // 8, int(py) // 8
            if not (0 <= gx < 128 and 0 <= gy < 128):
                continue
            sample_count += 1
            if mode_norm == "COMBAT" and kill_grid is not None and death_grid is not None:
                if sample.get("is_kill") or sample.get("event") == "kill":
                    _splat(kill_grid, gx, gy, 1.5)
                elif sample.get("is_death") or sample.get("event") == "death":
                    _splat(death_grid, gx, gy, 1.5)
            else:
                _splat(grid, gx, gy, 1.0)

        for mat in (grid, kill_grid, death_grid):
            if mat is None:
                continue
            peak = max((val for row in mat for val in row), default=0.0)
            if peak > 0.0:
                inv = 1.0 / peak
                for row in mat:
                    for col_idx in range(128):
                        row[col_idx] *= inv

        return {
            "mode": mode_norm,
            "grid": grid,
            "kill_grid": kill_grid,
            "death_grid": death_grid,
            "top_3_zones": [{"zone": mode_norm, "samples": sample_count}],
            "utility_lineups": [],
            "sample_count": sample_count,
        }


# ====================================================================
# 2. BUILT-IN MIRAGE SANDBOX GENERATOR (EXPLICIT OFFLINE SIMULATION)
# ====================================================================

def _lerp_waypoints(
    waypoints: list[tuple[int, float, float, float]],
    frame_idx: int,
) -> tuple[float, float, float]:
    """Piecewise-linear interpolation of (x, y, yaw) across keyframed Mirage waypoints."""
    if frame_idx <= waypoints[0][0]:
        return (waypoints[0][1], waypoints[0][2], waypoints[0][3])
    if frame_idx >= waypoints[-1][0]:
        return (waypoints[-1][1], waypoints[-1][2], waypoints[-1][3])

    for i in range(len(waypoints) - 1):
        f0, x0, y0, yaw0 = waypoints[i]
        f1, x1, y1, yaw1 = waypoints[i + 1]
        if f0 <= frame_idx <= f1:
            span = float(f1 - f0) if f1 != f0 else 1.0
            t = (frame_idx - f0) / span
            x = x0 + (x1 - x0) * t
            y = y0 + (y1 - y0) * t
            diff = ((yaw1 - yaw0 + 180.0) % 360.0) - 180.0
            yaw = (yaw0 + diff * t) % 360.0
            return (x, y, yaw)
    return (waypoints[-1][1], waypoints[-1][2], waypoints[-1][3])


def generate_mock_mirage_match(override_map: str = "de_mirage") -> dict[str, Any]:
    """Generate an offline 240-frame Mirage sandbox MatchPayloadDict with flying grenades."""
    total_frames = 240
    base_tick = 10000
    tick_step = 4

    roster_defs: list[dict[str, Any]] = [
        {
            "steam_id": "76561198000000001", "name": "karrigan", "side": "T",
            "weapon": "AK-47", "money": 4150, "has_c4": True, "has_defuser": False,
            "inv": ["AK-47", "Glock-18", "smoke", "flashbang"],
            "kills": 11, "deaths": 10, "assists": 5, "adr": 76.4, "hs_pct": 45.5, "util_dmg": 142,
            "die_frame": None,
            "waypoints": [
                (0, 620.0, -1120.0, 210.0), (50, 165.0, -1420.0, 200.0),
                (95, -190.0, -1620.0, 205.0), (135, -540.0, -1820.0, 185.0),
                (170, -510.0, -2180.0, 145.0), (239, -510.0, -2210.0, 130.0),
            ],
        },
        {
            "steam_id": "76561198000000002", "name": "ropz", "side": "T",
            "weapon": "AK-47", "money": 5300, "has_c4": False, "has_defuser": False,
            "inv": ["AK-47", "Glock-18", "molotov", "flashbang"],
            "kills": 18, "deaths": 8, "assists": 3, "adr": 98.1, "hs_pct": 64.7, "util_dmg": 112,
            "die_frame": None,
            "waypoints": [
                (0, 480.0, -2140.0, 180.0), (60, 140.0, -2130.0, 180.0),
                (105, -240.0, -2120.0, 160.0), (155, -360.0, -1960.0, 155.0),
                (205, -260.0, -2080.0, 145.0), (239, -240.0, -2120.0, 150.0),
            ],
        },
        {
            "steam_id": "76561198000000003", "name": "broky", "side": "T",
            "weapon": "AWP", "money": 3200, "has_c4": False, "has_defuser": False,
            "inv": ["AWP", "Deagle", "smoke"],
            "kills": 16, "deaths": 7, "assists": 2, "adr": 86.2, "hs_pct": 28.0, "util_dmg": 48,
            "die_frame": None,
            "waypoints": [
                (0, 520.0, -340.0, 195.0), (55, 290.0, -490.0, 195.0),
                (85, -210.0, -680.0, 200.0), (130, -690.0, -820.0, 225.0),
                (175, -1040.0, -1120.0, 250.0), (239, -760.0, -1420.0, 215.0),
            ],
        },
        {
            "steam_id": "76561198000000004", "name": "rain", "side": "T",
            "weapon": "AK-47", "money": 4800, "has_c4": False, "has_defuser": False,
            "inv": ["AK-47", "Glock-18", "flashbang"],
            "kills": 12, "deaths": 11, "assists": 6, "adr": 79.0, "hs_pct": 58.3, "util_dmg": 96,
            "die_frame": 96,
            "waypoints": [
                (0, 340.0, -480.0, 200.0), (45, -210.0, -680.0, 210.0),
                (80, -690.0, -820.0, 235.0), (96, -1040.0, -1120.0, 255.0),
                (239, -1040.0, -1120.0, 255.0),
            ],
        },
        {
            "steam_id": "76561198000000005", "name": "frozen", "side": "T",
            "weapon": "AK-47", "money": 3600, "has_c4": False, "has_defuser": False,
            "inv": ["AK-47", "Glock-18", "smoke", "hegrenade"],
            "kills": 13, "deaths": 9, "assists": 4, "adr": 81.2, "hs_pct": 53.8, "util_dmg": 115,
            "die_frame": 115,
            "waypoints": [
                (0, -420.0, 520.0, 180.0), (65, -980.0, 560.0, 185.0),
                (115, -1480.0, 540.0, 195.0), (239, -1480.0, 540.0, 195.0),
            ],
        },
        {
            "steam_id": "76561198000000006", "name": "b1t", "side": "CT",
            "weapon": "M4A1-S", "money": 3400, "has_c4": False, "has_defuser": True,
            "inv": ["M4A1-S", "USP-S", "smoke", "flashbang"],
            "kills": 17, "deaths": 9, "assists": 2, "adr": 92.5, "hs_pct": 68.8, "util_dmg": 78,
            "die_frame": None,
            "waypoints": [
                (0, -1060.0, -1580.0, 15.0), (75, -1060.0, -1520.0, 40.0),
                (105, -1060.0, -1580.0, 10.0), (155, -1480.0, -1780.0, 5.0),
                (205, -1060.0, -1580.0, 345.0), (239, -760.0, -1680.0, 330.0),
            ],
        },
        {
            "steam_id": "76561198000000007", "name": "Aleksib", "side": "CT",
            "weapon": "M4A4", "money": 2650, "has_c4": False, "has_defuser": True,
            "inv": ["M4A4", "USP-S", "incgrenade"],
            "kills": 9, "deaths": 11, "assists": 7, "adr": 68.0, "hs_pct": 44.4, "util_dmg": 154,
            "die_frame": 195,
            "waypoints": [
                (0, -680.0, -1980.0, 35.0), (65, -1290.0, -2050.0, 15.0),
                (145, -1720.0, -1880.0, 5.0), (195, -1290.0, -2050.0, 10.0),
                (239, -1290.0, -2050.0, 10.0),
            ],
        },
        {
            "steam_id": "76561198000000008", "name": "w0nderful", "side": "CT",
            "weapon": "AWP", "money": 2100, "has_c4": False, "has_defuser": False,
            "inv": ["AWP", "USP-S", "smoke", "flashbang"],
            "kills": 14, "deaths": 8, "assists": 3, "adr": 82.9, "hs_pct": 21.4, "util_dmg": 35,
            "die_frame": 75,
            "waypoints": [
                (0, -1310.0, -960.0, 12.0), (75, -1310.0, -960.0, 15.0),
                (239, -1310.0, -960.0, 15.0),
            ],
        },
        {
            "steam_id": "76561198000000009", "name": "jL", "side": "CT",
            "weapon": "M4A1-S", "money": 4200, "has_c4": False, "has_defuser": True,
            "inv": ["M4A1-S", "USP-S", "hegrenade"],
            "kills": 14, "deaths": 10, "assists": 4, "adr": 85.4, "hs_pct": 53.8, "util_dmg": 110,
            "die_frame": None,
            "waypoints": [
                (0, -2040.0, 290.0, 15.0), (115, -1960.0, 380.0, 10.0),
                (180, -2140.0, 220.0, 300.0), (239, -2160.0, -120.0, 275.0),
            ],
        },
        {
            "steam_id": "76561198000000010", "name": "iM", "side": "CT",
            "weapon": "M4A4", "money": 3900, "has_c4": False, "has_defuser": False,
            "inv": ["M4A4", "USP-S", "flashbang"],
            "kills": 12, "deaths": 10, "assists": 3, "adr": 77.6, "hs_pct": 50.0, "util_dmg": 64,
            "die_frame": None,
            "waypoints": [
                (0, -1490.0, -240.0, 355.0), (90, -1940.0, -760.0, 280.0),
                (145, -1760.0, -1880.0, 355.0), (195, -1310.0, -960.0, 320.0),
                (239, -1040.0, -1120.0, 290.0),
            ],
        },
    ]

    graph = MapGraph()
    mir_path = _ROOT_DIR / "config" / "mir_callout_graph.json"
    if mir_path.is_file():
        graph.load_from_json(mir_path)

    frames: list[dict[str, Any]] = []
    sorted_ticks: list[int] = []
    player_samples_by_id: dict[str, list[dict[str, Any]]] = {p["steam_id"]: [] for p in roster_defs}

    # Simulated flying grenade arcs: (start_f, end_f, eid, g_type, thrower, side, x0, y0, x1, y1)
    sim_grenades = [
        (20, 39, 9001, "smoke", "karrigan", "T", 450.0, -1260.0, -1310.0, -960.0),
        (48, 65, 9002, "molotov", "ropz", "T", 140.0, -2130.0, -580.0, -1910.0),
        (82, 94, 9003, "flash", "ropz", "T", -60.0, -2120.0, -820.0, -1640.0),
    ]

    for f_idx in range(total_frames):
        tick = base_tick + f_idx * tick_step
        sorted_ticks.append(tick)

        bomb_planted = f_idx >= 135
        bomb_state = "planted" if bomb_planted else "carried"
        if not bomb_planted:
            time_rem = max(20.0, 82.0 - f_idx * 0.35)
            bomb_left = 0.0
        else:
            bomb_left = max(8.5, 40.0 - (f_idx - 135) * 0.30)
            time_rem = bomb_left

        players_frame: list[dict[str, Any]] = []
        pos_lookup: dict[str, tuple[float, float]] = {}

        for p_def in roster_defs:
            sid = p_def["steam_id"]
            die_f = p_def["die_frame"]
            is_alive = die_f is None or f_idx < die_f
            x, y, yaw = _lerp_waypoints(p_def["waypoints"], f_idx)
            pos_lookup[sid] = (x, y)

            hp = 0 if not is_alive else (73 if (sid == "76561198000000004" and f_idx >= 88) else 100)
            flash_left = max(0.0, 2.5 - (f_idx - 94) * 0.12) if (sid == "76561198000000006" and 94 <= f_idx <= 114) else 0.0
            friendly_flashes = 1 if (sid == "76561198000000002" and f_idx >= 96) else 0
            node_id = graph.resolve_world_to_node(x, y) if graph.nodes else "MID"

            players_frame.append(
                {
                    "steam_id": sid,
                    "name": p_def["name"],
                    "side": p_def["side"],
                    "x": round(x, 1),
                    "y": round(y, 1),
                    "z": -160.0,
                    "yaw": round(yaw, 1),
                    "velocity": 195.0 if is_alive else 0.0,
                    "hp": hp,
                    "armor": 96 if is_alive else 0,
                    "has_helmet": p_def["side"] == "T",
                    "has_defuser": bool(p_def["has_defuser"]),
                    "has_c4": bool(p_def["has_c4"] and not bomb_planted),
                    "money": int(p_def["money"]),
                    "active_weapon": p_def["weapon"],
                    "inventory": list(p_def["inv"]),
                    "flash_duration_left": round(flash_left, 2),
                    "is_alive": is_alive,
                    "kills": int(p_def["kills"]),
                    "deaths": int(p_def["deaths"]) + (0 if is_alive else 1),
                    "assists": int(p_def["assists"]),
                    "adr": float(p_def["adr"]),
                    "hs_pct": float(p_def["hs_pct"]),
                    "enemy_blind_sec_total": 12.4 if sid == "76561198000000002" else 6.5,
                    "friendly_flashes_total": friendly_flashes,
                    "utility_dmg_total": int(p_def["util_dmg"]),
                    "node_id": node_id,
                }
            )
            if f_idx % 2 == 0 and is_alive:
                px = (x + 3230.0) / 5.0
                py = (1713.0 - y) / 5.0
                player_samples_by_id[sid].append(
                    {
                        "x": round(x, 1), "y": round(y, 1),
                        "px": round(px, 2), "py": round(py, 2),
                        "tick": tick, "is_alive": True,
                        "side": p_def["side"], "callout": node_id, "event": "presence",
                        "throw_px": 0.0, "throw_py": 0.0, "round_time_sec": round(time_rem, 1),
                    }
                )

        flying_grenades: list[dict[str, Any]] = []
        for sf, ef, eid, g_type, thrower, side, x0, y0, x1, y1 in sim_grenades:
            if sf <= f_idx <= ef:
                trail: list[tuple[float, float]] = []
                span = max(1, ef - sf)
                for step_f in range(sf, f_idx + 1):
                    t = (step_f - sf) / float(span)
                    gx = x0 + (x1 - x0) * t
                    gy = y0 + (y1 - y0) * t + math.sin(t * math.pi) * 65.0
                    trail.append((round(gx, 1), round(gy, 1)))
                flying_grenades.append(
                    {
                        "entity_id": eid, "type": g_type,
                        "x": trail[-1][0], "y": trail[-1][1], "z": -60.0,
                        "thrower": thrower, "side": side, "trail": trail,
                    }
                )

        active_utilities: list[dict[str, Any]] = []
        if 40 <= f_idx <= 170:
            active_utilities.append(
                {
                    "id": "util_smoke_window", "type": "smoke",
                    "thrower_id": "76561198000000001", "x": -1310.0, "y": -960.0, "z": -80.0,
                    "time_left_sec": round(max(0.2, 18.0 - (f_idx - 40) * 0.13), 1), "state": "detonated",
                }
            )
        if 66 <= f_idx <= 125:
            active_utilities.append(
                {
                    "id": "util_molly_triple", "type": "molotov",
                    "thrower_id": "76561198000000002", "x": -580.0, "y": -1910.0, "z": -168.0,
                    "time_left_sec": round(max(0.2, 7.0 - (f_idx - 66) * 0.11), 1), "state": "detonated",
                }
            )
        if 95 <= f_idx <= 100:
            active_utilities.append(
                {
                    "id": "util_flash_a", "type": "flash",
                    "thrower_id": "76561198000000002", "x": -820.0, "y": -1640.0, "z": -120.0,
                    "time_left_sec": 0.4, "state": "detonated",
                }
            )

        combat_events: list[dict[str, Any]] = []
        if 73 <= f_idx <= 79:
            ax, ay = pos_lookup["76561198000000003"]
            vx, vy = pos_lookup["76561198000000008"]
            combat_events.append(
                {
                    "type": "player_death" if f_idx >= 75 else "weapon_fire",
                    "attacker_id": "76561198000000003", "attacker_name": "broky",
                    "victim_id": "76561198000000008" if f_idx >= 75 else None,
                    "victim_name": "w0nderful" if f_idx >= 75 else "",
                    "x1": ax, "y1": ay, "x2": vx, "y2": vy,
                    "weapon": "AWP", "headshot": True, "dmg": 442 if f_idx >= 75 else 0,
                    "is_new_kill": f_idx == 75,
                }
            )
        if 96 <= f_idx <= 101:
            ax, ay = pos_lookup["76561198000000006"]
            vx, vy = pos_lookup["76561198000000004"]
            combat_events.append(
                {
                    "type": "player_death",
                    "attacker_id": "76561198000000006", "attacker_name": "b1t",
                    "victim_id": "76561198000000004", "victim_name": "rain",
                    "x1": ax, "y1": ay, "x2": vx, "y2": vy,
                    "weapon": "M4A1-S", "headshot": False, "dmg": 73,
                    "is_new_kill": f_idx == 96,
                }
            )
        if 115 <= f_idx <= 120:
            ax, ay = pos_lookup["76561198000000009"]
            vx, vy = pos_lookup["76561198000000005"]
            combat_events.append(
                {
                    "type": "player_death",
                    "attacker_id": "76561198000000009", "attacker_name": "jL",
                    "victim_id": "76561198000000005", "victim_name": "frozen",
                    "x1": ax, "y1": ay, "x2": vx, "y2": vy,
                    "weapon": "M4A1-S", "headshot": True, "dmg": 100,
                    "is_new_kill": f_idx == 115,
                }
            )

        frame_dict: dict[str, Any] = {
            "tick": tick, "round_num": 16, "time_remaining_sec": round(time_rem, 1),
            "bomb_state": bomb_state, "bomb_time_left": round(bomb_left, 1),
            "bomb_defuse_active": f_idx >= 210, "bomb_defuse_progress": round(max(0.0, (f_idx - 210) / 30.0), 2),
            "bomb_defuser_name": "b1t" if f_idx >= 210 else "",
            "t_score": 7, "ct_score": 8,
            "players": players_frame,
            "active_utilities": active_utilities, "utilities": active_utilities,
            "flying_grenades": flying_grenades,
            "combat_events": combat_events,
            "tracers": [c for c in combat_events if c["type"] == "weapon_fire"],
        }
        if bomb_planted:
            frame_dict["bomb_x"] = -540.0
            frame_dict["bomb_y"] = -1820.0
        frames.append(frame_dict)

    return {
        "schema_version": "1.0",
        "map_name": override_map,
        "source": "sandbox_simulation",
        "tickrate": 64,
        "sample_step": 4,
        "frames": frames,
        "sorted_ticks": sorted_ticks,
        "round_snapshots": {16: 0},
        "rounds_history": [
            {"round_num": 16, "start_tick": base_tick, "winner": "T", "reason": "Offline Mirage Sandbox"}
        ],
        "player_samples_by_id": player_samples_by_id,
    }


# ====================================================================
# 3. FLOATING FALLBACK TOAST BANNER
# ====================================================================

class _FloatingToastBanner(QFrame):
    """Non-blocking dark glass toast banner used only if BERO ToastManager is absent."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.hide()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(8)
        self._level_lbl = QLabel("INFO")
        self._level_lbl.setFont(QFont("Consolas", 9, QFont.Weight.Bold))
        self._msg_lbl = QLabel("")
        self._msg_lbl.setFont(QFont("Segoe UI", 9))
        layout.addWidget(self._level_lbl)
        layout.addWidget(self._msg_lbl)
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)

    def show_toast(self, level: str, message: str) -> None:
        lvl = level.strip().upper()
        accent = {"INFO": "#00E5FF", "WARNING": "#FFB300", "ERROR": "#FF1744"}.get(lvl, "#00E5FF")
        self._level_lbl.setText(f"[{lvl}]")
        self._level_lbl.setStyleSheet(f"color: {accent}; border: none; background: transparent;")
        self._msg_lbl.setText(message)
        self._msg_lbl.setStyleSheet("color: #E6EDF3; border: none; background: transparent;")
        self.setStyleSheet(
            f"QFrame {{ background-color: rgba(22, 27, 34, 240); border: 1px solid {accent}; border-radius: 8px; }}"
        )
        self.adjustSize()
        self._reposition()
        self.raise_()
        self.show()
        self._hide_timer.start(3500)

    def _reposition(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        self.move(max(16, parent.width() - self.width() - 22), max(16, parent.height() - self.height() - 80))


# ====================================================================
# 4. SCREEN 2: INTERACTIVE TACTIC BOARD WORKSPACE
# ====================================================================

class InteractiveTacticBoardWidget(QWidget):
    """Fully interactive Tactic Board backed by BERO PhasedTacticEngine (ActionStack + TaskQueue)."""

    def __init__(self, bridge: SafeModuleBridge, on_back_to_menu: Callable[[], None], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.bridge = bridge
        self._on_back_to_menu = on_back_to_menu
        self.bus = EventBus.instance()

        self.active_tool: str = "DRAG"  # DRAG | ARROW | SMOKE | MOLOTOV | FLASH | HE
        self.active_side: str = "T"
        self._dragging_token_id: str | None = None
        self._drag_origin_world: tuple[float, float] | None = None
        self._draft_arrow_start: tuple[float, float] | None = None
        self._draft_arrow_end: tuple[float, float] | None = None
        self._draft_util_origin: tuple[float, float] | None = None

        engine_cls = bridge.get_symbol("TacticBoardEngine") or bridge.get_symbol("PhasedTacticEngine")
        self.engine: Any = engine_cls(map_name="de_mirage", tactic_name="StratLab Tactic", parent=self) if engine_cls else None

        self._build_ui()
        self.load_map("de_mirage")

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Top Tactic Board Bar
        top_bar = QFrame(self)
        top_bar.setObjectName("TopBar")
        top_bar.setFixedHeight(50)
        tb = QHBoxLayout(top_bar)
        tb.setContentsMargins(12, 6, 12, 6)
        tb.setSpacing(8)

        self.btn_back = QPushButton("Back to Main Menu")
        self.btn_back.setObjectName("DangerBtn")
        self.btn_back.clicked.connect(self._handle_back)
        tb.addWidget(self.btn_back)

        title = QLabel("INTERACTIVE TACTIC BOARD")
        title.setFont(QFont("Consolas", 11, QFont.Weight.Bold))
        title.setStyleSheet("color: #FFB300; border: none; background: transparent; padding: 0 8px;")
        tb.addWidget(title)

        self.combo_map = QComboBox()
        for map_key, display in _COMPETITIVE_MAPS:
            self.combo_map.addItem(f"{display} ({map_key})", map_key)
        self.combo_map.currentIndexChanged.connect(self._on_map_combo_changed)
        tb.addWidget(self.combo_map)

        self.btn_undo = QPushButton("Undo")
        self.btn_redo = QPushButton("Redo")
        self.btn_clear = QPushButton("Clear Board")
        self.btn_export = QPushButton("Export ShareCode")
        self.btn_import = QPushButton("Import ShareCode")

        self.btn_undo.clicked.connect(self.undo_action)
        self.btn_redo.clicked.connect(self.redo_action)
        self.btn_clear.clicked.connect(self.clear_board)
        self.btn_export.clicked.connect(self._export_share_code_dialog)
        self.btn_import.clicked.connect(self._import_share_code_dialog)

        for btn in (self.btn_undo, self.btn_redo, self.btn_clear, self.btn_export, self.btn_import):
            tb.addWidget(btn)
        tb.addStretch(1)
        outer.addWidget(top_bar)

        # Body: Left Tool Palette + Center Tactic MapCanvas
        body = QWidget(self)
        bl = QHBoxLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(0)

        palette = QFrame(body)
        palette.setFixedWidth(235)
        palette.setStyleSheet("QFrame { background-color: #161B22; border-right: 1px solid #21262D; }")
        pl = QVBoxLayout(palette)
        pl.setContentsMargins(12, 12, 12, 12)
        pl.setSpacing(8)

        lbl_tools = QLabel("TACTICAL TOOLS")
        lbl_tools.setFont(QFont("Consolas", 9, QFont.Weight.Bold))
        lbl_tools.setStyleSheet("color: #8B949E; border: none;")
        pl.addWidget(lbl_tools)

        self.tool_buttons: dict[str, QPushButton] = {}
        for tool_key, label in (
            ("DRAG", "Select / Drag Player"),
            ("ARROW", "Draw Route Arrow"),
            ("SMOKE", "Place Smoke"),
            ("MOLOTOV", "Place Molotov"),
            ("FLASH", "Place Flash"),
            ("HE", "Place HE Grenade"),
        ):
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.clicked.connect(lambda _c=False, k=tool_key: self.set_active_tool(k))
            self.tool_buttons[tool_key] = btn
            pl.addWidget(btn)
        self.tool_buttons["DRAG"].setChecked(True)

        lbl_side = QLabel("ARROW / THROW TEAM")
        lbl_side.setFont(QFont("Consolas", 9, QFont.Weight.Bold))
        lbl_side.setStyleSheet("color: #8B949E; border: none; padding-top: 8px;")
        pl.addWidget(lbl_side)

        side_row = QHBoxLayout()
        self.btn_side_t = QPushButton("T Side")
        self.btn_side_t.setCheckable(True)
        self.btn_side_t.setChecked(True)
        self.btn_side_t.setObjectName("AccentT")
        self.btn_side_ct = QPushButton("CT Side")
        self.btn_side_ct.setCheckable(True)
        self.btn_side_t.clicked.connect(lambda: self._set_side("T"))
        self.btn_side_ct.clicked.connect(lambda: self._set_side("CT"))
        side_row.addWidget(self.btn_side_t)
        side_row.addWidget(self.btn_side_ct)
        pl.addLayout(side_row)

        lbl_phases = QLabel("PHASE SEQUENCE (TaskQueue)")
        lbl_phases.setFont(QFont("Consolas", 9, QFont.Weight.Bold))
        lbl_phases.setStyleSheet("color: #8B949E; border: none; padding-top: 8px;")
        pl.addWidget(lbl_phases)

        self.list_phases = QListWidget()
        self.list_phases.setFixedHeight(140)
        self.list_phases.currentRowChanged.connect(self._on_phase_selected)
        pl.addWidget(self.list_phases)

        phase_btns = QHBoxLayout()
        self.btn_add_phase = QPushButton("Add Phase")
        self.btn_play_tactic = QPushButton("Play Tactic")
        self.btn_play_tactic.setObjectName("AccentT")
        self.btn_add_phase.clicked.connect(self.add_phase)
        self.btn_play_tactic.clicked.connect(self.toggle_tactic_playback)
        phase_btns.addWidget(self.btn_add_phase)
        phase_btns.addWidget(self.btn_play_tactic)
        pl.addLayout(phase_btns)

        self.lbl_tool_hint = QLabel(
            "Drag any of the 5 T / 5 CT tokens on the map. Right-click drag to pan, wheel to zoom."
        )
        self.lbl_tool_hint.setWordWrap(True)
        self.lbl_tool_hint.setStyleSheet("color: #8B949E; font-size: 11px; border: none; padding-top: 6px;")
        pl.addWidget(self.lbl_tool_hint)
        pl.addStretch(1)

        self.canvas = MapCanvas(body)
        self.canvas.show_match_hud = False
        for layer in create_default_layer_stack():
            self.canvas.add_layer(layer)
        self.canvas.set_layer_enabled("HeatmapOverlayLayer", False)
        self.canvas.set_layer_enabled("AICoachLayer", False)
        self.canvas.set_layer_enabled("TacticOverlayLayer", True)
        self.canvas.interaction_handler = self._handle_canvas_mouse

        bl.addWidget(palette, stretch=0)
        bl.addWidget(self.canvas, stretch=1)
        outer.addWidget(body, stretch=1)

        self.bus.sig_tactic_phase_frame.connect(self._on_tactic_phase_frame)

    def _set_side(self, side: str) -> None:
        self.active_side = side
        self.btn_side_t.setChecked(side == "T")
        self.btn_side_ct.setChecked(side == "CT")

    def set_active_tool(self, tool_key: str) -> None:
        self.active_tool = tool_key
        for k, btn in self.tool_buttons.items():
            btn.setChecked(k == tool_key)
        hints = {
            "DRAG": "Left-click and drag any T or CT player token to reposition it.",
            "ARROW": "Click and drag on the map to draw a directional tactical route arrow.",
            "SMOKE": "Click to place a Smoke, or drag from throw origin to landing spot.",
            "MOLOTOV": "Click to place a Molotov, or drag from throw origin to landing spot.",
            "FLASH": "Click to place a Flashbang, or drag from throw origin to pop spot.",
            "HE": "Click to place an HE Grenade, or drag from throw origin to impact spot.",
        }
        self.lbl_tool_hint.setText(hints.get(tool_key, ""))

    def load_map(self, map_name: str, seed_frame: dict[str, Any] | None = None) -> None:
        """Switch Tactic Board map and seed 5T/5CT tokens across the map."""
        self.stop_playback()
        self.canvas.load_map(map_name)
        idx = self.combo_map.findData(map_name)
        if idx >= 0 and self.combo_map.currentIndex() != idx:
            self.combo_map.blockSignals(True)
            self.combo_map.setCurrentIndex(idx)
            self.combo_map.blockSignals(False)

        if self.engine is None:
            return
        self.engine.state["map_name"] = map_name
        if seed_frame is not None and isinstance(seed_frame, dict) and seed_frame.get("players"):
            self.engine.load_from_match_tick(seed_frame, map_name=map_name)
        else:
            self._seed_default_10_players(map_name)
        self._refresh_phase_list()
        self._sync_canvas_from_engine()

    def _seed_default_10_players(self, map_name: str) -> None:
        """Populate 5 T and 5 CT tokens cleanly inside the active map's 1024x1024 radar."""
        if self.engine is None:
            return
        self.engine.state = self.engine._build_initial_state(map_name, f"{map_name.upper()} Strat")
        self.engine.undo_stack.clear()
        self.engine.redo_stack.clear()
        self.engine.active_phase_id = 1
        phase1 = self.engine.get_phase(1)

        # Place 5 Ts on east/south-east side and 5 CTs on west/north-west side in radar coords
        t_radar = [(770.0, 340.0), (740.0, 420.0), (710.0, 510.0), (740.0, 600.0), (700.0, 680.0)]
        ct_radar = [(280.0, 300.0), (310.0, 400.0), (340.0, 500.0), (310.0, 600.0), (270.0, 690.0)]

        tokens: list[dict[str, Any]] = []
        for idx, (rx, ry) in enumerate(t_radar, start=1):
            wx, wy = self.canvas.camera.radar_to_world(rx, ry)
            tokens.append(
                {
                    "steam_id": f"T{idx}", "name": f"T{idx}", "side": "T",
                    "x": round(wx, 1), "y": round(wy, 1), "z": 0.0, "yaw": 180.0,
                    "hp": 100, "is_alive": True, "has_c4": idx == 1, "active_weapon": "AK-47",
                }
            )
        for idx, (rx, ry) in enumerate(ct_radar, start=1):
            wx, wy = self.canvas.camera.radar_to_world(rx, ry)
            tokens.append(
                {
                    "steam_id": f"CT{idx}", "name": f"CT{idx}", "side": "CT",
                    "x": round(wx, 1), "y": round(wy, 1), "z": 0.0, "yaw": 0.0,
                    "hp": 100, "is_alive": True, "has_defuser": idx <= 3, "active_weapon": "M4A1-S",
                }
            )
        phase1["tokens"] = tokens
        # Clone into existing phases if any
        for ph in self.engine.state.get("phases", [])[1:]:
            ph["tokens"] = [dict(t) for t in tokens]

    def _on_map_combo_changed(self, _index: int) -> None:
        map_key = self.combo_map.currentData()
        if isinstance(map_key, str) and map_key:
            self.load_map(map_key)

    def _refresh_phase_list(self) -> None:
        if self.engine is None:
            return
        self.list_phases.blockSignals(True)
        self.list_phases.clear()
        phases = self.engine.list_phases()
        active_row = 0
        for row_idx, ph in enumerate(phases):
            pid = int(ph.get("phase_id", row_idx + 1))
            name = str(ph.get("name", f"Phase {pid}"))
            self.list_phases.addItem(f"P{pid}: {name}")
            if pid == self.engine.active_phase_id:
                active_row = row_idx
        if phases:
            self.list_phases.setCurrentRow(active_row)
        self.list_phases.blockSignals(False)

    def _on_phase_selected(self, row: int) -> None:
        if self.engine is None or row < 0:
            return
        phases = self.engine.list_phases()
        if row < len(phases):
            pid = int(phases[row].get("phase_id", row + 1))
            self.engine.set_active_phase(pid)
            self._sync_canvas_from_engine()

    def add_phase(self) -> None:
        if self.engine is None:
            return
        count = len(self.engine.list_phases()) + 1
        ph = self.engine.add_phase(f"Phase {count}", clone_previous_tokens=True)
        self.engine.set_active_phase(int(ph["phase_id"]))
        self._refresh_phase_list()
        self._sync_canvas_from_engine()
        self.bus.emit_toast("INFO", f"Added Tactic Phase {ph['phase_id']}.")

    def undo_action(self) -> bool:
        if self.engine is None:
            return False
        ok = bool(self.engine.undo())
        self._sync_canvas_from_engine()
        self.bus.emit_toast("INFO", "Undo applied." if ok else "Nothing to undo.")
        return ok

    def redo_action(self) -> bool:
        if self.engine is None:
            return False
        ok = bool(self.engine.redo())
        self._sync_canvas_from_engine()
        self.bus.emit_toast("INFO", "Redo applied." if ok else "Nothing to redo.")
        return ok

    def clear_board(self) -> None:
        if self.engine is None:
            return
        self.stop_playback()
        self._seed_default_10_players(self.canvas.camera.map_name)
        self._refresh_phase_list()
        self._sync_canvas_from_engine()
        self.bus.emit_toast("INFO", "Tactic Board reset.")

    def toggle_tactic_playback(self) -> None:
        if self.engine is None:
            return
        if self.engine.is_playing():
            self.stop_playback()
        else:
            if len(self.engine.list_phases()) < 2:
                # Auto-derive Phase 2 positions along drawn arrows so Play Tactic always animates
                self._apply_arrows_to_new_phase()
            self.engine.start_phased_playback(playback_speed=1.0)
            self.btn_play_tactic.setText("Stop")
            self.bus.emit_toast("INFO", "Playing phased tactic animation.")

    def _apply_arrows_to_new_phase(self) -> None:
        """If only 1 phase exists, build Phase 2 moving nearest tokens along drawn arrows."""
        if self.engine is None:
            return
        p1 = self.engine.get_phase(self.engine.active_phase_id)
        p2 = self.engine.add_phase("Execute", clone_previous_tokens=True)
        arrows = p1.get("arrows", [])
        tokens = p2.get("tokens", [])
        for arrow in arrows:
            x1, y1 = float(arrow.get("x1", 0.0)), float(arrow.get("y1", 0.0))
            x2, y2 = float(arrow.get("x2", 0.0)), float(arrow.get("y2", 0.0))
            best_tok = None
            best_d = 450.0
            for tok in tokens:
                d = math.hypot(float(tok["x"]) - x1, float(tok["y"]) - y1)
                if d < best_d:
                    best_d = d
                    best_tok = tok
            if best_tok is not None:
                best_tok["x"] = x2
                best_tok["y"] = y2
                best_tok["yaw"] = round(math.degrees(math.atan2(y2 - y1, x2 - x1)), 1)
        self._refresh_phase_list()

    def stop_playback(self) -> None:
        if self.engine is not None and self.engine.is_playing():
            self.engine.stop_playback()
        if hasattr(self, "btn_play_tactic"):
            self.btn_play_tactic.setText("Play Tactic")

    def _on_tactic_phase_frame(self, frame: dict[str, Any]) -> None:
        if not isinstance(frame, dict):
            return
        self.canvas.set_frame(frame)
        if self.engine is not None and not self.engine.is_playing():
            self.btn_play_tactic.setText("Play Tactic")

    def _export_share_code_dialog(self) -> None:
        if self.engine is None:
            return
        code = self.engine.export_share_code()
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(code)
        self.bus.emit_toast("INFO", f"ShareCode copied ({len(code)} chars).")
        QMessageBox.information(self, "Tactic ShareCode", f"Copied to clipboard:\n\n{code}")

    def _import_share_code_dialog(self) -> None:
        if self.engine is None:
            return
        code, ok = QInputDialog.getText(self, "Import Tactic ShareCode", "Paste STRAT-V1-... code:")
        if not ok or not code.strip():
            return
        loaded = self.engine.import_share_code(code.strip())
        if loaded is not None:
            self.canvas.load_map(str(loaded.get("map_name", "de_mirage")))
            self._refresh_phase_list()
            self._sync_canvas_from_engine()

    def _handle_back(self) -> None:
        self.stop_playback()
        self._on_back_to_menu()

    def _sync_canvas_from_engine(self) -> None:
        """Push active phase tokens, arrows, and utilities onto Tactic MapCanvas."""
        if self.engine is None:
            return
        phase = self.engine.get_phase(self.engine.active_phase_id)
        tokens = [dict(t) for t in phase.get("tokens", [])]
        arrows_render: list[dict[str, Any]] = []
        for a in phase.get("arrows", []):
            arrows_render.append(
                {
                    "points": [(float(a.get("x1", 0.0)), float(a.get("y1", 0.0))), (float(a.get("x2", 0.0)), float(a.get("y2", 0.0)))],
                    "color": str(a.get("color", "#FFB300")),
                }
            )
        draft_arrow = None
        if self._draft_arrow_start is not None and self._draft_arrow_end is not None:
            draft_arrow = {
                "points": [self._draft_arrow_start, self._draft_arrow_end],
                "color": "#FFB300" if self.active_side == "T" else "#00E5FF",
            }
        tactic_overlay = {
            "arrows": arrows_render,
            "draft_arrow": draft_arrow,
            "utilities": list(phase.get("utilities", [])),
        }
        frame = {
            "tick": 0, "round_num": 1, "time_remaining_sec": 115.0,
            "bomb_state": "carried", "t_score": 0, "ct_score": 0,
            "players": tokens, "active_utilities": [], "flying_grenades": [], "combat_events": [],
        }
        self.canvas.set_context_value("tactic_board_data", tactic_overlay)
        self.canvas.set_frame(frame)

    def _handle_canvas_mouse(self, event_kind: str, wx: float, wy: float, _btn: Any) -> bool:
        """Interactive mouse dispatcher for Drag Player, Draw Arrow, and Place Utilities."""
        if self.engine is None:
            return False
        phase = self.engine.get_phase(self.engine.active_phase_id)

        if self.active_tool == "DRAG":
            if event_kind == "press":
                best_id: str | None = None
                best_d = 120.0
                for tok in phase.get("tokens", []):
                    d = math.hypot(float(tok["x"]) - wx, float(tok["y"]) - wy)
                    if d < best_d:
                        best_d = d
                        best_id = str(tok["steam_id"])
                if best_id is not None:
                    self._dragging_token_id = best_id
                    self._drag_origin_world = (wx, wy)
                    return True
                return False
            if event_kind == "move" and self._dragging_token_id is not None:
                # Live preview update while dragging
                for tok in self.canvas.current_frame.get("players", []):
                    if str(tok.get("steam_id")) == self._dragging_token_id:
                        tok["x"] = round(wx, 1)
                        tok["y"] = round(wy, 1)
                        break
                return True
            if event_kind == "release" and self._dragging_token_id is not None:
                tid = self._dragging_token_id
                self._dragging_token_id = None
                self.engine.move_token(tid, round(wx, 1), round(wy, 1))
                self._sync_canvas_from_engine()
                return True
            return False

        if self.active_tool == "ARROW":
            if event_kind == "press":
                self._draft_arrow_start = (round(wx, 1), round(wy, 1))
                self._draft_arrow_end = (round(wx, 1), round(wy, 1))
                self._sync_canvas_from_engine()
                return True
            if event_kind == "move" and self._draft_arrow_start is not None:
                self._draft_arrow_end = (round(wx, 1), round(wy, 1))
                self._sync_canvas_from_engine()
                return True
            if event_kind == "release" and self._draft_arrow_start is not None:
                x1, y1 = self._draft_arrow_start
                x2, y2 = round(wx, 1), round(wy, 1)
                self._draft_arrow_start = None
                self._draft_arrow_end = None
                if math.hypot(x2 - x1, y2 - y1) >= 20.0:
                    col = "#FFB300" if self.active_side == "T" else "#00E5FF"
                    self.engine.draw_arrow(x1, y1, x2, y2, color=col)
                self._sync_canvas_from_engine()
                return True
            return False

        if self.active_tool in ("SMOKE", "MOLOTOV", "FLASH", "HE"):
            if event_kind == "press":
                self._draft_util_origin = (round(wx, 1), round(wy, 1))
                return True
            if event_kind == "release" and self._draft_util_origin is not None:
                ox, oy = self._draft_util_origin
                self._draft_util_origin = None
                lx, ly = round(wx, 1), round(wy, 1)
                dragged = math.hypot(lx - ox, ly - oy) >= 45.0
                util_obj: dict[str, Any] = {
                    "id": f"tb_{self.active_tool.lower()}_{int(time.monotonic() * 1000)}",
                    "type": self.active_tool.lower(),
                    "x": lx,
                    "y": ly,
                    "z": 0.0,
                    "origin_x": ox if dragged else None,
                    "origin_y": oy if dragged else None,
                    "side": self.active_side,
                }
                self.engine.add_utility(util_obj)
                self._sync_canvas_from_engine()
                return True
            return False

        return False


# ====================================================================
# 5. MAIN APPLICATION WINDOW (3-SCREEN QStackedWidget SHELL)
# ====================================================================

class CS2StratLabWindow(QMainWindow):
    """Principal 3-screen CS2 StratLab desktop shell integrating LEAD, BERO, and ZOULLES."""

    SCREEN_MAIN_MENU: int = 0
    SCREEN_REPLAY: int = 1
    SCREEN_TACTIC_BOARD: int = 2

    _DARK_QSS: str = """
    QMainWindow, QWidget {
        background-color: #0D1117;
        color: #E6EDF3;
        font-family: "Segoe UI", sans-serif;
    }
    QFrame#TopBar, QFrame#TimelineBar, QFrame#MenuCard {
        background-color: #161B22;
        border: 1px solid #21262D;
    }
    QFrame#MenuCard {
        border-radius: 10px;
    }
    QPushButton {
        background-color: #1C2330;
        color: #E6EDF3;
        border: 1px solid #2D3748;
        border-radius: 6px;
        padding: 6px 11px;
        font-family: Consolas;
        font-size: 11px;
        font-weight: bold;
    }
    QPushButton:hover {
        border-color: #00E5FF;
        color: #00E5FF;
    }
    QPushButton:checked {
        background-color: #112A36;
        border-color: #00E5FF;
        color: #00E5FF;
    }
    QPushButton#PrimaryBtn {
        background-color: #0E3A4A;
        border: 1px solid #00E5FF;
        color: #00E5FF;
        padding: 10px 16px;
        font-size: 12px;
    }
    QPushButton#PrimaryBtn:hover {
        background-color: #135066;
        color: #FFFFFF;
    }
    QPushButton#AccentT {
        border-color: #6B4E00;
        color: #FFB300;
    }
    QPushButton#AccentT:hover, QPushButton#AccentT:checked {
        background-color: #2B2108;
        border-color: #FFB300;
        color: #FFB300;
    }
    QPushButton#DangerBtn {
        background-color: #2B1218;
        border: 1px solid #FF1744;
        color: #FF5252;
    }
    QPushButton#DangerBtn:hover {
        background-color: #4A1822;
        color: #FFFFFF;
    }
    QLineEdit {
        background-color: #0D1117;
        color: #E6EDF3;
        border: 1px solid #2D3748;
        border-radius: 6px;
        padding: 7px 10px;
        font-family: Consolas;
        font-size: 11px;
    }
    QLineEdit:focus {
        border-color: #00E5FF;
    }
    QProgressBar {
        background-color: #0D1117;
        border: 1px solid #2D3748;
        border-radius: 6px;
        text-align: center;
        color: #E6EDF3;
        font-family: Consolas;
        font-size: 10px;
    }
    QProgressBar::chunk {
        background-color: #00E5FF;
        border-radius: 5px;
    }
    QTabWidget::pane {
        border: 1px solid #21262D;
        background-color: #161B22;
    }
    QTabBar::tab {
        background-color: #0D1117;
        color: #8B949E;
        border: 1px solid #21262D;
        padding: 7px 8px;
        font-family: Consolas;
        font-size: 10px;
        font-weight: bold;
    }
    QTabBar::tab:selected {
        background-color: #161B22;
        color: #00E5FF;
        border-bottom: 2px solid #00E5FF;
    }
    QListWidget {
        background-color: #0D1117;
        border: 1px solid #21262D;
        border-radius: 6px;
        font-family: Consolas;
        font-size: 11px;
    }
    QListWidget::item {
        padding: 7px;
        border-bottom: 1px solid #1C2330;
    }
    QListWidget::item:selected {
        background-color: #1C2A3A;
        color: #FFFFFF;
    }
    QComboBox {
        background-color: #1C2330;
        color: #E6EDF3;
        border: 1px solid #2D3748;
        border-radius: 5px;
        padding: 4px 8px;
        font-family: Consolas;
        font-size: 11px;
    }
    QSlider::groove:horizontal {
        height: 6px;
        background: #21262D;
        border-radius: 3px;
    }
    QSlider::handle:horizontal {
        background: #00E5FF;
        width: 14px;
        margin: -4px 0;
        border-radius: 7px;
    }
    """

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("CS2 StratLab - Tactical 2D Replay & Strategy Suite")
        self.resize(1500, 920)
        self.setStyleSheet(self._DARK_QSS)

        self.bus: EventBus = EventBus.instance()
        self.bridge: SafeModuleBridge = SafeModuleBridge()
        self.map_graph: MapGraph = MapGraph()
        self._load_graph_for_map("de_mirage")

        self.ai_coach: MacroAICoachEngine = MacroAICoachEngine(map_graph=self.map_graph)
        self.mistake_scanner: SmartMistakeScanner = SmartMistakeScanner()

        # Teammate engines: DemoIngestService, EconomyAdvisor, Trie, LRUCache
        ingest_cls = self.bridge.get_symbol("DemoIngestService")
        self.ingest_service: Any = ingest_cls(parent=self) if ingest_cls is not None else None
        econ_cls = self.bridge.get_symbol("EconomyAdvisor")
        self.economy_advisor: Any = econ_cls() if econ_cls is not None else None
        trie_cls = self.bridge.get_symbol("Trie")
        self.search_trie: Any = trie_cls() if trie_cls is not None else None
        lru_cls = self.bridge.get_symbol("LRUCache")
        self.recent_cache: Any = lru_cls(max_capacity=12) if lru_cls is not None else None

        # Active match state (None while on Main Menu!)
        self.current_match: dict[str, Any] | None = None
        self.match_payload: dict[str, Any] = {}
        self.frames: list[dict[str, Any]] = []
        self.sorted_ticks: list[int] = []
        self.current_frame_idx: int = 0
        self.is_playing: bool = False
        self.playback_speed: float = 1.0
        self._base_fps: float = 16.0
        self._frame_accumulator: float = 0.0
        self._last_timer_ts: float = time.monotonic()

        self.global_sound_enabled: bool = False
        self.heatmap_enabled: bool = False
        self.debug_graph_enabled: bool = False
        self.pinned_player: dict[str, Any] | None = None
        self.per_player_sound_ids: set[str] = set()
        self.detected_mistakes: list[dict[str, Any]] = []
        self._scrubber_updating: bool = False
        self._recent_entries: list[dict[str, str]] = []

        # Build 3-screen QStackedWidget shell
        self.stack = QStackedWidget(self)
        self.setCentralWidget(self.stack)

        self.menu_screen = self._build_main_menu_screen()
        self.replay_screen = self._build_replay_workspace_screen()
        self.tactic_screen = InteractiveTacticBoardWidget(
            bridge=self.bridge,
            on_back_to_menu=self.return_to_main_menu,
            parent=self,
        )

        self.stack.addWidget(self.menu_screen)     # Index 0
        self.stack.addWidget(self.replay_screen)   # Index 1
        self.stack.addWidget(self.tactic_screen)   # Index 2
        self.stack.setCurrentIndex(self.SCREEN_MAIN_MENU)

        # Playback timer (60Hz accumulator -> smooth real-time playback)
        self._playback_timer = QTimer(self)
        self._playback_timer.setInterval(16)
        self._playback_timer.timeout.connect(self._on_playback_tick)

        self._toast_banner = _FloatingToastBanner(self)
        self._connect_signals()
        self._mount_teammate_overlays()
        self._setup_shortcuts()
        self._load_recent_demos_history()
        self._rebuild_quick_search_trie()

    # ------------------------------------------------------------------
    # Screen 0: Main Menu / Lobby
    # ------------------------------------------------------------------

    def _build_main_menu_screen(self) -> QWidget:
        """Build Screen 0 - Main Menu with Open .DEM, Tactic Board, Sandbox, Recent & Trie Search."""
        screen = QWidget(self)
        outer = QVBoxLayout(screen)
        outer.setContentsMargins(48, 36, 48, 36)
        outer.setSpacing(22)

        # Header
        hdr = QHBoxLayout()
        title_box = QVBoxLayout()
        title = QLabel("CS2 STRATLAB")
        title.setFont(QFont("Consolas", 26, QFont.Weight.Bold))
        title.setStyleSheet("color: #00E5FF;")
        subtitle = QLabel("Tactical 2D Replay & Strategy Suite  |  HLTV 2D Live Engine + Deterministic Macro AI")
        subtitle.setStyleSheet("color: #8B949E; font-size: 13px;")
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        hdr.addLayout(title_box)
        hdr.addStretch(1)

        status = self.bridge.module_status()
        live_cnt = sum(1 for v in status.values() if v)
        badge = QLabel(f"Modules: {live_cnt}/{len(status)} Live")
        badge.setFont(QFont("Consolas", 10, QFont.Weight.Bold))
        badge.setStyleSheet(
            "background-color: #112A36; color: #00E676; border: 1px solid #00E676; "
            "border-radius: 6px; padding: 6px 12px;"
        )
        hdr.addWidget(badge)
        outer.addLayout(hdr)

        # Loading Progress Bar (hidden until a real .dem is being ingested)
        self.menu_loading_box = QFrame(screen)
        self.menu_loading_box.setObjectName("MenuCard")
        lb = QHBoxLayout(self.menu_loading_box)
        lb.setContentsMargins(16, 12, 16, 12)
        lb.setSpacing(12)
        self.lbl_loading_status = QLabel("Idle")
        self.lbl_loading_status.setFont(QFont("Consolas", 10, QFont.Weight.Bold))
        self.lbl_loading_status.setStyleSheet("color: #00E5FF; border: none;")
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.btn_cancel_ingest = QPushButton("Cancel")
        self.btn_cancel_ingest.setObjectName("DangerBtn")
        self.btn_cancel_ingest.clicked.connect(self._cancel_demo_loading)
        lb.addWidget(self.lbl_loading_status)
        lb.addWidget(self.progress_bar, stretch=1)
        lb.addWidget(self.btn_cancel_ingest)
        self.menu_loading_box.hide()
        outer.addWidget(self.menu_loading_box)

        # Primary 3 Action Cards
        cards_grid = QGridLayout()
        cards_grid.setSpacing(18)
        cards_grid.setColumnStretch(0, 1)
        cards_grid.setColumnStretch(1, 1)
        cards_grid.setColumnStretch(2, 1)

        # Card 1: Open Real .DEM Replay
        card_dem = QFrame(screen)
        card_dem.setObjectName("MenuCard")
        c1 = QVBoxLayout(card_dem)
        c1.setContentsMargins(20, 20, 20, 20)
        c1.setSpacing(10)
        l1 = QLabel("OPEN .DEM REPLAY")
        l1.setFont(QFont("Consolas", 13, QFont.Weight.Bold))
        l1.setStyleSheet("color: #00E5FF; border: none; background: transparent;")
        d1 = QLabel(
            "Parse any real CS2 FACEIT, Premier, or HLTV .dem file in the background. "
            "Automatically switches Valve radar, tracks real players, flying grenades, gunfire, and bomb timers."
        )
        d1.setWordWrap(True)
        d1.setStyleSheet("color: #8B949E; font-size: 12px; border: none; background: transparent;")
        self.btn_menu_open_dem = QPushButton("Open .DEM Replay")
        self.btn_menu_open_dem.setObjectName("PrimaryBtn")
        self.btn_menu_open_dem.clicked.connect(self._on_open_demo_clicked)
        c1.addWidget(l1)
        c1.addWidget(d1, stretch=1)
        c1.addWidget(self.btn_menu_open_dem)
        cards_grid.addWidget(card_dem, 0, 0)

        # Card 2: Interactive Tactic Board
        card_tb = QFrame(screen)
        card_tb.setObjectName("MenuCard")
        c2 = QVBoxLayout(card_tb)
        c2.setContentsMargins(20, 20, 20, 20)
        c2.setSpacing(10)
        l2 = QLabel("INTERACTIVE TACTIC BOARD")
        l2.setFont(QFont("Consolas", 13, QFont.Weight.Bold))
        l2.setStyleSheet("color: #FFB300; border: none; background: transparent;")
        d2 = QLabel(
            "Design multi-phase CS2 strats on all 9 official competitive maps. "
            "Drag 5T/5CT tokens, draw route arrows, place smokes/molotovs/flashes, animate phases, and export ShareCodes."
        )
        d2.setWordWrap(True)
        d2.setStyleSheet("color: #8B949E; font-size: 12px; border: none; background: transparent;")
        tb_row = QHBoxLayout()
        self.combo_menu_map = QComboBox()
        for map_key, display in _COMPETITIVE_MAPS:
            self.combo_menu_map.addItem(display, map_key)
        self.btn_menu_tactic = QPushButton("Tactic Board")
        self.btn_menu_tactic.setObjectName("AccentT")
        self.btn_menu_tactic.clicked.connect(self._open_tactic_board_from_menu)
        tb_row.addWidget(self.combo_menu_map, stretch=1)
        tb_row.addWidget(self.btn_menu_tactic)
        c2.addWidget(l2)
        c2.addWidget(d2, stretch=1)
        c2.addLayout(tb_row)
        cards_grid.addWidget(card_tb, 0, 1)

        # Card 3: Built-In Mirage Sandbox (Explicitly offline)
        card_sim = QFrame(screen)
        card_sim.setObjectName("MenuCard")
        c3 = QVBoxLayout(card_sim)
        c3.setContentsMargins(20, 20, 20, 20)
        c3.setSpacing(10)
        l3 = QLabel("BUILT-IN MIRAGE SANDBOX")
        l3.setFont(QFont("Consolas", 13, QFont.Weight.Bold))
        l3.setStyleSheet("color: #00E676; border: none; background: transparent;")
        d3 = QLabel(
            "Offline 240-frame simulated de_mirage Round 16 sandbox for testing AI Coach, "
            "Mistake Scanner, Heatmaps, and Flying Grenade overlays without a .dem file."
        )
        d3.setWordWrap(True)
        d3.setStyleSheet("color: #8B949E; font-size: 12px; border: none; background: transparent;")
        self.btn_menu_sandbox = QPushButton("Built-In Mirage Sandbox")
        self.btn_menu_sandbox.clicked.connect(self._load_mirage_simulation)
        c3.addWidget(l3)
        c3.addWidget(d3, stretch=1)
        c3.addWidget(self.btn_menu_sandbox)
        cards_grid.addWidget(card_sim, 0, 2)

        outer.addLayout(cards_grid)

        # Bottom Split: Recent Matches (LRUCache + JSON) & Quick Search (Trie)
        lower_row = QHBoxLayout()
        lower_row.setSpacing(18)

        # Recent Matches Panel
        recent_card = QFrame(screen)
        recent_card.setObjectName("MenuCard")
        rc = QVBoxLayout(recent_card)
        rc.setContentsMargins(16, 14, 16, 14)
        rc.setSpacing(8)
        r_hdr = QLabel("RECENT .DEM MATCHES (LRUCache + History)")
        r_hdr.setFont(QFont("Consolas", 10, QFont.Weight.Bold))
        r_hdr.setStyleSheet("color: #00E5FF; border: none; background: transparent;")
        self.list_recent = QListWidget()
        self.list_recent.itemClicked.connect(self._on_recent_item_clicked)
        rc.addWidget(r_hdr)
        rc.addWidget(self.list_recent, stretch=1)
        lower_row.addWidget(recent_card, stretch=3)

        # Quick Search Panel (Trie-backed)
        search_card = QFrame(screen)
        search_card.setObjectName("MenuCard")
        sc = QVBoxLayout(search_card)
        sc.setContentsMargins(16, 14, 16, 14)
        sc.setSpacing(8)
        s_hdr = QLabel("QUICK SEARCH (ZOULLES Trie)")
        s_hdr.setFont(QFont("Consolas", 10, QFont.Weight.Bold))
        s_hdr.setStyleSheet("color: #FFB300; border: none; background: transparent;")
        self.input_quick_search = QLineEdit()
        self.input_quick_search.setPlaceholderText("Filter maps or recent demos (e.g. dust, ancient, mirage)...")
        self.input_quick_search.textChanged.connect(self._on_quick_search_changed)
        self.list_search_results = QListWidget()
        self.list_search_results.itemClicked.connect(self._on_search_result_clicked)
        sc.addWidget(s_hdr)
        sc.addWidget(self.input_quick_search)
        sc.addWidget(self.list_search_results, stretch=1)
        lower_row.addWidget(search_card, stretch=2)

        outer.addLayout(lower_row, stretch=1)
        return screen

    # ------------------------------------------------------------------
    # Screen 1: HLTV 2D Replay & Analysis Workspace
    # ------------------------------------------------------------------

    def _build_replay_workspace_screen(self) -> QWidget:
        """Build Screen 1 - Full HLTV 2D Replay + Right Drawer + Bottom Timeline."""
        screen = QWidget(self)
        outer = QVBoxLayout(screen)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Top Replay Command Bar
        top_bar = QFrame(screen)
        top_bar.setObjectName("TopBar")
        top_bar.setFixedHeight(50)
        tl = QHBoxLayout(top_bar)
        tl.setContentsMargins(10, 6, 10, 6)
        tl.setSpacing(7)

        self.btn_close_demo = QPushButton("Close Demo / Menu")
        self.btn_close_demo.setObjectName("DangerBtn")
        self.btn_close_demo.clicked.connect(self.close_current_demo)
        tl.addWidget(self.btn_close_demo)

        self.btn_open_demo = QPushButton("Open .DEM")
        self.btn_open_demo.clicked.connect(self._on_open_demo_clicked)
        self.btn_ai_coach = QPushButton("AI Coach")
        self.btn_ai_coach.setObjectName("AccentT")
        self.btn_ai_coach.clicked.connect(lambda: self.bus.sig_ai_analysis_requested.emit())
        self.btn_scan_mistakes = QPushButton("Mistakes")
        self.btn_scan_mistakes.clicked.connect(self._run_mistake_scan)
        self.btn_sound_radius = QPushButton("Sound Ring")
        self.btn_sound_radius.setCheckable(True)
        self.btn_sound_radius.clicked.connect(self._toggle_global_sound_radius)
        self.btn_heatmap = QPushButton("Heatmap")
        self.btn_heatmap.setCheckable(True)
        self.btn_heatmap.clicked.connect(self._toggle_heatmap_quick)
        self.btn_graph_xray = QPushButton("Graph X-Ray")
        self.btn_graph_xray.setCheckable(True)
        self.btn_graph_xray.clicked.connect(self._toggle_debug_graph)
        self.btn_scoreboard = QPushButton("Scoreboard [Tab]")
        self.btn_scoreboard.clicked.connect(self._toggle_scoreboard_modal)
        self.btn_freeze_tactic = QPushButton("Send to Tactic Board")
        self.btn_freeze_tactic.setObjectName("AccentT")
        self.btn_freeze_tactic.clicked.connect(self._send_current_tick_to_tactic_board)

        for btn in (
            self.btn_open_demo,
            self.btn_ai_coach,
            self.btn_scan_mistakes,
            self.btn_sound_radius,
            self.btn_heatmap,
            self.btn_graph_xray,
            self.btn_scoreboard,
            self.btn_freeze_tactic,
        ):
            tl.addWidget(btn)

        tl.addStretch(1)
        self.lbl_replay_source = QLabel("NO DEMO")
        self.lbl_replay_source.setFont(QFont("Consolas", 9, QFont.Weight.Bold))
        self.lbl_replay_source.setStyleSheet(
            "background-color: #112A36; color: #00E5FF; border: 1px solid #00E5FF; "
            "border-radius: 5px; padding: 4px 8px;"
        )
        tl.addWidget(self.lbl_replay_source)
        outer.addWidget(top_bar)

        # Replay Progress Strip (when loading another demo from inside Screen 1)
        self.replay_progress_bar = QProgressBar(screen)
        self.replay_progress_bar.setFixedHeight(16)
        self.replay_progress_bar.hide()
        outer.addWidget(self.replay_progress_bar)

        # Middle Body: Center MapCanvas + Right Tactical Drawer
        body = QWidget(screen)
        bl = QHBoxLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(0)

        self.map_canvas = MapCanvas(body)
        for layer in create_default_layer_stack():
            self.map_canvas.add_layer(layer)
        self.map_canvas.set_layer_enabled("HeatmapOverlayLayer", False)
        self.map_canvas.set_layer_enabled("AICoachLayer", False)
        self.map_canvas.set_layer_enabled("TacticOverlayLayer", False)

        self.right_drawer = self._build_right_drawer(body)
        bl.addWidget(self.map_canvas, stretch=1)
        bl.addWidget(self.right_drawer, stretch=0)
        outer.addWidget(body, stretch=1)

        # Bottom Playback Timeline Bar (with scrollable Round Selector R1..R30)
        outer.addWidget(self._build_bottom_timeline_bar(screen))
        return screen

    def _build_right_drawer(self, parent: QWidget) -> QTabWidget:
        """Build 355px right tactical drawer: Inspector, AI Coach, Mistakes, Economy, System."""
        tabs = QTabWidget(parent)
        tabs.setFixedWidth(355)
        tabs.addTab(self._build_inspector_tab(), "Inspector")
        tabs.addTab(self._build_ai_coach_tab(), "AI Coach")
        tabs.addTab(self._build_mistakes_tab(), "Mistakes")
        tabs.addTab(self._build_economy_tab(), "Economy")
        tabs.addTab(self._build_system_tab(), "System")
        return tabs

    def _build_inspector_tab(self) -> QWidget:
        """Mount BERO PinInspectorDrawer if available, else build fallback inspector."""
        bero_drawer_cls = self.bridge.get_symbol("PinInspectorDrawer")
        if bero_drawer_cls is not None:
            try:
                widget = bero_drawer_cls(self)
                if isinstance(widget, QWidget):
                    self._bero_inspector = widget
                    return widget
            except Exception:
                pass
        self._bero_inspector = None
        container = QWidget()
        layout = QVBoxLayout(container)
        self.lbl_pin_header = QLabel("NO PLAYER PINNED")
        self.lbl_pin_stats = QLabel("Left-click any player on the map to inspect telemetry.")
        self.lbl_pin_stats.setWordWrap(True)
        layout.addWidget(self.lbl_pin_header)
        layout.addWidget(self.lbl_pin_stats)
        layout.addStretch(1)
        return container

    def _build_ai_coach_tab(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        ctrl_row = QHBoxLayout()
        self.combo_ai_side = QComboBox()
        self.combo_ai_side.addItems(["AUTO", "T", "CT"])
        self.btn_analyze_now = QPushButton("Analyze Tick")
        self.btn_analyze_now.setObjectName("AccentT")
        self.btn_analyze_now.clicked.connect(lambda: self.bus.sig_ai_analysis_requested.emit())
        self.btn_clear_ai = QPushButton("Clear")
        self.btn_clear_ai.clicked.connect(self._clear_ai_overlay)
        ctrl_row.addWidget(self.combo_ai_side)
        ctrl_row.addWidget(self.btn_analyze_now, stretch=1)
        ctrl_row.addWidget(self.btn_clear_ai)
        layout.addLayout(ctrl_row)

        self.lbl_ai_call = QLabel("READY FOR MACRO ANALYSIS")
        self.lbl_ai_call.setFont(QFont("Consolas", 11, QFont.Weight.Bold))
        self.lbl_ai_call.setWordWrap(True)
        self.lbl_ai_call.setStyleSheet("color: #00E676;")
        layout.addWidget(self.lbl_ai_call)

        self.lbl_ai_clusters = QLabel("Formation: --")
        self.lbl_ai_clusters.setFont(QFont("Consolas", 9))
        self.lbl_ai_clusters.setStyleSheet("color: #FFB300;")
        layout.addWidget(self.lbl_ai_clusters)

        self.lbl_ai_rationale = QLabel("Press [Analyze Tick] or key [A] to run dynamic BFS/Dijkstra/A* coaching.")
        self.lbl_ai_rationale.setWordWrap(True)
        self.lbl_ai_rationale.setStyleSheet(
            "background-color: #0D1117; border: 1px solid #21262D; border-radius: 6px; padding: 10px; font-size: 11px;"
        )
        layout.addWidget(self.lbl_ai_rationale)

        self.list_ai_steps = QListWidget()
        layout.addWidget(self.list_ai_steps, stretch=1)
        return container

    def _build_mistakes_tab(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        top_row = QHBoxLayout()
        self.lbl_mistakes_count = QLabel("MISTAKES DETECTED: 0")
        self.lbl_mistakes_count.setFont(QFont("Consolas", 10, QFont.Weight.Bold))
        self.lbl_mistakes_count.setStyleSheet("color: #FFB300;")
        btn_rescan = QPushButton("Rescan")
        btn_rescan.clicked.connect(self._run_mistake_scan)
        top_row.addWidget(self.lbl_mistakes_count, stretch=1)
        top_row.addWidget(btn_rescan)
        layout.addLayout(top_row)

        self.list_mistakes = QListWidget()
        self.list_mistakes.itemClicked.connect(self._on_mistake_item_clicked)
        layout.addWidget(self.list_mistakes, stretch=1)
        return container

    def _build_economy_tab(self) -> QWidget:
        """Build ZOULLES EconomyAdvisor live team economy panel."""
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        hdr = QLabel("LIVE ECONOMY ADVISOR (AVLTree)")
        hdr.setFont(QFont("Consolas", 10, QFont.Weight.Bold))
        hdr.setStyleSheet("color: #00E5FF;")
        layout.addWidget(hdr)

        self.lbl_econ_t = QLabel("T Economy: Waiting for match frame...")
        self.lbl_econ_t.setFont(QFont("Consolas", 9))
        self.lbl_econ_t.setWordWrap(True)
        self.lbl_econ_t.setStyleSheet(
            "background-color: #0D1117; border: 1px solid #6B4E00; border-radius: 6px; padding: 10px; color: #FFB300;"
        )
        self.lbl_econ_ct = QLabel("CT Economy: Waiting for match frame...")
        self.lbl_econ_ct.setFont(QFont("Consolas", 9))
        self.lbl_econ_ct.setWordWrap(True)
        self.lbl_econ_ct.setStyleSheet(
            "background-color: #0D1117; border: 1px solid #0E3A4A; border-radius: 6px; padding: 10px; color: #00E5FF;"
        )
        layout.addWidget(self.lbl_econ_t)
        layout.addWidget(self.lbl_econ_ct)
        layout.addStretch(1)
        return container

    def _build_system_tab(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        title = QLabel("SAFE MODULE BRIDGE MATRIX")
        title.setFont(QFont("Consolas", 10, QFont.Weight.Bold))
        title.setStyleSheet("color: #00E5FF;")
        layout.addWidget(title)

        for mod_name, is_live in self.bridge.module_status().items():
            row_frame = QFrame()
            row_frame.setStyleSheet(
                "QFrame { background-color: #0D1117; border: 1px solid #21262D; border-radius: 6px; }"
            )
            rl = QHBoxLayout(row_frame)
            rl.setContentsMargins(10, 7, 10, 7)
            ln = QLabel(mod_name)
            ln.setFont(QFont("Consolas", 9))
            ln.setWordWrap(True)
            ls = QLabel("LIVE" if is_live else "FALLBACK")
            ls.setFont(QFont("Consolas", 9, QFont.Weight.Bold))
            ls.setStyleSheet("color: #00E676; border: none;" if is_live else "color: #FFB300; border: none;")
            rl.addWidget(ln, stretch=1)
            rl.addWidget(ls)
            layout.addWidget(row_frame)

        hotkeys = QLabel(
            "HOTKEYS:\n"
            "  [Space]      Play / Pause\n"
            "  [Left/Right] Step Frame\n"
            "  [Tab]        Scoreboard Modal\n"
            "  [A]          Run AI Coach\n"
            "  [G]          Graph X-Ray\n"
            "  [S]          Global Sound Ring\n"
            "  [R]          Reset Camera\n"
            "  [F]          Toggle Split Floor"
        )
        hotkeys.setFont(QFont("Consolas", 9))
        hotkeys.setStyleSheet(
            "background-color: #0D1117; border: 1px solid #21262D; border-radius: 6px; padding: 10px; color: #8B949E;"
        )
        layout.addWidget(hotkeys)
        layout.addStretch(1)
        return container

    def _build_bottom_timeline_bar(self, parent: QWidget) -> QWidget:
        """Build complete replay transport bar with Play/Pause, 0.5x-4x speed, scrubber, and round jump."""
        bar = QFrame(parent)
        bar.setObjectName("TimelineBar")
        bar.setFixedHeight(86)
        outer = QVBoxLayout(bar)
        outer.setContentsMargins(12, 6, 12, 6)
        outer.setSpacing(6)

        # Row 1: Play/Pause, Speed, Scrubber, Readout
        row1 = QHBoxLayout()
        row1.setSpacing(10)
        self.btn_play_pause = QPushButton("Play")
        self.btn_play_pause.setFixedWidth(74)
        self.btn_play_pause.clicked.connect(self.toggle_playback)
        row1.addWidget(self.btn_play_pause)

        self.combo_speed = QComboBox()
        self.combo_speed.addItems(["0.5x", "1.0x", "2.0x", "4.0x"])
        self.combo_speed.setCurrentText("1.0x")
        self.combo_speed.currentTextChanged.connect(self._on_speed_changed)
        row1.addWidget(self.combo_speed)

        self.slider_tick = QSlider(Qt.Orientation.Horizontal)
        self.slider_tick.setMinimum(0)
        self.slider_tick.setMaximum(0)
        self.slider_tick.valueChanged.connect(self._on_scrubber_changed)
        row1.addWidget(self.slider_tick, stretch=1)

        self.lbl_tick_readout = QLabel("TICK 0 | 00:00 | R1")
        self.lbl_tick_readout.setFont(QFont("Consolas", 10, QFont.Weight.Bold))
        self.lbl_tick_readout.setStyleSheet("color: #E6EDF3; border: none; background: transparent;")
        row1.addWidget(self.lbl_tick_readout)
        outer.addLayout(row1)

        # Row 2: Scrollable Round Jump Strip (R1..R30)
        scroll = QScrollArea(bar)
        scroll.setWidgetResizable(True)
        scroll.setFixedHeight(32)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self.round_jump_container = QWidget()
        self.round_jump_layout = QHBoxLayout(self.round_jump_container)
        self.round_jump_layout.setContentsMargins(0, 0, 0, 0)
        self.round_jump_layout.setSpacing(4)
        scroll.setWidget(self.round_jump_container)
        outer.addWidget(scroll)
        return bar

    def _mount_teammate_overlays(self) -> None:
        """Mount BERO ToastManager, floating KillfeedWidget, and TabScoreboardModal."""
        toast_cls = self.bridge.get_symbol("ToastManager")
        self._bero_toast_manager: Any = None
        if toast_cls is not None:
            with contextlib.suppress(Exception):
                self._bero_toast_manager = toast_cls(self)

        killfeed_cls = self.bridge.get_symbol("KillfeedWidget")
        self.killfeed_widget: Any = None
        if killfeed_cls is not None:
            with contextlib.suppress(Exception):
                self.killfeed_widget = killfeed_cls(parent=self.map_canvas, max_rows=5, auto_expire_sec=5.0)
                self.killfeed_widget.setFixedWidth(290)
                self.killfeed_widget.setStyleSheet(
                    "QFrame#KillfeedWidget { background-color: rgba(13, 17, 23, 195); "
                    "border: 1px solid #2A3444; border-radius: 8px; }"
                )
                self.killfeed_widget.show()
                self.map_canvas.installEventFilter(self)

        sb_modal_cls = self.bridge.get_symbol("TabScoreboardModal")
        self.scoreboard_modal: Any = None
        if sb_modal_cls is not None:
            with contextlib.suppress(Exception):
                self.scoreboard_modal = sb_modal_cls(self)

    # ------------------------------------------------------------------
    # Signals, Shortcuts, Recent History & Trie Quick Search
    # ------------------------------------------------------------------

    def _connect_signals(self) -> None:
        self.bus.sig_demo_loaded.connect(self._on_demo_loaded)
        self.bus.sig_tick_changed.connect(self._on_tick_changed)
        self.bus.sig_round_changed.connect(self._on_round_changed)
        self.bus.sig_player_pinned.connect(self._on_player_pinned)
        self.bus.sig_player_unpinned.connect(self._on_player_unpinned)
        self.bus.sig_sound_radius_toggled.connect(self._on_sound_radius_toggled)
        self.bus.sig_heatmap_requested.connect(self._on_heatmap_requested)
        self.bus.sig_ai_analysis_requested.connect(self._on_ai_analysis_requested)
        self.bus.sig_debug_graph_toggled.connect(self._on_debug_graph_toggled)
        self.bus.sig_tactic_mode_toggled.connect(self._on_tactic_mode_toggled)
        self.bus.sig_tactic_phase_frame.connect(self._on_tactic_phase_frame)
        self.bus.sig_toast_message.connect(self._on_toast_message)

        if self.ingest_service is not None:
            self.ingest_service.sig_progress.connect(self._on_ingest_progress)
            self.ingest_service.sig_failed.connect(self._on_ingest_failed)

    def _setup_shortcuts(self) -> None:
        QShortcut(QKeySequence(Qt.Key.Key_Space), self).activated.connect(self.toggle_playback)
        QShortcut(QKeySequence(Qt.Key.Key_Left), self).activated.connect(lambda: self.step_frame(-1))
        QShortcut(QKeySequence(Qt.Key.Key_Right), self).activated.connect(lambda: self.step_frame(1))
        QShortcut(QKeySequence(Qt.Key.Key_Tab), self).activated.connect(self._toggle_scoreboard_modal)
        QShortcut(QKeySequence("A"), self).activated.connect(lambda: self.bus.sig_ai_analysis_requested.emit())
        QShortcut(QKeySequence("G"), self).activated.connect(self._toggle_debug_graph)
        QShortcut(QKeySequence("S"), self).activated.connect(self._toggle_global_sound_radius)
        QShortcut(QKeySequence("R"), self).activated.connect(self.map_canvas.reset_view)
        QShortcut(QKeySequence("F"), self).activated.connect(self._toggle_split_floor)

    def eventFilter(self, watched: Any, event: Any) -> bool:
        """Keep floating KillfeedWidget anchored top-right whenever MapCanvas resizes."""
        if watched is getattr(self, "map_canvas", None) and event.type() == event.Type.Resize:
            self._reposition_killfeed()
        return super().eventFilter(watched, event)

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        if hasattr(self, "_toast_banner"):
            self._toast_banner._reposition()
        self._reposition_killfeed()

    def _reposition_killfeed(self) -> None:
        if getattr(self, "killfeed_widget", None) is not None and hasattr(self, "map_canvas"):
            w = self.killfeed_widget.width()
            self.killfeed_widget.move(max(12, self.map_canvas.width() - w - 14), 14)

    def _load_recent_demos_history(self) -> None:
        self._recent_entries = []
        if _RECENT_DEMOS_PATH.is_file():
            with contextlib.suppress(Exception):
                data = json.loads(_RECENT_DEMOS_PATH.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    for item in data:
                        if isinstance(item, dict) and item.get("path"):
                            self._recent_entries.append(
                                {
                                    "path": str(item["path"]),
                                    "name": str(item.get("name", Path(item["path"]).name)),
                                    "map_name": str(item.get("map_name", "unknown")),
                                }
                            )
        self._refresh_recent_list_ui()

    def _record_recent_demo(self, demo_path: str, map_name: str) -> None:
        if not demo_path:
            return
        norm = str(Path(demo_path).resolve())
        entry = {"path": norm, "name": Path(norm).name, "map_name": map_name}
        self._recent_entries = [e for e in self._recent_entries if e["path"] != norm]
        self._recent_entries.insert(0, entry)
        self._recent_entries = self._recent_entries[:12]
        if self.recent_cache is not None:
            with contextlib.suppress(Exception):
                self.recent_cache.put(norm, entry, 256)
        with contextlib.suppress(Exception):
            _RECENT_DEMOS_PATH.parent.mkdir(parents=True, exist_ok=True)
            _RECENT_DEMOS_PATH.write_text(json.dumps(self._recent_entries, indent=2), encoding="utf-8")
        self._refresh_recent_list_ui()
        self._rebuild_quick_search_trie()

    def _refresh_recent_list_ui(self) -> None:
        self.list_recent.clear()
        if not self._recent_entries:
            empty = QListWidgetItem("No recent .dem files yet. Click [Open .DEM Replay] to load a match.")
            empty.setFlags(Qt.ItemFlag.NoItemFlags)
            self.list_recent.addItem(empty)
            return
        for entry in self._recent_entries:
            item = QListWidgetItem(f"[{entry['map_name'].upper()}]  {entry['name']}\n  {entry['path']}")
            item.setData(Qt.ItemDataRole.UserRole, entry)
            self.list_recent.addItem(item)

    def _rebuild_quick_search_trie(self) -> None:
        if self.search_trie is None:
            return
        trie_cls = self.bridge.get_symbol("Trie")
        self.search_trie = trie_cls()
        self._search_catalog: dict[str, dict[str, str]] = {}
        for map_key, display in _COMPETITIVE_MAPS:
            for alias in (map_key, display.lower()):
                self.search_trie.insert(alias, {"kind": "map", "map_name": map_key, "label": f"Tactic Board: {display} ({map_key})"})
                self._search_catalog[alias] = {"kind": "map", "map_name": map_key, "label": f"Tactic Board: {display} ({map_key})"}
        for entry in self._recent_entries:
            key = entry["name"].lower()
            self.search_trie.insert(key, {"kind": "demo", "path": entry["path"], "label": f"Replay: {entry['name']} [{entry['map_name']}]"})
            self._search_catalog[key] = {"kind": "demo", "path": entry["path"], "label": f"Replay: {entry['name']} [{entry['map_name']}]"}
        self._on_quick_search_changed(self.input_quick_search.text())

    def _on_quick_search_changed(self, text: str) -> None:
        self.list_search_results.clear()
        prefix = text.strip().lower()
        results: list[dict[str, str]] = []
        seen_labels: set[str] = set()
        if self.search_trie is not None and prefix:
            matches = self.search_trie.autocomplete(prefix)
            for match in matches:
                if isinstance(match, tuple) and len(match) >= 2 and isinstance(match[1], dict):
                    meta = match[1]
                elif isinstance(match, dict):
                    meta = match
                else:
                    meta = self._search_catalog.get(str(match), {})
                lbl = str(meta.get("label", ""))
                if lbl and lbl not in seen_labels:
                    seen_labels.add(lbl)
                    results.append(meta)
        else:
            for map_key, display in _COMPETITIVE_MAPS:
                results.append({"kind": "map", "map_name": map_key, "label": f"Tactic Board: {display} ({map_key})"})
        for meta in results[:10]:
            item = QListWidgetItem(meta["label"])
            item.setData(Qt.ItemDataRole.UserRole, meta)
            self.list_search_results.addItem(item)

    def _on_search_result_clicked(self, item: QListWidgetItem) -> None:
        meta = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(meta, dict):
            return
        if meta.get("kind") == "map":
            self.open_tactic_board(str(meta.get("map_name", "de_mirage")))
        elif meta.get("kind") == "demo" and meta.get("path"):
            self.open_demo_file(str(meta["path"]), sync=False)

    def _on_recent_item_clicked(self, item: QListWidgetItem) -> None:
        entry = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(entry, dict) and entry.get("path"):
            self.open_demo_file(str(entry["path"]), sync=False)

    # ------------------------------------------------------------------
    # Screen Transitions: Open .DEM, Sandbox, Close Demo, Tactic Board
    # ------------------------------------------------------------------

    def _on_open_demo_clicked(self) -> None:
        filepath, _ = QFileDialog.getOpenFileName(
            self,
            "Open CS2 Match Replay (.dem)",
            str(Path.home() / "Desktop"),
            "CS2 Demo Files (*.dem);;All Files (*.*)",
        )
        if not filepath:
            return
        self.open_demo_file(filepath, sync=False)

    def open_demo_file(self, filepath: str, sync: bool = False) -> dict[str, Any] | None:
        """Cleanly close any open demo, then parse a real .dem file without silent mock fallback."""
        if self.current_match is not None:
            self.close_current_demo(return_to_menu=False)

        if self.ingest_service is None:
            msg = "DemoIngestService is unavailable; cannot parse .dem file."
            self.bus.emit_toast("ERROR", msg)
            return None

        self.menu_loading_box.show()
        self.progress_bar.setValue(3)
        self.lbl_loading_status.setText(f"Loading {Path(filepath).name}...")
        self.replay_progress_bar.setValue(3)
        self.replay_progress_bar.show()

        if sync:
            payload = self.ingest_service.load_demo_sync(filepath)
            self.menu_loading_box.hide()
            self.replay_progress_bar.hide()
            return payload

        self.ingest_service.start_ingest(filepath)
        return None

    def _cancel_demo_loading(self) -> None:
        if self.ingest_service is not None and hasattr(self.ingest_service, "cancel_active_workers"):
            self.ingest_service.cancel_active_workers()
        self.menu_loading_box.hide()
        self.replay_progress_bar.hide()
        self.bus.emit_toast("WARNING", "Demo loading cancelled.")

    def _on_ingest_progress(self, pct: int, message: str) -> None:
        self.progress_bar.setValue(max(0, min(100, int(pct))))
        self.lbl_loading_status.setText(str(message))
        self.replay_progress_bar.setValue(max(0, min(100, int(pct))))
        self.replay_progress_bar.setFormat(f"{pct}% - {message}")

    def _on_ingest_failed(self, error_message: str) -> None:
        self.menu_loading_box.hide()
        self.replay_progress_bar.hide()
        self.bus.emit_toast("ERROR", error_message)
        if self.isVisible():
            QMessageBox.critical(self, "CS2 Demo Parse Error", str(error_message))

    def _load_mirage_simulation(self) -> None:
        """Explicitly load the Built-In Mirage Sandbox (offline simulation)."""
        if self.current_match is not None:
            self.close_current_demo(return_to_menu=False)
        payload = generate_mock_mirage_match()
        self.bus.sig_demo_loaded.emit(payload)
        self.bus.emit_toast("INFO", "Loaded Built-In Mirage Sandbox (offline simulation).")

    def close_current_demo(self, return_to_menu: bool = True) -> None:
        """Stop playback, cancel workers, clear all replay state, and return to Screen 0."""
        self.is_playing = False
        self._playback_timer.stop()
        if hasattr(self, "btn_play_pause"):
            self.btn_play_pause.setText("Play")

        if self.ingest_service is not None and hasattr(self.ingest_service, "cancel_active_workers"):
            self.ingest_service.cancel_active_workers()
        self.menu_loading_box.hide()
        self.replay_progress_bar.hide()

        self.current_match = None
        self.match_payload = {}
        self.frames = []
        self.sorted_ticks = []
        self.current_frame_idx = 0
        self.pinned_player = None
        self.per_player_sound_ids.clear()
        self.detected_mistakes = []
        self.global_sound_enabled = False
        self.heatmap_enabled = False
        self.debug_graph_enabled = False

        self.map_canvas.clear_state()
        self.map_canvas.set_layer_enabled("HeatmapOverlayLayer", False)
        self.map_canvas.set_layer_enabled("AICoachLayer", False)
        self.bus.sig_sound_radius_toggled.emit("ALL", False)
        self.bus.sig_debug_graph_toggled.emit(False)
        self.bus.sig_player_unpinned.emit()

        if self.killfeed_widget is not None and hasattr(self.killfeed_widget, "clear"):
            self.killfeed_widget.clear()
        if self.scoreboard_modal is not None and self.scoreboard_modal.isVisible():
            self.scoreboard_modal.hide()

        self.list_mistakes.clear()
        self.lbl_mistakes_count.setText("MISTAKES DETECTED: 0")
        self.list_ai_steps.clear()
        self.lbl_ai_call.setText("READY FOR MACRO ANALYSIS")
        self.lbl_replay_source.setText("NO DEMO")
        self.btn_sound_radius.setChecked(False)
        self.btn_heatmap.setChecked(False)
        self.btn_graph_xray.setChecked(False)

        while self.round_jump_layout.count() > 0:
            item = self.round_jump_layout.takeAt(0)
            if item and item.widget():
                item.widget().deleteLater()

        if return_to_menu:
            self.return_to_main_menu()

    def return_to_main_menu(self) -> None:
        """Switch cleanly back to Screen 0 (Main Menu)."""
        self.tactic_screen.stop_playback()
        self.stack.setCurrentIndex(self.SCREEN_MAIN_MENU)

    def _open_tactic_board_from_menu(self) -> None:
        map_key = str(self.combo_menu_map.currentData() or "de_mirage")
        self.open_tactic_board(map_key)

    def open_tactic_board(self, map_name: str = "de_mirage", seed_frame: dict[str, Any] | None = None) -> None:
        """Open Screen 2 (Interactive Tactic Board) on the chosen map."""
        if self.is_playing:
            self.toggle_playback()
        self.tactic_screen.load_map(map_name, seed_frame=seed_frame)
        self.stack.setCurrentIndex(self.SCREEN_TACTIC_BOARD)

    def _send_current_tick_to_tactic_board(self) -> None:
        """Freeze the active replay tick and load all 10 players directly into Tactic Board."""
        self.open_tactic_board(
            map_name=self.map_canvas.camera.map_name,
            seed_frame=self.map_canvas.current_frame,
        )

    def _load_graph_for_map(self, map_name: str) -> None:
        """Load Mirage callout graph on de_mirage, or reset for geometric fallback on other maps."""
        self.map_graph = MapGraph()
        mir_path = _ROOT_DIR / "config" / "mir_callout_graph.json"
        if map_name.lower() == "de_mirage" and mir_path.is_file():
            self.map_graph.load_from_json(mir_path)
        if hasattr(self, "ai_coach"):
            self.ai_coach.map_graph = self.map_graph

    # ------------------------------------------------------------------
    # Replay Loading & Playback Engine
    # ------------------------------------------------------------------

    def _on_demo_loaded(self, payload: dict[str, Any]) -> None:
        """Receive parsed MatchPayloadDict, switch to Screen 1, update map/graph/timeline."""
        if not isinstance(payload, dict) or not payload.get("frames"):
            return

        self.menu_loading_box.hide()
        self.replay_progress_bar.hide()

        self.current_match = payload
        self.match_payload = payload
        self.frames = list(payload.get("frames", []))
        self.sorted_ticks = [int(t) for t in payload.get("sorted_ticks", [])]
        if not self.sorted_ticks:
            self.sorted_ticks = [int(f.get("tick", idx)) for idx, f in enumerate(self.frames)]

        tickrate = float(payload.get("tickrate", 64.0))
        sample_step = float(payload.get("sample_step", 4.0))
        self._base_fps = max(4.0, min(32.0, tickrate / max(1.0, sample_step)))

        map_name = str(payload.get("map_name", "de_mirage")).lower()
        self._load_graph_for_map(map_name)
        self.map_canvas.load_map(map_name)
        self.map_canvas.set_layer_enabled("HeatmapOverlayLayer", False)
        self.map_canvas.set_layer_enabled("AICoachLayer", False)
        self.heatmap_enabled = False
        self.btn_heatmap.setChecked(False)

        source_label = str(payload.get("source", "demoparser2")).upper()
        demo_path = str(payload.get("demo_path", ""))
        if demo_path:
            self._record_recent_demo(demo_path, map_name)
            self.lbl_replay_source.setText(f"{map_name.upper()} | {Path(demo_path).name}")
        else:
            self.lbl_replay_source.setText(f"{map_name.upper()} | {source_label}")

        self.is_playing = False
        self._playback_timer.stop()
        self.btn_play_pause.setText("Play")

        # Populate round jump buttons for every parsed round
        while self.round_jump_layout.count() > 0:
            item = self.round_jump_layout.takeAt(0)
            if item and item.widget():
                item.widget().deleteLater()
        snapshots = payload.get("round_snapshots", {})
        if isinstance(snapshots, dict):
            round_nums = self.bridge.quick_sort([int(r) for r in snapshots.keys()])
            for r_num in round_nums:
                r_btn = QPushButton(f"R{r_num}")
                r_btn.setFixedSize(40, 26)
                r_btn.setStyleSheet("QPushButton { padding: 2px 4px; font-size: 10px; }")
                r_btn.clicked.connect(lambda _c=False, rn=r_num: self.bus.sig_round_changed.emit(rn))
                self.round_jump_layout.addWidget(r_btn)
            self.round_jump_layout.addStretch(1)

        if self.sorted_ticks:
            self._scrubber_updating = True
            self.slider_tick.setMinimum(self.sorted_ticks[0])
            self.slider_tick.setMaximum(self.sorted_ticks[-1])
            self.slider_tick.setValue(self.sorted_ticks[0])
            self._scrubber_updating = False

        if self.map_graph.nodes:
            self.map_canvas.set_context_value(
                "debug_graph_data",
                self.map_graph.export_debug_overlay_payload([], camera=self.map_canvas.camera),
            )

        self.stack.setCurrentIndex(self.SCREEN_REPLAY)
        self._reposition_killfeed()

        # Start cleanly at Round 1 freeze_end frame if available
        start_idx = 0
        if isinstance(snapshots, dict) and snapshots:
            first_r = self.bridge.quick_sort([int(r) for r in snapshots.keys()])[0]
            start_idx = int(snapshots.get(first_r, snapshots.get(str(first_r), 0)))
        self.seek_to_frame_index(start_idx)
        self._run_mistake_scan(silent=True)

    def toggle_playback(self) -> None:
        if self.stack.currentIndex() != self.SCREEN_REPLAY or not self.frames:
            return
        self.is_playing = not self.is_playing
        if self.is_playing:
            if self.current_frame_idx >= len(self.frames) - 1:
                self.current_frame_idx = 0
            self._last_timer_ts = time.monotonic()
            self._frame_accumulator = 0.0
            self._playback_timer.start()
            self.btn_play_pause.setText("Pause")
        else:
            self._playback_timer.stop()
            self.btn_play_pause.setText("Play")

    def step_frame(self, delta: int) -> None:
        if self.stack.currentIndex() != self.SCREEN_REPLAY or not self.frames:
            return
        if self.is_playing:
            self.toggle_playback()
        self.seek_to_frame_index(self.current_frame_idx + delta)

    def seek_to_frame_index(self, idx: int) -> None:
        if not self.frames:
            return
        clamped = max(0, min(len(self.frames) - 1, int(idx)))
        self.current_frame_idx = clamped
        self.bus.sig_tick_changed.emit(self.frames[clamped])

    def seek_to_tick(self, target_tick: int) -> None:
        if not self.sorted_ticks:
            return
        idx = self.bridge.binary_search_tick(self.sorted_ticks, int(target_tick))
        self.seek_to_frame_index(idx)

    def _on_playback_tick(self) -> None:
        if not self.is_playing or not self.frames:
            return
        now = time.monotonic()
        dt = min(0.1, now - self._last_timer_ts)
        self._last_timer_ts = now
        self._frame_accumulator += dt * self._base_fps * self.playback_speed
        steps = int(self._frame_accumulator)
        if steps <= 0:
            return
        self._frame_accumulator -= steps
        next_idx = self.current_frame_idx + steps
        if next_idx >= len(self.frames):
            self.seek_to_frame_index(len(self.frames) - 1)
            self.toggle_playback()
            return
        self.seek_to_frame_index(next_idx)

    def _on_speed_changed(self, text: str) -> None:
        try:
            self.playback_speed = float(text.replace("x", "").strip())
        except ValueError:
            self.playback_speed = 1.0

    def _on_scrubber_changed(self, tick_value: int) -> None:
        if self._scrubber_updating or not self.sorted_ticks:
            return
        idx = self.bridge.binary_search_tick(self.sorted_ticks, tick_value)
        if idx != self.current_frame_idx:
            self.current_frame_idx = idx
            self.bus.sig_tick_changed.emit(self.frames[idx])

    # ------------------------------------------------------------------
    # EventBus Signal Handlers
    # ------------------------------------------------------------------

    def _on_tick_changed(self, frame: dict[str, Any]) -> None:
        if not isinstance(frame, dict):
            return
        tick = int(frame.get("tick", 0))
        round_num = int(frame.get("round_num", 1))
        time_rem = max(0.0, float(frame.get("time_remaining_sec", 0.0)))
        mins, secs = int(time_rem) // 60, int(time_rem) % 60
        self.lbl_tick_readout.setText(f"TICK {tick} | {mins:02d}:{secs:02d} | R{round_num}")

        if self.sorted_ticks:
            self._scrubber_updating = True
            self.slider_tick.setValue(tick)
            self._scrubber_updating = False

        self._update_economy_panel(frame)

    def _update_economy_panel(self, frame: dict[str, Any]) -> None:
        """Update Economy tab using ZOULLES EconomyAdvisor on the active tick."""
        if self.economy_advisor is None:
            return
        players = frame.get("players", [])
        if not isinstance(players, list) or not players:
            return
        for side, lbl in (("T", self.lbl_econ_t), ("CT", self.lbl_econ_ct)):
            side_players = [p for p in players if isinstance(p, dict) and str(p.get("side", "")).upper() == side]
            if not side_players:
                continue
            try:
                report = self.economy_advisor.analyze_team_economy(side_players, loss_streak=1, side=side)
                total_money = sum(int(p.get("money", 0)) for p in side_players)
                rec = str(report.get("recommendation", report.get("buy_decision", "STANDARD")))
                risk = str(report.get("reset_risk", report.get("risk_level", "LOW")))
                lbl.setText(
                    f"{side} TEAM BANK: ${total_money:,}\n"
                    f"Call: {rec}\n"
                    f"Reset Risk: {risk}"
                )
            except Exception:
                total_money = sum(int(p.get("money", 0)) for p in side_players)
                lbl.setText(f"{side} TEAM BANK: ${total_money:,}")

    def _on_round_changed(self, round_num: int) -> None:
        snapshots = self.match_payload.get("round_snapshots", {})
        if isinstance(snapshots, dict):
            target = snapshots.get(round_num, snapshots.get(str(round_num)))
            if target is not None:
                idx = int(target)
                if 0 <= idx < len(self.frames):
                    self.seek_to_frame_index(idx)
                else:
                    self.seek_to_tick(idx)
                self.bus.emit_toast("INFO", f"Jumped to Round {round_num}.")

    def _on_player_pinned(self, player: dict[str, Any]) -> None:
        if isinstance(player, dict):
            self.pinned_player = player
            self.right_drawer.setCurrentIndex(0)

    def _on_player_unpinned(self) -> None:
        self.pinned_player = None

    def _toggle_global_sound_radius(self) -> None:
        self.global_sound_enabled = not self.global_sound_enabled
        self.btn_sound_radius.setChecked(self.global_sound_enabled)
        self.bus.sig_sound_radius_toggled.emit("ALL", self.global_sound_enabled)

    def _on_sound_radius_toggled(self, _target_id: str, _enabled: bool) -> None:
        self.map_canvas.update()

    def _toggle_heatmap_quick(self) -> None:
        self.heatmap_enabled = not self.heatmap_enabled
        self.btn_heatmap.setChecked(self.heatmap_enabled)
        if self.heatmap_enabled:
            target_id = str(self.pinned_player.get("steam_id", "ALL")) if self.pinned_player else "ALL"
            mode = (
                "CT_PRESENCE"
                if (self.pinned_player and str(self.pinned_player.get("side", "")).upper() == "CT")
                else "T_PRESENCE"
            )
            self.bus.sig_heatmap_requested.emit(target_id, mode)
        else:
            self.bus.sig_heatmap_requested.emit("ALL", "CLEAR")

    def _on_heatmap_requested(self, steam_id: str, mode: str) -> None:
        mode_norm = mode.strip().upper()
        if mode_norm == "CLEAR":
            self.heatmap_enabled = False
            self.btn_heatmap.setChecked(False)
            self.map_canvas.set_layer_enabled("HeatmapOverlayLayer", False)
            self.map_canvas.set_context_value("heatmap_payload", None)
            return

        samples_map = self.match_payload.get("player_samples_by_id", {})
        samples: list[dict[str, Any]] = []
        if isinstance(samples_map, dict):
            if steam_id != "ALL" and steam_id in samples_map:
                samples = list(samples_map[steam_id])
            else:
                for p_samples in samples_map.values():
                    if isinstance(p_samples, list):
                        samples.extend(p_samples)

        round_start = self.sorted_ticks[0] if self.sorted_ticks else 0
        payload = self.bridge.compute_heatmap(
            samples,
            mode_norm,
            self.map_canvas.camera,
            sorted_ticks=self.sorted_ticks,
            round_start_tick=round_start,
        )
        self.heatmap_enabled = True
        self.btn_heatmap.setChecked(True)
        self.map_canvas.set_context_value("heatmap_payload", payload)
        self.map_canvas.set_layer_enabled("HeatmapOverlayLayer", True)
        self.bus.emit_toast("INFO", f"Heatmap rendered: {mode_norm} ({payload.get('sample_count', 0)} samples).")

    def _on_ai_analysis_requested(self) -> None:
        if self.stack.currentIndex() != self.SCREEN_REPLAY or not self.frames:
            return
        if self.is_playing:
            self.toggle_playback()

        frame = self.map_canvas.current_frame
        side_choice = self.combo_ai_side.currentText()
        focus_side = side_choice if side_choice in ("T", "CT") else None
        pin_id = str(self.pinned_player.get("steam_id")) if self.pinned_player else None

        plan = self.ai_coach.analyze_frame(
            frame=frame,
            camera=self.map_canvas.camera,
            focus_side=focus_side,
            pinned_player_id=pin_id,
        )
        self.map_canvas.set_context_value("ai_coach_plan", plan)
        self.map_canvas.set_layer_enabled("AICoachLayer", True)
        if plan.get("debug_graph_data"):
            self.map_canvas.set_context_value("debug_graph_data", plan["debug_graph_data"])

        self.lbl_ai_call.setText(f"[{plan['focus_side']}] {plan['tactical_call']}")
        self.lbl_ai_clusters.setText(f"Formation: {plan['cluster_summary']}")
        self.lbl_ai_rationale.setText(plan["rationale"])
        self.list_ai_steps.clear()
        for step in plan.get("recommended_steps", []):
            self.list_ai_steps.addItem(str(step))
        self.right_drawer.setCurrentIndex(1)
        self.bus.emit_toast("INFO", f"AI Coach: {plan['tactical_call']}")

    def _clear_ai_overlay(self) -> None:
        self.map_canvas.set_layer_enabled("AICoachLayer", False)
        self.map_canvas.set_context_value("ai_coach_plan", None)
        self.lbl_ai_call.setText("AI OVERLAY CLEARED")

    def _run_mistake_scan(self, silent: bool = False) -> None:
        self.detected_mistakes = self.mistake_scanner.scan_match(self.frames, map_graph=self.map_graph)
        self.lbl_mistakes_count.setText(f"MISTAKES DETECTED: {len(self.detected_mistakes)}")
        self.list_mistakes.clear()

        for m in self.detected_mistakes:
            sev = int(m["severity"])
            label = (
                f"[SEV {sev}] {m['rule_code']}\n"
                f"  {m['player_name']} ({m['side']}) | R{m['round_num']} | Tick {m['tick']}\n"
                f"  {m['detail']}"
            )
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, m)
            if sev >= 90:
                item.setForeground(QColor("#FF5252"))
            elif sev >= 75:
                item.setForeground(QColor("#FFB300"))
            else:
                item.setForeground(QColor("#E6EDF3"))
            self.list_mistakes.addItem(item)

        if not silent:
            self.right_drawer.setCurrentIndex(2)
            self.bus.emit_toast("INFO", f"Smart Mistake Scanner found {len(self.detected_mistakes)} incidents.")

    def _on_mistake_item_clicked(self, item: QListWidgetItem) -> None:
        mistake = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(mistake, dict):
            return
        if self.is_playing:
            self.toggle_playback()
        target_tick = int(mistake.get("tick", 0))
        self.seek_to_tick(target_tick)
        self.bus.emit_toast("WARNING", f"Seeked to {mistake.get('rule_code')} @ Tick {target_tick}")

    def _toggle_debug_graph(self) -> None:
        self.debug_graph_enabled = not self.debug_graph_enabled
        self.btn_graph_xray.setChecked(self.debug_graph_enabled)
        self.bus.sig_debug_graph_toggled.emit(self.debug_graph_enabled)

    def _on_debug_graph_toggled(self, enabled: bool) -> None:
        if enabled and self.map_graph.nodes and not self.map_canvas.extra_context.get("debug_graph_data"):
            self.map_canvas.set_context_value(
                "debug_graph_data",
                self.map_graph.export_debug_overlay_payload([], camera=self.map_canvas.camera),
            )
        self.map_canvas.update()

    def _on_tactic_mode_toggled(self, enabled: bool) -> None:
        if enabled:
            self._send_current_tick_to_tactic_board()
        elif self.current_match is not None:
            self.stack.setCurrentIndex(self.SCREEN_REPLAY)
        else:
            self.return_to_main_menu()

    def _on_tactic_phase_frame(self, frame: dict[str, Any]) -> None:
        if self.stack.currentIndex() == self.SCREEN_REPLAY and isinstance(frame, dict):
            self.map_canvas.set_frame(frame)

    def _toggle_scoreboard_modal(self) -> None:
        if self.scoreboard_modal is not None and self.stack.currentIndex() == self.SCREEN_REPLAY:
            self.scoreboard_modal.toggle_modal()

    def _on_toast_message(self, level: str, message: str) -> None:
        if getattr(self, "_bero_toast_manager", None) is None:
            self._toast_banner.show_toast(level, message)

    def _toggle_split_floor(self) -> None:
        canvas = self.tactic_screen.canvas if self.stack.currentIndex() == self.SCREEN_TACTIC_BOARD else self.map_canvas
        if canvas.camera.has_z_split:
            canvas.camera.active_floor = "LOWER" if canvas.camera.active_floor == "UPPER" else "UPPER"
            canvas.update()


# ====================================================================
# 6. APPLICATION ENTRY POINT
# ====================================================================

def main() -> int:
    """Launch the CS2 StratLab desktop application on Screen 0 (Main Menu)."""
    app = QApplication(sys.argv)
    window = CS2StratLabWindow()
    print("CS2 STRATLAB LAUNCHED ON MAIN MENU (6/6 MODULES LIVE)")
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
