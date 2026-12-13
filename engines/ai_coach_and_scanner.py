"""Deterministic 5v5 Macro AI Coach and 6-Rule Smart Mistake Scanner for CS2 StratLab.

Integrates directly with LEAD's Phase 2B MapGraph (core/graph_engine.py) for
dynamic risk-weighted Dijkstra, A* pathfinding, and BFS tactical clustering,
and formats vector plans directly for Phase 2A AICoachLayer and DebugGraphLayer.

Strictly adheres to zero built-in sort/sorted/heapq/deque/bisect/lru_cache rules.
"""

from __future__ import annotations

import math
from pathlib import Path
import sys
from typing import Any

if __package__ is None or __package__ == "":
    _ROOT_DIR = Path(__file__).resolve().parent.parent
    if str(_ROOT_DIR) not in sys.path:
        sys.path.insert(0, str(_ROOT_DIR))

from core.graph_engine import MapGraph


_UTILITY_KEYWORDS: tuple[str, ...] = (
    "smoke",
    "flash",
    "flashbang",
    "molotov",
    "incgrenade",
    "incendiary",
    "hegrenade",
    "decoy",
)

_FALLBACK_A_WORLD: tuple[float, float] = (-540.0, -1820.0)
_FALLBACK_B_WORLD: tuple[float, float] = (-2040.0, 290.0)


def _is_utility_item(item_name: str) -> bool:
    """Return True if an inventory string represents a grenade/utility item."""
    token = item_name.strip().lower()
    if not token:
        return False
    if token == "he" or token == "he grenade":
        return True
    for kw in _UTILITY_KEYWORDS:
        if kw in token:
            return True
    return False


def _count_utility_items(inventory: Any) -> int:
    """Count total utility items held inside a player's inventory list."""
    if not isinstance(inventory, list):
        return 0
    count = 0
    for item in inventory:
        if isinstance(item, str) and _is_utility_item(item):
            count += 1
    return count


