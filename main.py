"""CounterStrat - CS2 Tactical 2D Replay Analyzer, Macro AI Coach & Interactive Tactic Board.

Implements a refined 3-screen desktop application shell (QStackedWidget):
- Screen 0 (Main Menu): Visual map thumbnail grid from official Valve radars,
  Open .DEM Replay (Ctrl+O), Tactic Board launcher, Mirage Demo Sandbox,
  Recent Matches (LRUCache + JSON), and ZOULLES Trie quick search.
- Screen 1 (2D Replay): Continuous QElapsedTimer-driven 60 FPS frame interpolation
  (players, shortest-angle yaw, flying grenade tips, timers), throttled sidebar
  refresh, KillfeedWidget, TabScoreboardModal, PinInspectorDrawer, AI Coach,
  6-Rule Mistake Scanner, EconomyAdvisor, and Close Demo (Ctrl+W).
- Screen 2 (Interactive Tactic Board): Unified editable object model (spawnable
  T/CT players, freehand pen, arrows, sightlines, smokes, molotovs, flashes, HEs,
  C4 bomb, text notes, eraser), world-space hit-testing, drag/move/rename/duplicate/
  delete, ActionStack Undo/Redo, TaskQueue phased playback, and ShareCodes.
"""

from __future__ import annotations

import contextlib
import copy
import importlib
import json
import math
from pathlib import Path
import sys
import time
from typing import Any, Callable


def _safe_preload_data_stack() -> None:
    """Pre-import pandas/pyarrow/polars/demoparser2 safely before PySide6 import hooks."""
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

from PySide6.QtCore import QElapsedTimer, QEvent, QPoint, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QFont,
    QIcon,
    QKeyEvent,
    QLinearGradient,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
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
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QStackedWidget,
    QTabWidget,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

_ROOT_DIR = Path(__file__).resolve().parent
if str(_ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(_ROOT_DIR))

from core.event_bus import EventBus
from core.graph_engine import MapGraph
from core.paths import get_bundle_root, get_user_data_dir, resource_path
from engines.ai_coach_and_scanner import MacroAICoachEngine, SmartMistakeScanner
from ui.fonts import load_app_fonts, make_mono_font, make_ui_font
from ui.icons import make_toggle_icon, make_vector_icon
from ui.map_canvas import MapCanvas
from ui.render_layers import create_default_layer_stack


_ROOT_DIR = get_bundle_root()
_RECENT_DEMOS_PATH = get_user_data_dir() / "recent_matches.json"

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
    ("de_cache", "Cache"),
    ("de_cbble", "Cobblestone"),
    ("de_tuscan", "Tuscan"),
    ("de_office", "Office"),
    ("de_italy", "Italy"),
)

_MENU_FEATURED_MAPS: tuple[tuple[str, str], ...] = _COMPETITIVE_MAPS

_PLAYBACK_SPEEDS: tuple[float, ...] = (0.25, 0.5, 1.0, 2.0, 4.0)

_TACTIC_SWATCHES: tuple[tuple[str, str], ...] = (
    ("#D49B38", "T Gold"),
    ("#5390D9", "CT Blue"),
    ("#EDF0F5", "White"),
    ("#D94B4B", "Alert Red"),
    ("#3BA56B", "Safe Green"),
)

_STROKE_WIDTHS: tuple[tuple[str, float], ...] = (
    ("Thin", 1.8),
    ("Medium", 2.8),
    ("Thick", 4.2),
)


# ====================================================================
# 1. CONTINUOUS 60 FPS FRAME INTERPOLATOR
# ====================================================================

def interpolate_frames(
    frame_a: dict[str, Any],
    frame_b: dict[str, Any],
    alpha: float,
) -> dict[str, Any]:
    """Interpolate players, shortest-angle yaw, flying grenades, and timers at 60 FPS.

    Skips linear position interpolation if player displacement exceeds 350.0 world
    units between frame_a and frame_b so spawns/round resets never rubber-band.
    """
    t = max(0.0, min(1.0, float(alpha)))
    if t <= 0.001 or frame_a is frame_b:
        return frame_a

    # 1. Players interpolation (matched by steam_id, <= 350.0u teleport guard)
    b_players_by_id: dict[str, dict[str, Any]] = {}
    for pb in frame_b.get("players", []):
        if isinstance(pb, dict) and pb.get("is_alive", False):
            b_players_by_id[str(pb.get("steam_id", ""))] = pb

    interp_players: list[dict[str, Any]] = []
    for pa in frame_a.get("players", []):
        if not isinstance(pa, dict):
            continue
        sid = str(pa.get("steam_id", ""))
        pb = b_players_by_id.get(sid) if pa.get("is_alive", False) else None
        if pb is not None:
            ax, ay, az = float(pa.get("x", 0.0)), float(pa.get("y", 0.0)), float(pa.get("z", 0.0))
            bx, by, bz = float(pb.get("x", 0.0)), float(pb.get("y", 0.0)), float(pb.get("z", 0.0))
            dist = math.hypot(bx - ax, by - ay)
            if dist <= 350.0:
                yaw_a = float(pa.get("yaw", 0.0))
                yaw_b = float(pb.get("yaw", 0.0))
                delta_yaw = ((yaw_b - yaw_a + 180.0) % 360.0) - 180.0
                yaw_interp = (yaw_a + delta_yaw * t) % 360.0

                fl_a = float(pa.get("flash_duration_left", 0.0))
                fl_b = float(pb.get("flash_duration_left", 0.0))
                p_copy = dict(pa)
                p_copy["x"] = ax + (bx - ax) * t
                p_copy["y"] = ay + (by - ay) * t
                p_copy["z"] = az + (bz - az) * t
                p_copy["yaw"] = yaw_interp
                p_copy["flash_duration_left"] = max(0.0, fl_a + (fl_b - fl_a) * t)
                interp_players.append(p_copy)
                continue
        interp_players.append(pa)

    # 2. Flying grenades smooth tip interpolation (matched by entity_id)
    b_fly_by_eid: dict[int, dict[str, Any]] = {}
    for gb in frame_b.get("flying_grenades", []):
        if isinstance(gb, dict) and "entity_id" in gb:
            b_fly_by_eid[int(gb["entity_id"])] = gb

    interp_flying: list[dict[str, Any]] = []
    for ga in frame_a.get("flying_grenades", []):
        if not isinstance(ga, dict):
            continue
        eid = int(ga.get("entity_id", -1))
        gb = b_fly_by_eid.get(eid)
        if gb is not None:
            gx_a, gy_a, gz_a = float(ga.get("x", 0.0)), float(ga.get("y", 0.0)), float(ga.get("z", 0.0))
            gx_b, gy_b, gz_b = float(gb.get("x", 0.0)), float(gb.get("y", 0.0)), float(gb.get("z", 0.0))
            if math.hypot(gx_b - gx_a, gy_b - gy_a) <= 500.0:
                ix = gx_a + (gx_b - gx_a) * t
                iy = gy_a + (gy_b - gy_a) * t
                iz = gz_a + (gz_b - gz_a) * t
                g_copy = dict(ga)
                g_copy["x"] = ix
                g_copy["y"] = iy
                g_copy["z"] = iz
                trail = list(ga.get("trail", []))
                trail.append((ix, iy))
                g_copy["trail"] = trail
                interp_flying.append(g_copy)
                continue
        interp_flying.append(ga)

    # 3. Smooth timer & utility countdown interpolation
    time_a = float(frame_a.get("time_remaining_sec", 0.0))
    time_b = float(frame_b.get("time_remaining_sec", time_a))
    interp_time = time_a + (time_b - time_a) * t if abs(time_b - time_a) <= 2.5 else time_a

    bomb_a = float(frame_a.get("bomb_time_left", 0.0))
    bomb_b = float(frame_b.get("bomb_time_left", bomb_a))
    interp_bomb = bomb_a + (bomb_b - bomb_a) * t if abs(bomb_b - bomb_a) <= 2.5 else bomb_a

    def_a = float(frame_a.get("bomb_defuse_progress", 0.0))
    def_b = float(frame_b.get("bomb_defuse_progress", def_a))
    interp_def = def_a + (def_b - def_a) * t if def_b >= def_a else def_a

    b_utils_by_id: dict[str, dict[str, Any]] = {}
    for ub in frame_b.get("active_utilities", []):
        if isinstance(ub, dict) and "id" in ub:
            b_utils_by_id[str(ub["id"])] = ub

    interp_utils: list[dict[str, Any]] = []
    for ua in frame_a.get("active_utilities", []):
        if not isinstance(ua, dict):
            continue
        ub = b_utils_by_id.get(str(ua.get("id", "")))
        if ub is not None:
            ta = float(ua.get("time_left_sec", 0.0))
            tb = float(ub.get("time_left_sec", ta))
            u_copy = dict(ua)
            rem = max(0.0, ta + (tb - ta) * t)
            u_copy["time_left_sec"] = rem
            u_copy["remaining_sec"] = rem
            interp_utils.append(u_copy)
        else:
            interp_utils.append(ua)

    out = dict(frame_a)
    out["players"] = interp_players
    out["flying_grenades"] = interp_flying
    out["active_utilities"] = interp_utils
    out["utilities"] = interp_utils
    out["time_remaining_sec"] = interp_time
    out["bomb_time_left"] = interp_bomb
    out["bomb_defuse_progress"] = interp_def
    return out


# ====================================================================
# 2. TEAMMATE DECOUPLING LAYER (SafeModuleBridge)
# ====================================================================

class SafeModuleBridge:
    """Safely imports BERO and ZOULLES modules with complete from-scratch fallbacks."""

    def __init__(self) -> None:
        self._modules: dict[str, Any] = {}
        self._symbols: dict[str, Any] = {}
        self._probe_teammate_modules()

    def _safe_import(self, module_name: str, expected_symbols: tuple[str, ...]) -> bool:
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
        return self._symbols.get(name)

    def module_status(self) -> dict[str, bool]:
        return {
            "LEAD Core (MapCanvas + Graph + AI Coach)": True,
            "ZOULLES core.ds_library": self._modules.get("core.ds_library") is not None,
            "ZOULLES engines.economy_and_heatmap": self._modules.get("engines.economy_and_heatmap") is not None,
            "BERO core.io_and_structures": self._modules.get("core.io_and_structures") is not None,
            "BERO engines.tactic_board_engine": self._modules.get("engines.tactic_board_engine") is not None,
            "BERO ui.panels_and_hud": self._modules.get("ui.panels_and_hud") is not None,
        }

    def binary_search_tick(self, sorted_ticks: list[int], target_tick: int) -> int:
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
        lo, hi = 0, len(sorted_ticks) - 1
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
        return lo if abs(sorted_ticks[lo] - target_tick) < abs(sorted_ticks[hi] - target_tick) else hi

    def quick_sort(
        self,
        items: list[Any],
        key: Callable[[Any], Any] | None = None,
        reverse: bool = False,
        key_name: str | None = None,
    ) -> list[Any]:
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
                    wrapped = [{"_k": key(x) if key is not None else x, "_v": x} for x in items]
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
                if not ((prev_k < curr_k) if reverse else (prev_k > curr_k)):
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
                map_cfg = None
                if camera is not None:
                    map_cfg = {
                        "pos_x": float(getattr(camera, "pos_x", -3230.0)),
                        "pos_y": float(getattr(camera, "pos_y", 1713.0)),
                        "scale": float(getattr(camera, "scale", 5.0)),
                        "radar_size": int(getattr(camera, "radar_size", 1024)),
                    }
                engine = engine_cls(map_config=map_cfg)
                if hasattr(engine, "generate_matrix"):
                    res = engine.generate_matrix(
                        player_samples,
                        mode_norm,
                        sorted_ticks=sorted_ticks,
                        round_start_tick=round_start_tick,
                    )
                    if isinstance(res, dict) and "mode" in res:
                        return res
            except Exception:
                pass
        return {
            "mode": mode_norm,
            "grid": [[0.0] * 128 for _ in range(128)],
            "kill_grid": None,
            "death_grid": None,
            "top_3_zones": [],
            "utility_lineups": [],
            "sample_count": 0,
        }


# ====================================================================
# 3. BUILT-IN MIRAGE SANDBOX GENERATOR (OFFLINE DEMO)
# ====================================================================

def _lerp_waypoints(waypoints: list[tuple[int, float, float, float]], frame_idx: int) -> tuple[float, float, float]:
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
            diff = ((yaw1 - yaw0 + 180.0) % 360.0) - 180.0
            return (x0 + (x1 - x0) * t, y0 + (y1 - y0) * t, (yaw0 + diff * t) % 360.0)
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
                (0, -1310.0, -960.0, 12.0), (75, -1310.0, -960.0, 15.0), (239, -1310.0, -960.0, 15.0),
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
        bomb_left = max(8.5, 40.0 - (f_idx - 135) * 0.30) if bomb_planted else 0.0
        time_rem = bomb_left if bomb_planted else max(20.0, 82.0 - f_idx * 0.35)

        players_frame: list[dict[str, Any]] = []
        pos_lookup: dict[str, tuple[float, float]] = {}
        ct_sn, t_sn = 1, 6
        for p_def in roster_defs:
            sid = p_def["steam_id"]
            if p_def["side"] == "CT":
                slot_n = ct_sn
                ct_sn += 1
            else:
                slot_n = t_sn
                t_sn += 1
            die_f = p_def["die_frame"]
            is_alive = die_f is None or f_idx < die_f
            x, y, yaw = _lerp_waypoints(p_def["waypoints"], f_idx)
            pos_lookup[sid] = (x, y)
            node_id = graph.resolve_world_to_node(x, y) if graph.nodes else "MID"
            players_frame.append(
                {
                    "steam_id": sid, "slot_num": slot_n, "name": p_def["name"], "side": p_def["side"],
                    "x": round(x, 1), "y": round(y, 1), "z": -160.0, "yaw": round(yaw, 1),
                    "velocity": 195.0 if is_alive else 0.0,
                    "hp": 0 if not is_alive else 100, "armor": 96 if is_alive else 0,
                    "has_helmet": p_def["side"] == "T",
                    "has_defuser": bool(p_def["has_defuser"]),
                    "has_c4": bool(p_def["has_c4"] and not bomb_planted),
                    "money": int(p_def["money"]), "active_weapon": p_def["weapon"],
                    "inventory": list(p_def["inv"]),
                    "flash_duration_left": round(max(0.0, 2.5 - (f_idx - 94) * 0.12), 2)
                    if (sid == "76561198000000006" and 94 <= f_idx <= 114) else 0.0,
                    "is_alive": is_alive,
                    "kills": int(p_def["kills"]), "deaths": int(p_def["deaths"]) + (0 if is_alive else 1),
                    "assists": int(p_def["assists"]),
                    "damage_total": int(round(float(p_def["adr"]) * 16.0)),
                    "headshots": int(round(int(p_def["kills"]) * float(p_def["hs_pct"]) / 100.0)),
                    "adr": float(p_def["adr"]),
                    "hs_pct": float(p_def["hs_pct"]),
                    "enemy_blind_sec_total": 12.4 if sid == "76561198000000002" else 6.5,
                    "friendly_flashes_total": 1 if (sid == "76561198000000002" and f_idx >= 96) else 0,
                    "utility_dmg_total": int(p_def["util_dmg"]), "node_id": node_id,
                }
            )
            if f_idx % 2 == 0 and is_alive:
                player_samples_by_id[sid].append(
                    {
                        "x": round(x, 1), "y": round(y, 1),
                        "px": round((x + 3230.0) / 5.0, 2), "py": round((1713.0 - y) / 5.0, 2),
                        "tick": tick, "is_alive": True, "side": p_def["side"], "callout": node_id,
                        "event": "presence", "throw_px": 0.0, "throw_py": 0.0, "round_time_sec": round(time_rem, 1),
                    }
                )

        flying_grenades: list[dict[str, Any]] = []
        for sf, ef, eid, g_type, thrower, side, x0, y0, x1, y1 in sim_grenades:
            if sf <= f_idx <= ef:
                trail: list[tuple[float, float]] = []
                span = max(1, ef - sf)
                for step_f in range(sf, f_idx + 1):
                    t_f = (step_f - sf) / float(span)
                    gx = x0 + (x1 - x0) * t_f
                    gy = y0 + (y1 - y0) * t_f + math.sin(t_f * math.pi) * 65.0
                    trail.append((round(gx, 1), round(gy, 1)))
                flying_grenades.append(
                    {
                        "entity_id": eid, "type": g_type, "x": trail[-1][0], "y": trail[-1][1],
                        "z": -60.0, "thrower": thrower, "side": side, "trail": trail,
                    }
                )

        active_utilities: list[dict[str, Any]] = []
        if 40 <= f_idx <= 170:
            active_utilities.append(
                {
                    "id": "util_smoke_window", "type": "smoke", "thrower_id": "76561198000000001",
                    "x": -1310.0, "y": -960.0, "z": -80.0,
                    "time_left_sec": round(max(0.2, 18.0 - (f_idx - 40) * 0.13), 1), "state": "detonated",
                }
            )
        if 66 <= f_idx <= 125:
            active_utilities.append(
                {
                    "id": "util_molly_triple", "type": "molotov", "thrower_id": "76561198000000002",
                    "x": -580.0, "y": -1910.0, "z": -168.0,
                    "time_left_sec": round(max(0.2, 7.0 - (f_idx - 66) * 0.11), 1), "state": "detonated",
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
                    "x1": ax, "y1": ay, "x2": vx, "y2": vy, "weapon": "AWP",
                    "headshot": True, "dmg": 442 if f_idx >= 75 else 0, "is_new_kill": f_idx == 75,
                }
            )

        frame_dict: dict[str, Any] = {
            "tick": tick, "round_num": 16, "time_remaining_sec": round(time_rem, 1),
            "bomb_state": bomb_state, "bomb_time_left": round(bomb_left, 1),
            "bomb_defuse_active": f_idx >= 210, "bomb_defuse_progress": round(max(0.0, (f_idx - 210) / 30.0), 2),
            "bomb_defuser_name": "b1t" if f_idx >= 210 else "",
            "t_score": 7, "ct_score": 8, "players": players_frame,
            "active_utilities": active_utilities, "utilities": active_utilities,
            "flying_grenades": flying_grenades, "combat_events": combat_events,
            "tracers": [c for c in combat_events if c["type"] == "weapon_fire"],
        }
        if bomb_planted:
            frame_dict["bomb_x"] = -540.0
            frame_dict["bomb_y"] = -1820.0
        frames.append(frame_dict)

    sandbox_kills: list[dict[str, Any]] = [
        {
            "tick": base_tick + 75 * 4,
            "round_num": 16,
            "attacker_id": "76561198000000003",
            "attacker_name": "broky",
            "attacker_side": "T",
            "assister_id": "76561198000000002",
            "assister_name": "rain",
            "assisted_flash": True,
            "victim_id": "76561198000000008",
            "victim_name": "w0nderful",
            "victim_side": "CT",
            "weapon": "AWP",
            "headshot": True,
            "penetrated": False,
            "thru_smoke": False,
            "noscope": False,
            "attacker_blind": False,
        },
        {
            "tick": base_tick + 115 * 4,
            "round_num": 16,
            "attacker_id": "76561198000000004",
            "attacker_name": "ropz",
            "attacker_side": "T",
            "assister_id": "76561198000000001",
            "assister_name": "karrigan",
            "assisted_flash": False,
            "victim_id": "76561198000000007",
            "victim_name": "jL",
            "victim_side": "CT",
            "weapon": "AK-47",
            "headshot": True,
            "penetrated": False,
            "thru_smoke": True,
            "noscope": False,
            "attacker_blind": False,
        },
    ]

    sandbox_history: list[dict[str, Any]] = []
    hist_seq = (
        ("CT", "E"), ("CT", "D"), ("T", "B"), ("CT", "E"), ("CT", "T"), ("T", "E"),
        ("T", "B"), ("CT", "D"), ("T", "E"), ("CT", "E"), ("T", "B"), ("CT", "E"),
        ("T", "E"), ("CT", "D"), ("T", "B"), ("T", "B"),
    )
    t_s = ct_s = 0
    t_ls = ct_ls = 0
    for idx_r, (win_side, r_code) in enumerate(hist_seq, start=1):
        if idx_r in (1, 13):
            t_ls = ct_ls = 0
        if win_side == "T":
            t_s += 1
        else:
            ct_s += 1
        sandbox_history.append(
            {
                "round_num": idx_r,
                "start_tick": base_tick if idx_r == 16 else max(0, base_tick - (16 - idx_r) * 3200),
                "winner": win_side,
                "win_reason_code": r_code,
                "reason": "Bomb Exploded" if r_code == "B" else ("Bomb Defused" if r_code == "D" else ("Time Expired" if r_code == "T" else "Elimination")),
                "t_score": t_s,
                "ct_score": ct_s,
                "t_loss_streak": t_ls,
                "ct_loss_streak": ct_ls,
                "t_loss_bonus": 1400 + 500 * t_ls,
                "ct_loss_bonus": 1400 + 500 * ct_ls,
            }
        )
        if win_side == "T":
            t_ls = max(0, t_ls - 1)
            ct_ls = min(4, ct_ls + 1)
        else:
            ct_ls = max(0, ct_ls - 1)
            t_ls = min(4, t_ls + 1)

    return {
        "schema_version": "1.0", "map_name": override_map, "source": "sandbox_simulation",
        "tickrate": 64, "sample_step": 4, "frames": frames, "sorted_ticks": sorted_ticks,
        "kills": sandbox_kills,
        "round_snapshots": {16: 0},
        "rounds_history": sandbox_history,
        "player_samples_by_id": player_samples_by_id,
    }


