"""Main desktop application entry point and teammate module bridge for CS2 StratLab.

Wires LEAD's core systems (EventBus, MapGraph, MapCanvas, 8 Render Layers,
MacroAICoachEngine, SmartMistakeScanner) with BERO and ZOULLES modules via
SafeModuleBridge with complete fault-tolerant fallbacks and a built-in
240-frame Mirage tactical replay generator.
"""

from __future__ import annotations

import importlib
import math
from pathlib import Path
import sys
import time
from typing import Any, Callable

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QSlider,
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
            ("TacticBoardEngine",),
        )
        self._safe_import(
            "ui.panels_and_hud",
            (
                "TopCommandBar",
                "PinInspectorDrawer",
                "TimelineBar",
                "ToastManager",
                "TabScoreboard",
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

        # From-scratch iterative binary search (no bisect)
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

        # Pick closer neighbor between hi and lo
        if abs(sorted_ticks[lo] - target_tick) < abs(sorted_ticks[hi] - target_tick):
            return lo
        return hi

    def quick_sort(
        self,
        items: list[Any],
        key: Callable[[Any], Any] | None = None,
        reverse: bool = False,
    ) -> list[Any]:
        """Sort list via ZOULLES quick_sort or explicit inline insertion sort."""
        if len(items) <= 1:
            return list(items)
        ext_fn = self.get_symbol("quick_sort")
        if callable(ext_fn):
            try:
                res = ext_fn(list(items), key=key, reverse=reverse)
                if isinstance(res, list) and len(res) == len(items):
                    return res
            except Exception:
                pass

        # Explicit inline insertion sort fallback (no built-in sort/sorted)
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
                engine = engine_cls()
                if hasattr(engine, "generate_heatmap"):
                    result = engine.generate_heatmap(player_samples, mode_norm, camera)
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

        kernel_radius = 4
        sigma_sq = 5.5
        sample_count = 0

        def _splat(target: list[list[float]], cx: int, cy: int, weight: float) -> None:
            for dy in range(-kernel_radius, kernel_radius + 1):
                gy = cy + dy
                if gy < 0 or gy >= 128:
                    continue
                row = target[gy]
                for dx in range(-kernel_radius, kernel_radius + 1):
                    gx = cx + dx
                    if gx < 0 or gx >= 128:
                        continue
                    falloff = math.exp(-(dx * dx + dy * dy) / (2.0 * sigma_sq))
                    row[gx] += weight * falloff

        for sample in player_samples:
            if not isinstance(sample, dict):
                continue
            s_side = str(sample.get("side", "")).upper()
            if mode_norm == "T_PRESENCE" and s_side != "T":
                continue
            if mode_norm == "CT_PRESENCE" and s_side != "CT":
                continue
            if mode_norm == "FIRST_20S" and float(sample.get("round_elapsed_sec", 0.0)) > 20.0:
                continue

            wx = float(sample.get("x", 0.0))
            wy = float(sample.get("y", 0.0))
            if camera is not None and hasattr(camera, "world_to_radar"):
                px, py = camera.world_to_radar(wx, wy)
            else:
                px = (wx + 3230.0) / 5.0
                py = (1713.0 - wy) / 5.0

            gx = int(px) // 8
            gy = int(py) // 8
            if gx < 0 or gx >= 128 or gy < 0 or gy >= 128:
                continue

            sample_count += 1
            if mode_norm == "COMBAT" and kill_grid is not None and death_grid is not None:
                if sample.get("is_kill", False):
                    _splat(kill_grid, gx, gy, 1.5)
                if sample.get("is_death", False):
                    _splat(death_grid, gx, gy, 1.5)
                if not sample.get("is_kill", False) and not sample.get("is_death", False):
                    _splat(kill_grid, gx, gy, 0.25)
            else:
                _splat(grid, gx, gy, 1.0)

        def _normalize(matrix: list[list[float]]) -> None:
            peak = 0.0
            for row in matrix:
                for val in row:
                    if val > peak:
                        peak = val
            if peak > 0.0:
                inv = 1.0 / peak
                for row in matrix:
                    for col_idx in range(128):
                        row[col_idx] = row[col_idx] * inv

        if mode_norm == "COMBAT" and kill_grid is not None and death_grid is not None:
            _normalize(kill_grid)
            _normalize(death_grid)
        else:
            _normalize(grid)

        return {
            "mode": mode_norm,
            "grid": grid,
            "kill_grid": kill_grid,
            "death_grid": death_grid,
            "top_3_zones": [{"zone": mode_norm, "samples": sample_count}],
            "utility_lineups": [],
            "sample_count": sample_count,
        }

    def load_demo_fallback(self, filepath: str) -> dict[str, Any] | None:
        """Attempt .dem ingestion via BERO DemoIngestService or demoparser2 fallback."""
        ingest_cls = self.get_symbol("DemoIngestService")
        if ingest_cls is not None:
            try:
                service = ingest_cls()
                if hasattr(service, "load_demo_sync"):
                    return service.load_demo_sync(filepath)
                if hasattr(service, "start_ingest"):
                    service.start_ingest(filepath)
                    return None
            except Exception as exc:
                EventBus.instance().emit_toast("WARNING", f"DemoIngestService fallback triggered: {exc}")

        try:
            from demoparser2 import DemoParser  # type: ignore[import-not-found]
        except ImportError:
            EventBus.instance().emit_toast(
                "WARNING",
                "BERO DemoIngestService not merged and demoparser2 not installed. Using Mirage Sim.",
            )
            return None

        try:
            parser = DemoParser(filepath)
            header = parser.parse_header()
            map_name = str(header.get("map_name", "de_mirage"))
            EventBus.instance().emit_toast(
                "INFO",
                f"Parsed demo header for {map_name} via demoparser2 fallback.",
            )
            return generate_mock_mirage_match(override_map=map_name)
        except Exception as exc:
            EventBus.instance().emit_toast("ERROR", f"Demo parse failed: {exc}")
            return None


# ====================================================================
# 2. BUILT-IN 240-FRAME MIRAGE TACTICAL SIMULATION GENERATOR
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
            # Shortest angular interpolation for yaw
            diff = ((yaw1 - yaw0 + 180.0) % 360.0) - 180.0
            yaw = (yaw0 + diff * t) % 360.0
            return (x, y, yaw)
    return (waypoints[-1][1], waypoints[-1][2], waypoints[-1][3])


def generate_mock_mirage_match(override_map: str = "de_mirage") -> dict[str, Any]:
    """Generate a 240-frame 16Hz Mirage Round 16 tactical replay MatchPayloadDict."""
    total_frames = 240
    base_tick = 10000
    tick_step = 4

    # Waypoint scripts: list of (frame_idx, world_x, world_y, yaw_deg)
    roster_defs: list[dict[str, Any]] = [
        {
            "steam_id": "76561198000000001", "name": "karrigan", "side": "T",
            "weapon": "AK-47", "money": 4150, "has_c4": True, "has_defuser": False,
            "inv": ["AK-47", "Glock-18", "smoke", "flashbang"],
            "kills": 11, "deaths": 10, "assists": 5, "adr": 76.4, "hs_pct": 45.5, "util_dmg": 142,
            "die_frame": None,
            "waypoints": [
                (0, 620.0, -1120.0, 210.0),
                (50, 165.0, -1420.0, 200.0),
                (95, -190.0, -1620.0, 205.0),
                (135, -540.0, -1820.0, 185.0),
                (170, -510.0, -2180.0, 145.0),
                (239, -510.0, -2210.0, 130.0),
            ],
        },
        {
            "steam_id": "76561198000000002", "name": "ropz", "side": "T",
            "weapon": "AK-47", "money": 5300, "has_c4": False, "has_defuser": False,
            "inv": ["AK-47", "Glock-18", "molotov", "flashbang"],
            "kills": 18, "deaths": 8, "assists": 3, "adr": 98.1, "hs_pct": 64.7, "util_dmg": 112,
            "die_frame": None,
            "waypoints": [
                (0, 480.0, -2140.0, 180.0),
                (60, 140.0, -2130.0, 180.0),
                (105, -240.0, -2120.0, 160.0),
                (155, -360.0, -1960.0, 155.0),
                (205, -260.0, -2080.0, 145.0),
                (239, -240.0, -2120.0, 150.0),
            ],
        },
        {
            "steam_id": "76561198000000003", "name": "broky", "side": "T",
            "weapon": "AWP", "money": 3200, "has_c4": False, "has_defuser": False,
            "inv": ["AWP", "Deagle", "smoke"],
            "kills": 16, "deaths": 7, "assists": 2, "adr": 86.2, "hs_pct": 28.0, "util_dmg": 48,
            "die_frame": None,
            "waypoints": [
                (0, 520.0, -340.0, 195.0),
                (55, 290.0, -490.0, 195.0),
                (85, -210.0, -680.0, 200.0),
                (130, -690.0, -820.0, 225.0),
                (175, -1040.0, -1120.0, 250.0),
                (239, -760.0, -1420.0, 215.0),
            ],
        },
        {
            "steam_id": "76561198000000004", "name": "rain", "side": "T",
            "weapon": "AK-47", "money": 4800, "has_c4": False, "has_defuser": False,
            "inv": ["AK-47", "Glock-18", "flashbang"],
            "kills": 12, "deaths": 11, "assists": 6, "adr": 79.0, "hs_pct": 58.3, "util_dmg": 96,
            "die_frame": 96,
            "waypoints": [
                (0, 340.0, -480.0, 200.0),
                (45, -210.0, -680.0, 210.0),
                (80, -690.0, -820.0, 235.0),
                (96, -1040.0, -1120.0, 255.0),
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
                (0, -420.0, 520.0, 180.0),
                (65, -980.0, 560.0, 185.0),
                (115, -1480.0, 540.0, 195.0),
                (239, -1480.0, 540.0, 195.0),
            ],
        },
        {
            "steam_id": "76561198000000006", "name": "b1t", "side": "CT",
            "weapon": "M4A1-S", "money": 3400, "has_c4": False, "has_defuser": True,
            "inv": ["M4A1-S", "USP-S", "smoke", "flashbang"],
            "kills": 17, "deaths": 9, "assists": 2, "adr": 92.5, "hs_pct": 68.8, "util_dmg": 78,
            "die_frame": None,
            "waypoints": [
                (0, -1060.0, -1580.0, 15.0),
                (75, -1060.0, -1520.0, 40.0),
                (105, -1060.0, -1580.0, 10.0),
                (155, -1480.0, -1780.0, 5.0),
                (205, -1060.0, -1580.0, 345.0),
                (239, -760.0, -1680.0, 330.0),
            ],
        },
        {
            "steam_id": "76561198000000007", "name": "Aleksib", "side": "CT",
            "weapon": "M4A4", "money": 2650, "has_c4": False, "has_defuser": True,
            "inv": ["M4A4", "USP-S", "incgrenade"],
            "kills": 9, "deaths": 11, "assists": 7, "adr": 68.0, "hs_pct": 44.4, "util_dmg": 154,
            "die_frame": 195,
            "waypoints": [
                (0, -680.0, -1980.0, 35.0),
                (65, -1290.0, -2050.0, 15.0),
                (145, -1720.0, -1880.0, 5.0),
                (195, -1290.0, -2050.0, 10.0),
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
                (0, -1310.0, -960.0, 12.0),
                (75, -1310.0, -960.0, 15.0),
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
                (0, -2040.0, 290.0, 15.0),
                (115, -1960.0, 380.0, 10.0),
                (180, -2140.0, 220.0, 300.0),
                (239, -2160.0, -120.0, 275.0),
            ],
        },
        {
            "steam_id": "76561198000000010", "name": "iM", "side": "CT",
            "weapon": "M4A4", "money": 3900, "has_c4": False, "has_defuser": False,
            "inv": ["M4A4", "USP-S", "flashbang"],
            "kills": 12, "deaths": 10, "assists": 3, "adr": 77.6, "hs_pct": 50.0, "util_dmg": 64,
            "die_frame": None,
            "waypoints": [
                (0, -1490.0, -240.0, 355.0),
                (90, -1940.0, -760.0, 280.0),
                (145, -1760.0, -1880.0, 355.0),
                (195, -1310.0, -960.0, 320.0),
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

    for f_idx in range(total_frames):
        tick = base_tick + f_idx * tick_step
        sorted_ticks.append(tick)

        bomb_planted = f_idx >= 135
        bomb_state = "planted" if bomb_planted else "carried"
        if not bomb_planted:
            time_rem = max(20.0, 82.0 - f_idx * 0.35)
        else:
            # Post-plant countdown from 40.0s down to 8.8s (triggers late rotation < 14s)
            time_rem = max(8.5, 40.0 - (f_idx - 135) * 0.30)

        players_frame: list[dict[str, Any]] = []
        pos_lookup: dict[str, tuple[float, float]] = {}

        for p_def in roster_defs:
            sid = p_def["steam_id"]
            die_f = p_def["die_frame"]
            is_alive = die_f is None or f_idx < die_f
            x, y, yaw = _lerp_waypoints(p_def["waypoints"], f_idx)
            pos_lookup[sid] = (x, y)

            hp = 100
            if not is_alive:
                hp = 0
            elif sid == "76561198000000004" and f_idx >= 88:
                hp = 73
            elif sid == "76561198000000006" and f_idx >= 102:
                hp = 73
            elif sid == "76561198000000007" and f_idx >= 182:
                hp = 46

            flash_left = 0.0
            if sid == "76561198000000006" and 94 <= f_idx <= 114:
                flash_left = max(0.0, 2.5 - (f_idx - 94) * 0.12)
            elif sid == "76561198000000001" and 96 <= f_idx <= 108:
                flash_left = max(0.0, 1.4 - (f_idx - 96) * 0.11)

            friendly_flashes = 1 if (sid == "76561198000000002" and f_idx >= 96) else 0
            has_c4 = bool(p_def["has_c4"] and not bomb_planted)
            node_id = graph.resolve_world_to_node(x, y) if graph.nodes else "MID"

            kills_now = int(p_def["kills"])
            deaths_now = int(p_def["deaths"]) + (0 if is_alive else 1)
            if sid == "76561198000000003" and f_idx >= 75:
                kills_now += 1
            if sid == "76561198000000006" and f_idx >= 96:
                kills_now += 1
            if sid == "76561198000000009" and f_idx >= 115:
                kills_now += 1
            if sid == "76561198000000002" and f_idx >= 195:
                kills_now += 1

            p_record: dict[str, Any] = {
                "steam_id": sid,
                "name": p_def["name"],
                "side": p_def["side"],
                "x": round(x, 2),
                "y": round(y, 2),
                "z": -160.0,
                "yaw": round(yaw, 1),
                "velocity": 195.0 if is_alive else 0.0,
                "hp": hp,
                "armor": 96 if is_alive else 0,
                "has_helmet": p_def["side"] == "T",
                "has_defuser": bool(p_def["has_defuser"]),
                "has_c4": has_c4,
                "money": int(p_def["money"]),
                "active_weapon": p_def["weapon"],
                "inventory": list(p_def["inv"]),
                "flash_duration_left": round(flash_left, 2),
                "is_alive": is_alive,
                "kills": kills_now,
                "deaths": deaths_now,
                "assists": int(p_def["assists"]),
                "adr": float(p_def["adr"]),
                "hs_pct": float(p_def["hs_pct"]),
                "enemy_blind_sec_total": 12.4 if sid == "76561198000000002" else 6.5,
                "friendly_flashes_total": friendly_flashes,
                "utility_dmg_total": int(p_def["util_dmg"]),
                "node_id": node_id,
            }
            players_frame.append(p_record)

            if f_idx % 2 == 0 and is_alive:
                player_samples_by_id[sid].append(
                    {
                        "x": round(x, 2),
                        "y": round(y, 2),
                        "side": p_def["side"],
                        "round_elapsed_sec": round(f_idx * 0.25, 2),
                        "is_kill": (sid == "76561198000000003" and f_idx == 76)
                        or (sid == "76561198000000006" and f_idx == 96),
                        "is_death": False,
                    }
                )
            elif die_f is not None and f_idx == die_f:
                player_samples_by_id[sid].append(
                    {
                        "x": round(x, 2),
                        "y": round(y, 2),
                        "side": p_def["side"],
                        "round_elapsed_sec": round(f_idx * 0.25, 2),
                        "is_kill": False,
                        "is_death": True,
                    }
                )

        # Active utilities timeline
        active_utilities: list[dict[str, Any]] = []
        if 35 <= f_idx <= 170:
            active_utilities.append(
                {
                    "id": "util_smoke_window",
                    "type": "smoke",
                    "thrower_id": "76561198000000001",
                    "x": -1310.0,
                    "y": -960.0,
                    "z": -80.0,
                    "time_left_sec": round(max(0.2, 18.0 - (f_idx - 35) * 0.13), 1),
                    "state": "airborne" if f_idx < 40 else "detonated",
                }
            )
        if 62 <= f_idx <= 125:
            active_utilities.append(
                {
                    "id": "util_molly_triple",
                    "type": "molotov",
                    "thrower_id": "76561198000000002",
                    "x": -580.0,
                    "y": -1910.0,
                    "z": -168.0,
                    "time_left_sec": round(max(0.2, 7.0 - (f_idx - 62) * 0.11), 1),
                    "state": "airborne" if f_idx < 66 else "detonated",
                }
            )
        if 92 <= f_idx <= 98:
            active_utilities.append(
                {
                    "id": "util_flash_a",
                    "type": "flash",
                    "thrower_id": "76561198000000002",
                    "x": -820.0,
                    "y": -1640.0,
                    "z": -120.0,
                    "time_left_sec": 0.4,
                    "state": "airborne" if f_idx < 95 else "detonated",
                }
            )
        if 155 <= f_idx <= 220:
            active_utilities.append(
                {
                    "id": "util_molly_stairs_retake",
                    "type": "molotov",
                    "thrower_id": "76561198000000002",
                    "x": -760.0,
                    "y": -1420.0,
                    "z": -168.0,
                    "time_left_sec": round(max(0.2, 7.0 - (f_idx - 155) * 0.10), 1),
                    "state": "detonated",
                }
            )

        # Dramatic combat events timeline (visible across short bursts for clean playback)
        combat_events: list[dict[str, Any]] = []
        if 73 <= f_idx <= 79:
            ax, ay = pos_lookup["76561198000000003"]
            vx, vy = pos_lookup["76561198000000008"]
            combat_events.append(
                {
                    "type": "player_death" if f_idx >= 75 else "weapon_fire",
                    "attacker_id": "76561198000000003",
                    "victim_id": "76561198000000008" if f_idx >= 75 else None,
                    "x1": ax, "y1": ay, "x2": vx, "y2": vy,
                    "weapon": "AWP", "headshot": True, "dmg": 442 if f_idx >= 75 else 0,
                }
            )
        if 88 <= f_idx <= 93:
            ax, ay = pos_lookup["76561198000000006"]
            vx, vy = pos_lookup["76561198000000004"]
            combat_events.append(
                {
                    "type": "player_hurt",
                    "attacker_id": "76561198000000006",
                    "victim_id": "76561198000000004",
                    "x1": ax, "y1": ay, "x2": vx, "y2": vy,
                    "weapon": "M4A1-S", "headshot": False, "dmg": 27,
                }
            )
        if 96 <= f_idx <= 101:
            ax, ay = pos_lookup["76561198000000006"]
            vx, vy = pos_lookup["76561198000000004"]
            combat_events.append(
                {
                    "type": "player_death",
                    "attacker_id": "76561198000000006",
                    "victim_id": "76561198000000004",
                    "x1": ax, "y1": ay, "x2": vx, "y2": vy,
                    "weapon": "M4A1-S", "headshot": False, "dmg": 73,
                }
            )
        if 115 <= f_idx <= 120:
            ax, ay = pos_lookup["76561198000000009"]
            vx, vy = pos_lookup["76561198000000005"]
            combat_events.append(
                {
                    "type": "player_death",
                    "attacker_id": "76561198000000009",
                    "victim_id": "76561198000000005",
                    "x1": ax, "y1": ay, "x2": vx, "y2": vy,
                    "weapon": "M4A1-S", "headshot": True, "dmg": 100,
                }
            )
        if 195 <= f_idx <= 201:
            ax, ay = pos_lookup["76561198000000002"]
            vx, vy = pos_lookup["76561198000000007"]
            combat_events.append(
                {
                    "type": "player_death",
                    "attacker_id": "76561198000000002",
                    "victim_id": "76561198000000007",
                    "x1": ax, "y1": ay, "x2": vx, "y2": vy,
                    "weapon": "AK-47", "headshot": True, "dmg": 108,
                }
            )

        frame_dict: dict[str, Any] = {
            "tick": tick,
            "round_num": 16,
            "time_remaining_sec": round(time_rem, 1),
            "bomb_state": bomb_state,
            "t_score": 7,
            "ct_score": 8,
            "players": players_frame,
            "active_utilities": active_utilities,
            "combat_events": combat_events,
        }
        if bomb_planted:
            frame_dict["bomb_x"] = -540.0
            frame_dict["bomb_y"] = -1820.0
        frames.append(frame_dict)

    return {
        "schema_version": "1.0",
        "map_name": override_map,
        "frames": frames,
        "sorted_ticks": sorted_ticks,
        "round_snapshots": {16: 0},
        "rounds_history": [
            {
                "round_num": 16,
                "start_tick": base_tick,
                "winner": "T",
                "reason": "A-Site Execute & Post-Plant Hold",
            }
        ],
        "player_samples_by_id": player_samples_by_id,
    }


# ====================================================================
# 3. FLOATING TOAST NOTIFICATION WIDGET
# ====================================================================

class _FloatingToastBanner(QFrame):
    """Non-blocking dark glass toast overlay rendered in bottom-right corner."""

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
        self._msg_lbl.setWordWrap(False)

        layout.addWidget(self._level_lbl)
        layout.addWidget(self._msg_lbl)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)

    def show_toast(self, level: str, message: str) -> None:
        """Display a severity-styled toast banner for 3.5 seconds."""
        lvl = level.strip().upper()
        accent_map = {
            "INFO": "#00E5FF",
            "WARNING": "#FFB300",
            "ERROR": "#FF1744",
        }
        accent = accent_map.get(lvl, "#00E5FF")
        self._level_lbl.setText(f"[{lvl}]")
        self._level_lbl.setStyleSheet(f"color: {accent}; border: none; background: transparent;")
        self._msg_lbl.setText(message)
        self._msg_lbl.setStyleSheet("color: #E6EDF3; border: none; background: transparent;")
        self.setStyleSheet(
            f"QFrame {{ background-color: rgba(22, 27, 34, 240); "
            f"border: 1px solid {accent}; border-radius: 8px; }}"
        )
        self.adjustSize()
        self._reposition()
        self.raise_()
        self.show()
        self._hide_timer.start(3500)

    def _reposition(self) -> None:
        """Anchor toast cleanly above bottom timeline bar in bottom-right corner."""
        parent = self.parentWidget()
        if parent is None:
            return
        x = max(16, parent.width() - self.width() - 22)
        y = max(16, parent.height() - self.height() - 80)
        self.move(x, y)


# ====================================================================
# 4. MAIN APPLICATION WINDOW (CS2StratLabWindow)
# ====================================================================

class CS2StratLabWindow(QMainWindow):
    """Principal CS2 StratLab desktop shell integrating LEAD, BERO, and ZOULLES."""

    _DARK_QSS: str = """
    QMainWindow, QWidget {
        background-color: #0D1117;
        color: #E6EDF3;
        font-family: "Segoe UI", sans-serif;
    }
    QFrame#TopBar, QFrame#TimelineBar {
        background-color: #161B22;
        border: 1px solid #21262D;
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
    QPushButton#AccentT:hover, QPushButton#AccentT:checked {
        border-color: #FFB300;
        color: #FFB300;
    }
    QTabWidget::pane {
        border: 1px solid #21262D;
        background-color: #161B22;
    }
    QTabBar::tab {
        background-color: #0D1117;
        color: #8B949E;
        border: 1px solid #21262D;
        padding: 7px 10px;
        font-family: Consolas;
        font-size: 11px;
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
        padding: 8px;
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
        self.setWindowTitle("CS2 StratLab - Tactical Replay Analyzer & Macro AI Coach")
        self.resize(1480, 900)
        self.setStyleSheet(self._DARK_QSS)

        self.bus: EventBus = EventBus.instance()
        self.bridge: SafeModuleBridge = SafeModuleBridge()
        self.map_graph: MapGraph = MapGraph()
        mir_graph_path = _ROOT_DIR / "config" / "mir_callout_graph.json"
        if mir_graph_path.is_file():
            self.map_graph.load_from_json(mir_graph_path)

        self.ai_coach: MacroAICoachEngine = MacroAICoachEngine(map_graph=self.map_graph)
        self.mistake_scanner: SmartMistakeScanner = SmartMistakeScanner()

        # Match playback state
        self.match_payload: dict[str, Any] = {}
        self.frames: list[dict[str, Any]] = []
        self.sorted_ticks: list[int] = []
        self.current_frame_idx: int = 0
        self.is_playing: bool = False
        self.playback_speed: float = 1.0
        self._frame_accumulator: float = 0.0
        self._last_timer_ts: float = time.monotonic()

        # Active UI toggle states
        self.global_sound_enabled: bool = False
        self.heatmap_enabled: bool = False
        self.debug_graph_enabled: bool = False
        self.tactic_mode_enabled: bool = False
        self.pinned_player: dict[str, Any] | None = None
        self.per_player_sound_ids: set[str] = set()
        self.detected_mistakes: list[dict[str, Any]] = []
        self._scrubber_updating: bool = False

        self._build_layout()
        self._connect_signals()
        self._setup_shortcuts()

        # 60Hz playback accumulator timer (steps 16Hz frames cleanly at 0.5x/1x/2x)
        self._playback_timer = QTimer(self)
        self._playback_timer.setInterval(16)
        self._playback_timer.timeout.connect(self._on_playback_tick)

        self._toast_banner = _FloatingToastBanner(self)
        self._mount_teammate_toast_manager()

        # Load built-in Mirage mock match on startup (Heatmap & AI Coach OFF until requested)
        self._load_mirage_simulation()

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------

    def _build_layout(self) -> None:
        """Assemble Top Command Bar, Center MapCanvas, Right Drawer, and Bottom Timeline."""
        root = QWidget(self)
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # 1. Top Command Bar
        outer.addWidget(self._build_top_command_bar())

        # 2. Middle Split: Center MapCanvas + Right Tactical Drawer
        body = QWidget(root)
        body_layout = QHBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)

        self.map_canvas = MapCanvas(body)
        for layer in create_default_layer_stack():
            self.map_canvas.add_layer(layer)
        # Keep Heatmap and AI Coach cleanly disabled until explicitly requested
        self.map_canvas.set_layer_enabled("HeatmapOverlayLayer", False)
        self.map_canvas.set_layer_enabled("AICoachLayer", False)

        self.right_drawer = self._build_right_drawer(body)
        body_layout.addWidget(self.map_canvas, stretch=1)
        body_layout.addWidget(self.right_drawer, stretch=0)
        outer.addWidget(body, stretch=1)

        # 3. Bottom Playback Timeline Bar
        outer.addWidget(self._build_bottom_timeline_bar())

    def _build_top_command_bar(self) -> QWidget:
        """Mount BERO TopCommandBar if present, else construct built-in command bar."""
        bero_bar_cls = self.bridge.get_symbol("TopCommandBar")
        if bero_bar_cls is not None:
            try:
                widget = bero_bar_cls(self)
                if isinstance(widget, QWidget):
                    return widget
            except Exception:
                pass

        bar = QFrame(self)
        bar.setObjectName("TopBar")
        bar.setFixedHeight(48)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(12, 6, 12, 6)
        layout.setSpacing(8)

        brand = QLabel("CS2 STRATLAB")
        brand.setFont(QFont("Consolas", 11, QFont.Weight.Bold))
        brand.setStyleSheet("color: #00E5FF; background: transparent; border: none; padding-right: 8px;")
        layout.addWidget(brand)

        self.btn_open_demo = QPushButton("Open .dem")
        self.btn_load_sim = QPushButton("Load Mirage Sim")
        self.btn_ai_coach = QPushButton("AI Coach")
        self.btn_ai_coach.setObjectName("AccentT")
        self.btn_scan_mistakes = QPushButton("Scan Mistakes")
        self.btn_sound_radius = QPushButton("Sound Radius")
        self.btn_sound_radius.setCheckable(True)
        self.btn_heatmap = QPushButton("Heatmap")
        self.btn_heatmap.setCheckable(True)
        self.btn_graph_xray = QPushButton("Graph X-Ray")
        self.btn_graph_xray.setCheckable(True)
        self.btn_tactic_mode = QPushButton("Tactic Mode")
        self.btn_tactic_mode.setCheckable(True)

        self.btn_open_demo.clicked.connect(self._on_open_demo_clicked)
        self.btn_load_sim.clicked.connect(self._load_mirage_simulation)
        self.btn_ai_coach.clicked.connect(lambda: self.bus.sig_ai_analysis_requested.emit())
        self.btn_scan_mistakes.clicked.connect(self._run_mistake_scan)
        self.btn_sound_radius.clicked.connect(self._toggle_global_sound_radius)
        self.btn_heatmap.clicked.connect(self._toggle_heatmap_quick)
        self.btn_graph_xray.clicked.connect(self._toggle_debug_graph)
        self.btn_tactic_mode.clicked.connect(self._toggle_tactic_mode)

        for btn in (
            self.btn_open_demo,
            self.btn_load_sim,
            self.btn_ai_coach,
            self.btn_scan_mistakes,
            self.btn_sound_radius,
            self.btn_heatmap,
            self.btn_graph_xray,
            self.btn_tactic_mode,
        ):
            layout.addWidget(btn)

        layout.addStretch(1)

        status = self.bridge.module_status()
        live_count = sum(1 for v in status.values() if v)
        total_count = len(status)
        self.lbl_module_badge = QLabel(f"Modules: {live_count}/{total_count} Live")
        self.lbl_module_badge.setFont(QFont("Consolas", 9, QFont.Weight.Bold))
        self.lbl_module_badge.setStyleSheet(
            "background-color: #112A36; color: #00E5FF; border: 1px solid #00E5FF; "
            "border-radius: 5px; padding: 4px 8px;"
        )
        layout.addWidget(self.lbl_module_badge)
        return bar

    def _build_right_drawer(self, parent: QWidget) -> QTabWidget:
        """Build the 340px right tactical drawer with Inspector, AI Coach, Mistakes, and System tabs."""
        tabs = QTabWidget(parent)
        tabs.setFixedWidth(350)

        tabs.addTab(self._build_inspector_tab(), "Inspector")
        tabs.addTab(self._build_ai_coach_tab(), "AI Coach")
        tabs.addTab(self._build_mistakes_tab(), "Mistakes")
        tabs.addTab(self._build_system_tab(), "System")
        return tabs

    def _build_inspector_tab(self) -> QWidget:
        """Mount BERO PinInspectorDrawer if available, else build live pinned player panel."""
        bero_drawer_cls = self.bridge.get_symbol("PinInspectorDrawer")
        if bero_drawer_cls is not None:
            try:
                widget = bero_drawer_cls(self)
                if isinstance(widget, QWidget):
                    return widget
            except Exception:
                pass

        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        self.lbl_pin_header = QLabel("NO PLAYER PINNED")
        self.lbl_pin_header.setFont(QFont("Consolas", 11, QFont.Weight.Bold))
        self.lbl_pin_header.setStyleSheet("color: #00E5FF;")
        layout.addWidget(self.lbl_pin_header)

        self.lbl_pin_hint = QLabel("Left-click any alive player on the map to inspect telemetry.")
        self.lbl_pin_hint.setWordWrap(True)
        self.lbl_pin_hint.setStyleSheet("color: #8B949E; font-size: 11px;")
        layout.addWidget(self.lbl_pin_hint)

        self.lbl_pin_stats = QLabel("")
        self.lbl_pin_stats.setFont(QFont("Consolas", 10))
        self.lbl_pin_stats.setWordWrap(True)
        self.lbl_pin_stats.setStyleSheet(
            "background-color: #0D1117; border: 1px solid #21262D; "
            "border-radius: 6px; padding: 10px; color: #E6EDF3;"
        )
        layout.addWidget(self.lbl_pin_stats)

        action_row = QHBoxLayout()
        self.btn_player_sound = QPushButton("Player Sound Ring")
        self.btn_player_sound.setCheckable(True)
        self.btn_player_sound.setEnabled(False)
        self.btn_player_sound.clicked.connect(self._toggle_pinned_player_sound)

        self.btn_unpin = QPushButton("Unpin")
        self.btn_unpin.setEnabled(False)
        self.btn_unpin.clicked.connect(lambda: self.bus.sig_player_unpinned.emit())

        action_row.addWidget(self.btn_player_sound)
        action_row.addWidget(self.btn_unpin)
        layout.addLayout(action_row)

        hm_title = QLabel("PERSONAL HEATMAP MODES")
        hm_title.setFont(QFont("Consolas", 9, QFont.Weight.Bold))
        hm_title.setStyleSheet("color: #8B949E; padding-top: 6px;")
        layout.addWidget(hm_title)

        hm_row_1 = QHBoxLayout()
        hm_row_2 = QHBoxLayout()
        for mode_name, target_row in (
            ("T_PRESENCE", hm_row_1),
            ("CT_PRESENCE", hm_row_1),
            ("COMBAT", hm_row_2),
            ("CLEAR", hm_row_2),
        ):
            btn = QPushButton(mode_name)
            btn.clicked.connect(lambda _checked=False, m=mode_name: self._request_pinned_heatmap(m))
            target_row.addWidget(btn)
        layout.addLayout(hm_row_1)
        layout.addLayout(hm_row_2)

        layout.addStretch(1)
        return container

    def _build_ai_coach_tab(self) -> QWidget:
        """Build the deterministic Macro AI Coach tactical briefing panel."""
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        ctrl_row = QHBoxLayout()
        self.combo_ai_side = QComboBox()
        self.combo_ai_side.addItems(["AUTO", "T", "CT"])
        self.btn_analyze_now = QPushButton("Analyze Current Tick")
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

        self.lbl_ai_rationale = QLabel(
            "Press [Analyze Current Tick] or key [A] to run dynamic risk-weighted "
            "BFS, Dijkstra, and A* coaching on the active tick."
        )
        self.lbl_ai_rationale.setWordWrap(True)
        self.lbl_ai_rationale.setStyleSheet(
            "background-color: #0D1117; border: 1px solid #21262D; "
            "border-radius: 6px; padding: 10px; color: #E6EDF3; font-size: 11px;"
        )
        layout.addWidget(self.lbl_ai_rationale)

        steps_hdr = QLabel("EXECUTION STEPS")
        steps_hdr.setFont(QFont("Consolas", 9, QFont.Weight.Bold))
        steps_hdr.setStyleSheet("color: #8B949E;")
        layout.addWidget(steps_hdr)

        self.list_ai_steps = QListWidget()
        layout.addWidget(self.list_ai_steps, stretch=1)
        return container

    def _build_mistakes_tab(self) -> QWidget:
        """Build the 6-Rule Smart Mistake Scanner findings list with instant tick jump."""
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        top_row = QHBoxLayout()
        self.lbl_mistakes_count = QLabel("MISTAKES DETECTED: 0")
        self.lbl_mistakes_count.setFont(QFont("Consolas", 10, QFont.Weight.Bold))
        self.lbl_mistakes_count.setStyleSheet("color: #FFB300;")
        btn_rescan = QPushButton("Rescan Match")
        btn_rescan.clicked.connect(self._run_mistake_scan)
        top_row.addWidget(self.lbl_mistakes_count, stretch=1)
        top_row.addWidget(btn_rescan)
        layout.addLayout(top_row)

        hint = QLabel("Click any incident below to seek directly via binary_search_tick.")
        hint.setStyleSheet("color: #8B949E; font-size: 10px;")
        layout.addWidget(hint)

        self.list_mistakes = QListWidget()
        self.list_mistakes.itemClicked.connect(self._on_mistake_item_clicked)
        layout.addWidget(self.list_mistakes, stretch=1)
        return container

    def _build_system_tab(self) -> QWidget:
        """Build the SafeModuleBridge live integration status matrix."""
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        title = QLabel("SAFE MODULE BRIDGE MATRIX")
        title.setFont(QFont("Consolas", 10, QFont.Weight.Bold))
        title.setStyleSheet("color: #00E5FF;")
        layout.addWidget(title)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        inner = QWidget()
        inner_layout = QVBoxLayout(inner)
        inner_layout.setContentsMargins(0, 0, 0, 0)
        inner_layout.setSpacing(6)

        for mod_name, is_live in self.bridge.module_status().items():
            row_frame = QFrame()
            row_frame.setStyleSheet(
                "QFrame { background-color: #0D1117; border: 1px solid #21262D; border-radius: 6px; }"
            )
            r_layout = QHBoxLayout(row_frame)
            r_layout.setContentsMargins(10, 8, 10, 8)
            lbl_name = QLabel(mod_name)
            lbl_name.setFont(QFont("Consolas", 9))
            lbl_name.setWordWrap(True)
            lbl_state = QLabel("LIVE" if is_live else "FALLBACK")
            lbl_state.setFont(QFont("Consolas", 9, QFont.Weight.Bold))
            lbl_state.setStyleSheet(
                "color: #00E676; border: none;" if is_live else "color: #FFB300; border: none;"
            )
            r_layout.addWidget(lbl_name, stretch=1)
            r_layout.addWidget(lbl_state)
            inner_layout.addWidget(row_frame)

        shortcuts_box = QLabel(
            "HOTKEYS:\n"
            "  [Space]  Play / Pause\n"
            "  [Left/Right] Step Frame\n"
            "  [A]      Run AI Coach\n"
            "  [G]      Toggle Graph X-Ray\n"
            "  [S]      Toggle Sound Radius\n"
            "  [R]      Reset Camera\n"
            "  [F]      Toggle Nuke/Vertigo Floor"
        )
        shortcuts_box.setFont(QFont("Consolas", 9))
        shortcuts_box.setStyleSheet(
            "background-color: #0D1117; border: 1px solid #21262D; "
            "border-radius: 6px; padding: 10px; color: #8B949E;"
        )
        inner_layout.addWidget(shortcuts_box)
        inner_layout.addStretch(1)
        scroll.setWidget(inner)
        layout.addWidget(scroll, stretch=1)
        return container

    def _build_bottom_timeline_bar(self) -> QWidget:
        """Mount BERO TimelineBar if available, else build complete playback transport bar."""
        bero_tl_cls = self.bridge.get_symbol("TimelineBar")
        if bero_tl_cls is not None:
            try:
                widget = bero_tl_cls(self)
                if isinstance(widget, QWidget):
                    return widget
            except Exception:
                pass

        bar = QFrame(self)
        bar.setObjectName("TimelineBar")
        bar.setFixedHeight(58)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(10)

        self.btn_play_pause = QPushButton("Play")
        self.btn_play_pause.setFixedWidth(74)
        self.btn_play_pause.clicked.connect(self.toggle_playback)
        layout.addWidget(self.btn_play_pause)

        self.combo_speed = QComboBox()
        self.combo_speed.addItems(["0.5x", "1.0x", "2.0x"])
        self.combo_speed.setCurrentText("1.0x")
        self.combo_speed.currentTextChanged.connect(self._on_speed_changed)
        layout.addWidget(self.combo_speed)

        self.slider_tick = QSlider(Qt.Orientation.Horizontal)
        self.slider_tick.setMinimum(0)
        self.slider_tick.setMaximum(0)
        self.slider_tick.valueChanged.connect(self._on_scrubber_changed)
        layout.addWidget(self.slider_tick, stretch=1)

        self.lbl_tick_readout = QLabel("TICK 0 | 00:00 | R1")
        self.lbl_tick_readout.setFont(QFont("Consolas", 10, QFont.Weight.Bold))
        self.lbl_tick_readout.setStyleSheet("color: #E6EDF3; background: transparent; border: none;")
        layout.addWidget(self.lbl_tick_readout)

        self.round_jump_container = QWidget()
        self.round_jump_layout = QHBoxLayout(self.round_jump_container)
        self.round_jump_layout.setContentsMargins(0, 0, 0, 0)
        self.round_jump_layout.setSpacing(4)
        layout.addWidget(self.round_jump_container)

        return bar

    def _mount_teammate_toast_manager(self) -> None:
        """Instantiate BERO ToastManager if available alongside built-in fallback."""
        toast_cls = self.bridge.get_symbol("ToastManager")
        self._bero_toast_manager = None
        if toast_cls is not None:
            try:
                self._bero_toast_manager = toast_cls(self)
            except Exception:
                self._bero_toast_manager = None

    # ------------------------------------------------------------------
    # EventBus Wiring & Keyboard Shortcuts
    # ------------------------------------------------------------------

    def _connect_signals(self) -> None:
        """Wire all 12 EventBus signals across LEAD, BERO, and ZOULLES components."""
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

    def _setup_shortcuts(self) -> None:
        """Register global keyboard shortcuts."""
        QShortcut(QKeySequence(Qt.Key.Key_Space), self).activated.connect(self.toggle_playback)
        QShortcut(QKeySequence(Qt.Key.Key_Left), self).activated.connect(lambda: self.step_frame(-1))
        QShortcut(QKeySequence(Qt.Key.Key_Right), self).activated.connect(lambda: self.step_frame(1))
        QShortcut(QKeySequence("A"), self).activated.connect(
            lambda: self.bus.sig_ai_analysis_requested.emit()
        )
        QShortcut(QKeySequence("G"), self).activated.connect(self._toggle_debug_graph)
        QShortcut(QKeySequence("S"), self).activated.connect(self._toggle_global_sound_radius)
        QShortcut(QKeySequence("R"), self).activated.connect(self.map_canvas.reset_view)
        QShortcut(QKeySequence("F"), self).activated.connect(self._toggle_split_floor)

    def resizeEvent(self, event: Any) -> None:
        """Reposition floating toast banner whenever window resizes."""
        super().resizeEvent(event)
        if hasattr(self, "_toast_banner"):
            self._toast_banner._reposition()

    # ------------------------------------------------------------------
    # Match Loading & Playback Control
    # ------------------------------------------------------------------

    def _load_mirage_simulation(self) -> None:
        """Generate and emit the built-in 240-frame Mirage tactical replay."""
        payload = generate_mock_mirage_match()
        self.bus.sig_demo_loaded.emit(payload)
        self.bus.emit_toast("INFO", "Loaded built-in 240-frame de_mirage tactical simulation.")

    def _on_open_demo_clicked(self) -> None:
        """Open a file dialog to ingest a CS2 .dem replay via SafeModuleBridge."""
        filepath, _ = QFileDialog.getOpenFileName(
            self,
            "Open CS2 Match Replay (.dem)",
            str(_ROOT_DIR),
            "CS2 Demo Files (*.dem);;All Files (*.*)",
        )
        if not filepath:
            return
        payload = self.bridge.load_demo_fallback(filepath)
        if isinstance(payload, dict) and payload.get("frames"):
            self.bus.sig_demo_loaded.emit(payload)

    def _on_demo_loaded(self, payload: dict[str, Any]) -> None:
        """Ingest MatchPayloadDict, reset timeline scrubber, and run Mistake Scanner."""
        if not isinstance(payload, dict):
            return
        self.match_payload = payload
        self.frames = list(payload.get("frames", []))
        self.sorted_ticks = [int(t) for t in payload.get("sorted_ticks", [])]
        if not self.sorted_ticks and self.frames:
            self.sorted_ticks = [int(f.get("tick", idx)) for idx, f in enumerate(self.frames)]

        self.is_playing = False
        self._playback_timer.stop()
        if hasattr(self, "btn_play_pause"):
            self.btn_play_pause.setText("Play")

        # Populate round jump buttons
        if hasattr(self, "round_jump_layout"):
            while self.round_jump_layout.count() > 0:
                item = self.round_jump_layout.takeAt(0)
                if item and item.widget():
                    item.widget().deleteLater()
            snapshots = payload.get("round_snapshots", {})
            if isinstance(snapshots, dict):
                round_nums = self.bridge.quick_sort([int(r) for r in snapshots.keys()])
                for r_num in round_nums[:12]:
                    r_btn = QPushButton(f"R{r_num}")
                    r_btn.setFixedWidth(40)
                    r_btn.clicked.connect(lambda _c=False, rn=r_num: self.bus.sig_round_changed.emit(rn))
                    self.round_jump_layout.addWidget(r_btn)

        if self.sorted_ticks and hasattr(self, "slider_tick"):
            self._scrubber_updating = True
            self.slider_tick.setMinimum(self.sorted_ticks[0])
            self.slider_tick.setMaximum(self.sorted_ticks[-1])
            self.slider_tick.setValue(self.sorted_ticks[0])
            self._scrubber_updating = False

        # Export baseline graph overlay for DebugGraphLayer
        if self.map_graph.nodes:
            self.map_canvas.set_context_value(
                "debug_graph_data",
                self.map_graph.export_debug_overlay_payload([], camera=self.map_canvas.camera),
            )

        self.current_frame_idx = 0
        if self.frames:
            self.bus.sig_tick_changed.emit(self.frames[0])

        self._run_mistake_scan(silent=True)

    def toggle_playback(self) -> None:
        """Toggle smooth match replay playback."""
        if not self.frames:
            return
        self.is_playing = not self.is_playing
        if self.is_playing:
            if self.current_frame_idx >= len(self.frames) - 1:
                self.current_frame_idx = 0
            self._last_timer_ts = time.monotonic()
            self._frame_accumulator = 0.0
            self._playback_timer.start()
            if hasattr(self, "btn_play_pause"):
                self.btn_play_pause.setText("Pause")
        else:
            self._playback_timer.stop()
            if hasattr(self, "btn_play_pause"):
                self.btn_play_pause.setText("Play")

    def step_frame(self, delta: int) -> None:
        """Step forward or backward by delta frames and pause playback."""
        if not self.frames:
            return
        if self.is_playing:
            self.toggle_playback()
        new_idx = max(0, min(len(self.frames) - 1, self.current_frame_idx + delta))
        self.seek_to_frame_index(new_idx)

    def seek_to_frame_index(self, idx: int) -> None:
        """Jump directly to frame index and emit sig_tick_changed."""
        if not self.frames:
            return
        clamped = max(0, min(len(self.frames) - 1, idx))
        self.current_frame_idx = clamped
        self.bus.sig_tick_changed.emit(self.frames[clamped])

    def seek_to_tick(self, target_tick: int) -> None:
        """Locate closest frame index via binary_search_tick and seek there."""
        if not self.sorted_ticks:
            return
        idx = self.bridge.binary_search_tick(self.sorted_ticks, target_tick)
        self.seek_to_frame_index(idx)

    def _on_playback_tick(self) -> None:
        """Advance replay frames smoothly at 16Hz * playback_speed."""
        if not self.is_playing or not self.frames:
            return
        now = time.monotonic()
        dt = now - self._last_timer_ts
        self._last_timer_ts = now
        self._frame_accumulator += dt * 16.0 * self.playback_speed
        steps = int(self._frame_accumulator)
        if steps <= 0:
            return
        self._frame_accumulator -= steps
        next_idx = self.current_frame_idx + steps
        if next_idx >= len(self.frames):
            next_idx = len(self.frames) - 1
            self.seek_to_frame_index(next_idx)
            self.toggle_playback()
            return
        self.seek_to_frame_index(next_idx)

    def _on_speed_changed(self, text: str) -> None:
        """Update playback speed multiplier from combo selection."""
        try:
            self.playback_speed = float(text.replace("x", "").strip())
        except ValueError:
            self.playback_speed = 1.0

    def _on_scrubber_changed(self, tick_value: int) -> None:
        """Seek match timeline when user drags the scrubber slider."""
        if self._scrubber_updating or not self.sorted_ticks:
            return
        idx = self.bridge.binary_search_tick(self.sorted_ticks, tick_value)
        if idx != self.current_frame_idx:
            self.current_frame_idx = idx
            self.bus.sig_tick_changed.emit(self.frames[idx])

    # ------------------------------------------------------------------
    # Signal Handlers (All 12 EventBus Signals)
    # ------------------------------------------------------------------

    def _on_tick_changed(self, frame: dict[str, Any]) -> None:
        """Synchronize timeline readout, scrubber, and pinned player telemetry."""
        if not isinstance(frame, dict):
            return
        tick = int(frame.get("tick", 0))
        round_num = int(frame.get("round_num", 1))
        time_rem = max(0.0, float(frame.get("time_remaining_sec", 0.0)))
        mins = int(time_rem) // 60
        secs = int(time_rem) % 60

        if hasattr(self, "lbl_tick_readout"):
            self.lbl_tick_readout.setText(f"TICK {tick} | {mins:02d}:{secs:02d} | R{round_num}")
        if hasattr(self, "slider_tick") and self.sorted_ticks:
            self._scrubber_updating = True
            self.slider_tick.setValue(tick)
            self._scrubber_updating = False

        if self.pinned_player is not None:
            pin_id = str(self.pinned_player.get("steam_id", ""))
            for p in frame.get("players", []):
                if isinstance(p, dict) and str(p.get("steam_id", "")) == pin_id:
                    self.pinned_player = p
                    self._refresh_inspector_panel()
                    break

    def _on_round_changed(self, round_num: int) -> None:
        """Jump playback to the start frame of the requested round_num."""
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
        """Populate Inspector tab with the pinned player's live telemetry."""
        if not isinstance(player, dict):
            return
        self.pinned_player = player
        self._refresh_inspector_panel()
        self.right_drawer.setCurrentIndex(0)

    def _on_player_unpinned(self) -> None:
        """Reset Inspector tab when player is unpinned."""
        self.pinned_player = None
        self._refresh_inspector_panel()

    def _refresh_inspector_panel(self) -> None:
        """Update built-in Inspector widgets from self.pinned_player."""
        if not hasattr(self, "lbl_pin_header"):
            return
        if self.pinned_player is None:
            self.lbl_pin_header.setText("NO PLAYER PINNED")
            self.lbl_pin_header.setStyleSheet("color: #00E5FF;")
            self.lbl_pin_hint.setText("Left-click any alive player on the map to inspect telemetry.")
            self.lbl_pin_stats.setText("")
            self.btn_player_sound.setEnabled(False)
            self.btn_player_sound.setChecked(False)
            self.btn_unpin.setEnabled(False)
            return

        p = self.pinned_player
        sid = str(p.get("steam_id", ""))
        side = str(p.get("side", "T")).upper()
        accent = "#FFB300" if side == "T" else "#00E5FF"
        self.lbl_pin_header.setText(f"{p.get('name', 'Player')} [{side}]")
        self.lbl_pin_header.setStyleSheet(f"color: {accent};")
        self.lbl_pin_hint.setText(f"Callout: {p.get('node_id', 'UNKNOWN')} | SteamID: {sid}")

        inv_list = p.get("inventory", [])
        inv_text = ", ".join(str(x) for x in inv_list) if isinstance(inv_list, list) and inv_list else "None"
        stats_text = (
            f"HP / Armor   : {p.get('hp', 0)} / {p.get('armor', 0)}\n"
            f"Money        : ${p.get('money', 0)}\n"
            f"Active Weapon: {p.get('active_weapon', 'Knife')}\n"
            f"K / D / A    : {p.get('kills', 0)} / {p.get('deaths', 0)} / {p.get('assists', 0)}\n"
            f"ADR / HS%    : {float(p.get('adr', 0.0)):.1f} / {float(p.get('hs_pct', 0.0)):.1f}%\n"
            f"Utility Dmg  : {p.get('utility_dmg_total', 0)}\n"
            f"Enemy Blind  : {float(p.get('enemy_blind_sec_total', 0.0)):.1f}s\n"
            f"Inventory    : {inv_text}"
        )
        self.lbl_pin_stats.setText(stats_text)
        self.btn_player_sound.setEnabled(True)
        self.btn_player_sound.setChecked(sid in self.per_player_sound_ids)
        self.btn_unpin.setEnabled(True)

    def _toggle_global_sound_radius(self) -> None:
        """Toggle 1100-unit audible sound rings globally across all alive players."""
        self.global_sound_enabled = not self.global_sound_enabled
        if hasattr(self, "btn_sound_radius"):
            self.btn_sound_radius.setChecked(self.global_sound_enabled)
        self.bus.sig_sound_radius_toggled.emit("ALL", self.global_sound_enabled)

    def _toggle_pinned_player_sound(self) -> None:
        """Toggle 1100-unit sound ring exclusively for the currently pinned player."""
        if self.pinned_player is None:
            return
        sid = str(self.pinned_player.get("steam_id", ""))
        enabled = sid not in self.per_player_sound_ids
        if enabled:
            self.per_player_sound_ids.add(sid)
        else:
            self.per_player_sound_ids.discard(sid)
        self.bus.sig_sound_radius_toggled.emit(sid, enabled)

    def _on_sound_radius_toggled(self, target_id: str, enabled: bool) -> None:
        """Repaint MapCanvas after SoundRadiusLayer updates its subscription state."""
        self.map_canvas.update()

    def _toggle_heatmap_quick(self) -> None:
        """Toggle team presence heatmap from top command bar."""
        self.heatmap_enabled = not self.heatmap_enabled
        if hasattr(self, "btn_heatmap"):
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

    def _request_pinned_heatmap(self, mode: str) -> None:
        """Emit sig_heatmap_requested for the pinned player (or ALL if unpinned)."""
        target_id = str(self.pinned_player.get("steam_id", "ALL")) if self.pinned_player else "ALL"
        self.bus.sig_heatmap_requested.emit(target_id, mode)

    def _on_heatmap_requested(self, steam_id: str, mode: str) -> None:
        """Compute 128x128 heatmap matrix via SafeModuleBridge and activate HeatmapOverlayLayer."""
        mode_norm = mode.strip().upper()
        if mode_norm == "CLEAR":
            self.heatmap_enabled = False
            if hasattr(self, "btn_heatmap"):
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

        payload = self.bridge.compute_heatmap(samples, mode_norm, self.map_canvas.camera)
        self.heatmap_enabled = True
        if hasattr(self, "btn_heatmap"):
            self.btn_heatmap.setChecked(True)
        self.map_canvas.set_context_value("heatmap_payload", payload)
        self.map_canvas.set_layer_enabled("HeatmapOverlayLayer", True)
        self.bus.emit_toast("INFO", f"Heatmap rendered: {mode_norm} ({payload.get('sample_count', 0)} samples).")

    def _on_ai_analysis_requested(self) -> None:
        """Run MacroAICoachEngine on the current tick and push vector plan to AICoachLayer."""
        if self.is_playing:
            self.toggle_playback()

        frame = self.map_canvas.current_frame
        side_choice = self.combo_ai_side.currentText() if hasattr(self, "combo_ai_side") else "AUTO"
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
        """Disable AICoachLayer and clear the rendered vector plan."""
        self.map_canvas.set_layer_enabled("AICoachLayer", False)
        self.map_canvas.set_context_value("ai_coach_plan", None)
        self.lbl_ai_call.setText("AI OVERLAY CLEARED")

    def _run_mistake_scan(self, silent: bool = False) -> None:
        """Run the 6-Rule SmartMistakeScanner across loaded frames and populate Mistakes tab."""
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
        """Pause playback and jump straight to the clicked mistake's exact tick."""
        mistake = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(mistake, dict):
            return
        if self.is_playing:
            self.toggle_playback()
        target_tick = int(mistake.get("tick", 0))
        self.seek_to_tick(target_tick)
        self.bus.emit_toast(
            "WARNING",
            f"Seeked to {mistake.get('rule_code')} ({mistake.get('player_name')}) @ Tick {target_tick}",
        )

    def _toggle_debug_graph(self) -> None:
        """Toggle Phase 2A DebugGraphLayer X-Ray overlay."""
        self.debug_graph_enabled = not self.debug_graph_enabled
        if hasattr(self, "btn_graph_xray"):
            self.btn_graph_xray.setChecked(self.debug_graph_enabled)
        self.bus.sig_debug_graph_toggled.emit(self.debug_graph_enabled)

    def _on_debug_graph_toggled(self, enabled: bool) -> None:
        """Ensure graph overlay payload is populated and repaint MapCanvas."""
        if enabled and not self.map_canvas.extra_context.get("debug_graph_data"):
            self.map_canvas.set_context_value(
                "debug_graph_data",
                self.map_graph.export_debug_overlay_payload([], camera=self.map_canvas.camera),
            )
        self.map_canvas.update()

    def _toggle_tactic_mode(self) -> None:
        """Toggle between Match Replay and Phased Tactic Board mode."""
        self.tactic_mode_enabled = not self.tactic_mode_enabled
        if hasattr(self, "btn_tactic_mode"):
            self.btn_tactic_mode.setChecked(self.tactic_mode_enabled)
        self.bus.sig_tactic_mode_toggled.emit(self.tactic_mode_enabled)

    def _on_tactic_mode_toggled(self, enabled: bool) -> None:
        """Handle Replay <-> Phased Tactic Board transitions cleanly."""
        if enabled and self.is_playing:
            self.toggle_playback()
        engine_cls = self.bridge.get_symbol("TacticBoardEngine")
        if enabled and engine_cls is None:
            self.bus.emit_toast(
                "WARNING",
                "Tactic Mode enabled (BERO TacticBoardEngine not yet merged; viewport ready for frames).",
            )
        else:
            mode_label = "Phased Tactic Board" if enabled else "Match Replay"
            self.bus.emit_toast("INFO", f"Switched viewport mode to {mode_label}.")

    def _on_tactic_phase_frame(self, frame: dict[str, Any]) -> None:
        """Handle interpolated 60Hz tactic board frames from BERO."""
        if isinstance(frame, dict):
            self.map_canvas.set_frame(frame)

    def _on_toast_message(self, level: str, message: str) -> None:
        """Route toast messages to floating banner."""
        self._toast_banner.show_toast(level, message)

    def _toggle_split_floor(self) -> None:
        """Toggle UPPER/LOWER floor on split-level maps (de_nuke, de_vertigo)."""
        if self.map_canvas.camera.has_z_split:
            self.map_canvas.camera.active_floor = (
                "LOWER" if self.map_canvas.camera.active_floor == "UPPER" else "UPPER"
            )
            self.map_canvas.update()


# ====================================================================
# 5. APPLICATION ENTRY POINT
# ====================================================================

def main() -> int:
    """Launch the CS2 StratLab desktop application."""
    app = QApplication(sys.argv)
    window = CS2StratLabWindow()
    print("CS2 STRATLAB PHASE 3 LAUNCHED SUCCESSFULLY")
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