def _insertion_sort_mistakes_desc(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Explicit inline insertion sort ordering mistakes descending by severity, then tick."""
    result = list(items)
    for i in range(1, len(result)):
        current = result[i]
        curr_sev = int(current.get("severity", 0))
        curr_tick = int(current.get("tick", 0))
        j = i - 1
        while j >= 0:
            prev_sev = int(result[j].get("severity", 0))
            prev_tick = int(result[j].get("tick", 0))
            should_shift = (prev_sev < curr_sev) or (prev_sev == curr_sev and prev_tick > curr_tick)
            if not should_shift:
                break
            result[j + 1] = result[j]
            j -= 1
        result[j + 1] = current
    return result


def _sort_mistakes_descending(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sort mistake records descending by severity via ZOULLES quick_sort or inline insertion sort."""
    if len(items) <= 1:
        return list(items)
    try:
        from core import ds_library  # type: ignore[import-not-found]
        qsort = getattr(ds_library, "quick_sort", None)
        if callable(qsort):
            try:
                sorted_res = qsort(list(items), key_name="severity", descending=True)
                if isinstance(sorted_res, list) and len(sorted_res) == len(items):
                    return sorted_res
            except TypeError:
                pass
    except ImportError:
        pass
    return _insertion_sort_mistakes_desc(items)


def _sort_clusters_desc(clusters: list[list[str]]) -> list[list[str]]:
    """Order BFS node clusters descending by cluster size using inline insertion sort."""
    ordered = list(clusters)
    for i in range(1, len(ordered)):
        current = ordered[i]
        j = i - 1
        while j >= 0 and len(ordered[j]) < len(current):
            ordered[j + 1] = ordered[j]
            j -= 1
        ordered[j + 1] = current
    return ordered


def _world_to_radar_safe(camera: Any, wx: float, wy: float) -> tuple[float, float]:
    """Convert CS2 world (wx, wy) to 1024x1024 radar pixels via CameraState or Mirage fallback."""
    if camera is not None and hasattr(camera, "world_to_radar"):
        return camera.world_to_radar(wx, wy)
    px = (wx - (-3230.0)) / 5.0
    py = (1713.0 - wy) / 5.0
    return (px, py)


# ====================================================================
# 1. DETERMINISTIC 5v5 MACRO AI COACH ENGINE
# ====================================================================

class MacroAICoachEngine:
    """Reactive all-map 5v5 Macro AI Coach backed by MapGraph BFS, Dijkstra, and A*."""

    def __init__(self, map_graph: MapGraph | None = None) -> None:
        self.map_graph: MapGraph = map_graph if map_graph is not None else MapGraph()
        self._graph_cache: dict[str, MapGraph] = {}
        if self.map_graph.nodes:
            self._graph_cache[self.map_graph.map_name.lower()] = self.map_graph
        else:
            if self.map_graph.load_for_map("de_mirage"):
                self._graph_cache["de_mirage"] = self.map_graph

    def _get_graph_for_map(self, map_name: str) -> MapGraph:
        """Return a loaded MapGraph for any competitive map (cached per map)."""
        key = str(map_name or "de_mirage").strip().lower()
        if self.map_graph.nodes and self.map_graph.map_name.lower() == key:
            self._graph_cache[key] = self.map_graph
            return self.map_graph
        cached = self._graph_cache.get(key)
        if cached is not None and cached.nodes:
            self.map_graph = cached
            return cached
        graph = MapGraph()
        if graph.load_for_map(key):
            self._graph_cache[key] = graph
            self.map_graph = graph
            return graph
        return self.map_graph

    def analyze_frame(
        self,
        frame: dict[str, Any],
        camera: Any,
        focus_side: str | None = None,
        pinned_player_id: str | None = None,
    ) -> dict[str, Any]:
        """Analyze live TickFrameDict and produce state-driven calls, A* arrows, and utility targets."""
        resolved_side = self._resolve_focus_side(frame, focus_side, pinned_player_id)
        active_map = str(getattr(camera, "map_name", self.map_graph.map_name or "de_mirage")).lower()
        graph = self._get_graph_for_map(active_map)
        if not graph.nodes or graph.map_name.lower() != active_map:
            return self._analyze_geometric_fallback(frame, camera, resolved_side)
        return self._analyze_with_graph(graph, frame, camera, resolved_side)

    @staticmethod
    def _resolve_focus_side(
        frame: dict[str, Any],
        focus_side: str | None,
        pinned_player_id: str | None,
    ) -> str:
        """Choose target coaching side ('T' or 'CT')."""
        if isinstance(focus_side, str) and focus_side.strip().upper() in ("T", "CT"):
            return focus_side.strip().upper()
        if pinned_player_id:
            for player in frame.get("players", []):
                if isinstance(player, dict) and str(player.get("steam_id", "")) == pinned_player_id:
                    p_side = str(player.get("side", "")).upper()
                    if p_side in ("T", "CT"):
                        return p_side
        bomb_state = str(frame.get("bomb_state", "carried")).lower()
        return "CT" if bomb_state == "planted" else "T"

    @staticmethod
    def _count_team_utility(players: list[dict[str, Any]]) -> dict[str, int]:
        """Count smokes, flashes, molotovs, and HE grenades currently held by alive players."""
        counts = {"smoke": 0, "flash": 0, "molotov": 0, "he": 0}
        for p in players:
            inv = p.get("inventory", [])
            if not isinstance(inv, list):
                continue
            for item in inv:
                tok = str(item).strip().lower()
                if "smoke" in tok:
                    counts["smoke"] += 1
                elif "flash" in tok:
                    counts["flash"] += 1
                elif "molotov" in tok or "incgrenade" in tok or "incendiary" in tok:
                    counts["molotov"] += 1
                elif tok in ("he", "hegrenade", "he grenade") or "hegrenade" in tok:
                    counts["he"] += 1
        return counts

    @staticmethod
    def _find_site_ids(graph: MapGraph) -> tuple[str, str]:
        """Resolve A_SITE and B_SITE node IDs on any MapGraph."""
        a_id = "A_SITE" if "A_SITE" in graph.nodes else ""
        b_id = "B_SITE" if "B_SITE" in graph.nodes else ""
        for nid, node in graph.nodes.items():
            if not a_id and node.is_bombsite == "A":
                a_id = nid
            elif not b_id and node.is_bombsite == "B":
                b_id = nid
        if not a_id and graph.nodes:
            a_id = next(iter(graph.nodes.keys()))
        if not b_id and graph.nodes:
            b_id = list(graph.nodes.keys())[-1]
        return (a_id, b_id)

    @staticmethod
    def _detect_bomb_node(graph: MapGraph, frame: dict[str, Any], a_id: str, b_id: str) -> tuple[str, str]:
        """Return (nearest_node_id, closest_site_id) for planted or dropped C4."""
        bx = frame.get("bomb_x")
        by = frame.get("bomb_y")
        if bx is not None and by is not None:
            bxf, byf = float(bx), float(by)
            nid = graph.resolve_world_to_node(bxf, byf)
            na, nb = graph.nodes[a_id], graph.nodes[b_id]
            site = a_id if math.hypot(bxf - na.x, byf - na.y) <= math.hypot(bxf - nb.x, byf - nb.y) else b_id
            return (nid, site)

        for p in frame.get("players", []):
            if isinstance(p, dict) and p.get("has_c4", False):
                px, py = float(p.get("x", 0.0)), float(p.get("y", 0.0))
                nid = graph.resolve_world_to_node(px, py)
                na, nb = graph.nodes[a_id], graph.nodes[b_id]
                site = a_id if math.hypot(px - na.x, py - na.y) <= math.hypot(px - nb.x, py - nb.y) else b_id
                return (nid, site)

        t_alive = [
            p for p in frame.get("players", [])
            if isinstance(p, dict) and p.get("is_alive", True) and str(p.get("side", "")).upper() == "T"
        ]
        if t_alive:
            cx = sum(float(p.get("x", 0.0)) for p in t_alive) / len(t_alive)
            cy = sum(float(p.get("y", 0.0)) for p in t_alive) / len(t_alive)
            nid = graph.resolve_world_to_node(cx, cy)
            na, nb = graph.nodes[a_id], graph.nodes[b_id]
            site = a_id if math.hypot(cx - na.x, cy - na.y) <= math.hypot(cx - nb.x, cy - nb.y) else b_id
            return (nid, site)
        return (a_id, a_id)

    @staticmethod
    def _site_neighbors(graph: MapGraph, site_id: str) -> list[str]:
        """Return adjacent node IDs ordered by descending danger/chokepoint priority."""
        edges = graph.adjacency.get(site_id, [])
        scored: list[tuple[float, str]] = []
        seen: set[str] = set()
        for e in edges:
            tid = e.target_id
            if tid in seen or tid == site_id:
                continue
            seen.add(tid)
            sc = e.risk_penalty + (2.0 if e.corridor_type == "chokepoint" else 0.0)
            scored.append((sc, tid))
            j = len(scored) - 1
            while j > 0 and scored[j][0] > scored[j - 1][0]:
                scored[j], scored[j - 1] = scored[j - 1], scored[j]
                j -= 1
        return [nid for _sc, nid in scored]

    @staticmethod
    def _format_cluster_summary(graph: MapGraph, clusters: list[list[str]]) -> str:
        """Produce readable tactical cluster summary using human-friendly callout names."""
        if not clusters:
            return "No Alive Friendly Units"
        ordered = _sort_clusters_desc(clusters)

        def _dn(nid: str) -> str:
            n = graph.nodes.get(nid)
            return n.display_name if n is not None else nid

        if len(ordered) == 1:
            return f"{len(ordered[0])}-Man Stack (Core: {_dn(ordered[0][0])})"
        shape = "-".join(str(len(c)) for c in ordered)
        tail = ordered[-1]
        if len(tail) == 1:
            return f"{shape} Split (Lurk/Anchor: {_dn(tail[0])})"
        return f"{shape} Split ({_dn(ordered[0][0])} + {_dn(ordered[1][0])})"

    @staticmethod
    def _path_to_arrows(
        graph: MapGraph,
        path_nodes: list[str],
        camera: Any,
        label_prefix: str,
        color: str,
        start_step: int,
        origin_world: tuple[float, float] | None = None,
    ) -> list[dict[str, Any]]:
        """Convert graph path into 1-2 crisp Bezier vectors anchored on live player origin."""
        if not path_nodes:
            return []
        if len(path_nodes) == 1:
            dst = graph.nodes[path_nodes[0]]
            if origin_world is None:
                return []
            fx, fy = _world_to_radar_safe(camera, origin_world[0], origin_world[1])
            tx, ty = _world_to_radar_safe(camera, dst.x, dst.y)
            if math.hypot(tx - fx, ty - fy) < 12.0:
                return []
            return [
                {
                    "from_px": round(fx, 2), "from_py": round(fy, 2),
                    "to_px": round(tx, 2), "to_py": round(ty, 2),
                    "label": f"{label_prefix} -> {dst.display_name}",
                    "color": color, "step": start_step,
                }
            ]

        segments: list[tuple[tuple[float, float], str]] = []
        first_origin = origin_world if origin_world is not None else (
            graph.nodes[path_nodes[0]].x, graph.nodes[path_nodes[0]].y
        )
        if len(path_nodes) <= 3:
            segments.append((first_origin, path_nodes[-1]))
        else:
            mid_idx = len(path_nodes) // 2
            mid_node = graph.nodes[path_nodes[mid_idx]]
            segments.append((first_origin, path_nodes[mid_idx]))
            segments.append(((mid_node.x, mid_node.y), path_nodes[-1]))

        arrows: list[dict[str, Any]] = []
        step = start_step
        for (ox, oy), dst_id in segments:
            dst = graph.nodes[dst_id]
            fx, fy = _world_to_radar_safe(camera, ox, oy)
            tx, ty = _world_to_radar_safe(camera, dst.x, dst.y)
            if math.hypot(tx - fx, ty - fy) < 8.0:
                continue
            arrows.append(
                {
                    "from_px": round(fx, 2), "from_py": round(fy, 2),
                    "to_px": round(tx, 2), "to_py": round(ty, 2),
                    "label": f"{label_prefix} -> {dst.display_name}",
                    "color": color, "step": step,
                }
            )
            step += 1
        return arrows

    @staticmethod
    def _make_utility_target(
        graph: MapGraph,
        node_id: str,
        util_type: str,
        label: str,
        camera: Any,
    ) -> dict[str, Any] | None:
        """Build an AICoachLayer utility target anchored at a map callout node."""
        node = graph.nodes.get(node_id)
        if node is None:
            return None
        px, py = _world_to_radar_safe(camera, node.x, node.y)
        color_map = {"smoke": "#E2E8F0", "flash": "#F2D879", "molotov": "#E57A3C"}
        return {
            "px": round(px, 2), "py": round(py, 2),
            "type": util_type, "label": label,
            "color": color_map.get(util_type, "#3BA56B"),
        }

    def _add_gated_utility(
        self,
        graph: MapGraph,
        targets: list[dict[str, Any]],
        avail: dict[str, int],
        node_id: str,
        util_type: str,
        label: str,
        camera: Any,
    ) -> bool:
        """Only recommend utility types that alive teammates actually possess."""
        if avail.get(util_type, 0) <= 0:
            return False
        obj = self._make_utility_target(graph, node_id, util_type, label, camera)
        if obj is None:
            return False
        targets.append(obj)
        avail[util_type] -= 1
        return True

    def _analyze_with_graph(
        self,
        graph: MapGraph,
        frame: dict[str, Any],
        camera: Any,
        focus_side: str,
    ) -> dict[str, Any]:
        """Run multi-branch reactive BFS/Dijkstra/A* tactical analysis on any loaded MapGraph."""
        a_id, b_id = self._find_site_ids(graph)
        a_node, b_node = graph.nodes[a_id], graph.nodes[b_id]

        friendlies: list[dict[str, Any]] = []
        enemies: list[dict[str, Any]] = []
        friendly_nodes: list[str] = []
        friendly_by_node: dict[str, dict[str, Any]] = {}
        enemy_nodes: list[str] = []

        for player in frame.get("players", []):
            if not isinstance(player, dict) or not player.get("is_alive", True):
                continue
            p_side = str(player.get("side", "")).upper()
            wx, wy = float(player.get("x", 0.0)), float(player.get("y", 0.0))
            nid = graph.resolve_world_to_node(wx, wy)
            if p_side == focus_side:
                friendlies.append(player)
                friendly_nodes.append(nid)
                friendly_by_node.setdefault(nid, player)
            elif p_side in ("T", "CT"):
                enemies.append(player)
                enemy_nodes.append(nid)

        graph.update_dynamic_risk_weights(frame, friendly_side=focus_side)
        clusters = _sort_clusters_desc(graph.bfs_connected_clusters(friendly_nodes, max_hop_distance=2))
        cluster_summary = self._format_cluster_summary(graph, clusters)

        f_cnt = len(friendlies)
        e_cnt = len(enemies)
        bomb_state = str(frame.get("bomb_state", "carried")).lower()
        time_rem = float(frame.get("time_remaining_sec", 60.0))
        bomb_rem = float(frame.get("bomb_time_left", time_rem)) if bomb_state == "planted" else time_rem
        avail_util = self._count_team_utility(friendlies)
        total_util = avail_util["smoke"] + avail_util["flash"] + avail_util["molotov"]
        util_budget = dict(avail_util)

        active_smokes = sum(
            1 for u in frame.get("active_utilities", [])
            if isinstance(u, dict) and str(u.get("type", "")).lower() == "smoke"
        )
        active_mollies = sum(
            1 for u in frame.get("active_utilities", [])
            if isinstance(u, dict) and str(u.get("type", "")).lower() == "molotov"
        )

        # Count enemy density near A_SITE vs B_SITE
        e_near_a = 0
        e_near_b = 0
        for ep in enemies:
            ex, ey = float(ep.get("x", 0.0)), float(ep.get("y", 0.0))
            da = math.hypot(ex - a_node.x, ey - a_node.y)
            db = math.hypot(ex - b_node.x, ey - b_node.y)
            if da <= 1350.0 and da <= db:
                e_near_a += 1
            elif db <= 1350.0 and db < da:
                e_near_b += 1

        arrows: list[dict[str, Any]] = []
        utility_targets: list[dict[str, Any]] = []
        recommended_steps: list[str] = []
        highlighted_path: list[str] = []
        map_tag = graph.map_name.replace("de_", "").upper()

        if f_cnt == 0:
            return {
                "focus_side": focus_side,
                "tactical_call": f"{focus_side} ELIMINATED - ROUND OVER",
                "rationale": f"No alive {focus_side} players remain on {map_tag}.",
                "cluster_summary": cluster_summary,
                "recommended_steps": ["Inspect opening duel timing in Mistakes tab."],
                "highlighted_path": [],
                "arrows": [],
                "utility_targets": [],
                "debug_graph_data": graph.export_debug_overlay_payload([], camera=camera),
            }

        def _origin_for(nid: str) -> tuple[float, float]:
            pl = friendly_by_node.get(nid)
            if pl is not None:
                return (float(pl.get("x", 0.0)), float(pl.get("y", 0.0)))
            nd = graph.nodes[nid]
            return (nd.x, nd.y)

        def _dn(nid: str) -> str:
            nd = graph.nodes.get(nid)
            return nd.display_name if nd is not None else nid

        lead_node = clusters[0][0]
        sec_node = clusters[1][0] if len(clusters) > 1 else friendly_nodes[-1]
        t_accent = "#D49B38"
        ct_accent = "#5390D9"
        go_accent = "#3BA56B"

        # ------------------------------------------------------------------
        # BRANCH 1 & 2: BOMB PLANTED (CT RETAKE / SAVE  vs  T POST-PLANT)
        # ------------------------------------------------------------------
        if bomb_state == "planted":
            _bomb_node, planted_site = self._detect_bomb_node(graph, frame, a_id, b_id)
            site_letter = "A" if planted_site == a_id else "B"
            site_chokes = self._site_neighbors(graph, planted_site)

            if focus_side == "CT":
                if bomb_rem < 12.0:
                    res = graph.a_star_path(lead_node, planted_site, use_risk_weights=False)
                    highlighted_path = res["path"]
                    arrows.extend(self._path_to_arrows(graph, highlighted_path, camera, "Sprint Defuse", "#D94B4B", 1, _origin_for(lead_node)))
                    self._add_gated_utility(graph, utility_targets, util_budget, planted_site, "smoke", "SMOKE BOMB", camera)
                    self._add_gated_utility(graph, utility_targets, util_budget, site_chokes[0] if site_chokes else planted_site, "flash", "POP FLASH", camera)
                    tactical_call = f"URGENT STICK DEFUSE / FAST RETAKE ON {site_letter}"
                    rationale = (
                        f"Only {bomb_rem:.1f}s on C4 ({f_cnt}v{e_cnt} on {map_tag}). "
                        f"No time for slow clears; sprint directly via {' -> '.join(_dn(n) for n in highlighted_path)} "
                        f"({res['base_time_sec']:.1f}s) and stick defuse under smoke cover."
                    )
                    recommended_steps = [
                        f"1. Sprint shortest path to {site_letter} Site ({res['base_time_sec']:.1f}s run time).",
                        "2. Drop bomb smoke immediately if available and tap/stick defuse.",
                        "3. Remaining CT holds post-plant swing angles instead of baiting.",
                    ]
                elif f_cnt <= 2 and e_cnt >= f_cnt + 2:
                    escape_goal = "CT_SPAWN" if "CT_SPAWN" in graph.nodes else (b_id if planted_site == a_id else a_id)
                    res = graph.a_star_path(lead_node, escape_goal, use_risk_weights=True)
                    highlighted_path = res["path"]
                    arrows.extend(self._path_to_arrows(graph, highlighted_path, camera, "Save Exit", ct_accent, 1, _origin_for(lead_node)))
                    tactical_call = f"SAVE WEAPONS - LOW RETAKE ODDS ({f_cnt}v{e_cnt})"
                    rationale = (
                        f"Heavily outnumbered {f_cnt}v{e_cnt} retake on {site_letter} ({bomb_rem:.1f}s left, {total_util} team nades). "
                        f"Preserve rifles along low-risk exit {' -> '.join(_dn(n) for n in highlighted_path)} to protect next-round economy."
                    )
                    recommended_steps = [
                        f"1. Disengage silently toward {_dn(escape_goal)} avoiding enemy hunting lanes.",
                        "2. Do not burn remaining utility unless cutting off exit hunters.",
                        "3. Keep rifles alive to stabilize next round economy.",
                    ]
                else:
                    res = graph.a_star_path(lead_node, planted_site, use_risk_weights=True)
                    highlighted_path = res["path"]
                    arrows.extend(self._path_to_arrows(graph, highlighted_path, camera, "Retake Lane 1", ct_accent, 1, _origin_for(lead_node)))
                    if sec_node != lead_node:
                        sec_res = graph.a_star_path(sec_node, planted_site, use_risk_weights=True)
                        arrows.extend(self._path_to_arrows(graph, sec_res["path"], camera, "Pinch Lane 2", go_accent, len(arrows) + 1, _origin_for(sec_node)))
                    if site_chokes:
                        self._add_gated_utility(graph, utility_targets, util_budget, site_chokes[0], "flash", f"FLASH {_dn(site_chokes[0])}", camera)
                        self._add_gated_utility(graph, utility_targets, util_budget, planted_site, "smoke", "DEFUSE SMOKE", camera)
                        if len(site_chokes) > 1:
                            self._add_gated_utility(graph, utility_targets, util_budget, site_chokes[1], "molotov", f"CLEAR {_dn(site_chokes[1])}", camera)
                    tactical_call = f"COORDINATED PINCH RETAKE ON {site_letter}"
                    util_txt = f"{avail_util['smoke']}S/{avail_util['flash']}F/{avail_util['molotov']}M ready" if total_util > 0 else "dry retake (0 nades)"
                    rationale = (
                        f"{f_cnt}v{e_cnt} retake on {map_tag} {site_letter} Site ({bomb_rem:.1f}s left, {util_txt}). "
                        f"Formation: {cluster_summary}. Risk-aware A* routes around enemy angles via {' -> '.join(_dn(n) for n in highlighted_path)}."
                    )
                    recommended_steps = [
                        f"1. Sync contact from {_dn(lead_node)} and {_dn(sec_node)} onto {site_letter} Site.",
                        f"2. Path primary retake through {' -> '.join(_dn(n) for n in highlighted_path)} ({res['base_time_sec']:.1f}s).",
                        "3. Clear deep post-plant cubbies with utility or trade pairs before tapping C4.",
                    ]
            else:
                hold_a = site_chokes[0] if site_chokes else planted_site
                hold_b = site_chokes[1] if len(site_chokes) > 1 else planted_site
                res = graph.a_star_path(lead_node, hold_a, use_risk_weights=True)
                highlighted_path = res["path"]
                arrows.extend(self._path_to_arrows(graph, highlighted_path, camera, "Crossfire 1", t_accent, 1, _origin_for(lead_node)))
                if sec_node != lead_node and hold_b != hold_a:
                    sec_res = graph.a_star_path(sec_node, hold_b, use_risk_weights=True)
                    arrows.extend(self._path_to_arrows(graph, sec_res["path"], camera, "Crossfire 2", go_accent, len(arrows) + 1, _origin_for(sec_node)))
                self._add_gated_utility(graph, utility_targets, util_budget, planted_site, "molotov", "DENY DEFUSE", camera)
                self._add_gated_utility(graph, utility_targets, util_budget, hold_a, "smoke", f"DELAY {_dn(hold_a)}", camera)

                if bomb_rem <= 15.0 or f_cnt <= 2:
                    tactical_call = f"PLAY BOMB TIME - DENY DEFUSE ON {site_letter}"
                    rationale = (
                        f"{f_cnt}v{e_cnt} late post-plant on {map_tag} {site_letter} ({bomb_rem:.1f}s left). "
                        f"Hide until defuse audio cue; burn remaining clock instead of taking dry 1v1 duels."
                    )
                else:
                    tactical_call = f"POST-PLANT CROSSFIRE SETUP ON {site_letter}"
                    rationale = (
                        f"{f_cnt}v{e_cnt} post-plant on {map_tag} {site_letter} ({bomb_rem:.1f}s left, {cluster_summary}). "
                        f"Anchor passive crossfire between {_dn(hold_a)} and {_dn(hold_b)} and save molotov for defuse tap."
                    )
                recommended_steps = [
                    f"1. Hold passive trade angles from {_dn(hold_a)} and {_dn(hold_b)}.",
                    f"2. Delay CT retake chokes ({active_smokes} smokes, {active_mollies} mollies active).",
                    "3. Jiggle/molotov bomb only on confirmed defuse audio.",
                ]

        # ------------------------------------------------------------------
        # BRANCH 3: DROPPED C4
        # ------------------------------------------------------------------
        elif bomb_state == "dropped":
            bomb_node, _ = self._detect_bomb_node(graph, frame, a_id, b_id)
            bomb_label = _dn(bomb_node)
            b_neighbors = self._site_neighbors(graph, bomb_node)
            if focus_side == "CT":
                guard_a = b_neighbors[0] if b_neighbors else bomb_node
                res = graph.a_star_path(lead_node, guard_a, use_risk_weights=True)
                highlighted_path = res["path"]
                arrows.extend(self._path_to_arrows(graph, highlighted_path, camera, "Lock C4", ct_accent, 1, _origin_for(lead_node)))
                if len(b_neighbors) > 1 and sec_node != lead_node:
                    sec_res = graph.a_star_path(sec_node, b_neighbors[1], use_risk_weights=True)
                    arrows.extend(self._path_to_arrows(graph, sec_res["path"], camera, "Crossfire", go_accent, len(arrows) + 1, _origin_for(sec_node)))
                self._add_gated_utility(graph, utility_targets, util_budget, bomb_node, "molotov", "DENY PICKUP", camera)
                tactical_call = f"LOCK DOWN DROPPED C4 AT {bomb_label}"
                rationale = (
                    f"C4 dropped at {bomb_label} on {map_tag} ({f_cnt}v{e_cnt}, {time_rem:.1f}s left). "
                    f"Collapse crossfires onto C4 sightlines and stop over-peeking far sites."
                )
                recommended_steps = [
                    f"1. Collapse CT anchors into crossfire around {bomb_label}.",
                    "2. Hold passive angles on the dropped bomb; force Ts into utility.",
                    "3. Do not chase solo frags away from C4.",
                ]
            else:
                res = graph.a_star_path(lead_node, bomb_node, use_risk_weights=True)
                highlighted_path = res["path"]
                arrows.extend(self._path_to_arrows(graph, highlighted_path, camera, "Recover C4", t_accent, 1, _origin_for(lead_node)))
                self._add_gated_utility(graph, utility_targets, util_budget, bomb_node, "smoke", "COVER C4", camera)
                self._add_gated_utility(graph, utility_targets, util_budget, b_neighbors[0] if b_neighbors else bomb_node, "flash", "CLEAR C4", camera)
                tactical_call = f"RECOVER DROPPED C4 AT {bomb_label}"
                rationale = (
                    f"Bomb down at {bomb_label} ({f_cnt}v{e_cnt}, {time_rem:.1f}s left). "
                    f"Route safe A* recovery along {' -> '.join(_dn(n) for n in highlighted_path)} with trade support."
                )
                recommended_steps = [
                    f"1. Smoke/flash {bomb_label} sightlines before touching C4.",
                    f"2. Send 2-man trade pair via {' -> '.join(_dn(n) for n in highlighted_path)} ({res['base_time_sec']:.1f}s).",
                    "3. Pivot straight to the quieter site once bomb is secured.",
                ]

        # ------------------------------------------------------------------
        # BRANCH 4: LATE-ROUND LOW CLOCK (< 28s, BOMB NOT PLANTED)
        # ------------------------------------------------------------------
        elif time_rem < 28.0:
            cost_a, cost_b = self._site_dijkstra_costs(graph, friendly_nodes, a_id, b_id)
            weak_site = a_id if cost_a <= cost_b else b_id
            weak_letter = "A" if weak_site == a_id else "B"
            if focus_side == "T":
                res = graph.a_star_path(lead_node, weak_site, use_risk_weights=True)
                highlighted_path = res["path"]
                arrows.extend(self._path_to_arrows(graph, highlighted_path, camera, "Fast Hit", "#D94B4B", 1, _origin_for(lead_node)))
                chokes = self._site_neighbors(graph, weak_site)
                if chokes:
                    self._add_gated_utility(graph, utility_targets, util_budget, chokes[0], "flash", "ENTRY FLASH", camera)
                tactical_call = f"URGENT DIRECT HIT ON {weak_letter} ({time_rem:.0f}s LEFT)"
                rationale = (
                    f"Critical clock ({time_rem:.1f}s remaining, {f_cnt}v{e_cnt} on {map_tag}). "
                    f"Zero time for defaults or fakes; commit immediately to {weak_letter} Site via "
                    f"{' -> '.join(_dn(n) for n in highlighted_path)} ({res['base_time_sec']:.1f}s)."
                )
                recommended_steps = [
                    f"1. Sprint directly into {weak_letter} Site with bomb carrier protected.",
                    "2. Pop remaining flashes on entry; skip deep corner lurks.",
                    "3. Plant immediately on first safe default spot.",
                ]
            else:
                def_site = a_id if e_near_a >= e_near_b else b_id
                def_letter = "A" if def_site == a_id else "B"
                res = graph.a_star_path(lead_node, def_site, use_risk_weights=True)
                highlighted_path = res["path"]
                arrows.extend(self._path_to_arrows(graph, highlighted_path, camera, "Hold Site", ct_accent, 1, _origin_for(lead_node)))
                chokes = self._site_neighbors(graph, def_site)
                if chokes:
                    self._add_gated_utility(graph, utility_targets, util_budget, chokes[0], "smoke", f"STALL {_dn(chokes[0])}", camera)
                    self._add_gated_utility(graph, utility_targets, util_budget, chokes[0], "molotov", "BURN ENTRY", camera)
                tactical_call = f"HOLD ANGLES - FORCE LATE EXEC ({time_rem:.0f}s LEFT)"
                rationale = (
                    f"Clock favors CT ({time_rem:.1f}s left, {f_cnt}v{e_cnt} on {map_tag}). "
                    f"Hold site anchors around {def_letter} and stall choke entries with remaining smoke/incendiary."
                )
                recommended_steps = [
                    "1. Zero aggressive dry peeks; let the round timer pressure Ts.",
                    f"2. Drop stall utility on {def_letter} choke on first contact.",
                    "3. Play anti-flash and trade tightly if Ts burst late.",
                ]

        # ------------------------------------------------------------------
        # BRANCH 5: T-SIDE MID-ROUND / EXECUTE
        # ------------------------------------------------------------------
        elif focus_side == "T":
            cost_a, cost_b = self._site_dijkstra_costs(graph, friendly_nodes, a_id, b_id)
            if e_near_a >= 3 and e_near_b <= 1:
                target_site, stacked_mode = b_id, True
            elif e_near_b >= 3 and e_near_a <= 1:
                target_site, stacked_mode = a_id, True
            else:
                target_site = a_id if cost_a <= cost_b else b_id
                stacked_mode = False

            site_letter = "A" if target_site == a_id else "B"
            res = graph.a_star_path(lead_node, target_site, use_risk_weights=True)
            highlighted_path = res["path"]
            via_node = highlighted_path[len(highlighted_path) // 2] if len(highlighted_path) >= 3 else lead_node
            chokes = self._site_neighbors(graph, target_site)

            if f_cnt <= 2 and e_cnt >= 4:
                arrows.extend(self._path_to_arrows(graph, highlighted_path, camera, "Lurk Pick", t_accent, 1, _origin_for(lead_node)))
                self._add_gated_utility(graph, utility_targets, util_budget, via_node, "flash", f"PICK {_dn(via_node)}", camera)
                tactical_call = f"ISOLATED PICK / FAKE PRESSURE TOWARD {site_letter}"
                rationale = (
                    f"Outnumbered {f_cnt}v{e_cnt} on {map_tag} ({time_rem:.1f}s left). "
                    f"Avoid running into stacked site anchors; hunt an isolated opening pick via {_dn(via_node)}."
                )
                recommended_steps = [
                    f"1. Probe {_dn(via_node)} silently to catch an over-aggressive CT.",
                    "2. Fake noise opposite site before committing C4.",
                    "3. Re-evaluate site entry only after equalizing numbers.",
                ]
            elif stacked_mode:
                opp_letter = "A" if site_letter == "B" else "B"
                arrows.extend(self._path_to_arrows(graph, highlighted_path, camera, "Fast Rotate", go_accent, 1, _origin_for(lead_node)))
                if sec_node != lead_node:
                    sec_res = graph.a_star_path(sec_node, target_site, use_risk_weights=True)
                    arrows.extend(self._path_to_arrows(graph, sec_res["path"], camera, "Support", t_accent, len(arrows) + 1, _origin_for(sec_node)))
                if chokes:
                    self._add_gated_utility(graph, utility_targets, util_budget, chokes[0], "smoke", f"CUT {_dn(chokes[0])}", camera)
                    self._add_gated_utility(graph, utility_targets, util_budget, target_site, "flash", f"FLASH {site_letter}", camera)
                tactical_call = f"EXPLOIT WEAK {site_letter} SITE - ROTATE FAST"
                rationale = (
                    f"CTs heavily stacked {opp_letter} ({e_near_a} near A vs {e_near_b} near B on {map_tag}). "
                    f"Pivot immediately to open {site_letter} Site via {' -> '.join(_dn(n) for n in highlighted_path)} ({res['base_time_sec']:.1f}s)."
                )
                recommended_steps = [
                    f"1. Cut noise and rotate pack directly toward weak {site_letter} Site.",
                    f"2. Smoke rotator choke {_dn(chokes[0]) if chokes else site_letter} before CTs arrive.",
                    "3. Entry together to overwhelm the lone anchor.",
                ]
            elif len(clusters) >= 2:
                arrows.extend(self._path_to_arrows(graph, highlighted_path, camera, "Main Pack", go_accent, 1, _origin_for(lead_node)))
                pinch_goal = chokes[1] if len(chokes) > 1 else target_site
                sec_res = graph.a_star_path(sec_node, pinch_goal, use_risk_weights=True)
                arrows.extend(self._path_to_arrows(graph, sec_res["path"], camera, "Split Pinch", t_accent, len(arrows) + 1, _origin_for(sec_node)))
                if chokes:
                    self._add_gated_utility(graph, utility_targets, util_budget, chokes[0], "smoke", f"SMOKE {_dn(chokes[0])}", camera)
                    self._add_gated_utility(graph, utility_targets, util_budget, target_site, "flash", f"FLASH {site_letter}", camera)
                tactical_call = f"{site_letter}-SITE SPLIT EXECUTE VIA {_dn(via_node)}"
                rationale = (
                    f"{f_cnt}v{e_cnt} on {map_tag} ({cluster_summary}). Dijkstra favors {site_letter} "
                    f"(A risk {cost_a:.1f} vs B risk {cost_b:.1f}). Sync primary push with secondary pinch at {_dn(pinch_goal)}."
                )
                recommended_steps = [
                    f"1. Main pack advances {' -> '.join(_dn(n) for n in highlighted_path)} ({res['base_time_sec']:.1f}s).",
                    f"2. Secondary cluster pinches through {_dn(pinch_goal)} to break anchor crossfires.",
                    f"3. Utility status: {avail_util['smoke']}S / {avail_util['flash']}F / {avail_util['molotov']}M held.",
                ]
            else:
                arrows.extend(self._path_to_arrows(graph, highlighted_path, camera, "Site Execute", go_accent, 1, _origin_for(lead_node)))
                if total_util == 0:
                    tactical_call = f"DRY {site_letter}-SITE EXEC - NO UTILITY"
                    rationale = (
                        f"Grouped {cluster_summary} on {map_tag} ({f_cnt}v{e_cnt}) with zero remaining utility. "
                        f"Must trade aggressively on contact via {' -> '.join(_dn(n) for n in highlighted_path)}."
                    )
                    recommended_steps = [
                        f"1. Dry-swing {site_letter} Site in tight 2-man trade pairs (0 team nades).",
                        f"2. Commit along {' -> '.join(_dn(n) for n in highlighted_path)} ({res['base_time_sec']:.1f}s).",
                        "3. Pre-aim primary anchor angles; do not hesitate in the choke.",
                    ]
                else:
                    if chokes:
                        self._add_gated_utility(graph, utility_targets, util_budget, chokes[0], "smoke", f"SMOKE {_dn(chokes[0])}", camera)
                        if len(chokes) > 1:
                            self._add_gated_utility(graph, utility_targets, util_budget, chokes[1], "molotov", f"CLEAR {_dn(chokes[1])}", camera)
                    self._add_gated_utility(graph, utility_targets, util_budget, target_site, "flash", f"POP-FLASH {site_letter}", camera)
                    tactical_call = f"FULL {site_letter}-SITE EXECUTE"
                    rationale = (
                        f"Grouped {cluster_summary} on {map_tag} ({f_cnt}v{e_cnt}) with "
                        f"{avail_util['smoke']}S/{avail_util['flash']}F/{avail_util['molotov']}M ready. "
                        f"Dijkstra favors {site_letter} (A risk {cost_a:.1f} vs B risk {cost_b:.1f})."
                    )
                    recommended_steps = [
                        f"1. Layer smokes/molotovs on {site_letter} chokes before entry.",
                        f"2. Burst site along {' -> '.join(_dn(n) for n in highlighted_path)} ({res['base_time_sec']:.1f}s).",
                        "3. Throw site pop-flash for entry fragger and secure default plant.",
                    ]

        # ------------------------------------------------------------------
        # BRANCH 6: CT-SIDE MID-ROUND / DEFENSE
        # ------------------------------------------------------------------
        else:
            if e_near_a >= 3 or e_near_b >= 3:
                threat_site = a_id if e_near_a >= e_near_b else b_id
                t_letter = "A" if threat_site == a_id else "B"
                t_nd = graph.nodes[threat_site]
                far_nid = friendly_nodes[0]
                far_dist = -1.0
                for fn in friendly_nodes:
                    ox, oy = _origin_for(fn)
                    d = math.hypot(ox - t_nd.x, oy - t_nd.y)
                    if d > far_dist:
                        far_dist = d
                        far_nid = fn
                res = graph.a_star_path(far_nid, threat_site, use_risk_weights=True)
                highlighted_path = res["path"]
                arrows.extend(self._path_to_arrows(graph, highlighted_path, camera, "Early Rotate", ct_accent, 1, _origin_for(far_nid)))
                chokes = self._site_neighbors(graph, threat_site)
                if chokes:
                    self._add_gated_utility(graph, utility_targets, util_budget, chokes[0], "smoke", f"RESMOKE {_dn(chokes[0])}", camera)
                    self._add_gated_utility(graph, utility_targets, util_budget, chokes[0], "molotov", "STALL PUSH", camera)
                tactical_call = f"EARLY ROTATE & REINFORCE {t_letter} SITE"
                rationale = (
                    f"Heavy T stack detected toward {t_letter} on {map_tag} ({e_near_a} near A, {e_near_b} near B). "
                    f"Shift off-site rotator via {' -> '.join(_dn(n) for n in highlighted_path)} ({res['base_time_sec']:.1f}s) "
                    f"while anchor stalls choke."
                )
                recommended_steps = [
                    f"1. Re-smoke/molly {t_letter} entry choke to delay execute.",
                    f"2. Rotate {_dn(far_nid)} anchor safely along {' -> '.join(_dn(n) for n in highlighted_path)}.",
                    "3. Set up double crossfire on site before Ts break out.",
                ]
            elif f_cnt >= e_cnt + 2:
                hold_site = a_id if e_near_a >= e_near_b else b_id
                chokes = self._site_neighbors(graph, hold_site)
                anchor_dst = chokes[0] if chokes else hold_site
                res = graph.a_star_path(lead_node, anchor_dst, use_risk_weights=True)
                highlighted_path = res["path"]
                arrows.extend(self._path_to_arrows(graph, highlighted_path, camera, "Trade Anchor", go_accent, 1, _origin_for(lead_node)))
                tactical_call = f"PLAY SAFE TRADE SETUPS - ZERO SOLO PEEKS ({f_cnt}v{e_cnt})"
                rationale = (
                    f"Commanding {f_cnt}v{e_cnt} CT man advantage on {map_tag} ({time_rem:.1f}s left). "
                    f"Fall back into tradeable site crossfires around {_dn(anchor_dst)}; never give Ts free 1v1s."
                )
                recommended_steps = [
                    "1. Pull forward players back into passive double-angle setups.",
                    f"2. Anchor crossfire around {_dn(anchor_dst)} and maintain 2-man site coverage.",
                    "3. Trade immediately on contact; do not hunt alone.",
                ]
            else:
                ct_a = sum(1 for fp in friendlies if math.hypot(float(fp.get("x", 0.0)) - a_node.x, float(fp.get("y", 0.0)) - a_node.y) <= 1350.0)
                ct_b = sum(1 for fp in friendlies if math.hypot(float(fp.get("x", 0.0)) - b_node.x, float(fp.get("y", 0.0)) - b_node.y) <= 1350.0)
                gap_site = a_id if ct_a <= ct_b else b_id
                gap_letter = "A" if gap_site == a_id else "B"
                res = graph.a_star_path(lead_node, gap_site, use_risk_weights=True)
                highlighted_path = res["path"]
                arrows.extend(self._path_to_arrows(graph, highlighted_path, camera, "Info / Shift", ct_accent, 1, _origin_for(lead_node)))
                chokes = self._site_neighbors(graph, gap_site)
                if chokes:
                    self._add_gated_utility(graph, utility_targets, util_budget, chokes[0], "flash", f"INFO {_dn(chokes[0])}", camera)
                tactical_call = f"DISCIPLINED DEFAULT HOLD - WATCH {gap_letter} GAP"
                rationale = (
                    f"Balanced {f_cnt}v{e_cnt} mid-round on {map_tag} ({cluster_summary}). "
                    f"CT coverage: {ct_a} near A, {ct_b} near B. Keep info utility ready around {gap_letter} "
                    f"without over-committing rotators."
                )
                recommended_steps = [
                    f"1. Maintain disciplined default with focus on lighter {gap_letter} coverage ({ct_a}A / {ct_b}B).",
                    f"2. Use jump-spots or info flash near {_dn(chokes[0]) if chokes else gap_letter} to confirm T presence.",
                    "3. Keep fast rotator centered between sites until C4 is spotted.",
                ]

        return {
            "focus_side": focus_side,
            "tactical_call": tactical_call,
            "rationale": rationale,
            "cluster_summary": cluster_summary,
            "recommended_steps": recommended_steps,
            "highlighted_path": highlighted_path,
            "arrows": arrows,
            "utility_targets": utility_targets,
            "debug_graph_data": graph.export_debug_overlay_payload(highlighted_path=highlighted_path, camera=camera),
        }

    @staticmethod
    def _site_dijkstra_costs(
        graph: MapGraph,
        friendly_nodes: list[str],
        a_id: str,
        b_id: str,
    ) -> tuple[float, float]:
        """Compute average risk-weighted Dijkstra traversal cost to A_SITE and B_SITE."""
        if not friendly_nodes:
            return (0.0, 0.0)
        tot_a = 0.0
        tot_b = 0.0
        for fn in friendly_nodes:
            dists, _ = graph.dijkstra_shortest_paths(fn, use_risk_weights=True)
            tot_a += dists.get(a_id, 99.0)
            tot_b += dists.get(b_id, 99.0)
        n = float(len(friendly_nodes))
        return (tot_a / n, tot_b / n)

    def _analyze_geometric_fallback(
        self,
        frame: dict[str, Any],
        camera: Any,
        focus_side: str,
    ) -> dict[str, Any]:
        """Minimal fallback only for unknown custom maps absent from map_callouts.json."""
        friendlies = [
            p for p in frame.get("players", [])
            if isinstance(p, dict) and p.get("is_alive", True) and str(p.get("side", "")).upper() == focus_side
        ]
        enemies = [
            p for p in frame.get("players", [])
            if isinstance(p, dict) and p.get("is_alive", True) and str(p.get("side", "")).upper() != focus_side
        ]
        arrows: list[dict[str, Any]] = []
        map_label = str(getattr(camera, "display_name", "Custom Map")).upper()
        if friendlies:
            fx = sum(float(p.get("x", 0.0)) for p in friendlies) / len(friendlies)
            fy = sum(float(p.get("y", 0.0)) for p in friendlies) / len(friendlies)
            f_px, f_py = _world_to_radar_safe(camera, fx, fy)
            ex = sum(float(p.get("x", 0.0)) for p in enemies) / len(enemies) if enemies else fx + 400.0
            ey = sum(float(p.get("y", 0.0)) for p in enemies) / len(enemies) if enemies else fy - 400.0
            e_px, e_py = _world_to_radar_safe(camera, ex, ey)
            arrows.append(
                {
                    "from_px": round(f_px, 2), "from_py": round(f_py, 2),
                    "to_px": round((f_px + e_px) * 0.5, 2), "to_py": round((f_py + e_py) * 0.5, 2),
                    "label": f"{focus_side} Advance", "color": "#3BA56B", "step": 1,
                }
            )
        return {
            "focus_side": focus_side,
            "tactical_call": f"{map_label} {focus_side} TRADE ADVANCE ({len(friendlies)}v{len(enemies)})",
            "rationale": f"Custom map without callout graph ({len(friendlies)}v{len(enemies)}).",
            "cluster_summary": f"{len(friendlies)} Alive {focus_side} Units",
            "recommended_steps": ["1. Group into tradeable 2-man pairs.", "2. Contest map control together."],
            "highlighted_path": [],
            "arrows": arrows,
            "utility_targets": [],
            "debug_graph_data": {"nodes": [], "edges": [], "highlighted_path": []},
        }


# ====================================================================
# 2. 6-RULE DETERMINISTIC SMART MISTAKE SCANNER
# ====================================================================

class SmartMistakeScanner:
    """Scans match frames deterministically against 6 tactical mistake rules."""

    ISOLATED_DEATH_RADIUS: float = 950.0
    C4_SOLO_ENTRY_RADIUS: float = 900.0
    DRY_PEEK_UTILITY_RADIUS: float = 800.0
    LATE_ROTATION_TIME_SEC: float = 14.0
    LATE_ROTATION_DIST_UNITS: float = 1900.0

    def scan_match(
        self,
        frames: list[dict[str, Any]],
        map_graph: MapGraph | None = None,
    ) -> list[dict[str, Any]]:
        """Scan all TickFrameDict frames and return severity-sorted unique mistakes."""
        if not frames:
            return []

        mistakes: list[dict[str, Any]] = []
        seen_keys: set[tuple[int, str, str]] = set()

        prev_round: int | None = None
        prev_players_by_id: dict[str, dict[str, Any]] = {}
        last_c4_pos: tuple[float, float] | None = None

        for frame in frames:
            if not isinstance(frame, dict):
                continue

            tick = int(frame.get("tick", 0))
            round_num = int(frame.get("round_num", 1))
            time_rem = float(frame.get("time_remaining_sec", 115.0))
            bomb_state = str(frame.get("bomb_state", "carried")).lower()
            players = frame.get("players", [])
            active_utilities = frame.get("active_utilities", [])
            combat_events = frame.get("combat_events", [])

            if prev_round is not None and round_num != prev_round:
                prev_players_by_id = {}
                last_c4_pos = None
            prev_round = round_num

            players_by_id: dict[str, dict[str, Any]] = {}
            for p in players:
                if not isinstance(p, dict):
                    continue
                sid = str(p.get("steam_id", ""))
                if not sid:
                    continue
                players_by_id[sid] = p
                if p.get("has_c4", False) and p.get("is_alive", True):
                    last_c4_pos = (float(p.get("x", 0.0)), float(p.get("y", 0.0)))

            # Track explicit death events in combat_events on this tick
            death_victim_ids: set[str] = set()
            for evt in combat_events:
                if isinstance(evt, dict) and str(evt.get("type", "")).lower() == "player_death":
                    vid = evt.get("victim_id")
                    if vid:
                        death_victim_ids.add(str(vid))

            # Evaluate per-player transitions and live states
            for sid, player in players_by_id.items():
                prev_p = prev_players_by_id.get(sid)
                p_name = str(player.get("name", sid))
                p_side = str(player.get("side", "T")).upper()
                px = float(player.get("x", 0.0))
                py = float(player.get("y", 0.0))
                curr_alive = bool(player.get("is_alive", True))
                prev_alive = bool(prev_p.get("is_alive", True)) if prev_p is not None else curr_alive

                just_died = (prev_alive and not curr_alive) or (sid in death_victim_ids)

                # RULE 4: TEAM_FLASH_BLUNDER (Severity 70)
                if prev_p is not None:
                    prev_ff = int(prev_p.get("friendly_flashes_total", 0))
                    curr_ff = int(player.get("friendly_flashes_total", 0))
                    if curr_ff > prev_ff:
                        self._record_mistake(
                            mistakes,
                            seen_keys,
                            tick=tick,
                            round_num=round_num,
                            steam_id=sid,
                            player_name=p_name,
                            side=p_side,
                            rule_code="TEAM_FLASH_BLUNDER",
                            severity=70,
                            title="Team Flash Blunder",
                            detail=f"{p_name} flashed a teammate (total team flashes: {curr_ff}).",
                            x=px,
                            y=py,
                        )

                if just_died:
                    alive_teammates = [
                        other for other_id, other in players_by_id.items()
                        if other_id != sid
                        and str(other.get("side", "")).upper() == p_side
                        and bool(other.get("is_alive", True))
                    ]

                    min_mate_dist = math.inf
                    for mate in alive_teammates:
                        d = math.hypot(px - float(mate.get("x", 0.0)), py - float(mate.get("y", 0.0)))
                        if d < min_mate_dist:
                            min_mate_dist = d

                    # Check BFS isolation when MapGraph is available
                    bfs_isolated = False
                    if map_graph is not None and map_graph.nodes and alive_teammates:
                        victim_nid = map_graph.resolve_world_to_node(px, py)
                        mate_nids = [
                            map_graph.resolve_world_to_node(float(m.get("x", 0.0)), float(m.get("y", 0.0)))
                            for m in alive_teammates
                        ]
                        clusters = map_graph.bfs_connected_clusters([victim_nid] + mate_nids, max_hop_distance=2)
                        for cl in clusters:
                            if victim_nid in cl and len(cl) == 1:
                                bfs_isolated = True
                                break

                    # RULE 1: UNTRADED_ISOLATED_DEATH (Severity 90)
                    if alive_teammates and (min_mate_dist > self.ISOLATED_DEATH_RADIUS or bfs_isolated):
                        self._record_mistake(
                            mistakes,
                            seen_keys,
                            tick=tick,
                            round_num=round_num,
                            steam_id=sid,
                            player_name=p_name,
                            side=p_side,
                            rule_code="UNTRADED_ISOLATED_DEATH",
                            severity=90,
                            title="Untraded Isolated Death",
                            detail=(
                                f"{p_name} died with nearest alive teammate {min_mate_dist:.0f}u away "
                                f"(threshold {self.ISOLATED_DEATH_RADIUS:.0f}u)."
                            ),
                            x=px,
                            y=py,
                        )

                    # RULE 2: BOMB_CARRIER_SOLO_ENTRY (Severity 95)
                    carried_c4 = bool(player.get("has_c4", False)) or (
                        prev_p is not None and bool(prev_p.get("has_c4", False))
                    )
                    if carried_c4 and min_mate_dist > self.C4_SOLO_ENTRY_RADIUS:
                        dist_text = f"{min_mate_dist:.0f}u" if math.isfinite(min_mate_dist) else "no alive support"
                        self._record_mistake(
                            mistakes,
                            seen_keys,
                            tick=tick,
                            round_num=round_num,
                            steam_id=sid,
                            player_name=p_name,
                            side=p_side,
                            rule_code="BOMB_CARRIER_SOLO_ENTRY",
                            severity=95,
                            title="Bomb Carrier Solo Entry",
                            detail=f"C4 carrier {p_name} died isolated ({dist_text} from nearest teammate).",
                            x=px,
                            y=py,
                        )

                    # RULE 3: WASTED_UTILITY_ON_DEATH (Severity 75)
                    curr_util_cnt = _count_utility_items(player.get("inventory", []))
                    prev_util_cnt = _count_utility_items(prev_p.get("inventory", [])) if prev_p is not None else 0
                    held_util = curr_util_cnt if curr_util_cnt >= prev_util_cnt else prev_util_cnt
                    if held_util >= 2:
                        self._record_mistake(
                            mistakes,
                            seen_keys,
                            tick=tick,
                            round_num=round_num,
                            steam_id=sid,
                            player_name=p_name,
                            side=p_side,
                            rule_code="WASTED_UTILITY_ON_DEATH",
                            severity=75,
                            title="Wasted Utility on Death",
                            detail=f"{p_name} died holding {held_util} unused grenades in inventory.",
                            x=px,
                            y=py,
                        )

                    # RULE 5: DRY_PEEK_WITHOUT_UTILITY (Severity 65)
                    has_friendly_cover = False
                    for util in active_utilities:
                        if not isinstance(util, dict):
                            continue
                        u_type = str(util.get("type", "")).lower()
                        if u_type not in ("smoke", "flash"):
                            continue
                        thrower_id = str(util.get("thrower_id", ""))
                        thrower = players_by_id.get(thrower_id)
                        if thrower is not None and str(thrower.get("side", "")).upper() != p_side:
                            continue
                        u_dist = math.hypot(px - float(util.get("x", 0.0)), py - float(util.get("y", 0.0)))
                        if u_dist <= self.DRY_PEEK_UTILITY_RADIUS:
                            has_friendly_cover = True
                            break

                    if not has_friendly_cover:
                        self._record_mistake(
                            mistakes,
                            seen_keys,
                            tick=tick,
                            round_num=round_num,
                            steam_id=sid,
                            player_name=p_name,
                            side=p_side,
                            rule_code="DRY_PEEK_WITHOUT_UTILITY",
                            severity=65,
                            title="Dry Peek Without Utility",
                            detail=(
                                f"{p_name} died in combat with zero friendly smokes or flashes "
                                f"within {self.DRY_PEEK_UTILITY_RADIUS:.0f}u."
                            ),
                            x=px,
                            y=py,
                        )

            # RULE 6: LATE_SITE_ROTATION (Severity 80)
            if bomb_state == "planted" and time_rem < self.LATE_ROTATION_TIME_SEC:
                bomb_x, bomb_y = self._resolve_bomb_world_pos(frame, players_by_id, last_c4_pos, map_graph)
                for sid, player in players_by_id.items():
                    if not bool(player.get("is_alive", True)):
                        continue
                    if str(player.get("side", "")).upper() != "CT":
                        continue
                    px = float(player.get("x", 0.0))
                    py = float(player.get("y", 0.0))
                    dist_to_bomb = math.hypot(px - bomb_x, py - bomb_y)
                    if dist_to_bomb > self.LATE_ROTATION_DIST_UNITS:
                        p_name = str(player.get("name", sid))
                        self._record_mistake(
                            mistakes,
                            seen_keys,
                            tick=tick,
                            round_num=round_num,
                            steam_id=sid,
                            player_name=p_name,
                            side="CT",
                            rule_code="LATE_SITE_ROTATION",
                            severity=80,
                            title="Late Site Rotation",
                            detail=(
                                f"CT {p_name} stayed {dist_to_bomb:.0f}u from planted C4 with "
                                f"only {time_rem:.1f}s remaining."
                            ),
                            x=px,
                            y=py,
                        )

            # Snapshot shallow copies of current players for next tick delta comparison
            prev_players_by_id = {sid: dict(p) for sid, p in players_by_id.items()}

        return _sort_mistakes_descending(mistakes)

    @staticmethod
    def _resolve_bomb_world_pos(
        frame: dict[str, Any],
        players_by_id: dict[str, dict[str, Any]],
        last_c4_pos: tuple[float, float] | None,
        map_graph: MapGraph | None,
    ) -> tuple[float, float]:
        """Resolve approximate planted C4 world coordinates."""
        if "bomb_x" in frame and "bomb_y" in frame:
            return (float(frame["bomb_x"]), float(frame["bomb_y"]))
        if last_c4_pos is not None:
            return last_c4_pos

        a_pos = _FALLBACK_A_WORLD
        b_pos = _FALLBACK_B_WORLD
        if map_graph is not None:
            if "A_SITE" in map_graph.nodes:
                a_pos = (map_graph.nodes["A_SITE"].x, map_graph.nodes["A_SITE"].y)
            if "B_SITE" in map_graph.nodes:
                b_pos = (map_graph.nodes["B_SITE"].x, map_graph.nodes["B_SITE"].y)

        t_alive = [
            p for p in players_by_id.values()
            if bool(p.get("is_alive", True)) and str(p.get("side", "")).upper() == "T"
        ]
        if t_alive:
            cx = sum(float(p.get("x", 0.0)) for p in t_alive) / len(t_alive)
            cy = sum(float(p.get("y", 0.0)) for p in t_alive) / len(t_alive)
            da = math.hypot(cx - a_pos[0], cy - a_pos[1])
            db = math.hypot(cx - b_pos[0], cy - b_pos[1])
            return a_pos if da <= db else b_pos
        return a_pos

    @staticmethod
    def _record_mistake(
        mistakes: list[dict[str, Any]],
        seen_keys: set[tuple[int, str, str]],
        *,
        tick: int,
        round_num: int,
        steam_id: str,
        player_name: str,
        side: str,
        rule_code: str,
        severity: int,
        title: str,
        detail: str,
        x: float,
        y: float,
    ) -> None:
        """Append a deduplicated mistake record keyed by (round_num, steam_id, rule_code)."""
        key = (round_num, steam_id, rule_code)
        if key in seen_keys:
            return
        seen_keys.add(key)
        mistakes.append(
            {
                "tick": tick,
                "round_num": round_num,
                "steam_id": steam_id,
                "player_name": player_name,
                "side": side,
                "rule_code": rule_code,
                "severity": severity,
                "title": title,
                "detail": detail,
                "x": round(x, 2),
                "y": round(y, 2),
            }
        )


# ====================================================================
# STANDALONE SELF-TEST
# ====================================================================

if __name__ == "__main__":
    class _MockCamera:
        map_name: str = "de_mirage"
        display_name: str = "Mirage"

        @staticmethod
        def world_to_radar(wx: float, wy: float) -> tuple[float, float]:
            return ((wx + 3230.0) / 5.0, (1713.0 - wy) / 5.0)

    graph = MapGraph()
    graph.load_from_json(Path(__file__).resolve().parent.parent / "config" / "mir_callout_graph.json")
    coach = MacroAICoachEngine(map_graph=graph)
    scanner = SmartMistakeScanner()
    cam = _MockCamera()

    # Frame 1: Pre-death setup with 4 Ts near A, isolated C4 carrier at B_APARTMENTS
    frame_1: dict[str, Any] = {
        "tick": 12000,
        "round_num": 16,
        "time_remaining_sec": 62.0,
        "bomb_state": "carried",
        "t_score": 7,
        "ct_score": 8,
        "players": [
            {
                "steam_id": "t1", "name": "karrigan", "side": "T",
                "x": -980.0, "y": 560.0, "z": -80.0, "is_alive": True, "has_c4": True,
                "inventory": ["AK-47", "smoke", "flashbang", "molotov"], "friendly_flashes_total": 0,
            },
            {
                "steam_id": "t2", "name": "ropz", "side": "T",
                "x": 165.0, "y": -1420.0, "z": -160.0, "is_alive": True, "has_c4": False,
                "inventory": ["AK-47", "smoke"], "friendly_flashes_total": 0,
            },
            {
                "steam_id": "t3", "name": "rain", "side": "T",
                "x": -190.0, "y": -1620.0, "z": -160.0, "is_alive": True, "has_c4": False,
                "inventory": ["AK-47"], "friendly_flashes_total": 0,
            },
            {
                "steam_id": "ct1", "name": "b1t", "side": "CT",
                "x": -1290.0, "y": -2050.0, "z": -168.0, "is_alive": True, "has_c4": False,
                "inventory": ["M4A1-S", "smoke"], "friendly_flashes_total": 0,
            },
            {
                "steam_id": "ct2", "name": "jL", "side": "CT",
                "x": -2040.0, "y": 290.0, "z": -168.0, "is_alive": True, "has_c4": False,
                "inventory": ["M4A1-S"], "friendly_flashes_total": 0,
            },
        ],
        "active_utilities": [
            {"id": "m1", "type": "molotov", "thrower_id": "ct1", "x": -760.0, "y": -1420.0, "state": "detonated"},
        ],
        "combat_events": [],
    }

    # Frame 2: t1 (C4 carrier with 3 grenades) dies isolated dry-peeking at B_APARTMENTS;
    # t2 team-flashes a teammate; bomb later planted on A with ct2 stuck on B_SITE (<14s left)
    frame_2: dict[str, Any] = {
        "tick": 12064,
        "round_num": 16,
        "time_remaining_sec": 12.5,
        "bomb_state": "planted",
        "bomb_x": -540.0,
        "bomb_y": -1820.0,
        "t_score": 7,
        "ct_score": 8,
        "players": [
            {
                "steam_id": "t1", "name": "karrigan", "side": "T",
                "x": -980.0, "y": 560.0, "z": -80.0, "is_alive": False, "has_c4": True,
                "inventory": ["AK-47", "smoke", "flashbang", "molotov"], "friendly_flashes_total": 0,
            },
            {
                "steam_id": "t2", "name": "ropz", "side": "T",
                "x": -540.0, "y": -1820.0, "z": -160.0, "is_alive": True, "has_c4": False,
                "inventory": ["AK-47"], "friendly_flashes_total": 1,
            },
            {
                "steam_id": "t3", "name": "rain", "side": "T",
                "x": -460.0, "y": -1460.0, "z": -160.0, "is_alive": True, "has_c4": False,
                "inventory": ["AK-47"], "friendly_flashes_total": 0,
            },
            {
                "steam_id": "ct1", "name": "b1t", "side": "CT",
                "x": -1760.0, "y": -1880.0, "z": -168.0, "is_alive": True, "has_c4": False,
                "inventory": ["M4A1-S", "smoke"], "friendly_flashes_total": 0,
            },
            {
                "steam_id": "ct2", "name": "jL", "side": "CT",
                "x": -2040.0, "y": 290.0, "z": -168.0, "is_alive": True, "has_c4": False,
                "inventory": ["M4A1-S"], "friendly_flashes_total": 0,
            },
        ],
        "active_utilities": [
            {"id": "m1", "type": "molotov", "thrower_id": "t2", "x": -760.0, "y": -1420.0, "state": "detonated"},
        ],
        "combat_events": [
            {
                "type": "player_death",
                "attacker_id": "ct2",
                "victim_id": "t1",
                "x1": -2040.0, "y1": 290.0, "x2": -980.0, "y2": 560.0,
                "weapon": "M4A1-S", "headshot": True, "dmg": 100,
            }
        ],
    }

    t_plan = coach.analyze_frame(frame_1, cam, focus_side="T")
    ct_plan = coach.analyze_frame(frame_2, cam, focus_side="CT")
    assert len(t_plan["arrows"]) >= 1, "Expected T-side tactical arrows"
    assert len(t_plan["highlighted_path"]) >= 2, "Expected valid A* path for T-side"
    assert len(ct_plan["arrows"]) >= 1, "Expected CT-side retake arrows"
    assert len(ct_plan["highlighted_path"]) >= 2, "Expected valid A* retake path for CT-side"

    # Verify non-Mirage maps also use full MapGraph A* coaching
    class _InfernoCam(_MockCamera):
        map_name = "de_inferno"
        display_name = "Inferno"

    inf_plan = coach.analyze_frame(frame_1, _InfernoCam(), focus_side="T")
    assert len(inf_plan["arrows"]) >= 1 and len(inf_plan["highlighted_path"]) >= 2

    detected = scanner.scan_match([frame_1, frame_2], map_graph=graph)
    rule_codes = {m["rule_code"] for m in detected}
    expected_rules = {
        "UNTRADED_ISOLATED_DEATH",
        "BOMB_CARRIER_SOLO_ENTRY",
        "WASTED_UTILITY_ON_DEATH",
        "TEAM_FLASH_BLUNDER",
        "DRY_PEEK_WITHOUT_UTILITY",
        "LATE_SITE_ROTATION",
    }
    assert rule_codes == expected_rules, f"Missing rules: {expected_rules - rule_codes}"
    for i in range(len(detected) - 1):
        assert detected[i]["severity"] >= detected[i + 1]["severity"], "Mistakes not sorted descending"

    print(f"[AI COACH T ] {t_plan['tactical_call']} | {t_plan['cluster_summary']}")
    print(f"[AI COACH CT] {ct_plan['tactical_call']} | Path: {ct_plan['highlighted_path']}")
    print(f"[SCANNER    ] Detected {len(detected)} rules: {[m['rule_code'] for m in detected]}")
    print("LEAD PHASE 3 AI COACH & SCANNER VERIFIED SUCCESSFULLY")
