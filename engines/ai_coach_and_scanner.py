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
                sorted_res = qsort(list(items), key=lambda m: int(m.get("severity", 0)), reverse=True)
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
    """Deterministic 5v5 Macro AI Coach backed by MapGraph BFS, Dijkstra, and A*."""

    def __init__(self, map_graph: MapGraph | None = None) -> None:
        self.map_graph: MapGraph = map_graph if map_graph is not None else MapGraph()
        if not self.map_graph.nodes:
            default_graph_path = Path(__file__).resolve().parent.parent / "config" / "mir_callout_graph.json"
            if default_graph_path.is_file():
                self.map_graph.load_from_json(default_graph_path)

    def analyze_frame(
        self,
        frame: dict[str, Any],
        camera: Any,
        focus_side: str | None = None,
        pinned_player_id: str | None = None,
    ) -> dict[str, Any]:
        """Analyze a live TickFrameDict and produce vector arrows, utility targets, and callouts."""
        resolved_side = self._resolve_focus_side(frame, focus_side, pinned_player_id)
        active_map = str(getattr(camera, "map_name", self.map_graph.map_name)).lower()

        if active_map != self.map_graph.map_name.lower() or not self.map_graph.nodes:
            return self._analyze_geometric_fallback(frame, camera, resolved_side)

        return self._analyze_with_graph(frame, camera, resolved_side)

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

    def _detect_planted_site(self, frame: dict[str, Any]) -> str:
        """Infer whether the planted C4 is on A_SITE or B_SITE."""
        a_node = self.map_graph.nodes.get("A_SITE")
        b_node = self.map_graph.nodes.get("B_SITE")
        if a_node is None or b_node is None:
            return "A_SITE"

        if "bomb_x" in frame and "bomb_y" in frame:
            bx = float(frame["bomb_x"])
            by = float(frame["bomb_y"])
            da = math.hypot(bx - a_node.x, by - a_node.y)
            db = math.hypot(bx - b_node.x, by - b_node.y)
            return "A_SITE" if da <= db else "B_SITE"

        # Infer from C4 carrier position or alive T centroid
        t_xs: list[float] = []
        t_ys: list[float] = []
        for player in frame.get("players", []):
            if not isinstance(player, dict):
                continue
            if player.get("has_c4", False):
                px = float(player.get("x", 0.0))
                py = float(player.get("y", 0.0))
                da = math.hypot(px - a_node.x, py - a_node.y)
                db = math.hypot(px - b_node.x, py - b_node.y)
                return "A_SITE" if da <= db else "B_SITE"
            if player.get("is_alive", True) and str(player.get("side", "")).upper() == "T":
                t_xs.append(float(player.get("x", 0.0)))
                t_ys.append(float(player.get("y", 0.0)))

        if t_xs:
            cx = sum(t_xs) / len(t_xs)
            cy = sum(t_ys) / len(t_ys)
            da = math.hypot(cx - a_node.x, cy - a_node.y)
            db = math.hypot(cx - b_node.x, cy - b_node.y)
            return "A_SITE" if da <= db else "B_SITE"
        return "A_SITE"

    @staticmethod
    def _format_cluster_summary(clusters: list[list[str]]) -> str:
        """Produce a readable tactical cluster summary (e.g. '4-1 Split (Isolated: B_APARTMENTS)')."""
        if not clusters:
            return "No Alive Friendly Units"
        ordered = _sort_clusters_desc(clusters)
        if len(ordered) == 1:
            n = len(ordered[0])
            return f"{n}-Man Stack (Core: {ordered[0][0]})"
        shape = "-".join(str(len(c)) for c in ordered)
        tail = ordered[-1]
        if len(tail) == 1:
            return f"{shape} Split (Isolated: {tail[0]})"
        return f"{shape} Split (Primary: {ordered[0][0]}, Secondary: {ordered[1][0]})"

    def _path_to_arrows(
        self,
        path_nodes: list[str],
        camera: Any,
        label_prefix: str,
        color: str,
        start_step: int,
    ) -> list[dict[str, Any]]:
        """Convert a graph node path into condensed AICoachLayer Bezier arrows."""
        if len(path_nodes) < 2:
            return []

        # Condense long paths to at most 2 crisp macro movement vectors
        segments: list[tuple[str, str]] = []
        if len(path_nodes) <= 3:
            segments.append((path_nodes[0], path_nodes[-1]))
        else:
            mid_idx = len(path_nodes) // 2
            segments.append((path_nodes[0], path_nodes[mid_idx]))
            segments.append((path_nodes[mid_idx], path_nodes[-1]))

        arrows: list[dict[str, Any]] = []
        step = start_step
        for src_id, dst_id in segments:
            src = self.map_graph.nodes[src_id]
            dst = self.map_graph.nodes[dst_id]
            from_px, from_py = _world_to_radar_safe(camera, src.x, src.y)
            to_px, to_py = _world_to_radar_safe(camera, dst.x, dst.y)
            arrows.append(
                {
                    "from_px": round(from_px, 2),
                    "from_py": round(from_py, 2),
                    "to_px": round(to_px, 2),
                    "to_py": round(to_py, 2),
                    "label": f"{label_prefix} -> {dst.display_name}",
                    "color": color,
                    "step": step,
                }
            )
            step += 1
        return arrows

    def _make_utility_target(
        self,
        node_id: str,
        util_type: str,
        label: str,
        camera: Any,
    ) -> dict[str, Any] | None:
        """Build an AICoachLayer utility target anchored at a callout node."""
        node = self.map_graph.nodes.get(node_id)
        if node is None:
            return None
        px, py = _world_to_radar_safe(camera, node.x, node.y)
        color_map = {
            "smoke": "#E2E8F0",
            "flash": "#FFF59D",
            "molotov": "#FF6D00",
        }
        return {
            "px": round(px, 2),
            "py": round(py, 2),
            "type": util_type,
            "label": label,
            "color": color_map.get(util_type, "#00E676"),
        }

    def _analyze_with_graph(
        self,
        frame: dict[str, Any],
        camera: Any,
        focus_side: str,
    ) -> dict[str, Any]:
        """Run full MapGraph BFS + Dijkstra + A* analysis for de_mirage."""
        players = frame.get("players", [])
        friendlies: list[dict[str, Any]] = []
        enemies: list[dict[str, Any]] = []
        friendly_nodes: list[str] = []
        enemy_nodes: list[str] = []

        for player in players:
            if not isinstance(player, dict) or not player.get("is_alive", True):
                continue
            p_side = str(player.get("side", "")).upper()
            nid = self.map_graph.resolve_world_to_node(
                float(player.get("x", 0.0)),
                float(player.get("y", 0.0)),
            )
            if p_side == focus_side:
                friendlies.append(player)
                friendly_nodes.append(nid)
            elif p_side in ("T", "CT"):
                enemies.append(player)
                enemy_nodes.append(nid)

        self.map_graph.update_dynamic_risk_weights(frame, friendly_side=focus_side)
        clusters = _sort_clusters_desc(
            self.map_graph.bfs_connected_clusters(friendly_nodes, max_hop_distance=2)
        )
        cluster_summary = self._format_cluster_summary(clusters)

        bomb_state = str(frame.get("bomb_state", "carried")).lower()
        time_rem = float(frame.get("time_remaining_sec", 60.0))
        active_smokes = sum(
            1 for u in frame.get("active_utilities", [])
            if isinstance(u, dict) and str(u.get("type", "")).lower() == "smoke"
        )
        active_molotovs = sum(
            1 for u in frame.get("active_utilities", [])
            if isinstance(u, dict) and str(u.get("type", "")).lower() == "molotov"
        )

        arrows: list[dict[str, Any]] = []
        utility_targets: list[dict[str, Any]] = []
        recommended_steps: list[str] = []
        highlighted_path: list[str] = []

        if not friendly_nodes:
            debug_data = self.map_graph.export_debug_overlay_payload([], camera=camera)
            return {
                "focus_side": focus_side,
                "tactical_call": f"{focus_side} ELIMINATED - NO ACTIVE PLAY",
                "rationale": f"All {focus_side} players are eliminated on this tick.",
                "cluster_summary": cluster_summary,
                "recommended_steps": ["Review previous engagement in Mistake Scanner."],
                "highlighted_path": [],
                "arrows": [],
                "utility_targets": [],
                "debug_graph_data": debug_data,
            }

        lead_node = clusters[0][0]
        secondary_node = clusters[1][0] if len(clusters) > 1 else friendly_nodes[-1]

        if focus_side == "T":
            if bomb_state == "planted":
                planted_site = self._detect_planted_site(frame)
                site_letter = "A" if planted_site == "A_SITE" else "B"
                anchor_targets = (
                    ["FIREBOX", "PALACE_EXIT", "T_RAMP"]
                    if site_letter == "A"
                    else ["B_BENCH", "B_VAN", "B_APARTMENTS"]
                )
                primary_res = self.map_graph.a_star_path(lead_node, anchor_targets[0], use_risk_weights=True)
                highlighted_path = primary_res["path"]
                arrows.extend(
                    self._path_to_arrows(highlighted_path, camera, "Anchor", "#FFB300", 1)
                )
                if secondary_node != lead_node:
                    sec_res = self.map_graph.a_star_path(secondary_node, anchor_targets[1], use_risk_weights=True)
                    arrows.extend(
                        self._path_to_arrows(sec_res["path"], camera, "Crossfire", "#00E676", len(arrows) + 1)
                    )
                u_node = "TICKET_BOOTH" if site_letter == "A" else "MARKET_WINDOW"
                u_target = self._make_utility_target(u_node, "smoke", f"DELAY {u_node}", camera)
                if u_target:
                    utility_targets.append(u_target)
                m_node = "A_DEFAULT" if site_letter == "A" else "B_SITE"
                m_target = self._make_utility_target(m_node, "molotov", "DENY DEFUSE", camera)
                if m_target:
                    utility_targets.append(m_target)

                tactical_call = f"POST-PLANT CROSSFIRE HOLD ON {site_letter}"
                rationale = (
                    f"{len(friendlies)}v{len(enemies)} post-plant ({time_rem:.1f}s left). "
                    f"Formation: {cluster_summary}. Avoid dry peeking CT retake lanes; "
                    f"play tradeable crossfires around {planted_site} and hold defuse denial utility."
                )
                recommended_steps = [
                    f"1. Lock passive crossfire from {anchor_targets[0]} and {anchor_targets[1]}.",
                    f"2. Drop delay smoke toward {u_node} to isolate CT retake timings.",
                    f"3. Save molotov to deny defuse on {m_node} after bomb tap.",
                ]
            else:
                # Compare risk-weighted Dijkstra cost to A_SITE vs B_SITE across friendly nodes
                cost_a_total = 0.0
                cost_b_total = 0.0
                for fn in friendly_nodes:
                    dists, _ = self.map_graph.dijkstra_shortest_paths(fn, use_risk_weights=True)
                    cost_a_total += dists.get("A_SITE", 99.0)
                    cost_b_total += dists.get("B_SITE", 99.0)
                avg_a = cost_a_total / len(friendly_nodes)
                avg_b = cost_b_total / len(friendly_nodes)

                target_site = "A_SITE" if avg_a <= avg_b else "B_SITE"
                site_letter = "A" if target_site == "A_SITE" else "B"

                primary_res = self.map_graph.a_star_path(lead_node, target_site, use_risk_weights=True)
                highlighted_path = primary_res["path"]

                via_node = highlighted_path[len(highlighted_path) // 2] if len(highlighted_path) >= 3 else lead_node
                tactical_call = (
                    f"{site_letter}-SITE SPLIT VIA {via_node}"
                    if len(clusters) > 1
                    else f"{site_letter}-SITE EXECUTE VIA {via_node}"
                )

                arrows.extend(
                    self._path_to_arrows(highlighted_path, camera, "Main Pack", "#00E676", 1)
                )

                flank_target = "CONNECTOR" if site_letter == "A" else "SHORT_B"
                if secondary_node != lead_node and secondary_node != flank_target:
                    sec_res = self.map_graph.a_star_path(secondary_node, flank_target, use_risk_weights=True)
                    arrows.extend(
                        self._path_to_arrows(sec_res["path"], camera, "Split Pinch", "#FFB300", len(arrows) + 1)
                    )

                if site_letter == "A":
                    for nid, utype, lbl in (
                        ("JUNGLE", "smoke", "SMOKE JUNGLE"),
                        ("TICKET_BOOTH", "smoke", "SMOKE CT"),
                        ("A_SITE", "flash", "POP-FLASH A"),
                    ):
                        t_obj = self._make_utility_target(nid, utype, lbl, camera)
                        if t_obj:
                            utility_targets.append(t_obj)
                    recommended_steps = [
                        f"1. Smoke JUNGLE and TICKET_BOOTH to cut CT rotators ({active_smokes} smokes live).",
                        f"2. Lead pack paths {' -> '.join(highlighted_path)} ({primary_res['base_time_sec']:.1f}s base).",
                        "3. Sync secondary split pinch through CONNECTOR/PALACE to break site anchor crossfires.",
                    ]
                else:
                    for nid, utype, lbl in (
                        ("MARKET_WINDOW", "smoke", "SMOKE WINDOW"),
                        ("MARKET_DOOR", "smoke", "SMOKE DOOR"),
                        ("B_BENCH", "molotov", "MOLLY BENCH"),
                    ):
                        t_obj = self._make_utility_target(nid, utype, lbl, camera)
                        if t_obj:
                            utility_targets.append(t_obj)
                    recommended_steps = [
                        f"1. Smoke MARKET_WINDOW and MARKET_DOOR before B_APARTMENTS exit.",
                        f"2. Molotov B_BENCH and send main pack along {' -> '.join(highlighted_path)}.",
                        "3. Apply SHORT_B pinch pressure to collapse B_SITE anchor angles.",
                    ]

                rationale = (
                    f"{len(friendlies)}v{len(enemies)} ({time_rem:.1f}s left). "
                    f"Dijkstra risk score favors {target_site} (A={avg_a:.1f} vs B={avg_b:.1f}) "
                    f"with {active_molotovs} active molotovs and {active_smokes} smokes. "
                    f"Team geometry: {cluster_summary}."
                )
        else:
            # CT-SIDE COACHING
            if bomb_state == "planted":
                planted_site = self._detect_planted_site(frame)
                site_letter = "A" if planted_site == "A_SITE" else "B"

                retake_routes: list[tuple[str, dict[str, Any]]] = []
                for idx in range(min(3, len(friendly_nodes))):
                    fn = friendly_nodes[idx]
                    res = self.map_graph.a_star_path(fn, planted_site, use_risk_weights=True)
                    if res["path"]:
                        retake_routes.append((str(friendlies[idx].get("name", f"CT{idx + 1}")), res))

                if retake_routes:
                    highlighted_path = retake_routes[0][1]["path"]
                    colors = ("#00E676", "#00E5FF", "#FFB300")
                    step_cursor = 1
                    for r_idx, (pname, res) in enumerate(retake_routes):
                        seg_arrows = self._path_to_arrows(
                            res["path"],
                            camera,
                            pname,
                            colors[r_idx % len(colors)],
                            step_cursor,
                        )
                        arrows.extend(seg_arrows)
                        step_cursor += len(seg_arrows)

                via_lane = (
                    highlighted_path[1]
                    if len(highlighted_path) >= 3
                    else (highlighted_path[0] if highlighted_path else "JUNGLE")
                )
                tactical_call = f"SAFE {via_lane} RETAKE ON {site_letter}"

                flash_node = planted_site
                molly_node = "FIREBOX" if site_letter == "A" else "B_BENCH"
                for nid, utype, lbl in (
                    (flash_node, "flash", f"RETAKE FLASH {site_letter}"),
                    (molly_node, "molotov", f"CLEAR {molly_node}"),
                ):
                    t_obj = self._make_utility_target(nid, utype, lbl, camera)
                    if t_obj:
                        utility_targets.append(t_obj)

                rationale = (
                    f"{len(friendlies)}v{len(enemies)} CT retake on {planted_site} ({time_rem:.1f}s remaining). "
                    f"Risk-weighted A* avoids enemy-held chokepoints and {active_molotovs} active molotovs. "
                    f"CT formation: {cluster_summary}."
                )
                recommended_steps = [
                    f"1. Group CT rotators before swinging {planted_site} via {' -> '.join(highlighted_path)}.",
                    f"2. Clear {molly_node} with incendiary and pop-flash over {planted_site}.",
                    "3. Establish defuse smoke cover while teammates hold trade spacing.",
                ]
            else:
                # Mid-round CT defense / anchor rotation
                enemy_clusters = _sort_clusters_desc(
                    self.map_graph.bfs_connected_clusters(enemy_nodes, max_hop_distance=2)
                )
                threat_node_id = enemy_clusters[0][0] if enemy_clusters else "TOP_MID"
                threat_node = self.map_graph.nodes[threat_node_id]
                a_node = self.map_graph.nodes["A_SITE"]
                b_node = self.map_graph.nodes["B_SITE"]
                da = math.hypot(threat_node.x - a_node.x, threat_node.y - a_node.y)
                db = math.hypot(threat_node.x - b_node.x, threat_node.y - b_node.y)
                defend_site = "A_SITE" if da <= db else "B_SITE"
                site_letter = "A" if defend_site == "A_SITE" else "B"
                anchor_goal = "JUNGLE" if site_letter == "A" else "MARKET_DOOR"

                # Rotate the farthest friendly CT toward anchor_goal
                rotator_idx = 0
                max_dist = -1.0
                goal_node = self.map_graph.nodes[anchor_goal]
                for idx, player in enumerate(friendlies):
                    d = math.hypot(
                        float(player.get("x", 0.0)) - goal_node.x,
                        float(player.get("y", 0.0)) - goal_node.y,
                    )
                    if d > max_dist:
                        max_dist = d
                        rotator_idx = idx

                rot_start = friendly_nodes[rotator_idx]
                rot_res = self.map_graph.a_star_path(rot_start, anchor_goal, use_risk_weights=True)
                highlighted_path = rot_res["path"]
                arrows.extend(
                    self._path_to_arrows(
                        highlighted_path,
                        camera,
                        str(friendlies[rotator_idx].get("name", "Rotator")),
                        "#00E5FF",
                        1,
                    )
                )

                choke_smoke = "T_RAMP" if site_letter == "A" else "B_APARTMENTS"
                choke_molly = "TETRIS" if site_letter == "A" else "B_VAN"
                for nid, utype, lbl in (
                    (choke_smoke, "smoke", f"SMOKE {choke_smoke}"),
                    (choke_molly, "molotov", f"DELAY {choke_molly}"),
                ):
                    t_obj = self._make_utility_target(nid, utype, lbl, camera)
                    if t_obj:
                        utility_targets.append(t_obj)

                tactical_call = f"REINFORCE {site_letter}-SITE VIA {anchor_goal}"
                rationale = (
                    f"Enemy core detected near {threat_node_id} ({len(enemies)} alive T). "
                    f"CT formation: {cluster_summary}. Rotating off-site anchor safely along "
                    f"{' -> '.join(highlighted_path)} ({rot_res['base_time_sec']:.1f}s)."
                )
                recommended_steps = [
                    f"1. Re-smoke {choke_smoke} to stall enemy execute timing.",
                    f"2. Shift rotator via {' -> '.join(highlighted_path)} to reinforce {anchor_goal}.",
                    f"3. Keep flash support ready for crossfire around {defend_site}.",
                ]

        debug_data = self.map_graph.export_debug_overlay_payload(
            highlighted_path=highlighted_path,
            camera=camera,
        )
        return {
            "focus_side": focus_side,
            "tactical_call": tactical_call,
            "rationale": rationale,
            "cluster_summary": cluster_summary,
            "recommended_steps": recommended_steps,
            "highlighted_path": highlighted_path,
            "arrows": arrows,
            "utility_targets": utility_targets,
            "debug_graph_data": debug_data,
        }

    def _analyze_geometric_fallback(
        self,
        frame: dict[str, Any],
        camera: Any,
        focus_side: str,
    ) -> dict[str, Any]:
        """Dynamic geometric waypoint fallback for non-Mirage maps without a callout graph."""
        friendlies = [
            p for p in frame.get("players", [])
            if isinstance(p, dict) and p.get("is_alive", True) and str(p.get("side", "")).upper() == focus_side
        ]
        enemies = [
            p for p in frame.get("players", [])
            if isinstance(p, dict) and p.get("is_alive", True) and str(p.get("side", "")).upper() != focus_side
        ]

        arrows: list[dict[str, Any]] = []
        utility_targets: list[dict[str, Any]] = []
        map_label = str(getattr(camera, "display_name", "Map")).upper()

        if friendlies:
            fx = sum(float(p.get("x", 0.0)) for p in friendlies) / len(friendlies)
            fy = sum(float(p.get("y", 0.0)) for p in friendlies) / len(friendlies)
            f_px, f_py = _world_to_radar_safe(camera, fx, fy)

            if enemies:
                ex = sum(float(p.get("x", 0.0)) for p in enemies) / len(enemies)
                ey = sum(float(p.get("y", 0.0)) for p in enemies) / len(enemies)
                e_px, e_py = _world_to_radar_safe(camera, ex, ey)
            else:
                e_px, e_py = 512.0, 512.0

            # Compute perpendicular flank target away from enemy centroid
            dx = e_px - f_px
            dy = e_py - f_py
            dist = math.hypot(dx, dy)
            if dist > 1.0:
                mid_px = (f_px + e_px) * 0.5
                mid_py = (f_py + e_py) * 0.5
                flank_px = max(96.0, min(928.0, mid_px - (dy / dist) * 110.0))
                flank_py = max(96.0, min(928.0, mid_py + (dx / dist) * 110.0))
            else:
                flank_px, flank_py = 512.0, 512.0

            arrows.append(
                {
                    "from_px": round(f_px, 2),
                    "from_py": round(f_py, 2),
                    "to_px": round(flank_px, 2),
                    "to_py": round(flank_py, 2),
                    "label": f"{focus_side} Tactical Swing",
                    "color": "#00E676" if focus_side == "T" else "#00E5FF",
                    "step": 1,
                }
            )
            utility_targets.append(
                {
                    "px": round((f_px + e_px) * 0.5, 2),
                    "py": round((f_py + e_py) * 0.5, 2),
                    "type": "smoke",
                    "label": "MID-LANE SMOKE",
                    "color": "#E2E8F0",
                }
            )

        return {
            "focus_side": focus_side,
            "tactical_call": f"{map_label} GEOMETRIC {focus_side} FLANK",
            "rationale": (
                f"Dynamic geometric fallback active for {map_label} "
                f"({len(friendlies)}v{len(enemies)}). Recommending off-angle pressure "
                f"with vision denial smoke between team centroids."
            ),
            "cluster_summary": f"{len(friendlies)} Alive {focus_side} Units (Geometric Mode)",
            "recommended_steps": [
                "1. Drop line-of-sight smoke between team centroids.",
                "2. Coordinate trade spacing along the off-angle vector.",
                "3. Maintain crossfire discipline on site entry.",
            ],
            "highlighted_path": [],
            "arrows": arrows,
            "utility_targets": utility_targets,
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

    # Also verify non-Mirage geometric fallback
    class _InfernoCam(_MockCamera):
        map_name = "de_inferno"
        display_name = "Inferno"

    inf_plan = coach.analyze_frame(frame_1, _InfernoCam(), focus_side="T")
    assert len(inf_plan["arrows"]) == 1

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