# ====================================================================
# 4. MAP THUMBNAIL CARD & KEYBOARD SHORTCUTS REFERENCE MODAL
# ====================================================================

def _load_map_banner_pixmap(map_key: str, width: int, height: int, add_scrim: bool = True) -> QPixmap:
    """Load local CS Fandom map banner photo (fallback to Valve radar PNG if absent)."""
    pm = QPixmap(width, height)
    pm.fill(QColor("#12151C"))
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    banner_src: QPixmap | None = None
    for ext in ("jpg", "jpeg", "png", "webp"):
        cand = _ROOT_DIR / "assets" / "map_banners" / f"{map_key}.{ext}"
        if cand.is_file():
            loaded = QPixmap(str(cand))
            if not loaded.isNull() and loaded.width() >= 200:
                banner_src = loaded
                break

    if banner_src is not None:
        scaled = banner_src.scaled(
            width,
            height,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        ox = max(0, (scaled.width() - width) // 2)
        oy = max(0, (scaled.height() - height) // 2)
        painter.drawPixmap(0, 0, scaled, ox, oy, width, height)
    else:
        radar_path = _ROOT_DIR / "assets" / "maps" / f"{map_key}_radar.png"
        if radar_path.is_file():
            src = QPixmap(str(radar_path))
            if not src.isNull():
                crop = QRect(120, 120, 784, 784)
                scaled = src.copy(crop).scaled(
                    width,
                    height,
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
                ox = max(0, (scaled.width() - width) // 2)
                oy = max(0, (scaled.height() - height) // 2)
                painter.drawPixmap(0, 0, scaled, ox, oy, width, height)

    if add_scrim:
        grad = QLinearGradient(0.0, 0.0, 0.0, float(height))
        grad.setColorAt(0.0, QColor(11, 13, 17, 22))
        grad.setColorAt(0.50, QColor(11, 13, 17, 78))
        grad.setColorAt(1.0, QColor(11, 13, 17, 232))
        painter.fillRect(0, 0, width, height, QBrush(grad))
    painter.end()
    return pm


def _load_radar_thumbnail_pixmap(map_key: str, width: int, height: int) -> QPixmap:
    """Backward-compatible wrapper returning local CS Fandom map banner thumbnail."""
    return _load_map_banner_pixmap(map_key, width, height, add_scrim=True)


class _MapThumbnailCard(QPushButton):
    """Minimal clickable radar thumbnail card for the Main Menu map grid."""

    def __init__(self, map_key: str, display_name: str, on_click: Callable[[str], None], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.map_key = map_key
        self.display_name = display_name
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(f"Launch Tactic Board on {display_name} ({map_key})")
        self.setFixedHeight(86)
        self.setMinimumWidth(130)
        self._thumb = _load_map_banner_pixmap(map_key, 320, 180, add_scrim=False)
        self._hovered = False
        self.clicked.connect(lambda: on_click(self.map_key))

    def enterEvent(self, event: Any) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: Any) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event: Any) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        rect = self.rect().adjusted(1, 1, -1, -1)

        from PySide6.QtGui import QPainterPath
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(rect), 8.0, 8.0)
        painter.setClipPath(clip)

        scaled = self._thumb.scaled(
            rect.width(),
            rect.height(),
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        ox = max(0, (scaled.width() - rect.width()) // 2)
        oy = max(0, (scaled.height() - rect.height()) // 2)
        painter.drawPixmap(rect.topLeft(), scaled, QRect(ox, oy, rect.width(), rect.height()))

        # Sleek dark bottom gradient scrim for crisp white map title legibility
        grad = QLinearGradient(0.0, float(rect.top()), 0.0, float(rect.bottom()))
        grad.setColorAt(0.0, QColor(11, 13, 17, 15))
        grad.setColorAt(0.48, QColor(11, 13, 17, 72))
        grad.setColorAt(1.0, QColor(11, 13, 17, 232))
        painter.fillRect(rect, QBrush(grad))

        if self._hovered:
            painter.fillRect(rect, QColor(76, 139, 245, 28))

        painter.setClipping(False)
        painter.setPen(QPen(QColor("#4C8BF5") if self._hovered else QColor("#242A36"), 1.2 if self._hovered else 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(QRectF(rect), 8.0, 8.0)

        painter.setFont(make_ui_font(10, QFont.Weight.DemiBold))
        painter.setPen(QColor("#EDF0F5"))
        painter.drawText(rect.adjusted(10, 0, -10, -22), Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignLeft, self.display_name)

        painter.setFont(make_mono_font(8))
        painter.setPen(QColor("#B8C2D1"))
        painter.drawText(rect.adjusted(10, 0, -10, -8), Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignLeft, self.map_key)
        painter.end()


class _ShortcutsReferenceDialog(QDialog):
    """Minimal modal listing all standard desktop keyboard shortcuts."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("CounterStrat - Keyboard Shortcuts")
        self.setFixedSize(640, 520)
        self.setStyleSheet(
            "QDialog { background-color: #12151C; color: #EDF0F5; border: 1px solid #242A36; }"
            "QLabel { background: transparent; border: none; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        hdr = QLabel("Keyboard Shortcuts Reference")
        hdr.setFont(make_ui_font(13, QFont.Weight.DemiBold))
        layout.addWidget(hdr)

        grid = QGridLayout()
        grid.setSpacing(14)

        sections = [
            (
                "Global & Camera",
                [
                    ("Ctrl + O", "Open .dem Replay"),
                    ("Ctrl + W", "Close Demo / Return to Menu"),
                    ("F11", "Toggle Fullscreen"),
                    ("Esc", "Deselect / Cancel / Select Tool"),
                    ("F1 / ?", "Shortcuts Reference"),
                    ("Wheel / + / -", "Zoom In / Out"),
                    ("0 / R", "Reset Camera View"),
                    ("Mid / Right Drag", "Pan Map (Space+Drag in Board)"),
                ],
            ),
            (
                "Replay Controls",
                [
                    ("Space", "Play / Pause (60 FPS)"),
                    ("Left / Right", "Step 1 Frame"),
                    ("Shift + Left/Right", "Jump 5 Seconds"),
                    ("[ / ]", "Decrease / Increase Speed"),
                    ("Tab", "Scoreboard Overlay (Hold / Tap)"),
                    ("M", "Toggle Map Callouts"),
                    ("F", "Switch Floor (Nuke / Vertigo)"),
                    ("A / G / H / S", "AI Coach / Graph / Heatmap / Sound"),
                ],
            ),
            (
                "Tactic Board Editing",
                [
                    ("Ctrl + Z", "Undo (ActionStack)"),
                    ("Ctrl + Y / Shift+Z", "Redo"),
                    ("Del / Backspace", "Delete Selected Object"),
                    ("Ctrl + D", "Duplicate Selected Object"),
                    ("Ctrl + S", "Export ShareCode"),
                ],
            ),
            (
                "Tactic Board Tools",
                [
                    ("V / 1", "Select & Move"),
                    ("P / 2", "Freehand Pen"),
                    ("A / 3", "Directional Arrow"),
                    ("L / 4", "Straight / Sightline"),
                    ("5 / 6 / 7 / 8", "Smoke / Molotov / Flash / HE"),
                    ("9", "Place C4 Bomb"),
                    ("T / C", "Spawn T / CT Player"),
                    ("X / E", "Text Note / Eraser"),
                ],
            ),
        ]

        for idx, (sec_title, rows) in enumerate(sections):
            card = QFrame(self)
            card.setStyleSheet("QFrame { background-color: #181C25; border: 1px solid #242A36; border-radius: 7px; }")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(12, 10, 12, 10)
            cl.setSpacing(5)
            st = QLabel(sec_title)
            st.setFont(make_ui_font(10, QFont.Weight.DemiBold))
            st.setStyleSheet("color: #4C8BF5;")
            cl.addWidget(st)
            for key_txt, desc_txt in rows:
                rl = QHBoxLayout()
                kl = QLabel(key_txt)
                kl.setFont(make_mono_font(8, QFont.Weight.Bold))
                kl.setStyleSheet("color: #EDF0F5;")
                dl = QLabel(desc_txt)
                dl.setFont(make_ui_font(8))
                dl.setStyleSheet("color: #949EAE;")
                rl.addWidget(kl)
                rl.addStretch(1)
                rl.addWidget(dl)
                cl.addLayout(rl)
            cl.addStretch(1)
            grid.addWidget(card, idx // 2, idx % 2)

        layout.addLayout(grid, stretch=1)
        close_btn = QPushButton("Close")
        close_btn.setFixedWidth(90)
        close_btn.setToolTip("Close Shortcuts Reference (Esc)")
        close_btn.clicked.connect(self.accept)
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)


class _DemoLoadingOverlay(QFrame):
    """Non-blocking translucent loading overlay with progress bar and Cancel button."""

    def __init__(self, parent: QWidget, on_cancel: Callable[[], None]) -> None:
        super().__init__(parent)
        self.setObjectName("DemoLoadingOverlay")
        self.setStyleSheet(
            "QFrame#DemoLoadingOverlay { background-color: rgba(11, 13, 17, 200); border: none; }"
        )
        outer = QVBoxLayout(self)
        outer.setAlignment(Qt.AlignmentFlag.AlignCenter)

        card = QFrame(self)
        card.setFixedWidth(440)
        card.setStyleSheet(
            "QFrame { background-color: #12151C; border: 1px solid #2A3140; border-radius: 10px; }"
        )
        cl = QVBoxLayout(card)
        cl.setContentsMargins(22, 18, 22, 18)
        cl.setSpacing(10)

        self.lbl_title = QLabel("Loading Match Replay")
        self.lbl_title.setFont(QFont("Inter", 12, QFont.Weight.DemiBold))
        self.lbl_title.setStyleSheet("color: #EDF0F5; background: transparent; border: none;")

        self.lbl_stage = QLabel("Starting background parser...")
        self.lbl_stage.setFont(QFont("JetBrains Mono", 9))
        self.lbl_stage.setStyleSheet("color: #949EAE; background: transparent; border: none;")

        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setFixedHeight(18)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setToolTip("Cancel Demo Loading and Return to Menu")
        self.btn_cancel.clicked.connect(on_cancel)
        btn_row.addWidget(self.btn_cancel)

        cl.addWidget(self.lbl_title)
        cl.addWidget(self.lbl_stage)
        cl.addWidget(self.bar)
        cl.addLayout(btn_row)
        outer.addWidget(card)
        self.hide()

    def start_display(self, filename: str) -> None:
        self.lbl_title.setText(f"Loading {filename}")
        self.lbl_stage.setText("10% Reading map header...")
        self.bar.setValue(6)
        self.sync_geometry()
        self.show()
        self.raise_()

    def set_progress(self, pct: int, text: str) -> None:
        val = max(0, min(100, int(pct)))
        self.bar.setValue(val)
        self.lbl_stage.setText(f"{val}% {text}")

    def sync_geometry(self) -> None:
        parent = self.parentWidget()
        if parent is not None:
            self.setGeometry(parent.rect())


class _FloatingToastBanner(QFrame):
    """Minimal fallback toast banner used only when BERO ToastManager is unavailable."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.hide()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(8)
        self._level_lbl = QLabel("INFO")
        self._level_lbl.setFont(make_mono_font(9, QFont.Weight.Bold))
        self._msg_lbl = QLabel("")
        self._msg_lbl.setFont(make_ui_font(9))
        layout.addWidget(self._level_lbl)
        layout.addWidget(self._msg_lbl)
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)

    def show_toast(self, level: str, message: str) -> None:
        lvl = level.strip().upper()
        accent = {"INFO": "#4C8BF5", "WARNING": "#D49B38", "ERROR": "#D94B4B"}.get(lvl, "#4C8BF5")
        self._level_lbl.setText(lvl)
        self._level_lbl.setStyleSheet(f"color: {accent}; border: none; background: transparent;")
        self._msg_lbl.setText(message)
        self._msg_lbl.setStyleSheet("color: #EDF0F5; border: none; background: transparent;")
        self.setStyleSheet(
            f"QFrame {{ background-color: rgba(24, 28, 37, 245); border: 1px solid #242A36; border-left: 3px solid {accent}; border-radius: 6px; }}"
        )
        self.adjustSize()
        self._reposition()
        self.raise_()
        self.show()
        self._hide_timer.start(3200)

    def _reposition(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        self.move(max(16, parent.width() - self.width() - 20), max(16, parent.height() - self.height() - 78))


# ====================================================================
# 5. SCREEN 2: FULL-FEATURED INTERACTIVE TACTIC BOARD
# ====================================================================

def _point_to_segment_dist(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    """Euclidean distance from point (px, py) to segment (x1, y1)-(x2, y2)."""
    dx, dy = x2 - x1, y2 - y1
    len_sq = dx * dx + dy * dy
    if len_sq <= 1e-6:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / len_sq))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


class InteractiveTacticBoardWidget(QWidget):
    """Full-featured interactive Tactic Board with Unified Editable Object Model.

    Uses BERO's ActionStack for universal Undo/Redo across every object type
    (players, pen strokes, arrows, sightlines, utilities, C4, text callouts),
    TaskQueue/PhasedTacticEngine for phased animation, and STRAT-V1 ShareCodes.
    """

    def __init__(
        self,
        bridge: SafeModuleBridge,
        on_back_to_menu: Callable[[], None],
        on_back_to_replay: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.bridge = bridge
        self._on_back_to_menu = on_back_to_menu
        self._on_back_to_replay = on_back_to_replay
        self.bus = EventBus.instance()

        self.active_tool: str = "SELECT"
        self.active_color: str = "#D49B38"
        self.stroke_width: float = 2.8
        self.dashed_lines: bool = False
        self.selected_id: str | None = None

        # Unified per-phase editable board state: phase_id -> {"name": str, "objects": list[dict]}
        self.phases: list[dict[str, Any]] = []
        self.active_phase_idx: int = 0
        self._id_seq: int = 0

        # Drag / draft tracking
        self._drag_obj_id: str | None = None
        self._drag_last_world: tuple[float, float] | None = None
        self._drag_pre_snapshot: list[dict[str, Any]] | None = None
        self._drag_changed: bool = False
        self._draft_object: dict[str, Any] | None = None
        self._erasing_active: bool = False
        self._erase_pre_snapshot: list[dict[str, Any]] | None = None
        self._erase_changed: bool = False

        # BERO ActionStack for full Undo/Redo + PhasedTacticEngine for TaskQueue playback & ShareCodes
        stack_cls = bridge.get_symbol("ActionStack")
        self.undo_stack: Any = stack_cls(max_size=100) if stack_cls else None
        self.redo_stack: Any = stack_cls(max_size=100) if stack_cls else None
        engine_cls = bridge.get_symbol("TacticBoardEngine") or bridge.get_symbol("PhasedTacticEngine")
        self.engine: Any = engine_cls(map_name="de_mirage", tactic_name="CounterStrat Tactic", parent=self) if engine_cls else None

        self._build_ui()
        self.load_map("de_mirage")

    def _next_id(self, prefix: str) -> str:
        self._id_seq += 1
        return f"{prefix}_{self._id_seq}"

    def _active_phase(self) -> dict[str, Any]:
        if not self.phases:
            self.phases = [{"phase_id": 1, "name": "Phase 1: Default", "objects": []}]
            self.active_phase_idx = 0
        self.active_phase_idx = max(0, min(len(self.phases) - 1, self.active_phase_idx))
        return self.phases[self.active_phase_idx]

    def active_objects(self) -> list[dict[str, Any]]:
        """Return the mutable list of unified editable objects in the active phase."""
        return self._active_phase()["objects"]

    def _push_undo_snapshot(self, before_objects: list[dict[str, Any]]) -> None:
        """Push reversible before/after state pair onto BERO ActionStack."""
        after_objects = copy.deepcopy(self.active_objects())
        record = {
            "phase_idx": self.active_phase_idx,
            "before": copy.deepcopy(before_objects),
            "after": after_objects,
        }
        if self.undo_stack is not None:
            self.undo_stack.push(record)
        if self.redo_stack is not None:
            self.redo_stack.clear()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # 1. Top Compact Command & Drawing Property Bar
        top_bar = QFrame(self)
        top_bar.setObjectName("TopBar")
        top_bar.setFixedHeight(52)
        tb = QHBoxLayout(top_bar)
        tb.setContentsMargins(10, 6, 10, 6)
        tb.setSpacing(6)

        self.btn_back = QPushButton("Menu")
        self.btn_back.setIcon(make_vector_icon("home", size=18))
        self.btn_back.setToolTip("Return to Main Menu (Ctrl+W)")
        self.btn_back.clicked.connect(self._handle_back)
        tb.addWidget(self.btn_back)

        self.btn_back_to_replay = QPushButton("Back to Replay")
        self.btn_back_to_replay.setObjectName("PrimaryBtn")
        self.btn_back_to_replay.setIcon(make_vector_icon("step_back", size=18))
        self.btn_back_to_replay.setToolTip("Return to Active Demo Replay (Alt+Left)")
        self.btn_back_to_replay.clicked.connect(self._handle_back_to_replay)
        self.btn_back_to_replay.hide()
        tb.addWidget(self.btn_back_to_replay)

        self.combo_map = QComboBox()
        for map_key, display in _COMPETITIVE_MAPS:
            self.combo_map.addItem(display, map_key)
        self.combo_map.setToolTip("Switch Tactical Map")
        self.combo_map.currentIndexChanged.connect(self._on_map_combo_changed)
        tb.addWidget(self.combo_map)

        tb.addWidget(self._make_vsep())

        # Color Swatches
        self._swatch_buttons: dict[str, QToolButton] = {}
        for hex_col, cname in _TACTIC_SWATCHES:
            sw = QToolButton()
            sw.setCheckable(True)
            sw.setFixedSize(22, 22)
            sw.setToolTip(f"Stroke Color: {cname}")
            sw.setStyleSheet(
                f"QToolButton {{ background-color: {hex_col}; border: 2px solid #242A36; border-radius: 11px; }}"
                f"QToolButton:checked {{ border: 2px solid #EDF0F5; }}"
            )
            sw.clicked.connect(lambda _c=False, hc=hex_col: self.set_active_color(hc))
            self._swatch_buttons[hex_col] = sw
            tb.addWidget(sw)
        self._swatch_buttons[self.active_color].setChecked(True)

        self.combo_stroke = QComboBox()
        for s_label, s_val in _STROKE_WIDTHS:
            self.combo_stroke.addItem(s_label, s_val)
        self.combo_stroke.setCurrentIndex(1)
        self.combo_stroke.setToolTip("Stroke Thickness")
        self.combo_stroke.currentIndexChanged.connect(self._on_stroke_changed)
        tb.addWidget(self.combo_stroke)

        self.btn_dashed = QPushButton("Dashed")
        self.btn_dashed.setCheckable(True)
        self.btn_dashed.setToolTip("Toggle Solid / Dashed Arrows & Lines")
        self.btn_dashed.clicked.connect(self._on_dashed_toggled)
        tb.addWidget(self.btn_dashed)

        self.btn_tb_callouts = QToolButton()
        self.btn_tb_callouts.setCheckable(True)
        self.btn_tb_callouts.setFixedSize(38, 36)
        self.btn_tb_callouts.setIcon(make_toggle_icon("callouts", size=22))
        self.btn_tb_callouts.setIconSize(QSize(22, 22))
        self.btn_tb_callouts.setToolTip("Toggle Map Callouts (M)")
        self.btn_tb_callouts.clicked.connect(self.toggle_callouts_overlay)
        tb.addWidget(self.btn_tb_callouts)

        tb.addWidget(self._make_vsep())

        self.btn_undo = self._make_icon_btn("undo", "Undo (Ctrl+Z)", self.undo_action)
        self.btn_redo = self._make_icon_btn("redo", "Redo (Ctrl+Y)", self.redo_action)
        self.btn_delete_sel = self._make_icon_btn("trash", "Delete Selected (Del)", self.delete_selected)
        self.btn_clear = self._make_icon_btn("clear", "Reset Board", self.clear_board)
        self.btn_export = self._make_icon_btn("save", "Export ShareCode (Ctrl+S)", self.export_share_code_dialog)
        self.btn_import = QPushButton("Import")
        self.btn_import.setToolTip("Import STRAT-V1 ShareCode")
        self.btn_import.clicked.connect(self.import_share_code_dialog)

        for w in (self.btn_undo, self.btn_redo, self.btn_delete_sel, self.btn_clear, self.btn_export, self.btn_import):
            tb.addWidget(w)

        tb.addStretch(1)

        # Compact Phase Controls right in top bar
        self.combo_phase = QComboBox()
        self.combo_phase.setMinimumWidth(135)
        self.combo_phase.setToolTip("Select Active Tactic Phase")
        self.combo_phase.currentIndexChanged.connect(self._on_phase_combo_changed)
        self.btn_add_phase = self._make_icon_btn("plus", "Add Tactic Phase", self.add_phase)
        self.btn_play_tactic = QPushButton("Play")
        self.btn_play_tactic.setIcon(make_vector_icon("play", size=15))
        self.btn_play_tactic.setToolTip("Animate Phased Tactic (TaskQueue)")
        self.btn_play_tactic.clicked.connect(self.toggle_tactic_playback)
        tb.addWidget(self.combo_phase)
        tb.addWidget(self.btn_add_phase)
        tb.addWidget(self.btn_play_tactic)
        outer.addWidget(top_bar)

        # 2. Body: Left Slim Vertical Icon Tool Dock + Maximum-Space MapCanvas
        body = QWidget(self)
        bl = QHBoxLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(0)

        dock = QFrame(body)
        dock.setFixedWidth(62)
        dock.setStyleSheet("QFrame { background-color: #12151C; border-right: 1px solid #242A36; }")
        dl = QVBoxLayout(dock)
        dl.setContentsMargins(8, 8, 8, 8)
        dl.setSpacing(4)

        self.tool_buttons: dict[str, QToolButton] = {}
        tool_defs = (
            ("SELECT", "select", "Select / Drag Object (V / 1)"),
            ("PEN", "pen", "Freehand Pen (P / 2)"),
            ("ARROW", "arrow", "Tactical Arrow (A / 3)"),
            ("LINE", "line", "Straight / Sightline (L / 4)"),
            (None, None, None),
            ("SMOKE", "smoke", "Place Smoke (5) - Click or Drag for throw arc"),
            ("MOLOTOV", "molotov", "Place Molotov (6) - Click or Drag for throw arc"),
            ("FLASH", "flash", "Place Flashbang (7) - Click or Drag for throw arc"),
            ("HE", "he", "Place HE Grenade (8) - Click or Drag for throw arc"),
            ("C4", "c4", "Place C4 Bomb (9)"),
            (None, None, None),
            ("ADD_T", "add_t", "Spawn T Player (T)"),
            ("ADD_CT", "add_ct", "Spawn CT Player (C)"),
            ("TEXT", "text", "Place Text Callout (X)"),
            ("ERASER", "eraser", "Eraser (E) - Click or drag over objects"),
        )
        for t_key, icon_name, tooltip in tool_defs:
            if t_key is None:
                sep = QFrame(dock)
                sep.setFixedHeight(1)
                sep.setStyleSheet("background-color: #242A36; border: none;")
                dl.addWidget(sep)
                continue
            btn = QToolButton(dock)
            btn.setCheckable(True)
            btn.setFixedSize(44, 42)
            btn.setToolTip(str(tooltip))
            col_override = "#D49B38" if t_key == "ADD_T" else ("#5390D9" if t_key == "ADD_CT" else ("#D94B4B" if t_key == "C4" else "#DCE2EC"))
            btn.setIcon(make_toggle_icon(str(icon_name), normal_color=col_override, active_color="#4C8BF5", size=24))
            btn.setIconSize(QSize(24, 24))
            btn.clicked.connect(lambda _c=False, k=t_key: self.set_active_tool(k))
            self.tool_buttons[t_key] = btn
            dl.addWidget(btn)
        dl.addStretch(1)
        self.tool_buttons["SELECT"].setChecked(True)

        self.canvas = MapCanvas(body, connect_bus=False)
        self.canvas.show_match_hud = False
        for layer in create_default_layer_stack():
            self.canvas.add_layer(layer)
        self.canvas.set_layer_enabled("HeatmapOverlayLayer", False)
        self.canvas.set_layer_enabled("AICoachLayer", False)
        self.canvas.set_layer_enabled("TacticOverlayLayer", True)
        self.canvas.interaction_handler = self._handle_canvas_mouse

        bl.addWidget(dock, stretch=0)
        bl.addWidget(self.canvas, stretch=1)
        outer.addWidget(body, stretch=1)

        self.bus.sig_tactic_phase_frame.connect(self._on_tactic_phase_frame)

    @staticmethod
    def _make_vsep() -> QFrame:
        sep = QFrame()
        sep.setFixedWidth(1)
        sep.setFixedHeight(22)
        sep.setStyleSheet("background-color: #242A36; border: none;")
        return sep

    @staticmethod
    def _make_icon_btn(icon_name: str, tooltip: str, slot: Callable[[], Any]) -> QToolButton:
        btn = QToolButton()
        btn.setIcon(make_vector_icon(icon_name, size=22))
        btn.setIconSize(QSize(22, 22))
        btn.setFixedSize(38, 36)
        btn.setToolTip(tooltip)
        btn.clicked.connect(slot)
        return btn

    def set_active_color(self, hex_color: str) -> None:
        self.active_color = hex_color
        for hc, btn in self._swatch_buttons.items():
            btn.setChecked(hc == hex_color)

    def _on_stroke_changed(self, _idx: int) -> None:
        val = self.combo_stroke.currentData()
        if val is not None:
            self.stroke_width = float(val)

    def _on_dashed_toggled(self, checked: bool | None = None) -> None:
        self.dashed_lines = self.btn_dashed.isChecked() if checked is None else bool(checked)

    def toggle_callouts_overlay(self) -> None:
        layer = self.canvas.get_layer("CalloutOverlayLayer")
        enabled = not bool(layer.enabled) if layer is not None else False
        self.canvas.set_layer_enabled("CalloutOverlayLayer", enabled)
        if hasattr(self, "btn_tb_callouts"):
            self.btn_tb_callouts.setChecked(enabled)
        self.canvas.update()

    def set_active_tool(self, tool_key: str) -> None:
        if tool_key not in self.tool_buttons:
            return
        self.active_tool = tool_key
        self._draft_object = None
        for k, btn in self.tool_buttons.items():
            btn.setChecked(k == tool_key)
        if tool_key in ("PEN", "ARROW", "LINE", "SMOKE", "MOLOTOV", "FLASH", "HE", "C4", "ADD_T", "ADD_CT", "TEXT"):
            self.canvas.setCursor(Qt.CursorShape.CrossCursor)
        else:
            self.canvas.unsetCursor()

    def cancel_current_action(self) -> None:
        """Escape key handler: cancel draft, deselect object, return to Select tool."""
        self._draft_object = None
        self._drag_obj_id = None
        self._erasing_active = False
        self.selected_id = None
        self.set_active_tool("SELECT")
        self._sync_canvas()

    def load_map(self, map_name: str, seed_frame: dict[str, Any] | None = None) -> None:
        """Load map radar and seed either replay frame objects or clean default 5T/5CT players."""
        self.stop_playback()
        self.canvas.load_map(map_name)
        idx = self.combo_map.findData(map_name)
        if idx >= 0 and self.combo_map.currentIndex() != idx:
            self.combo_map.blockSignals(True)
            self.combo_map.setCurrentIndex(idx)
            self.combo_map.blockSignals(False)

        self.selected_id = None
        self._draft_object = None
        if self.undo_stack is not None:
            self.undo_stack.clear()
        if self.redo_stack is not None:
            self.redo_stack.clear()

        if seed_frame is not None and isinstance(seed_frame, dict) and seed_frame.get("players"):
            self._seed_from_replay_frame(seed_frame)
        else:
            self._seed_default_10_players()
        self._refresh_phase_combo()
        self._sync_canvas()

    def _seed_default_10_players(self) -> None:
        """Create Phase 1 with 5 T and 5 CT editable player objects."""
        t_radar = [(770.0, 340.0), (740.0, 420.0), (710.0, 510.0), (740.0, 600.0), (700.0, 680.0)]
        ct_radar = [(280.0, 300.0), (310.0, 400.0), (340.0, 500.0), (310.0, 600.0), (270.0, 690.0)]
        objs: list[dict[str, Any]] = []
        for idx, (rx, ry) in enumerate(t_radar, start=1):
            wx, wy = self.canvas.camera.radar_to_world(rx, ry)
            objs.append(
                {
                    "id": self._next_id("t_player"), "kind": "t_player", "steam_id": f"T{idx}",
                    "name": f"T{idx}", "side": "T", "x": round(wx, 1), "y": round(wy, 1),
                    "z": 0.0, "yaw": 180.0, "hp": 100, "is_alive": True, "has_c4": idx == 1,
                    "active_weapon": "AK-47",
                }
            )
        for idx, (rx, ry) in enumerate(ct_radar, start=1):
            wx, wy = self.canvas.camera.radar_to_world(rx, ry)
            objs.append(
                {
                    "id": self._next_id("ct_player"), "kind": "ct_player", "steam_id": f"CT{idx}",
                    "name": f"CT{idx}", "side": "CT", "x": round(wx, 1), "y": round(wy, 1),
                    "z": 0.0, "yaw": 0.0, "hp": 100, "is_alive": True, "has_defuser": idx <= 3,
                    "active_weapon": "M4A1-S",
                }
            )
        self.phases = [{"phase_id": 1, "name": "Phase 1: Default", "objects": objs}]
        self.active_phase_idx = 0

    def _seed_from_replay_frame(self, frame: dict[str, Any]) -> None:
        """Import alive players, active utilities, and C4 position from Replay into editable objects."""
        objs: list[dict[str, Any]] = []
        c4_placed = False
        for p in frame.get("players", []):
            if not isinstance(p, dict) or not p.get("is_alive", True):
                continue
            side = str(p.get("side", "T")).upper()
            kind = "t_player" if side == "T" else "ct_player"
            oid = self._next_id(kind)
            objs.append(
                {
                    "id": oid,
                    "kind": kind,
                    "steam_id": str(p.get("steam_id", oid)),
                    "name": str(p.get("name", side)),
                    "side": side,
                    "x": round(float(p.get("x", 0.0)), 1),
                    "y": round(float(p.get("y", 0.0)), 1),
                    "z": round(float(p.get("z", 0.0)), 1),
                    "yaw": round(float(p.get("yaw", 0.0)), 1),
                    "hp": int(p.get("hp", 100)),
                    "is_alive": True,
                    "has_c4": bool(p.get("has_c4", False)),
                    "has_defuser": bool(p.get("has_defuser", False)),
                    "active_weapon": str(p.get("active_weapon", "")),
                }
            )

        for u in frame.get("active_utilities") or frame.get("utilities") or []:
            if not isinstance(u, dict):
                continue
            u_type = str(u.get("type", "smoke")).lower()
            if u_type in ("smoke", "molotov", "flash", "he"):
                objs.append(
                    {
                        "id": self._next_id(u_type),
                        "kind": u_type,
                        "type": u_type,
                        "x": round(float(u.get("x", 0.0)), 1),
                        "y": round(float(u.get("y", 0.0)), 1),
                        "origin_x": None,
                        "origin_y": None,
                    }
                )

        if "bomb_x" in frame and "bomb_y" in frame:
            objs.append(
                {
                    "id": self._next_id("c4"),
                    "kind": "c4",
                    "x": round(float(frame["bomb_x"]), 1),
                    "y": round(float(frame["bomb_y"]), 1),
                }
            )
            c4_placed = True
        if not c4_placed:
            for p in objs:
                if p.get("has_c4"):
                    objs.append(
                        {
                            "id": self._next_id("c4"),
                            "kind": "c4",
                            "x": round(float(p["x"]) + 60.0, 1),
                            "y": round(float(p["y"]), 1),
                        }
                    )
                    break

        round_num = int(frame.get("round_num", 1))
        self.phases = [{"phase_id": 1, "name": f"Phase 1: R{round_num} Snapshot", "objects": objs}]
        self.active_phase_idx = 0

    def _on_map_combo_changed(self, _index: int) -> None:
        map_key = self.combo_map.currentData()
        if isinstance(map_key, str) and map_key:
            self.load_map(map_key)

    def _refresh_phase_combo(self) -> None:
        self.combo_phase.blockSignals(True)
        self.combo_phase.clear()
        for ph in self.phases:
            self.combo_phase.addItem(str(ph["name"]), int(ph["phase_id"]))
        if self.phases:
            self.combo_phase.setCurrentIndex(self.active_phase_idx)
        self.combo_phase.blockSignals(False)

    def _on_phase_combo_changed(self, idx: int) -> None:
        if 0 <= idx < len(self.phases):
            self.active_phase_idx = idx
            self.selected_id = None
            self._sync_canvas()

    def add_phase(self) -> None:
        next_id = len(self.phases) + 1
        cloned = copy.deepcopy(self.active_objects())
        self.phases.append({"phase_id": next_id, "name": f"Phase {next_id}: Execute", "objects": cloned})
        self.active_phase_idx = len(self.phases) - 1
        self._refresh_phase_combo()
        self._sync_canvas()
        self.bus.emit_toast("INFO", f"Added Phase {next_id}.")

    # ------------------------------------------------------------------
    # Object Manipulation: Hit-Test, Spawn, Move, Rename, Duplicate, Delete
    # ------------------------------------------------------------------

    def hit_test(self, wx: float, wy: float) -> dict[str, Any] | None:
        """Accurate world-space hit-testing across players, utilities, C4, text, arrows, lines, pen."""
        eff = max(0.25, self.canvas.camera.effective_scale())
        scale = self.canvas.camera.scale if self.canvas.camera.scale != 0.0 else 5.0
        px_to_world = scale / eff
        circle_hit_w = max(75.0, 16.0 * px_to_world)
        seg_hit_w = max(55.0, 11.0 * px_to_world)

        objs = self.active_objects()
        # Iterate top-down (reverse order so newly drawn items win clicks)
        for obj in reversed(objs):
            kind = str(obj.get("kind", "")).lower()
            if kind in ("t_player", "ct_player", "c4"):
                if math.hypot(wx - float(obj.get("x", 0.0)), wy - float(obj.get("y", 0.0))) <= circle_hit_w:
                    return obj
            elif kind in ("smoke", "molotov", "flash", "he"):
                rad_w = max(circle_hit_w, 120.0 if kind in ("smoke", "molotov") else 85.0)
                if math.hypot(wx - float(obj.get("x", 0.0)), wy - float(obj.get("y", 0.0))) <= rad_w:
                    return obj
                if obj.get("origin_x") is not None and obj.get("origin_y") is not None:
                    if _point_to_segment_dist(wx, wy, float(obj["origin_x"]), float(obj["origin_y"]), float(obj["x"]), float(obj["y"])) <= seg_hit_w:
                        return obj
            elif kind == "text":
                text_len = max(4, len(str(obj.get("text", "Note"))))
                half_w = max(90.0, text_len * 5.0 * px_to_world)
                half_h = max(45.0, 14.0 * px_to_world)
                if abs(wx - float(obj.get("x", 0.0))) <= half_w and abs(wy - float(obj.get("y", 0.0))) <= half_h:
                    return obj
            elif kind in ("arrow", "line", "pen"):
                pts = obj.get("points", [])
                if isinstance(pts, list) and len(pts) >= 2:
                    for i in range(len(pts) - 1):
                        d = _point_to_segment_dist(
                            wx, wy, float(pts[i][0]), float(pts[i][1]), float(pts[i + 1][0]), float(pts[i + 1][1])
                        )
                        if d <= seg_hit_w:
                            return obj
        return None

    def find_object_by_id(self, obj_id: str | None) -> dict[str, Any] | None:
        if obj_id is None:
            return None
        for obj in self.active_objects():
            if str(obj.get("id", "")) == str(obj_id):
                return obj
        return None

    @staticmethod
    def _translate_object(obj: dict[str, Any], dx: float, dy: float) -> None:
        """Translate any unified board object by (dx, dy) in world units."""
        kind = str(obj.get("kind", "")).lower()
        if kind in ("t_player", "ct_player", "c4", "text"):
            obj["x"] = round(float(obj.get("x", 0.0)) + dx, 1)
            obj["y"] = round(float(obj.get("y", 0.0)) + dy, 1)
        elif kind in ("smoke", "molotov", "flash", "he"):
            obj["x"] = round(float(obj.get("x", 0.0)) + dx, 1)
            obj["y"] = round(float(obj.get("y", 0.0)) + dy, 1)
            if obj.get("origin_x") is not None and obj.get("origin_y") is not None:
                obj["origin_x"] = round(float(obj["origin_x"]) + dx, 1)
                obj["origin_y"] = round(float(obj["origin_y"]) + dy, 1)
        elif kind in ("arrow", "line", "pen"):
            pts = obj.get("points", [])
            obj["points"] = [(round(float(px) + dx, 1), round(float(py) + dy, 1)) for px, py in pts]

    def spawn_player(self, side: str, wx: float, wy: float, custom_name: str | None = None) -> dict[str, Any]:
        """Spawn an editable T or CT player token at (wx, wy) with ActionStack Undo support."""
        before = copy.deepcopy(self.active_objects())
        side_u = "T" if side.upper() == "T" else "CT"
        kind = "t_player" if side_u == "T" else "ct_player"
        existing_cnt = sum(1 for o in self.active_objects() if o.get("kind") == kind)
        label = custom_name or f"{side_u}{existing_cnt + 1}"
        oid = self._next_id(kind)
        player_obj = {
            "id": oid, "kind": kind, "steam_id": oid, "name": label, "side": side_u,
            "x": round(wx, 1), "y": round(wy, 1), "z": 0.0,
            "yaw": 180.0 if side_u == "T" else 0.0,
            "hp": 100, "is_alive": True, "active_weapon": "AK-47" if side_u == "T" else "M4A1-S",
        }
        self.active_objects().append(player_obj)
        self.selected_id = oid
        self._push_undo_snapshot(before)
        self._sync_canvas()
        return player_obj

    def delete_selected(self) -> bool:
        """Delete the currently selected object (Del / Backspace)."""
        if self.selected_id is None:
            return False
        before = copy.deepcopy(self.active_objects())
        objs = self.active_objects()
        for idx in range(len(objs)):
            if str(objs[idx].get("id", "")) == str(self.selected_id):
                del objs[idx]
                self.selected_id = None
                self._push_undo_snapshot(before)
                self._sync_canvas()
                return True
        return False

    def duplicate_selected(self) -> dict[str, Any] | None:
        """Duplicate the selected object with a slight offset (Ctrl+D)."""
        target = self.find_object_by_id(self.selected_id)
        if target is None:
            return None
        before = copy.deepcopy(self.active_objects())
        dup = copy.deepcopy(target)
        new_id = self._next_id(str(dup.get("kind", "obj")))
        dup["id"] = new_id
        if "steam_id" in dup:
            dup["steam_id"] = new_id
        self._translate_object(dup, 110.0, -90.0)
        self.active_objects().append(dup)
        self.selected_id = new_id
        self._push_undo_snapshot(before)
        self._sync_canvas()
        return dup

    def edit_object_label(self, obj: dict[str, Any]) -> bool:
        """Open inline rename/edit dialog for a player token or text callout."""
        kind = str(obj.get("kind", "")).lower()
        if kind in ("t_player", "ct_player"):
            new_name, ok = QInputDialog.getText(self, "Rename Player / Role", "Name or Role (e.g. AWP, IGL, Lurk):", text=str(obj.get("name", "")))
            if ok and new_name.strip():
                before = copy.deepcopy(self.active_objects())
                obj["name"] = new_name.strip()
                self._push_undo_snapshot(before)
                self._sync_canvas()
                return True
        elif kind == "text":
            new_text, ok = QInputDialog.getText(self, "Edit Callout Note", "Callout text:", text=str(obj.get("text", "")))
            if ok and new_text.strip():
                before = copy.deepcopy(self.active_objects())
                obj["text"] = new_text.strip()
                self._push_undo_snapshot(before)
                self._sync_canvas()
                return True
        return False

    def undo_action(self) -> bool:
        """Undo most recent mutation via BERO ActionStack (Ctrl+Z)."""
        if self.undo_stack is None:
            return False
        rec = self.undo_stack.pop()
        if not isinstance(rec, dict):
            return False
        p_idx = int(rec.get("phase_idx", self.active_phase_idx))
        if 0 <= p_idx < len(self.phases):
            self.active_phase_idx = p_idx
            self.phases[p_idx]["objects"] = copy.deepcopy(rec["before"])
        if self.redo_stack is not None:
            self.redo_stack.push(rec)
        self.selected_id = None
        self._refresh_phase_combo()
        self._sync_canvas()
        return True

    def redo_action(self) -> bool:
        """Redo most recently undone mutation via BERO ActionStack (Ctrl+Y)."""
        if self.redo_stack is None:
            return False
        rec = self.redo_stack.pop()
        if not isinstance(rec, dict):
            return False
        p_idx = int(rec.get("phase_idx", self.active_phase_idx))
        if 0 <= p_idx < len(self.phases):
            self.active_phase_idx = p_idx
            self.phases[p_idx]["objects"] = copy.deepcopy(rec["after"])
        if self.undo_stack is not None:
            self.undo_stack.push(rec)
        self.selected_id = None
        self._refresh_phase_combo()
        self._sync_canvas()
        return True

    def clear_board(self) -> None:
        self.stop_playback()
        before = copy.deepcopy(self.active_objects())
        self._seed_default_10_players()
        self._push_undo_snapshot(before)
        self.selected_id = None
        self._refresh_phase_combo()
        self._sync_canvas()
        self.bus.emit_toast("INFO", "Tactic Board reset to default 5v5 positions.")

    # ------------------------------------------------------------------
    # BERO PhasedTacticEngine Bridge (TaskQueue Playback & ShareCodes)
    # ------------------------------------------------------------------

    def _sync_to_bero_engine(self) -> None:
        """Mirror unified phases into BERO PhasedTacticEngine for TaskQueue playback & ShareCodes."""
        if self.engine is None:
            return
        bero_phases: list[dict[str, Any]] = []
        for idx, ph in enumerate(self.phases):
            tokens: list[dict[str, Any]] = []
            utilities: list[dict[str, Any]] = []
            arrows: list[dict[str, Any]] = []
            extras: list[dict[str, Any]] = []
            for obj in ph.get("objects", []):
                k = str(obj.get("kind", "")).lower()
                if k in ("t_player", "ct_player"):
                    tokens.append(copy.deepcopy(obj))
                elif k in ("smoke", "molotov", "flash", "he"):
                    u_c = copy.deepcopy(obj)
                    u_c["type"] = k
                    utilities.append(u_c)
                elif k == "arrow" and len(obj.get("points", [])) >= 2:
                    pts = obj["points"]
                    arrows.append(
                        {
                            "id": obj["id"], "x1": pts[0][0], "y1": pts[0][1],
                            "x2": pts[-1][0], "y2": pts[-1][1],
                            "color": obj.get("color", "#D49B38"), "width": obj.get("width", 2.8),
                            "dashed": bool(obj.get("dashed", False)),
                        }
                    )
                else:
                    extras.append(copy.deepcopy(obj))
            bero_phases.append(
                {
                    "phase_id": int(ph.get("phase_id", idx + 1)),
                    "name": str(ph.get("name", f"Phase {idx + 1}")),
                    "start_time_sec": max(0.0, 115.0 - idx * 25.0),
                    "end_time_sec": max(0.0, 90.0 - idx * 25.0),
                    "duration_sec": 2.4,
                    "tokens": tokens,
                    "utilities": utilities,
                    "arrows": arrows,
                    "extras": extras,
                }
            )
        self.engine.state["map_name"] = self.canvas.camera.map_name
        self.engine.state["phases"] = bero_phases

    def toggle_tactic_playback(self) -> None:
        if self.engine is None:
            return
        if self.engine.is_playing():
            self.stop_playback()
            return
        if len(self.phases) < 2:
            # Auto-derive Phase 2 along drawn arrows so Play always demonstrates movement
            p2_objs = copy.deepcopy(self.active_objects())
            arrows = [o for o in p2_objs if o.get("kind") == "arrow" and len(o.get("points", [])) >= 2]
            players = [o for o in p2_objs if o.get("kind") in ("t_player", "ct_player")]
            for arr in arrows:
                x1, y1 = float(arr["points"][0][0]), float(arr["points"][0][1])
                x2, y2 = float(arr["points"][-1][0]), float(arr["points"][-1][1])
                best_p = None
                best_d = 480.0
                for pl in players:
                    d = math.hypot(float(pl["x"]) - x1, float(pl["y"]) - y1)
                    if d < best_d:
                        best_d = d
                        best_p = pl
                if best_p is not None:
                    best_p["x"], best_p["y"] = x2, y2
                    best_p["yaw"] = round(math.degrees(math.atan2(y2 - y1, x2 - x1)), 1)
            self.phases.append({"phase_id": 2, "name": "Phase 2: Execute", "objects": p2_objs})
            self._refresh_phase_combo()

        self._sync_to_bero_engine()
        self.engine.start_phased_playback(playback_speed=1.0)
        self.btn_play_tactic.setText("Stop")
        self.btn_play_tactic.setIcon(make_vector_icon("pause", size=15))

    def stop_playback(self) -> None:
        if self.engine is not None and self.engine.is_playing():
            self.engine.stop_playback()
        if hasattr(self, "btn_play_tactic"):
            self.btn_play_tactic.setText("Play")
            self.btn_play_tactic.setIcon(make_vector_icon("play", size=15))

    def _on_tactic_phase_frame(self, frame: dict[str, Any]) -> None:
        if not isinstance(frame, dict):
            return
        self.canvas.set_frame(frame)
        if self.engine is not None and not self.engine.is_playing():
            self.btn_play_tactic.setText("Play")
            self.btn_play_tactic.setIcon(make_vector_icon("play", size=15))

    def export_share_code_dialog(self) -> str:
        if self.engine is None:
            return ""
        self._sync_to_bero_engine()
        code = self.engine.export_share_code()
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(code)
        self.bus.emit_toast("INFO", f"ShareCode copied ({len(code)} chars).")
        if self.isVisible():
            QMessageBox.information(self, "Tactic ShareCode", f"Copied to clipboard:\n\n{code}")
        return code

    def import_share_code_dialog(self) -> None:
        if self.engine is None:
            return
        code, ok = QInputDialog.getText(self, "Import Tactic ShareCode", "Paste STRAT-V1-... code:")
        if not ok or not code.strip():
            return
        loaded = self.engine.import_share_code(code.strip())
        if loaded is None:
            return
        self.canvas.load_map(str(loaded.get("map_name", "de_mirage")))
        rebuilt: list[dict[str, Any]] = []
        for idx, ph in enumerate(loaded.get("phases", [])):
            objs: list[dict[str, Any]] = []
            for t in ph.get("tokens", []):
                t_c = dict(t)
                t_c.setdefault("kind", "t_player" if str(t_c.get("side", "T")).upper() == "T" else "ct_player")
                t_c.setdefault("id", str(t_c.get("steam_id", self._next_id("player"))))
                objs.append(t_c)
            for u in ph.get("utilities", []):
                u_c = dict(u)
                u_c.setdefault("kind", str(u_c.get("type", "smoke")).lower())
                u_c.setdefault("id", self._next_id("util"))
                objs.append(u_c)
            for a in ph.get("arrows", []):
                objs.append(
                    {
                        "id": str(a.get("id", self._next_id("arrow"))),
                        "kind": "arrow",
                        "points": [(float(a.get("x1", 0.0)), float(a.get("y1", 0.0))), (float(a.get("x2", 0.0)), float(a.get("y2", 0.0)))],
                        "color": str(a.get("color", "#D49B38")),
                        "width": float(a.get("width", 2.8)),
                        "dashed": bool(a.get("dashed", False)),
                    }
                )
            for ex in ph.get("extras", []):
                if isinstance(ex, dict):
                    objs.append(dict(ex))
            rebuilt.append({"phase_id": int(ph.get("phase_id", idx + 1)), "name": str(ph.get("name", f"Phase {idx + 1}")), "objects": objs})
        if rebuilt:
            self.phases = rebuilt
            self.active_phase_idx = 0
            self._refresh_phase_combo()
            self._sync_canvas()

    def _handle_back(self) -> None:
        self.stop_playback()
        self._on_back_to_menu()

    def _handle_back_to_replay(self) -> None:
        self.stop_playback()
        if self._on_back_to_replay is not None:
            self._on_back_to_replay()

    def set_replay_return_available(self, available: bool) -> None:
        self.btn_back_to_replay.setVisible(bool(available))
        self.btn_back_to_replay.setEnabled(bool(available))

    def _sync_canvas(self) -> None:
        """Sync unified objects (players + overlays) to Tactic MapCanvas."""
        objs = self.active_objects()
        players = [o for o in objs if o.get("kind") in ("t_player", "ct_player")]
        overlays = [o for o in objs if o.get("kind") not in ("t_player", "ct_player")]
        frame = {
            "tick": 0, "round_num": 1, "time_remaining_sec": 115.0,
            "bomb_state": "carried", "t_score": 0, "ct_score": 0,
            "players": players, "active_utilities": [], "flying_grenades": [], "combat_events": [],
        }
        self.canvas.set_context_value("tactic_selected_id", self.selected_id)
        self.canvas.set_context_value(
            "tactic_board_data",
            {"objects": overlays, "draft_object": self._draft_object},
        )
        self.canvas.set_frame(frame)

    def _handle_canvas_mouse(self, event_kind: str, wx: float, wy: float, extra: Any) -> bool:
        """Full interactive canvas event handler for all 13 Tactic Board tools."""
        # Right-click context menu on any object
        if event_kind == "context_menu":
            hit = self.hit_test(wx, wy)
            if hit is None:
                return False
            self.selected_id = str(hit["id"])
            self._sync_canvas()
            menu = QMenu(self)
            menu.setStyleSheet(
                "QMenu { background-color: #181C25; color: #EDF0F5; border: 1px solid #242A36; padding: 4px; }"
                "QMenu::item { padding: 6px 14px; border-radius: 4px; }"
                "QMenu::item:selected { background-color: #222834; color: #4C8BF5; }"
            )
            act_dup = QAction("Duplicate (Ctrl+D)", menu)
            act_dup.triggered.connect(self.duplicate_selected)
            menu.addAction(act_dup)

            if hit.get("kind") in ("t_player", "ct_player", "text"):
                act_edit = QAction("Rename / Edit", menu)
                act_edit.triggered.connect(lambda: self.edit_object_label(hit))
                menu.addAction(act_edit)

            act_del = QAction("Delete (Del)", menu)
            act_del.triggered.connect(self.delete_selected)
            menu.addAction(act_del)
            if isinstance(extra, QPoint):
                menu.exec(extra)
            return True

        # Double-click to rename player or edit text callout
        if event_kind == "double_click":
            hit = self.hit_test(wx, wy)
            if hit is not None and hit.get("kind") in ("t_player", "ct_player", "text"):
                self.selected_id = str(hit["id"])
                return self.edit_object_label(hit)
            return False

        # SELECT / DRAG tool
        if self.active_tool == "SELECT":
            if event_kind == "press":
                hit = self.hit_test(wx, wy)
                if hit is not None:
                    self.selected_id = str(hit["id"])
                    self._drag_obj_id = self.selected_id
                    self._drag_last_world = (wx, wy)
                    self._drag_pre_snapshot = copy.deepcopy(self.active_objects())
                    self._drag_changed = False
                    self._sync_canvas()
                    return True
                self.selected_id = None
                self._sync_canvas()
                return False
            if event_kind == "move" and self._drag_obj_id is not None and self._drag_last_world is not None:
                dx = wx - self._drag_last_world[0]
                dy = wy - self._drag_last_world[1]
                obj = self.find_object_by_id(self._drag_obj_id)
                if obj is not None and (abs(dx) > 0.2 or abs(dy) > 0.2):
                    self._translate_object(obj, dx, dy)
                    self._drag_last_world = (wx, wy)
                    self._drag_changed = True
                    self._sync_canvas()
                return True
            if event_kind == "release" and self._drag_obj_id is not None:
                if self._drag_changed and self._drag_pre_snapshot is not None:
                    self._push_undo_snapshot(self._drag_pre_snapshot)
                self._drag_obj_id = None
                self._drag_last_world = None
                self._drag_pre_snapshot = None
                self._drag_changed = False
                self._sync_canvas()
                return True
            return False

        # FREEHAND PEN tool
        if self.active_tool == "PEN":
            if event_kind == "press":
                self._draft_object = {
                    "id": self._next_id("pen"), "kind": "pen",
                    "points": [(round(wx, 1), round(wy, 1))],
                    "color": self.active_color, "width": self.stroke_width, "dashed": False,
                }
                self._sync_canvas()
                return True
            if event_kind == "move" and self._draft_object is not None:
                pts = self._draft_object["points"]
                if math.hypot(wx - pts[-1][0], wy - pts[-1][1]) >= 12.0:
                    pts.append((round(wx, 1), round(wy, 1)))
                    self._sync_canvas()
                return True
            if event_kind == "release" and self._draft_object is not None:
                pts = self._draft_object["points"]
                if len(pts) == 1:
                    pts.append((round(wx + 2.0, 1), round(wy + 2.0, 1)))
                before = copy.deepcopy(self.active_objects())
                committed = self._draft_object
                self._draft_object = None
                self.active_objects().append(committed)
                self.selected_id = committed["id"]
                self._push_undo_snapshot(before)
                self._sync_canvas()
                return True
            return False

        # ARROW & STRAIGHT LINE tools
        if self.active_tool in ("ARROW", "LINE"):
            kind = "arrow" if self.active_tool == "ARROW" else "line"
            if event_kind == "press":
                self._draft_object = {
                    "id": self._next_id(kind), "kind": kind,
                    "points": [(round(wx, 1), round(wy, 1)), (round(wx, 1), round(wy, 1))],
                    "color": self.active_color, "width": self.stroke_width, "dashed": self.dashed_lines,
                }
                self._sync_canvas()
                return True
            if event_kind == "move" and self._draft_object is not None:
                self._draft_object["points"][1] = (round(wx, 1), round(wy, 1))
                self._sync_canvas()
                return True
            if event_kind == "release" and self._draft_object is not None:
                p0, p1 = self._draft_object["points"][0], (round(wx, 1), round(wy, 1))
                self._draft_object["points"][1] = p1
                committed = self._draft_object
                self._draft_object = None
                if math.hypot(p1[0] - p0[0], p1[1] - p0[1]) >= 20.0:
                    before = copy.deepcopy(self.active_objects())
                    self.active_objects().append(committed)
                    self.selected_id = committed["id"]
                    self._push_undo_snapshot(before)
                self._sync_canvas()
                return True
            return False

        # UTILITIES (SMOKE, MOLOTOV, FLASH, HE) - click to drop or drag for throw arc
        if self.active_tool in ("SMOKE", "MOLOTOV", "FLASH", "HE"):
            kind = self.active_tool.lower()
            if event_kind == "press":
                self._draft_object = {
                    "id": self._next_id(kind), "kind": kind, "type": kind,
                    "x": round(wx, 1), "y": round(wy, 1),
                    "origin_x": round(wx, 1), "origin_y": round(wy, 1),
                }
                self._sync_canvas()
                return True
            if event_kind == "move" and self._draft_object is not None:
                self._draft_object["x"] = round(wx, 1)
                self._draft_object["y"] = round(wy, 1)
                self._sync_canvas()
                return True
            if event_kind == "release" and self._draft_object is not None:
                committed = self._draft_object
                self._draft_object = None
                ox, oy = float(committed["origin_x"]), float(committed["origin_y"])
                lx, ly = round(wx, 1), round(wy, 1)
                committed["x"], committed["y"] = lx, ly
                if math.hypot(lx - ox, ly - oy) < 45.0:
                    committed["origin_x"] = None
                    committed["origin_y"] = None
                before = copy.deepcopy(self.active_objects())
                self.active_objects().append(committed)
                self.selected_id = committed["id"]
                self._push_undo_snapshot(before)
                self._sync_canvas()
                return True
            return False

        # C4 BOMB placement
        if self.active_tool == "C4" and event_kind == "press":
            before = copy.deepcopy(self.active_objects())
            c4_obj = {"id": self._next_id("c4"), "kind": "c4", "x": round(wx, 1), "y": round(wy, 1)}
            self.active_objects().append(c4_obj)
            self.selected_id = c4_obj["id"]
            self._push_undo_snapshot(before)
            self._sync_canvas()
            return True

        # SPAWN T / CT PLAYER
        if self.active_tool in ("ADD_T", "ADD_CT") and event_kind == "press":
            self.spawn_player("T" if self.active_tool == "ADD_T" else "CT", wx, wy)
            return True

        # TEXT CALLOUT placement
        if self.active_tool == "TEXT" and event_kind == "press":
            note_text = "Callout"
            if self.isVisible():
                txt, ok = QInputDialog.getText(self, "Place Text Callout", "Label text:", text="Execute Timing")
                if not ok or not txt.strip():
                    return True
                note_text = txt.strip()
            before = copy.deepcopy(self.active_objects())
            t_obj = {
                "id": self._next_id("text"), "kind": "text",
                "x": round(wx, 1), "y": round(wy, 1),
                "text": note_text, "color": self.active_color,
            }
            self.active_objects().append(t_obj)
            self.selected_id = t_obj["id"]
            self._push_undo_snapshot(before)
            self._sync_canvas()
            return True

        # ERASER tool (click or drag over any object)
        if self.active_tool == "ERASER":
            if event_kind == "press":
                self._erasing_active = True
                self._erase_pre_snapshot = copy.deepcopy(self.active_objects())
                self._erase_changed = False
                self._erase_at(wx, wy)
                return True
            if event_kind == "move" and self._erasing_active:
                self._erase_at(wx, wy)
                return True
            if event_kind == "release" and self._erasing_active:
                if self._erase_changed and self._erase_pre_snapshot is not None:
                    self._push_undo_snapshot(self._erase_pre_snapshot)
                self._erasing_active = False
                self._erase_pre_snapshot = None
                self._erase_changed = False
                return True
            return False

        return False

    def _erase_at(self, wx: float, wy: float) -> bool:
        hit = self.hit_test(wx, wy)
        if hit is None:
            return False
        objs = self.active_objects()
        for idx in range(len(objs)):
            if objs[idx]["id"] == hit["id"]:
                if self.selected_id == hit["id"]:
                    self.selected_id = None
                del objs[idx]
                self._erase_changed = True
                self._sync_canvas()
                return True
        return False


# ====================================================================
# 6. MAIN APPLICATION WINDOW (REFINED PRO ESPORTS SHELL)
# ====================================================================

class CounterStratWindow(QMainWindow):
    """Principal 3-screen CounterStrat desktop shell integrating LEAD, BERO, and ZOULLES."""

    SCREEN_MAIN_MENU: int = 0
    SCREEN_REPLAY: int = 1
    SCREEN_TACTIC_BOARD: int = 2

    _PRO_QSS: str = """
    QMainWindow, QWidget {
        background-color: #0B0D11;
        color: #EDF0F5;
        font-family: "Inter", "Segoe UI Variable Text", "Segoe UI", sans-serif;
        font-size: 12px;
    }
    QToolTip {
        background-color: #181C25;
        color: #EDF0F5;
        border: 1px solid #30384A;
        padding: 5px 8px;
        border-radius: 5px;
        font-family: "Inter", "Segoe UI", sans-serif;
        font-size: 11px;
    }
    QFrame#TopBar, QFrame#TimelineBar {
        background-color: #12151C;
        border: none;
        border-bottom: 1px solid #242A36;
    }
    QFrame#TimelineBar {
        border-bottom: none;
        border-top: 1px solid #242A36;
    }
    QFrame#MenuCard {
        background-color: #12151C;
        border: 1px solid #242A36;
        border-radius: 8px;
    }
    QPushButton, QToolButton {
        background-color: #181C25;
        color: #EDF0F5;
        border: 1px solid #242A36;
        border-radius: 6px;
        padding: 5px 10px;
        font-size: 11px;
        font-weight: 600;
    }
    QPushButton:hover, QToolButton:hover {
        background-color: #222834;
        border-color: #364054;
    }
    QPushButton:checked, QToolButton:checked {
        background-color: #1C273A;
        border-color: #4C8BF5;
        color: #EDF0F5;
    }
    QPushButton#PrimaryBtn {
        background-color: #234782;
        border: 1px solid #4C8BF5;
        color: #EDF0F5;
        padding: 9px 16px;
        font-size: 12px;
    }
    QPushButton#PrimaryBtn:hover {
        background-color: #2D5AA3;
    }
    QPushButton#SubtleBtn {
        background-color: transparent;
        border: 1px solid #242A36;
        color: #949EAE;
        padding: 7px 14px;
    }
    QPushButton#SubtleBtn:hover {
        background-color: #181C25;
        color: #EDF0F5;
    }
    QLineEdit {
        background-color: #0B0D11;
        color: #EDF0F5;
        border: 1px solid #242A36;
        border-radius: 6px;
        padding: 7px 10px;
        font-size: 12px;
    }
    QLineEdit:focus {
        border-color: #4C8BF5;
    }
    QProgressBar {
        background-color: #0B0D11;
        border: 1px solid #242A36;
        border-radius: 5px;
        text-align: center;
        color: #EDF0F5;
        font-family: "JetBrains Mono", "Consolas", monospace;
        font-size: 10px;
    }
    QProgressBar::chunk {
        background-color: #4C8BF5;
        border-radius: 4px;
    }
    QTabWidget::pane {
        border: none;
        border-left: 1px solid #242A36;
        background-color: #12151C;
    }
    QTabBar::tab {
        background-color: #0B0D11;
        color: #949EAE;
        border: none;
        border-bottom: 2px solid transparent;
        padding: 8px 10px;
        font-size: 11px;
        font-weight: 600;
    }
    QTabBar::tab:hover {
        color: #EDF0F5;
    }
    QTabBar::tab:selected {
        background-color: #12151C;
        color: #EDF0F5;
        border-bottom: 2px solid #4C8BF5;
    }
    QListWidget {
        background-color: #0B0D11;
        border: 1px solid #242A36;
        border-radius: 6px;
        font-size: 11px;
        outline: none;
    }
    QListWidget::item {
        padding: 7px 8px;
        border-bottom: 1px solid #181C25;
    }
    QListWidget::item:hover {
        background-color: #181C25;
    }
    QListWidget::item:selected {
        background-color: #222834;
        color: #EDF0F5;
    }
    QComboBox {
        background-color: #181C25;
        color: #EDF0F5;
        border: 1px solid #242A36;
        border-radius: 6px;
        padding: 4px 8px;
        font-size: 11px;
    }
    QComboBox:hover {
        border-color: #364054;
    }
    QSlider::groove:horizontal {
        height: 4px;
        background: #242A36;
        border-radius: 2px;
    }
    QSlider::sub-page:horizontal {
        background: #4C8BF5;
        border-radius: 2px;
    }
    QSlider::handle:horizontal {
        background: #EDF0F5;
        border: 1px solid #4C8BF5;
        width: 12px;
        margin: -4px 0;
        border-radius: 6px;
    }
    """

    def __init__(self) -> None:
        super().__init__()
        self._ui_font_family, self._mono_font_family = load_app_fonts(QApplication.instance())
        self.setWindowTitle("CounterStrat - CS2 Tactical 2D Replay & Strategy Suite")
        self.resize(1500, 920)
        self.setStyleSheet(self._PRO_QSS)

        self.bus: EventBus = EventBus.instance()
        self.bridge: SafeModuleBridge = SafeModuleBridge()
        self.map_graph: MapGraph = MapGraph()
        self._load_graph_for_map("de_mirage")

        self.ai_coach: MacroAICoachEngine = MacroAICoachEngine(map_graph=self.map_graph)
        self.mistake_scanner: SmartMistakeScanner = SmartMistakeScanner()
        self._mistakes_scanned_for_match: bool = False

        ingest_cls = self.bridge.get_symbol("DemoIngestService")
        self.ingest_service: Any = ingest_cls(parent=self) if ingest_cls is not None else None
        econ_cls = self.bridge.get_symbol("EconomyAdvisor")
        self.economy_advisor: Any = econ_cls() if econ_cls is not None else None
        trie_cls = self.bridge.get_symbol("Trie")
        self.search_trie: Any = trie_cls() if trie_cls is not None else None
        lru_cls = self.bridge.get_symbol("LRUCache")
        self.recent_cache: Any = lru_cls(max_capacity=12) if lru_cls is not None else None

        # Match & 60 FPS continuous interpolation playback state
        self.current_match: dict[str, Any] | None = None
        self.match_payload: dict[str, Any] = {}
        self.frames: list[dict[str, Any]] = []
        self.sorted_ticks: list[int] = []
        self.match_kills: list[dict[str, Any]] = []
        self.round_start_ticks: list[int] = []
        self._tick_rate: float = 64.0
        self._last_econ_round: int = -1
        self._tab_press_ts: float = 0.0
        self._tab_opened_by_press: bool = False
        self.current_frame_idx: int = 0
        self.playback_frame_pos: float = 0.0
        self.is_playing: bool = False
        self.playback_speed: float = 1.0
        self._base_fps: float = 16.0
        self._elapsed_timer = QElapsedTimer()
        self._last_elapsed_ms: int = 0
        self._last_hud_sync_ts: float = 0.0
        self._last_hud_frame_idx: int = -1

        self.global_sound_enabled: bool = False
        self.heatmap_enabled: bool = False
        self.callouts_enabled: bool = False
        self.debug_graph_enabled: bool = False
        self.pinned_player: dict[str, Any] | None = None
        self.detected_mistakes: list[dict[str, Any]] = []
        self._scrubber_updating: bool = False
        self._recent_entries: list[dict[str, str]] = []
        self._shortcuts_dialog: _ShortcutsReferenceDialog | None = None

        self.stack = QStackedWidget(self)
        self.setCentralWidget(self.stack)

        self.menu_screen = self._build_main_menu_screen()
        self.replay_screen = self._build_replay_workspace_screen()
        self.tactic_screen = InteractiveTacticBoardWidget(
            bridge=self.bridge,
            on_back_to_menu=self.return_to_main_menu,
            on_back_to_replay=self.return_to_replay,
            parent=self,
        )
        self._replay_return_state: dict[str, Any] | None = None

        self.stack.addWidget(self.menu_screen)     # 0
        self.stack.addWidget(self.replay_screen)   # 1
        self.stack.addWidget(self.tactic_screen)   # 2
        self.stack.setCurrentIndex(self.SCREEN_MAIN_MENU)

        # Locked 60 FPS continuous interpolation timer (16ms)
        self._playback_timer = QTimer(self)
        self._playback_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._playback_timer.setInterval(16)
        self._playback_timer.timeout.connect(self._on_playback_tick)

        self._toast_banner = _FloatingToastBanner(self)
        self._loading_overlay = _DemoLoadingOverlay(self, on_cancel=self._cancel_demo_loading)
        self._connect_signals()
        self._mount_teammate_overlays()
        self._load_recent_demos_history()
        self._rebuild_quick_search_trie()

        # Install unified conflict-free keyboard shortcut filter on QApplication
        app_inst = QApplication.instance()
        if app_inst is not None:
            app_inst.installEventFilter(self)

    # ------------------------------------------------------------------
    # Screen 0: Refined Main Menu with Visual Map Thumbnail Grid
    # ------------------------------------------------------------------

    def _build_main_menu_screen(self) -> QWidget:
        screen = QWidget(self)
        outer = QVBoxLayout(screen)
        outer.setContentsMargins(52, 34, 52, 32)
        outer.setSpacing(22)

        # Minimal top wordmark header
        hdr = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(3)
        title = QLabel("COUNTERSTRAT")
        title.setFont(QFont("Inter", 20, QFont.Weight.Bold))
        title.setStyleSheet("color: #EDF0F5; letter-spacing: 1px;")
        subtitle = QLabel("Tactical 2D Replay & Strategy Workspace")
        subtitle.setStyleSheet("color: #949EAE; font-size: 13px;")
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        hdr.addLayout(title_box)
        hdr.addStretch(1)

        status = self.bridge.module_status()
        live_cnt = sum(1 for v in status.values() if v)
        status_pill = QLabel(f"Engine {live_cnt}/{len(status)} Live")
        status_pill.setFont(make_mono_font(9))
        status_pill.setStyleSheet(
            "background-color: #181C25; color: #949EAE; border: 1px solid #242A36; border-radius: 6px; padding: 5px 10px;"
        )
        btn_keys = QPushButton("Shortcuts (F1)")
        btn_keys.setIcon(make_vector_icon("keyboard", size=15))
        btn_keys.setToolTip("Open Keyboard Shortcuts Reference (F1)")
        btn_keys.setObjectName("SubtleBtn")
        btn_keys.clicked.connect(self.show_shortcuts_dialog)
        hdr.addWidget(status_pill)
        hdr.addWidget(btn_keys)
        outer.addLayout(hdr)

        # Loading Progress Bar (hidden until a real .dem is loading)
        self.menu_loading_box = QFrame(screen)
        self.menu_loading_box.setObjectName("MenuCard")
        lb = QHBoxLayout(self.menu_loading_box)
        lb.setContentsMargins(16, 10, 16, 10)
        lb.setSpacing(12)
        self.lbl_loading_status = QLabel("Idle")
        self.lbl_loading_status.setFont(make_mono_font(10))
        self.lbl_loading_status.setStyleSheet("color: #EDF0F5; border: none; background: transparent;")
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.btn_cancel_ingest = QPushButton("Cancel")
        self.btn_cancel_ingest.setToolTip("Cancel Active Demo Load")
        self.btn_cancel_ingest.clicked.connect(self._cancel_demo_loading)
        lb.addWidget(self.lbl_loading_status)
        lb.addWidget(self.progress_bar, stretch=1)
        lb.addWidget(self.btn_cancel_ingest)
        self.menu_loading_box.hide()
        outer.addWidget(self.menu_loading_box)

        # Primary 2 Action Cards + Subtle Sandbox Strip
        action_row = QHBoxLayout()
        action_row.setSpacing(16)

        card_dem = QFrame(screen)
        card_dem.setObjectName("MenuCard")
        c1 = QVBoxLayout(card_dem)
        c1.setContentsMargins(20, 18, 20, 18)
        c1.setSpacing(8)
        h1 = QLabel("Open .DEM Replay")
        h1.setFont(make_ui_font(13, QFont.Weight.DemiBold))
        h1.setStyleSheet("color: #EDF0F5; background: transparent; border: none;")
        p1 = QLabel("Parse FACEIT, Premier, or HLTV .dem replays with 60 FPS interpolation, real players, flying grenades, and Macro AI coaching.")
        p1.setWordWrap(True)
        p1.setStyleSheet("color: #949EAE; font-size: 12px; background: transparent; border: none;")
        r1_btns = QHBoxLayout()
        self.btn_menu_open_dem = QPushButton("Open .DEM File (Ctrl+O)")
        self.btn_menu_open_dem.setIcon(make_vector_icon("folder", size=16))
        self.btn_menu_open_dem.setToolTip("Open a CS2 .dem Match Replay File (Ctrl+O)")
        self.btn_menu_open_dem.setObjectName("PrimaryBtn")
        self.btn_menu_open_dem.clicked.connect(self._on_open_demo_clicked)
        self.btn_menu_sandbox = QPushButton("Mirage Demo Sandbox")
        self.btn_menu_sandbox.setToolTip("Launch Built-In Offline Mirage Simulation Replay")
        self.btn_menu_sandbox.setObjectName("SubtleBtn")
        self.btn_menu_sandbox.clicked.connect(self._load_mirage_simulation)
        r1_btns.addWidget(self.btn_menu_open_dem)
        r1_btns.addWidget(self.btn_menu_sandbox)
        r1_btns.addStretch(1)
        c1.addWidget(h1)
        c1.addWidget(p1)
        c1.addLayout(r1_btns)

        card_tb = QFrame(screen)
        card_tb.setObjectName("MenuCard")
        c2 = QVBoxLayout(card_tb)
        c2.setContentsMargins(20, 18, 20, 18)
        c2.setSpacing(8)
        h2 = QLabel("Tactic Board")
        h2.setFont(make_ui_font(13, QFont.Weight.DemiBold))
        h2.setStyleSheet("color: #EDF0F5; background: transparent; border: none;")
        p2 = QLabel("Interactive strategy editor with freehand drawing, arrows, utility trajectories, C4 placement, spawnable players, Undo/Redo, and ShareCodes.")
        p2.setWordWrap(True)
        p2.setStyleSheet("color: #949EAE; font-size: 12px; background: transparent; border: none;")
        r2_btns = QHBoxLayout()
        self.btn_menu_tactic = QPushButton("Launch Tactic Board")
        self.btn_menu_tactic.setIcon(make_vector_icon("send_board", size=16))
        self.btn_menu_tactic.setToolTip("Open Interactive Tactic Board on Mirage")
        self.btn_menu_tactic.clicked.connect(lambda: self.open_tactic_board("de_mirage"))
        r2_btns.addWidget(self.btn_menu_tactic)
        r2_btns.addStretch(1)
        c2.addWidget(h2)
        c2.addWidget(p2)
        c2.addLayout(r2_btns)

        action_row.addWidget(card_dem, stretch=3)
        action_row.addWidget(card_tb, stretch=2)
        outer.addLayout(action_row)

        # Visual Map Grid (Real Valve Radar Thumbnails)
        map_lbl = QLabel("Quick Launch Tactic Board by Map")
        map_lbl.setFont(make_ui_font(11, QFont.Weight.DemiBold))
        map_lbl.setStyleSheet("color: #949EAE;")
        outer.addWidget(map_lbl)

        map_grid = QGridLayout()
        map_grid.setSpacing(8)
        cols = 7
        for idx, (m_key, m_disp) in enumerate(_MENU_FEATURED_MAPS):
            card = _MapThumbnailCard(m_key, m_disp, self.open_tactic_board, screen)
            map_grid.addWidget(card, idx // cols, idx % cols)
            map_grid.setColumnStretch(idx % cols, 1)
        outer.addLayout(map_grid)

        # Bottom Split: Recent Matches (with map radar thumbnail icons) & Compact Trie Quick Search
        lower = QHBoxLayout()
        lower.setSpacing(16)

        recent_card = QFrame(screen)
        recent_card.setObjectName("MenuCard")
        rc = QVBoxLayout(recent_card)
        rc.setContentsMargins(16, 14, 16, 14)
        rc.setSpacing(8)
        r_top = QHBoxLayout()
        r_hdr = QLabel("Recent Matches")
        r_hdr.setFont(QFont("Inter", 11, QFont.Weight.DemiBold))
        r_hdr.setStyleSheet("color: #EDF0F5; background: transparent; border: none;")
        self.btn_clear_recent = QPushButton("Clear All")
        self.btn_clear_recent.setToolTip("Remove All Entries from Recent Matches")
        self.btn_clear_recent.setStyleSheet(
            "QPushButton { background: transparent; border: none; color: #949EAE; font-size: 11px; padding: 2px 6px; }"
            "QPushButton:hover { color: #D94B4B; }"
        )
        self.btn_clear_recent.clicked.connect(self.clear_recent_demos)
        self.btn_clear_recent.hide()
        r_top.addWidget(r_hdr)
        r_top.addStretch(1)
        r_top.addWidget(self.btn_clear_recent)
        self.list_recent = QListWidget()
        self.list_recent.setIconSize(QSize(56, 32))
        self.list_recent.itemClicked.connect(self._on_recent_item_clicked)
        rc.addLayout(r_top)
        rc.addWidget(self.list_recent, stretch=1)

        search_card = QFrame(screen)
        search_card.setObjectName("MenuCard")
        sc = QVBoxLayout(search_card)
        sc.setContentsMargins(16, 14, 16, 14)
        sc.setSpacing(8)
        s_hdr = QLabel("Quick Search")
        s_hdr.setFont(make_ui_font(11, QFont.Weight.DemiBold))
        s_hdr.setStyleSheet("color: #EDF0F5; background: transparent; border: none;")
        self.input_quick_search = QLineEdit()
        self.input_quick_search.setPlaceholderText("Search maps or recent demos...")
        self.input_quick_search.textChanged.connect(self._on_quick_search_changed)
        self.list_search_results = QListWidget()
        self.list_search_results.itemClicked.connect(self._on_search_result_clicked)
        sc.addWidget(s_hdr)
        sc.addWidget(self.input_quick_search)
        sc.addWidget(self.list_search_results, stretch=1)

        lower.addWidget(recent_card, stretch=3)
        lower.addWidget(search_card, stretch=2)
        outer.addLayout(lower, stretch=1)
        return screen

    # ------------------------------------------------------------------
    # Screen 1: Clean HLTV 2D Replay Workspace
    # ------------------------------------------------------------------

    def _build_replay_workspace_screen(self) -> QWidget:
        screen = QWidget(self)
        outer = QVBoxLayout(screen)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Clean Minimal Icon Top Bar
        top_bar = QFrame(screen)
        top_bar.setObjectName("TopBar")
        top_bar.setFixedHeight(52)
        tl = QHBoxLayout(top_bar)
        tl.setContentsMargins(10, 6, 10, 6)
        tl.setSpacing(6)

        self.btn_close_demo = QPushButton("Menu")
        self.btn_close_demo.setIcon(make_vector_icon("home", size=16))
        self.btn_close_demo.setToolTip("Return to Main Menu (Ctrl+W)")
        self.btn_close_demo.clicked.connect(lambda _c=False: self.return_to_main_menu())
        tl.addWidget(self.btn_close_demo)

        self.btn_open_demo = QPushButton("Open")
        self.btn_open_demo.setIcon(make_vector_icon("folder", size=16))
        self.btn_open_demo.setToolTip("Open Another .DEM Replay (Ctrl+O)")
        self.btn_open_demo.clicked.connect(self._on_open_demo_clicked)
        tl.addWidget(self.btn_open_demo)

        tl.addWidget(InteractiveTacticBoardWidget._make_vsep())

        self.btn_ai_coach = self._make_replay_tool_btn("ai", "Toggle AI Tactical Coach (A)", False, lambda: self.bus.sig_ai_analysis_requested.emit())
        self.btn_scan_mistakes = self._make_replay_tool_btn("warning", "Run Smart Mistake Scanner", False, lambda: self._run_mistake_scan(silent=False))
        self.btn_sound_radius = self._make_replay_tool_btn("sound", "Toggle Global Sound Radius 1100u (S)", True, self._toggle_global_sound_radius)
        self.btn_heatmap = self._make_replay_tool_btn("heatmap", "Toggle Personal Heatmap (H)", True, self._toggle_heatmap_quick)
        self.btn_callouts = self._make_replay_tool_btn("callouts", "Toggle Map Callouts (M)", True, self._toggle_callouts_overlay)
        self.btn_graph_xray = self._make_replay_tool_btn("graph", "Toggle Tactical Graph X-Ray (G)", True, self._toggle_debug_graph)
        self.btn_scoreboard = self._make_replay_tool_btn("scoreboard", "Toggle Scoreboard Overlay (Tab)", False, self._toggle_scoreboard_modal)
        self.btn_freeze_tactic = QPushButton("Send to Board")
        self.btn_freeze_tactic.setIcon(make_vector_icon("send_board", size=15))
        self.btn_freeze_tactic.setToolTip("Send Current Frame to Tactic Board")
        self.btn_freeze_tactic.clicked.connect(self._send_current_tick_to_tactic_board)

        for w in (
            self.btn_ai_coach, self.btn_scan_mistakes, self.btn_sound_radius,
            self.btn_heatmap, self.btn_callouts, self.btn_graph_xray, self.btn_scoreboard, self.btn_freeze_tactic,
        ):
            tl.addWidget(w)

        tl.addStretch(1)

        self.lbl_replay_source = QLabel("")
        self.lbl_replay_source.setFont(make_mono_font(9))
        self.lbl_replay_source.setStyleSheet("color: #949EAE; background: transparent; border: none; padding: 0 8px;")
        tl.addWidget(self.lbl_replay_source)

        self.btn_toggle_drawer = self._make_replay_tool_btn("sidebar", "Toggle Inspector Sidebar", True, self._toggle_right_drawer)
        self.btn_toggle_drawer.setChecked(True)
        self.btn_fullscreen = self._make_replay_tool_btn("fullscreen", "Toggle Fullscreen (F11)", False, self.toggle_fullscreen)
        self.btn_help_keys = self._make_replay_tool_btn("keyboard", "Keyboard Shortcuts (F1)", False, self.show_shortcuts_dialog)
        tl.addWidget(self.btn_toggle_drawer)
        tl.addWidget(self.btn_fullscreen)
        tl.addWidget(self.btn_help_keys)
        outer.addWidget(top_bar)

        self.replay_progress_bar = QProgressBar(screen)
        self.replay_progress_bar.setFixedHeight(16)
        self.replay_progress_bar.hide()
        outer.addWidget(self.replay_progress_bar)

        # Center MapCanvas + Collapsible Right Drawer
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

        outer.addWidget(self._build_bottom_timeline_bar(screen))
        return screen

    @staticmethod
    def _make_replay_tool_btn(icon_name: str, tooltip: str, checkable: bool, slot: Callable[[], Any]) -> QToolButton:
        btn = QToolButton()
        btn.setCheckable(checkable)
        btn.setFixedSize(38, 38)
        btn.setIcon(make_toggle_icon(icon_name, size=22) if checkable else make_vector_icon(icon_name, size=22))
        btn.setIconSize(QSize(22, 22))
        btn.setToolTip(tooltip)
        btn.clicked.connect(slot)
        return btn

    def _toggle_right_drawer(self) -> None:
        visible = self.btn_toggle_drawer.isChecked()
        self.right_drawer.setVisible(visible)
        QTimer.singleShot(0, self._reposition_killfeed)

    def _build_right_drawer(self, parent: QWidget) -> QTabWidget:
        tabs = QTabWidget(parent)
        tabs.setFixedWidth(345)
        tabs.addTab(self._build_inspector_tab(), "Inspector")
        tabs.addTab(self._build_ai_coach_tab(), "AI Coach")
        tabs.addTab(self._build_mistakes_tab(), "Mistakes")
        tabs.addTab(self._build_economy_tab(), "Economy")
        tabs.addTab(self._build_system_tab(), "System")
        tabs.currentChanged.connect(self._on_drawer_tab_changed)
        return tabs

    def _on_drawer_tab_changed(self, tab_idx: int) -> None:
        if tab_idx == 2 and self.frames and not self._mistakes_scanned_for_match:
            self._run_mistake_scan(silent=True)
        elif tab_idx == 3 and self.frames:
            self._update_economy_panel(self.map_canvas.current_frame)

    def _build_inspector_tab(self) -> QWidget:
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
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.addWidget(QLabel("Left-click a player to inspect."))
        layout.addStretch(1)
        return w

    def _build_ai_coach_tab(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        ctrl = QHBoxLayout()
        self.combo_ai_side = QComboBox()
        self.combo_ai_side.addItems(["AUTO", "T", "CT"])
        self.combo_ai_side.setToolTip("Select Team Side for Macro AI Coaching")
        self.btn_analyze_now = QPushButton("Analyze Tick")
        self.btn_analyze_now.setToolTip("Run Reactive Macro AI Coach on Current Tick (A)")
        self.btn_analyze_now.setObjectName("PrimaryBtn")
        self.btn_analyze_now.clicked.connect(lambda: self.bus.sig_ai_analysis_requested.emit())
        self.btn_clear_ai = QPushButton("Clear")
        self.btn_clear_ai.setToolTip("Clear AI Coach Overlay from Radar")
        self.btn_clear_ai.clicked.connect(self._clear_ai_overlay)
        ctrl.addWidget(self.combo_ai_side)
        ctrl.addWidget(self.btn_analyze_now, stretch=1)
        ctrl.addWidget(self.btn_clear_ai)
        layout.addLayout(ctrl)

        self.lbl_ai_call = QLabel("Ready for Macro Analysis")
        self.lbl_ai_call.setFont(make_ui_font(11, QFont.Weight.DemiBold))
        self.lbl_ai_call.setWordWrap(True)
        layout.addWidget(self.lbl_ai_call)

        self.lbl_ai_clusters = QLabel("Formation: --")
        self.lbl_ai_clusters.setFont(make_mono_font(9))
        self.lbl_ai_clusters.setStyleSheet("color: #949EAE;")
        layout.addWidget(self.lbl_ai_clusters)

        self.lbl_ai_rationale = QLabel("Press Analyze Tick or key A to run BFS/Dijkstra/A* coaching.")
        self.lbl_ai_rationale.setWordWrap(True)
        self.lbl_ai_rationale.setStyleSheet(
            "background-color: #181C25; border: 1px solid #242A36; border-radius: 6px; padding: 10px; color: #949EAE;"
        )
        layout.addWidget(self.lbl_ai_rationale)

        self.list_ai_steps = QListWidget()
        self.list_ai_steps.setWordWrap(True)
        self.list_ai_steps.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        layout.addWidget(self.list_ai_steps, stretch=1)
        return container

    def _build_mistakes_tab(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)
        top = QHBoxLayout()
        self.lbl_mistakes_count = QLabel("Incidents: 0")
        self.lbl_mistakes_count.setFont(make_mono_font(10, QFont.Weight.Bold))
        self.btn_rescan_mistakes = QPushButton("Rescan")
        self.btn_rescan_mistakes.setToolTip("Scan Loaded Match Frames for 6 Tactical Mistake Rules")
        self.btn_rescan_mistakes.clicked.connect(lambda: self._run_mistake_scan(silent=False))
        top.addWidget(self.lbl_mistakes_count, stretch=1)
        top.addWidget(self.btn_rescan_mistakes)
        layout.addLayout(top)

        self.list_mistakes = QListWidget()
        self.list_mistakes.setWordWrap(True)
        self.list_mistakes.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_mistakes.itemClicked.connect(self._on_mistake_item_clicked)
        layout.addWidget(self.list_mistakes, stretch=1)
        return container

    def _build_economy_card(self, side_title: str, accent_hex: str) -> dict[str, Any]:
        card = QFrame()
        card.setStyleSheet(
            f"QFrame {{ background-color: #161A23; border: 1px solid #242A36; "
            f"border-left: 3px solid {accent_hex}; border-radius: 6px; }}"
        )
        cl = QVBoxLayout(card)
        cl.setContentsMargins(10, 9, 10, 9)
        cl.setSpacing(6)

        top = QHBoxLayout()
        lbl_side = QLabel(side_title)
        lbl_side.setFont(make_ui_font(10, QFont.Weight.DemiBold))
        lbl_side.setStyleSheet(f"color: {accent_hex}; background: transparent; border: none;")
        lbl_call = QLabel("WAITING")
        lbl_call.setFont(make_mono_font(8, QFont.Weight.Bold))
        lbl_call.setStyleSheet(
            "background-color: #222834; color: #EDF0F5; border: 1px solid #364054; border-radius: 4px; padding: 2px 6px;"
        )
        top.addWidget(lbl_side)
        top.addStretch(1)
        top.addWidget(lbl_call)
        cl.addLayout(top)

        metrics_row = QHBoxLayout()
        lbl_bank = QLabel("Bank: $0  |  Avg: $0")
        lbl_bank.setFont(make_mono_font(8))
        lbl_bank.setStyleSheet("color: #EDF0F5; background: transparent; border: none;")
        lbl_risk = QLabel("RISK: LOW")
        lbl_risk.setFont(make_mono_font(8, QFont.Weight.Bold))
        lbl_risk.setStyleSheet("color: #3BA56B; background: transparent; border: none;")
        metrics_row.addWidget(lbl_bank)
        metrics_row.addStretch(1)
        metrics_row.addWidget(lbl_risk)
        cl.addLayout(metrics_row)

        lbl_bonus = QLabel("Loss Bonus: $1,400 (Streak 0)  |  Next Min: $0")
        lbl_bonus.setFont(make_mono_font(8))
        lbl_bonus.setStyleSheet("color: #949EAE; background: transparent; border: none;")
        lbl_bonus.setWordWrap(True)
        cl.addWidget(lbl_bonus)

        lbl_loadout = QLabel("Recommended Loadout: --")
        lbl_loadout.setFont(make_mono_font(8))
        lbl_loadout.setWordWrap(True)
        lbl_loadout.setStyleSheet(
            "background-color: #0E1118; color: #C7D0DF; border: 1px solid #242A36; border-radius: 4px; padding: 6px;"
        )
        cl.addWidget(lbl_loadout)

        lbl_rationale = QLabel("Load a replay to evaluate AVLTree round economy.")
        lbl_rationale.setFont(make_ui_font(8))
        lbl_rationale.setWordWrap(True)
        lbl_rationale.setStyleSheet("color: #949EAE; background: transparent; border: none;")
        cl.addWidget(lbl_rationale)

        lbl_roster = QLabel("")
        lbl_roster.setFont(make_mono_font(8))
        lbl_roster.setWordWrap(True)
        lbl_roster.setStyleSheet(
            "background-color: #0B0D11; color: #B8C2D1; border: 1px solid #1E2430; border-radius: 4px; padding: 6px;"
        )
        cl.addWidget(lbl_roster)

        return {
            "card": card,
            "lbl_call": lbl_call,
            "lbl_bank": lbl_bank,
            "lbl_risk": lbl_risk,
            "lbl_bonus": lbl_bonus,
            "lbl_loadout": lbl_loadout,
            "lbl_rationale": lbl_rationale,
            "lbl_roster": lbl_roster,
        }

    def _build_economy_tab(self) -> QWidget:
        outer_scroll = QScrollArea()
        outer_scroll.setWidgetResizable(True)
        outer_scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)

        hdr_row = QHBoxLayout()
        hdr = QLabel("Round Economy Advisor")
        hdr.setFont(make_ui_font(11, QFont.Weight.DemiBold))
        self.lbl_econ_round = QLabel("R1")
        self.lbl_econ_round.setFont(make_mono_font(9, QFont.Weight.Bold))
        self.lbl_econ_round.setStyleSheet(
            "background-color: #181C25; color: #949EAE; border: 1px solid #242A36; border-radius: 4px; padding: 2px 6px;"
        )
        hdr_row.addWidget(hdr)
        hdr_row.addStretch(1)
        hdr_row.addWidget(self.lbl_econ_round)
        layout.addLayout(hdr_row)

        self._econ_ct_card = self._build_economy_card("COUNTER-TERRORISTS", "#5390D9")
        self._econ_t_card = self._build_economy_card("TERRORISTS", "#D49B38")
        # Keep backward-compatible label references
        self.lbl_econ_ct = self._econ_ct_card["lbl_rationale"]
        self.lbl_econ_t = self._econ_t_card["lbl_rationale"]

        layout.addWidget(self._econ_ct_card["card"])
        layout.addWidget(self._econ_t_card["card"])
        layout.addStretch(1)
        outer_scroll.setWidget(container)
        return outer_scroll

    def _build_system_tab(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(6)
        hdr = QLabel("Module Bridge Status")
        hdr.setFont(make_ui_font(11, QFont.Weight.DemiBold))
        layout.addWidget(hdr)

        for mod_name, is_live in self.bridge.module_status().items():
            row = QFrame()
            row.setStyleSheet("QFrame { background-color: #181C25; border: 1px solid #242A36; border-radius: 6px; }")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(10, 7, 10, 7)
            ln = QLabel(mod_name)
            ln.setFont(make_mono_font(8))
            ln.setWordWrap(True)
            ln.setStyleSheet("border: none; background: transparent;")
            ls = QLabel("LIVE" if is_live else "FALLBACK")
            ls.setFont(make_mono_font(8, QFont.Weight.Bold))
            ls.setStyleSheet(
                "color: #3BA56B; border: none; background: transparent;"
                if is_live else "color: #D49B38; border: none; background: transparent;"
            )
            rl.addWidget(ln, stretch=1)
            rl.addWidget(ls)
            layout.addWidget(row)
        layout.addStretch(1)
        return container

    def _build_bottom_timeline_bar(self, parent: QWidget) -> QWidget:
        bar = QFrame(parent)
        bar.setObjectName("TimelineBar")
        bar.setFixedHeight(80)
        outer = QVBoxLayout(bar)
        outer.setContentsMargins(12, 6, 12, 6)
        outer.setSpacing(5)

        row1 = QHBoxLayout()
        row1.setSpacing(6)

        self.btn_step_back = self._make_replay_tool_btn("step_back", "Step Back 1 Frame (Left)", False, lambda: self.step_frame(-1))
        self.btn_step_back.setFixedSize(36, 36)
        self.btn_step_back.setIconSize(QSize(20, 20))
        self.btn_play_pause = self._make_replay_tool_btn("play", "Play / Pause (Space)", False, self.toggle_playback)
        self.btn_play_pause.setFixedSize(40, 40)
        self.btn_play_pause.setIconSize(QSize(22, 22))
        self.btn_step_fwd = self._make_replay_tool_btn("step_forward", "Step Forward 1 Frame (Right)", False, lambda: self.step_frame(1))
        self.btn_step_fwd.setFixedSize(36, 36)
        self.btn_step_fwd.setIconSize(QSize(20, 20))
        row1.addWidget(self.btn_step_back)
        row1.addWidget(self.btn_play_pause)
        row1.addWidget(self.btn_step_fwd)

        self.combo_speed = QComboBox()
        for sp in _PLAYBACK_SPEEDS:
            self.combo_speed.addItem(f"{sp:g}x", sp)
        self.combo_speed.setCurrentIndex(2)  # 1x
        self.combo_speed.setToolTip("Playback Speed ([ / ])")
        self.combo_speed.currentIndexChanged.connect(self._on_speed_combo_changed)
        row1.addWidget(self.combo_speed)

        self.slider_tick = QSlider(Qt.Orientation.Horizontal)
        self.slider_tick.setMinimum(0)
        self.slider_tick.setMaximum(0)
        self.slider_tick.setToolTip("Scrub Match Timeline (Left / Right to Step)")
        self.slider_tick.valueChanged.connect(self._on_scrubber_changed)
        row1.addWidget(self.slider_tick, stretch=1)

        self.lbl_tick_readout = QLabel("TICK 0 | 00:00 | R1")
        self.lbl_tick_readout.setFont(make_mono_font(9, QFont.Weight.DemiBold))
        self.lbl_tick_readout.setStyleSheet("color: #949EAE; border: none; background: transparent;")
        row1.addWidget(self.lbl_tick_readout)
        outer.addLayout(row1)

        scroll = QScrollArea(bar)
        scroll.setWidgetResizable(True)
        scroll.setFixedHeight(28)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.round_jump_container = QWidget()
        self.round_jump_container.setStyleSheet("background: transparent;")
        self.round_jump_layout = QHBoxLayout(self.round_jump_container)
        self.round_jump_layout.setContentsMargins(0, 0, 0, 0)
        self.round_jump_layout.setSpacing(4)
        scroll.setWidget(self.round_jump_container)
        outer.addWidget(scroll)
        return bar

    def _mount_teammate_overlays(self) -> None:
        toast_cls = self.bridge.get_symbol("ToastManager")
        self._bero_toast_manager: Any = None
        if toast_cls is not None:
            with contextlib.suppress(Exception):
                self._bero_toast_manager = toast_cls(self)

        killfeed_cls = self.bridge.get_symbol("KillfeedWidget")
        self.killfeed_widget: Any = None
        if killfeed_cls is not None:
            with contextlib.suppress(Exception):
                self.killfeed_widget = killfeed_cls(parent=self.map_canvas, max_rows=10, auto_expire_sec=5.5)
                self.map_canvas.installEventFilter(self)

        # Subtle freeze-time economy summary pill (bottom-center of MapCanvas during freeze time)
        self.lbl_freeze_econ_pill = QLabel("", self.map_canvas)
        self.lbl_freeze_econ_pill.setFont(make_mono_font(8, QFont.Weight.DemiBold))
        self.lbl_freeze_econ_pill.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.lbl_freeze_econ_pill.setStyleSheet(
            "background-color: rgba(15, 18, 25, 220); color: #DCE2EC; "
            "border: 1px solid #2A3140; border-radius: 5px; padding: 4px 10px;"
        )
        self.lbl_freeze_econ_pill.hide()

        sb_modal_cls = self.bridge.get_symbol("TabScoreboardModal")
        self.scoreboard_modal: Any = None
        if sb_modal_cls is not None:
            with contextlib.suppress(Exception):
                self.scoreboard_modal = sb_modal_cls(self)

    # ------------------------------------------------------------------
    # Unified Conflict-Free Desktop Keyboard Shortcuts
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

    def eventFilter(self, watched: Any, event: QEvent) -> bool:
        """Handle Killfeed resize anchoring and context-aware conflict-free desktop shortcuts."""
        if watched is getattr(self, "map_canvas", None) and event.type() == QEvent.Type.Resize:
            self._reposition_killfeed()
            return False

        # Handle TAB key release for hold-to-view Scoreboard (without getting stuck)
        if event.type() == QEvent.Type.KeyRelease and isinstance(event, QKeyEvent):
            if event.key() == Qt.Key.Key_Tab and not event.isAutoRepeat():
                if (
                    self.scoreboard_modal is not None
                    and self.scoreboard_modal.isVisible()
                    and self._tab_opened_by_press
                ):
                    held_sec = time.monotonic() - self._tab_press_ts
                    if held_sec >= 0.22:
                        self.scoreboard_modal.close_modal()
                    self._tab_opened_by_press = False
                    return True
            return False

        if event.type() == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
            # Ignore shortcuts when another modal dialog (except TabScoreboardModal) is active
            active_win = QApplication.activeWindow()
            allowed_wins = (self, self.scoreboard_modal) if self.scoreboard_modal is not None else (self,)
            if active_win is not None and active_win not in allowed_wins:
                return False

            focus_w = QApplication.focusWidget()
            is_text_input = isinstance(focus_w, (QLineEdit, QTextEdit, QPlainTextEdit))
            key = event.key()
            mods = event.modifiers()
            ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
            shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)

            # Global modifier shortcuts (always active)
            if ctrl and key == Qt.Key.Key_O:
                self._on_open_demo_clicked()
                return True
            if ctrl and key == Qt.Key.Key_W:
                if self.stack.currentIndex() in (self.SCREEN_REPLAY, self.SCREEN_TACTIC_BOARD):
                    self.return_to_main_menu()
                return True
            if key == Qt.Key.Key_F11:
                self.toggle_fullscreen()
                return True
            if key == Qt.Key.Key_F1 or (not is_text_input and key == Qt.Key.Key_Question):
                self.show_shortcuts_dialog()
                return True
            if key == Qt.Key.Key_Escape:
                if is_text_input and focus_w is not None:
                    focus_w.clearFocus()
                    return True
                if self.scoreboard_modal is not None and self.scoreboard_modal.isVisible():
                    self.scoreboard_modal.hide()
                    return True
                if self.stack.currentIndex() == self.SCREEN_TACTIC_BOARD:
                    self.tactic_screen.cancel_current_action()
                    return True
                if self.stack.currentIndex() == self.SCREEN_REPLAY and self.pinned_player is not None:
                    self.bus.sig_player_unpinned.emit()
                    return True
                return False

            # NEVER intercept single-key shortcuts while typing in text inputs
            if is_text_input:
                return False

            screen_idx = self.stack.currentIndex()

            # Camera zoom & reset shortcuts (Replay & Tactic Board)
            if screen_idx in (self.SCREEN_REPLAY, self.SCREEN_TACTIC_BOARD):
                active_canvas = self.map_canvas if screen_idx == self.SCREEN_REPLAY else self.tactic_screen.canvas
                if not ctrl and key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
                    active_canvas.zoom_in()
                    return True
                if not ctrl and key == Qt.Key.Key_Minus:
                    active_canvas.zoom_out()
                    return True
                if not ctrl and key in (Qt.Key.Key_0, Qt.Key.Key_R):
                    active_canvas.reset_view()
                    return True
                if not ctrl and key == Qt.Key.Key_M:
                    if screen_idx == self.SCREEN_REPLAY:
                        self._toggle_callouts_overlay()
                    else:
                        self.tactic_screen.toggle_callouts_overlay()
                    return True

            # Screen 1: Replay Mode Shortcuts
            if screen_idx == self.SCREEN_REPLAY:
                if key == Qt.Key.Key_Space and not ctrl:
                    self.toggle_playback()
                    return True
                if key == Qt.Key.Key_Left:
                    self.jump_seconds(-5.0) if shift else self.step_frame(-1)
                    return True
                if key == Qt.Key.Key_Right:
                    self.jump_seconds(5.0) if shift else self.step_frame(1)
                    return True
                if key == Qt.Key.Key_BracketLeft:
                    self.adjust_playback_speed(-1)
                    return True
                if key == Qt.Key.Key_BracketRight:
                    self.adjust_playback_speed(1)
                    return True
                if key == Qt.Key.Key_Tab:
                    if not event.isAutoRepeat():
                        self._handle_tab_key_press()
                    return True
                if not ctrl and key == Qt.Key.Key_F:
                    self._toggle_split_floor()
                    return True
                if not ctrl and key == Qt.Key.Key_A:
                    self.bus.sig_ai_analysis_requested.emit()
                    return True
                if not ctrl and key == Qt.Key.Key_G:
                    self._toggle_debug_graph()
                    return True
                if not ctrl and key == Qt.Key.Key_H:
                    self._toggle_heatmap_quick()
                    return True
                if not ctrl and key == Qt.Key.Key_S:
                    self._toggle_global_sound_radius()
                    return True

            # Screen 2: Tactic Board Shortcuts
            elif screen_idx == self.SCREEN_TACTIC_BOARD:
                if bool(mods & Qt.KeyboardModifier.AltModifier) and key == Qt.Key.Key_Left:
                    if self.current_match is not None and self.frames:
                        self.return_to_replay()
                        return True
                if ctrl and shift and key == Qt.Key.Key_Z:
                    self.tactic_screen.redo_action()
                    return True
                if ctrl and key == Qt.Key.Key_Z:
                    self.tactic_screen.undo_action()
                    return True
                if ctrl and key == Qt.Key.Key_Y:
                    self.tactic_screen.redo_action()
                    return True
                if ctrl and key == Qt.Key.Key_D:
                    self.tactic_screen.duplicate_selected()
                    return True
                if ctrl and key == Qt.Key.Key_S:
                    self.tactic_screen.export_share_code_dialog()
                    return True
                if key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
                    self.tactic_screen.delete_selected()
                    return True
                if not ctrl:
                    tool_hotkey_map = {
                        Qt.Key.Key_V: "SELECT", Qt.Key.Key_1: "SELECT",
                        Qt.Key.Key_P: "PEN", Qt.Key.Key_2: "PEN",
                        Qt.Key.Key_A: "ARROW", Qt.Key.Key_3: "ARROW",
                        Qt.Key.Key_L: "LINE", Qt.Key.Key_4: "LINE",
                        Qt.Key.Key_5: "SMOKE",
                        Qt.Key.Key_6: "MOLOTOV",
                        Qt.Key.Key_7: "FLASH",
                        Qt.Key.Key_8: "HE",
                        Qt.Key.Key_9: "C4",
                        Qt.Key.Key_T: "ADD_T",
                        Qt.Key.Key_C: "ADD_CT",
                        Qt.Key.Key_X: "TEXT",
                        Qt.Key.Key_E: "ERASER",
                    }
                    if key in tool_hotkey_map:
                        self.tactic_screen.set_active_tool(tool_hotkey_map[key])
                        return True
        return False

    def toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def show_shortcuts_dialog(self) -> None:
        if self._shortcuts_dialog is None:
            self._shortcuts_dialog = _ShortcutsReferenceDialog(self)
        self._shortcuts_dialog.show()
        self._shortcuts_dialog.raise_()

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        if hasattr(self, "_toast_banner"):
            self._toast_banner._reposition()
        if hasattr(self, "_loading_overlay") and self._loading_overlay.isVisible():
            self._loading_overlay.sync_geometry()
        self._reposition_killfeed()

    def _reposition_killfeed(self) -> None:
        if getattr(self, "killfeed_widget", None) is not None and hasattr(self, "map_canvas"):
            if hasattr(self.killfeed_widget, "reposition_top_right"):
                self.killfeed_widget.reposition_top_right()
            else:
                self.killfeed_widget.move(max(12, self.map_canvas.width() - self.killfeed_widget.width() - 14), 14)
        if getattr(self, "lbl_freeze_econ_pill", None) is not None and hasattr(self, "map_canvas"):
            if self.lbl_freeze_econ_pill.isVisible():
                self.lbl_freeze_econ_pill.adjustSize()
                px = max(16, (self.map_canvas.width() - self.lbl_freeze_econ_pill.width()) // 2)
                py = max(72, self.map_canvas.height() - 40)
                self.lbl_freeze_econ_pill.move(px, py)

    # ------------------------------------------------------------------
    # Recent Matches (with Map Thumbnails) & Trie Search
    # ------------------------------------------------------------------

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
                                    "map_name": str(item.get("map_name", "de_mirage")),
                                }
                            )
        self._refresh_recent_list_ui()

    def _persist_recent_entries(self) -> None:
        with contextlib.suppress(Exception):
            _RECENT_DEMOS_PATH.parent.mkdir(parents=True, exist_ok=True)
            _RECENT_DEMOS_PATH.write_text(json.dumps(self._recent_entries, indent=2), encoding="utf-8")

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
        self._persist_recent_entries()
        self._refresh_recent_list_ui()
        self._rebuild_quick_search_trie()

    def remove_recent_demo(self, demo_path: str) -> bool:
        """Delete a single entry from Recent Matches, LRU cache, and disk persistence."""
        target = str(demo_path or "")
        before_len = len(self._recent_entries)
        self._recent_entries = [e for e in self._recent_entries if e.get("path") != target]
        if len(self._recent_entries) == before_len:
            return False
        if self.recent_cache is not None:
            with contextlib.suppress(Exception):
                if hasattr(self.recent_cache, "delete"):
                    self.recent_cache.delete(target)
                elif hasattr(self.recent_cache, "remove"):
                    self.recent_cache.remove(target)
                else:
                    self.recent_cache.clear()
                    for e in self._recent_entries:
                        self.recent_cache.put(e["path"], e, 256)
        self._persist_recent_entries()
        self._refresh_recent_list_ui()
        self._rebuild_quick_search_trie()
        return True

    def clear_recent_demos(self) -> None:
        """Remove all entries from Recent Matches and persist empty history to disk."""
        self._recent_entries = []
        if self.recent_cache is not None:
            with contextlib.suppress(Exception):
                self.recent_cache.clear()
        self._persist_recent_entries()
        self._refresh_recent_list_ui()
        self._rebuild_quick_search_trie()

    def _refresh_recent_list_ui(self) -> None:
        self.list_recent.clear()
        if hasattr(self, "btn_clear_recent"):
            self.btn_clear_recent.setVisible(len(self._recent_entries) > 0)
        if not self._recent_entries:
            empty = QListWidgetItem("No recent replays yet. Press Ctrl+O or click Open .DEM File.")
            empty.setFlags(Qt.ItemFlag.NoItemFlags)
            self.list_recent.addItem(empty)
            return
        for entry in self._recent_entries:
            item = QListWidgetItem()
            item.setToolTip(entry["path"])
            item.setData(Qt.ItemDataRole.UserRole, entry)
            item.setSizeHint(QSize(0, 52))
            self.list_recent.addItem(item)

            row_w = QWidget()
            row_w.setStyleSheet("background: transparent;")
            rl = QHBoxLayout(row_w)
            rl.setContentsMargins(8, 6, 8, 6)
            rl.setSpacing(10)

            thumb_lbl = QLabel()
            thumb_lbl.setFixedSize(60, 34)
            thumb_lbl.setPixmap(_load_map_banner_pixmap(entry["map_name"], 60, 34, add_scrim=False))
            thumb_lbl.setStyleSheet("border: 1px solid #242A36; border-radius: 4px; background: #12151C;")
            rl.addWidget(thumb_lbl)

            text_box = QVBoxLayout()
            text_box.setContentsMargins(0, 0, 0, 0)
            text_box.setSpacing(2)
            lbl_n = QLabel(entry["name"])
            lbl_n.setFont(make_ui_font(9, QFont.Weight.DemiBold))
            lbl_n.setStyleSheet("color: #EDF0F5; background: transparent; border: none;")
            lbl_m = QLabel(entry["map_name"])
            lbl_m.setFont(make_mono_font(8))
            lbl_m.setStyleSheet("color: #949EAE; background: transparent; border: none;")
            text_box.addWidget(lbl_n)
            text_box.addWidget(lbl_m)
            rl.addLayout(text_box, stretch=1)

            btn_del = QToolButton(row_w)
            btn_del.setFixedSize(30, 30)
            btn_del.setIcon(make_vector_icon("trash", color="#949EAE", size=16))
            btn_del.setIconSize(QSize(16, 16))
            btn_del.setToolTip("Remove from Recent Matches")
            btn_del.setStyleSheet(
                "QToolButton { background: transparent; border: 1px solid transparent; border-radius: 5px; padding: 0px; }"
                "QToolButton:hover { background-color: rgba(217, 75, 75, 38); border-color: #D94B4B; }"
            )
            e_path = entry["path"]
            btn_del.clicked.connect(lambda _c=False, p=e_path: self.remove_recent_demo(p))
            rl.addWidget(btn_del)

            self.list_recent.setItemWidget(item, row_w)

    def _rebuild_quick_search_trie(self) -> None:
        if self.search_trie is None:
            return
        trie_cls = self.bridge.get_symbol("Trie")
        self.search_trie = trie_cls()
        self._search_catalog: dict[str, dict[str, str]] = {}
        for map_key, display in _COMPETITIVE_MAPS:
            meta = {"kind": "map", "map_name": map_key, "label": f"Tactic Board  -  {display} ({map_key})"}
            for alias in (map_key, display.lower()):
                self.search_trie.insert(alias, meta)
                self._search_catalog[alias] = meta
        for entry in self._recent_entries:
            meta = {"kind": "demo", "path": entry["path"], "label": f"Replay  -  {entry['name']} ({entry['map_name']})"}
            self.search_trie.insert(entry["name"].lower(), meta)
            self._search_catalog[entry["name"].lower()] = meta
        self._on_quick_search_changed(self.input_quick_search.text())

    def _on_quick_search_changed(self, text: str) -> None:
        self.list_search_results.clear()
        prefix = text.strip().lower()
        results: list[dict[str, str]] = []
        seen: set[str] = set()
        if self.search_trie is not None and prefix:
            for match in self.search_trie.autocomplete(prefix):
                meta = match[1] if (isinstance(match, tuple) and len(match) >= 2 and isinstance(match[1], dict)) else (
                    match if isinstance(match, dict) else self._search_catalog.get(str(match), {})
                )
                lbl = str(meta.get("label", ""))
                if lbl and lbl not in seen:
                    seen.add(lbl)
                    results.append(meta)
        else:
            for map_key, display in _COMPETITIVE_MAPS:
                results.append({"kind": "map", "map_name": map_key, "label": f"Tactic Board  -  {display} ({map_key})"})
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
    # Screen Transitions & Real Demo Loading
    # ------------------------------------------------------------------

    def _on_open_demo_clicked(self) -> None:
        filepath, _ = QFileDialog.getOpenFileName(
            self,
            "Open CS2 Match Replay (.dem)",
            str(Path.home() / "Desktop"),
            "CS2 Demo Files (*.dem);;All Files (*.*)",
        )
        if filepath:
            self.open_demo_file(filepath, sync=False)

    def open_demo_file(self, filepath: str, sync: bool = False) -> dict[str, Any] | None:
        if self.current_match is not None:
            self.close_current_demo(return_to_menu=False)
        if self.ingest_service is None:
            self.bus.emit_toast("ERROR", "DemoIngestService unavailable.")
            return None

        fname = Path(filepath).name
        self.menu_loading_box.show()
        self.progress_bar.setValue(6)
        self.lbl_loading_status.setText(f"Loading {fname}...")
        self.replay_progress_bar.setValue(6)
        self.replay_progress_bar.show()
        if not sync:
            self._loading_overlay.start_display(fname)

        if sync:
            payload = self.ingest_service.load_demo_sync(filepath)
            self.menu_loading_box.hide()
            self.replay_progress_bar.hide()
            self._loading_overlay.hide()
            return payload

        self.ingest_service.start_ingest(filepath)
        return None

    def _cancel_demo_loading(self) -> None:
        if self.ingest_service is not None and hasattr(self.ingest_service, "cancel_active_workers"):
            self.ingest_service.cancel_active_workers()
        self.menu_loading_box.hide()
        self.replay_progress_bar.hide()
        self._loading_overlay.hide()
        if self.current_match is None:
            self.stack.setCurrentIndex(self.SCREEN_MAIN_MENU)
        self.bus.emit_toast("WARNING", "Demo loading cancelled.")

    def _on_ingest_progress(self, pct: int, message: str) -> None:
        p_val = max(0, min(100, int(pct)))
        self.progress_bar.setValue(p_val)
        self.lbl_loading_status.setText(str(message))
        self.replay_progress_bar.setValue(p_val)
        self.replay_progress_bar.setFormat(f"{p_val}% - {message}")
        if self._loading_overlay.isVisible():
            self._loading_overlay.set_progress(p_val, str(message))

    def _on_ingest_failed(self, error_message: str) -> None:
        self.menu_loading_box.hide()
        self.replay_progress_bar.hide()
        self._loading_overlay.hide()
        self.bus.emit_toast("ERROR", error_message)
        if self.isVisible():
            QMessageBox.critical(self, "CS2 Demo Parse Error", str(error_message))

    def _load_mirage_simulation(self) -> None:
        if self.current_match is not None:
            self.close_current_demo(return_to_menu=False)
        self.bus.sig_demo_loaded.emit(generate_mock_mirage_match())
        self.bus.emit_toast("INFO", "Loaded Mirage Demo Sandbox (offline simulation).")

    def close_current_demo(self, return_to_menu: bool = True) -> None:
        """Stop playback, cancel/detach background loaders, clear replay state, and optionally go Home."""
        self.is_playing = False
        with contextlib.suppress(Exception):
            self._playback_timer.stop()
        with contextlib.suppress(Exception):
            self.tactic_screen.stop_playback()
        with contextlib.suppress(Exception):
            self.btn_play_pause.setIcon(make_vector_icon("play", size=17))

        if self.ingest_service is not None and hasattr(self.ingest_service, "cancel_active_workers"):
            with contextlib.suppress(Exception):
                self.ingest_service.cancel_active_workers()
        with contextlib.suppress(Exception):
            self.menu_loading_box.hide()
            self.replay_progress_bar.hide()
            self._loading_overlay.hide()

        popup = QApplication.activePopupWidget()
        if popup is not None:
            with contextlib.suppress(Exception):
                popup.close()
        if self.scoreboard_modal is not None:
            with contextlib.suppress(Exception):
                self.scoreboard_modal.close_modal()
        if self._shortcuts_dialog is not None and self._shortcuts_dialog.isVisible():
            with contextlib.suppress(Exception):
                self._shortcuts_dialog.hide()

        self.current_match = None
        self.match_payload = {}
        self.frames = []
        self.sorted_ticks = []
        self.match_kills = []
        self._last_econ_round = -1
        self._mistakes_scanned_for_match = False
        self.current_frame_idx = 0
        self.playback_frame_pos = 0.0
        self.pinned_player = None
        self.detected_mistakes = []
        self.global_sound_enabled = False
        self.heatmap_enabled = False
        self.callouts_enabled = False
        self.debug_graph_enabled = False
        self._tab_opened_by_press = False

        with contextlib.suppress(Exception):
            self.map_canvas.clear_state()
            self.map_canvas.set_layer_enabled("HeatmapOverlayLayer", False)
            self.map_canvas.set_layer_enabled("AICoachLayer", False)
            self.map_canvas.set_layer_enabled("CalloutOverlayLayer", False)
            self.bus.sig_sound_radius_toggled.emit("ALL", False)
            self.bus.sig_debug_graph_toggled.emit(False)
            self.bus.sig_player_unpinned.emit()

        if self.killfeed_widget is not None and hasattr(self.killfeed_widget, "clear"):
            with contextlib.suppress(Exception):
                self.killfeed_widget.clear()
        if getattr(self, "lbl_freeze_econ_pill", None) is not None:
            with contextlib.suppress(Exception):
                self.lbl_freeze_econ_pill.hide()

        with contextlib.suppress(Exception):
            self.list_mistakes.clear()
            self.lbl_mistakes_count.setText("Incidents: 0")
            self.list_ai_steps.clear()
            self.lbl_ai_call.setText("Ready for Macro Analysis")
            self.lbl_replay_source.setText("")
            self.btn_sound_radius.setChecked(False)
            self.btn_heatmap.setChecked(False)
            self.btn_callouts.setChecked(False)
            self.btn_graph_xray.setChecked(False)
            self._scrubber_updating = True
            self.slider_tick.setMinimum(0)
            self.slider_tick.setMaximum(0)
            self.slider_tick.setValue(0)
            self._scrubber_updating = False

        while self.round_jump_layout.count() > 0:
            item = self.round_jump_layout.takeAt(0)
            if item and item.widget():
                item.widget().deleteLater()

        if return_to_menu:
            self.stack.setCurrentIndex(self.SCREEN_MAIN_MENU)
            self._refresh_recent_list_ui()

    def return_to_main_menu(self) -> None:
        """Unconditionally clean up active replay/loader/overlays and navigate to Screen 0."""
        self.close_current_demo(return_to_menu=True)
        self.stack.setCurrentIndex(self.SCREEN_MAIN_MENU)
        self._refresh_recent_list_ui()

    def open_tactic_board(self, map_name: str = "de_mirage", seed_frame: dict[str, Any] | None = None) -> None:
        if self.is_playing:
            self.toggle_playback()
        if self.scoreboard_modal is not None and self.scoreboard_modal.isVisible():
            self.scoreboard_modal.close_modal()
        self.tactic_screen.set_replay_return_available(self.current_match is not None and bool(self.frames))
        self.tactic_screen.load_map(map_name, seed_frame=seed_frame)
        self.stack.setCurrentIndex(self.SCREEN_TACTIC_BOARD)

    def _send_current_tick_to_tactic_board(self) -> None:
        if self.is_playing:
            self.toggle_playback()
        cam = self.map_canvas.camera
        self._replay_return_state = {
            "map_name": str(self.current_match.get("map_name", cam.map_name)) if isinstance(self.current_match, dict) else cam.map_name,
            "playback_frame_pos": float(self.playback_frame_pos),
            "current_frame_idx": int(self.current_frame_idx),
            "camera_zoom": float(cam.zoom),
            "camera_offset_x": float(cam.offset_x),
            "camera_offset_y": float(cam.offset_y),
            "camera_floor": str(cam.active_floor),
        }
        self.open_tactic_board(
            map_name=cam.map_name,
            seed_frame=self.map_canvas.current_frame,
        )

    def return_to_replay(self) -> None:
        """Return seamlessly from Tactic Board to the active paused Replay session without re-parsing."""
        if self.current_match is None or not self.frames:
            self.return_to_main_menu()
            return
        self.tactic_screen.stop_playback()
        state = self._replay_return_state or {}
        target_map = str(state.get("map_name") or self.current_match.get("map_name", "de_mirage")).lower()
        if self.map_canvas.camera.map_name != target_map:
            self._load_graph_for_map(target_map)
            self.map_canvas.load_map(target_map)
        cam = self.map_canvas.camera
        if "camera_zoom" in state:
            cam.zoom = float(state["camera_zoom"])
            cam.offset_x = float(state.get("camera_offset_x", 0.0))
            cam.offset_y = float(state.get("camera_offset_y", 0.0))
            cam.active_floor = str(state.get("camera_floor", cam.active_floor))

        saved_pos = float(state.get("playback_frame_pos", self.playback_frame_pos))
        saved_idx = max(0, min(len(self.frames) - 1, int(state.get("current_frame_idx", int(saved_pos)))))
        self.stack.setCurrentIndex(self.SCREEN_REPLAY)
        self.seek_to_frame_index(saved_idx)
        self.playback_frame_pos = saved_pos
        self._reposition_killfeed()
        self.map_canvas.update()

    def _load_graph_for_map(self, map_name: str) -> None:
        self.map_graph = MapGraph()
        self.map_graph.load_for_map(map_name)
        if hasattr(self, "ai_coach"):
            self.ai_coach.map_graph = self.map_graph

    # ------------------------------------------------------------------
    # 60 FPS Continuous Interpolated Playback Engine
    # ------------------------------------------------------------------

    def _on_demo_loaded(self, payload: dict[str, Any]) -> None:
        if not isinstance(payload, dict) or not payload.get("frames"):
            return

        self.menu_loading_box.hide()
        self.replay_progress_bar.hide()
        self._loading_overlay.hide()
        self._mistakes_scanned_for_match = False

        self.current_match = payload
        self.match_payload = payload
        self.frames = list(payload.get("frames", []))
        self.sorted_ticks = [int(t) for t in payload.get("sorted_ticks", [])]
        if not self.sorted_ticks:
            self.sorted_ticks = [int(f.get("tick", idx)) for idx, f in enumerate(self.frames)]
        self.match_kills = [dict(k) for k in payload.get("kills", []) if isinstance(k, dict)]
        self.round_start_ticks = [int(t) for t in payload.get("round_start_ticks", [])]
        self._last_econ_round = -1

        tickrate = float(payload.get("tickrate", 64.0))
        self._tick_rate = max(1.0, tickrate)
        sample_step = float(payload.get("sample_step", 4.0))
        self._base_fps = max(4.0, min(32.0, tickrate / max(1.0, sample_step)))

        map_name = str(payload.get("map_name", "de_mirage")).lower()
        self._load_graph_for_map(map_name)
        self.map_canvas.load_map(map_name)
        self.map_canvas.set_layer_enabled("HeatmapOverlayLayer", False)
        self.map_canvas.set_layer_enabled("AICoachLayer", False)
        self.heatmap_enabled = False
        self.btn_heatmap.setChecked(False)

        demo_path = str(payload.get("demo_path", ""))
        if demo_path:
            self._record_recent_demo(demo_path, map_name)
            self.lbl_replay_source.setText(f"{map_name}  /  {Path(demo_path).name}")
        else:
            self.lbl_replay_source.setText(f"{map_name}  /  Sandbox")

        self.is_playing = False
        self._playback_timer.stop()
        self.btn_play_pause.setIcon(make_vector_icon("play", size=17))

        while self.round_jump_layout.count() > 0:
            item = self.round_jump_layout.takeAt(0)
            if item and item.widget():
                item.widget().deleteLater()
        snapshots = payload.get("round_snapshots", {})
        if isinstance(snapshots, dict):
            round_nums = self.bridge.quick_sort([int(r) for r in snapshots.keys()])
            for r_num in round_nums:
                r_btn = QPushButton(f"R{r_num}")
                r_btn.setFixedSize(36, 24)
                r_btn.setToolTip(f"Jump to Round {r_num}")
                r_btn.setStyleSheet(
                    'QPushButton { padding: 1px 3px; font-family: "JetBrains Mono", "Cascadia Mono", Consolas, monospace; font-size: 10px; }'
                )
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

        start_idx = 0
        if isinstance(snapshots, dict) and snapshots:
            first_r = self.bridge.quick_sort([int(r) for r in snapshots.keys()])[0]
            start_idx = int(snapshots.get(first_r, snapshots.get(str(first_r), 0)))
        self.seek_to_frame_index(start_idx)
        self.lbl_mistakes_count.setText("Incidents: Ready (Open tab or Rescan)")

    def toggle_playback(self) -> None:
        if self.stack.currentIndex() != self.SCREEN_REPLAY or not self.frames:
            return
        self.is_playing = not self.is_playing
        if self.is_playing:
            if self.current_frame_idx >= len(self.frames) - 1:
                self.current_frame_idx = 0
                self.playback_frame_pos = 0.0
            self._elapsed_timer.restart()
            self._last_elapsed_ms = 0
            self._playback_timer.start()
            self.btn_play_pause.setIcon(make_vector_icon("pause", size=17))
        else:
            self._playback_timer.stop()
            self.btn_play_pause.setIcon(make_vector_icon("play", size=17))

    def step_frame(self, delta: int) -> None:
        if self.stack.currentIndex() != self.SCREEN_REPLAY or not self.frames:
            return
        if self.is_playing:
            self.toggle_playback()
        self.seek_to_frame_index(self.current_frame_idx + delta)

    def jump_seconds(self, delta_sec: float) -> None:
        """Jump forward/backward by delta_sec seconds (Shift+Left / Shift+Right)."""
        if not self.frames:
            return
        delta_frames = int(round(delta_sec * self._base_fps))
        self.seek_to_frame_index(self.current_frame_idx + delta_frames)

    def adjust_playback_speed(self, step_dir: int) -> None:
        """Decrease/increase playback speed across 0.25x..4x ([ / ])."""
        idx = max(0, min(len(_PLAYBACK_SPEEDS) - 1, self.combo_speed.currentIndex() + step_dir))
        self.combo_speed.setCurrentIndex(idx)

    def seek_to_frame_index(self, idx: int) -> None:
        if not self.frames:
            return
        clamped = max(0, min(len(self.frames) - 1, int(idx)))
        self.current_frame_idx = clamped
        self.playback_frame_pos = float(clamped)
        self._last_hud_frame_idx = clamped
        self.bus.sig_tick_changed.emit(self.frames[clamped])

    def seek_to_tick(self, target_tick: int) -> None:
        if not self.sorted_ticks:
            return
        self.seek_to_frame_index(self.bridge.binary_search_tick(self.sorted_ticks, int(target_tick)))

    def _on_playback_tick(self) -> None:
        """Locked 60 FPS continuous interpolation loop with throttled sidebar HUD updates."""
        if not self.is_playing or not self.frames:
            return
        now_ms = self._elapsed_timer.elapsed()
        dt_sec = min(0.08, max(0.0, (now_ms - self._last_elapsed_ms) / 1000.0))
        self._last_elapsed_ms = now_ms

        self.playback_frame_pos += dt_sec * self._base_fps * self.playback_speed
        max_idx = len(self.frames) - 1
        if self.playback_frame_pos >= float(max_idx):
            self.seek_to_frame_index(max_idx)
            self.toggle_playback()
            return

        idx_a = int(self.playback_frame_pos)
        idx_b = min(max_idx, idx_a + 1)
        alpha = self.playback_frame_pos - float(idx_a)

        # Compute smoothly interpolated frame for full 60 FPS rendering
        interp = interpolate_frames(self.frames[idx_a], self.frames[idx_b], alpha)

        # Throttle heavy Qt sidebar / Killfeed / Scrubber refreshes to ~10-12Hz or kill frames
        now_mono = time.monotonic()
        if idx_a != self._last_hud_frame_idx:
            # Check intermediate frames for new kills so Killfeed never misses an elimination
            for mid_i in range(max(0, self._last_hud_frame_idx + 1), idx_a + 1):
                f_mid = self.frames[mid_i]
                if any(c.get("type") == "player_death" and c.get("is_new_kill") for c in f_mid.get("combat_events", [])):
                    self.bus.sig_tick_changed.emit(f_mid)
                    self._last_hud_sync_ts = now_mono
            self.current_frame_idx = idx_a
            self._last_hud_frame_idx = idx_a
            if now_mono - self._last_hud_sync_ts >= 0.085:
                self._last_hud_sync_ts = now_mono
                self.bus.sig_tick_changed.emit(interp)

        # Always apply the exact interpolated frame last so MapCanvas never snaps back to alpha=0
        self.map_canvas.set_frame(interp)
        if self.killfeed_widget is not None and hasattr(self.killfeed_widget, "update_for_tick"):
            self.killfeed_widget.update_for_tick(
                int(interp.get("tick", 0)),
                int(interp.get("round_num", 1)),
                self.match_kills,
                self._tick_rate,
                round_start_ticks=self.round_start_ticks,
            )

    def _on_speed_combo_changed(self, _idx: int) -> None:
        val = self.combo_speed.currentData()
        if val is not None:
            self.playback_speed = float(val)

    def _on_scrubber_changed(self, tick_value: int) -> None:
        if self._scrubber_updating or not self.sorted_ticks:
            return
        idx = self.bridge.binary_search_tick(self.sorted_ticks, tick_value)
        if idx != self.current_frame_idx:
            self.current_frame_idx = idx
            self.playback_frame_pos = float(idx)
            self._last_hud_frame_idx = idx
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

        if self.killfeed_widget is not None and hasattr(self.killfeed_widget, "update_for_tick"):
            self.killfeed_widget.update_for_tick(tick, round_num, self.match_kills, self._tick_rate)

        if self.scoreboard_modal is not None and self.scoreboard_modal.isVisible():
            self.scoreboard_modal.scoreboard.sync_frame(frame, self.match_payload)

        round_changed = round_num != self._last_econ_round
        if round_changed or (self.right_drawer.isVisible() and self.right_drawer.currentIndex() == 3):
            self._last_econ_round = round_num
            self._update_economy_panel(frame)
        elif getattr(self, "lbl_freeze_econ_pill", None) is not None:
            if time_rem < 110.5 and self.lbl_freeze_econ_pill.isVisible():
                self.lbl_freeze_econ_pill.hide()

    def _round_loss_streaks(self, round_num: int) -> tuple[int, int]:
        """Compute (t_loss_streak, ct_loss_streak) for round_num from match rounds_history."""
        history = self.match_payload.get("rounds_history", []) if isinstance(self.match_payload, dict) else []
        if not isinstance(history, list) or not history:
            return (0, 0)
        # First check if parsed rounds_history already recorded exact streaks for round_num
        for rec in history:
            if isinstance(rec, dict) and int(rec.get("round_num", -1)) == int(round_num):
                if "t_loss_streak" in rec and "ct_loss_streak" in rec:
                    return (int(rec["t_loss_streak"]), int(rec["ct_loss_streak"]))
        # Otherwise derive deterministically across prior rounds
        t_ls = ct_ls = 0
        ordered = self.bridge.quick_sort(
            [r for r in history if isinstance(r, dict)], key_name="round_num", reverse=False
        )
        for rec in ordered:
            rn = int(rec.get("round_num", 0))
            if rn >= round_num:
                break
            if rn in (1, 13):
                t_ls = ct_ls = 0
            winner = str(rec.get("winner", "")).upper()
            if winner == "T":
                t_ls = max(0, t_ls - 1)
                ct_ls = min(4, ct_ls + 1)
            elif winner == "CT":
                ct_ls = max(0, ct_ls - 1)
                t_ls = min(4, t_ls + 1)
        if round_num in (1, 13):
            return (0, 0)
        return (t_ls, ct_ls)

    def _render_economy_card(self, card_refs: dict[str, Any], report: dict[str, Any], side_players: list[dict[str, Any]]) -> None:
        buy_call = str(report.get("buy_call", "FULL ECO"))
        risk = str(report.get("reset_risk", "LOW"))
        bank = int(report.get("team_bank", 0))
        avg_cash = int(report.get("avg_cash", 0))
        streak = int(report.get("loss_streak", 0))
        bonus = int(report.get("loss_bonus", 1400))
        next_min = int(report.get("next_round_projected_min", 0))

        call_colors = {
            "FULL BUY": ("#3BA56B", "rgba(59, 165, 107, 36)"),
            "BONUS / ANTI-ECO": ("#4C8BF5", "rgba(76, 139, 245, 36)"),
            "FORCE BUY": ("#D49B38", "rgba(212, 155, 56, 36)"),
            "HALF BUY": ("#C99A49", "rgba(201, 154, 73, 30)"),
            "FULL ECO": ("#D94B4B", "rgba(217, 75, 75, 34)"),
        }
        fg_c, bg_c = call_colors.get(buy_call, ("#EDF0F5", "#222834"))
        card_refs["lbl_call"].setText(buy_call)
        card_refs["lbl_call"].setStyleSheet(
            f"background-color: {bg_c}; color: {fg_c}; border: 1px solid {fg_c}; border-radius: 4px; padding: 2px 6px;"
        )

        card_refs["lbl_bank"].setText(f"Bank: ${bank:,}  |  Avg: ${avg_cash:,}")
        risk_col = "#D94B4B" if risk == "HIGH" else ("#D49B38" if risk == "MEDIUM" else "#3BA56B")
        card_refs["lbl_risk"].setText(f"RISK: {risk}")
        card_refs["lbl_risk"].setStyleSheet(f"color: {risk_col}; background: transparent; border: none;")

        card_refs["lbl_bonus"].setText(
            f"Loss Bonus: ${bonus:,} (Streak {streak})  |  Next Min: ${next_min:,}"
        )

        loadouts = report.get("recommended_loadout", [])
        lo_lines: list[str] = []
        for item in loadouts[:3]:
            if not isinstance(item, dict):
                continue
            bname = str(item.get("bundle_name", "Save"))
            cost = int(item.get("cost", 0))
            lo_lines.append(f"- {bname} (${cost:,})")
        card_refs["lbl_loadout"].setText(
            "AVL Loadout:\n" + ("\n".join(lo_lines) if lo_lines else "- Default Pistol Save ($0)")
        )
        card_refs["lbl_rationale"].setText(str(report.get("rationale", "")))

        ordered_p = self.bridge.quick_sort(side_players, key_name="money", reverse=True)
        roster_lines: list[str] = []
        for p in ordered_p[:5]:
            nm = str(p.get("name", "Player"))[:13]
            mon = int(p.get("money", 0))
            wpn = str(p.get("active_weapon", "") or "Pistol")[:10]
            roster_lines.append(f"{nm:<13} ${mon:>5,}  {wpn}")
        card_refs["lbl_roster"].setText("\n".join(roster_lines))

    def _update_economy_panel(self, frame: dict[str, Any]) -> None:
        if self.economy_advisor is None or not isinstance(frame, dict):
            return
        players = frame.get("players", [])
        if not isinstance(players, list) or not players:
            return

        round_num = int(frame.get("round_num", 1))
        self.lbl_econ_round.setText(f"ROUND {round_num}")
        t_players = [p for p in players if isinstance(p, dict) and str(p.get("side", "")).upper() == "T"]
        ct_players = [p for p in players if isinstance(p, dict) and str(p.get("side", "")).upper() == "CT"]

        t_avg = sum(int(p.get("money", 0)) for p in t_players) / max(1, len(t_players))
        ct_avg = sum(int(p.get("money", 0)) for p in ct_players) / max(1, len(ct_players))
        t_streak, ct_streak = self._round_loss_streaks(round_num)

        ct_report: dict[str, Any] = {}
        t_report: dict[str, Any] = {}
        if ct_players:
            ct_report = self.economy_advisor.evaluate_round_economy(
                ct_players, loss_streak=ct_streak, side="CT", opponent_avg_money=t_avg, round_num=round_num
            )
            self._render_economy_card(self._econ_ct_card, ct_report, ct_players)
        if t_players:
            t_report = self.economy_advisor.evaluate_round_economy(
                t_players, loss_streak=t_streak, side="T", opponent_avg_money=ct_avg, round_num=round_num
            )
            self._render_economy_card(self._econ_t_card, t_report, t_players)

        # Subtle freeze-time economy summary pill on MapCanvas
        time_rem = float(frame.get("time_remaining_sec", 0.0))
        if getattr(self, "lbl_freeze_econ_pill", None) is not None:
            if time_rem >= 110.5 and ct_report and t_report:
                ct_k = ct_report.get("team_bank", 0) / 1000.0
                t_k = t_report.get("team_bank", 0) / 1000.0
                self.lbl_freeze_econ_pill.setText(
                    f"FREEZE BUY  |  CT: {ct_report['buy_call']} (${ct_k:.1f}k)   vs   T: {t_report['buy_call']} (${t_k:.1f}k)"
                )
                self.lbl_freeze_econ_pill.show()
                self._reposition_killfeed()
            else:
                self.lbl_freeze_econ_pill.hide()

    def _on_round_changed(self, round_num: int) -> None:
        snapshots = self.match_payload.get("round_snapshots", {})
        if isinstance(snapshots, dict):
            target = snapshots.get(round_num, snapshots.get(str(round_num)))
            if target is not None:
                idx = int(target)
                self.seek_to_frame_index(idx) if 0 <= idx < len(self.frames) else self.seek_to_tick(idx)
                ai_layer = self.map_canvas.get_layer("AICoachLayer")
                if ai_layer is not None and ai_layer.enabled:
                    self._on_ai_analysis_requested()

    def _toggle_callouts_overlay(self) -> None:
        self.callouts_enabled = not self.callouts_enabled
        self.btn_callouts.setChecked(self.callouts_enabled)
        self.map_canvas.set_layer_enabled("CalloutOverlayLayer", self.callouts_enabled)
        self.map_canvas.update()

    def _on_player_pinned(self, player: dict[str, Any]) -> None:
        if isinstance(player, dict):
            self.pinned_player = player
            self.right_drawer.setVisible(True)
            self.btn_toggle_drawer.setChecked(True)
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
            samples, mode_norm, self.map_canvas.camera, sorted_ticks=self.sorted_ticks, round_start_tick=round_start
        )
        self.heatmap_enabled = True
        self.btn_heatmap.setChecked(True)
        self.map_canvas.set_context_value("heatmap_payload", payload)
        self.map_canvas.set_layer_enabled("HeatmapOverlayLayer", True)

    def _on_ai_analysis_requested(self) -> None:
        if self.stack.currentIndex() != self.SCREEN_REPLAY or not self.frames:
            return
        if self.is_playing:
            self.toggle_playback()

        frame = self.map_canvas.current_frame
        side_choice = self.combo_ai_side.currentText()
        focus_side = side_choice if side_choice in ("T", "CT") else None
        pin_id = str(self.pinned_player.get("steam_id")) if self.pinned_player else None

        plan = self.ai_coach.analyze_frame(frame=frame, camera=self.map_canvas.camera, focus_side=focus_side, pinned_player_id=pin_id)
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
        self.right_drawer.setVisible(True)
        self.btn_toggle_drawer.setChecked(True)
        self.right_drawer.setCurrentIndex(1)

    def _clear_ai_overlay(self) -> None:
        self.map_canvas.set_layer_enabled("AICoachLayer", False)
        self.map_canvas.set_context_value("ai_coach_plan", None)
        self.lbl_ai_call.setText("AI Overlay Cleared")

    def _run_mistake_scan(self, silent: bool = False) -> None:
        self._mistakes_scanned_for_match = True
        self.detected_mistakes = self.mistake_scanner.scan_match(self.frames, map_graph=self.map_graph)
        self.lbl_mistakes_count.setText(f"Incidents: {len(self.detected_mistakes)}")
        self.list_mistakes.clear()
        for m in self.detected_mistakes:
            sev = int(m["severity"])
            item = QListWidgetItem(
                f"[{sev}] {m['rule_code']}  -  {m['player_name']} (R{m['round_num']})\n{m['detail']}"
            )
            item.setData(Qt.ItemDataRole.UserRole, m)
            if sev >= 90:
                item.setForeground(QColor("#D94B4B"))
            elif sev >= 75:
                item.setForeground(QColor("#D49B38"))
            else:
                item.setForeground(QColor("#EDF0F5"))
            self.list_mistakes.addItem(item)
        if not silent:
            self.right_drawer.setVisible(True)
            self.btn_toggle_drawer.setChecked(True)
            self.right_drawer.setCurrentIndex(2)

    def _on_mistake_item_clicked(self, item: QListWidgetItem) -> None:
        mistake = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(mistake, dict):
            return
        if self.is_playing:
            self.toggle_playback()
        self.seek_to_tick(int(mistake.get("tick", 0)))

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

    def _handle_tab_key_press(self) -> None:
        if self.scoreboard_modal is None or self.stack.currentIndex() != self.SCREEN_REPLAY:
            return
        if self.scoreboard_modal.isVisible():
            self.scoreboard_modal.close_modal()
            self._tab_opened_by_press = False
        else:
            self.scoreboard_modal.open_modal(self.map_canvas.current_frame, self.match_payload)
            self._tab_press_ts = time.monotonic()
            self._tab_opened_by_press = True

    def _toggle_scoreboard_modal(self) -> None:
        if self.scoreboard_modal is not None and self.stack.currentIndex() == self.SCREEN_REPLAY:
            if self.scoreboard_modal.isVisible():
                self.scoreboard_modal.close_modal()
            else:
                self.scoreboard_modal.open_modal(self.map_canvas.current_frame, self.match_payload)
            self._tab_opened_by_press = False

    def _on_toast_message(self, level: str, message: str) -> None:
        if getattr(self, "_bero_toast_manager", None) is None:
            self._toast_banner.show_toast(level, message)

    def _toggle_split_floor(self) -> None:
        canvas = self.tactic_screen.canvas if self.stack.currentIndex() == self.SCREEN_TACTIC_BOARD else self.map_canvas
        if canvas.camera.has_z_split:
            canvas.camera.active_floor = "LOWER" if canvas.camera.active_floor == "UPPER" else "UPPER"
            canvas.update()


# ====================================================================
# 7. APPLICATION ENTRY POINT
# ====================================================================

CS2StratLabWindow = CounterStratWindow


def main() -> int:
    """Launch the CounterStrat desktop application on Screen 0 (Main Menu)."""
    app = QApplication(sys.argv)
    ui_fam, mono_fam = load_app_fonts(app)
    window = CounterStratWindow()
    print(f"COUNTERSTRAT LAUNCHED ON MAIN MENU (Fonts: {ui_fam} / {mono_fam})")
    window.show()
    return app.exec()


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    raise SystemExit(main())
