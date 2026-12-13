"""From-scratch weighted tactical callout graph and pathfinding engine for CS2 StratLab.

Implements custom data structures without Python built-ins (no heapq, deque,
list.sort, or sorted):
- CustomFIFOQueue (singly linked node queue) for BFS tactical clustering.
- CustomMinPriorityQueue (binary min-heap with explicit parent/child math) for
  Dijkstra and A* shortest-path search.
- MapGraph with dynamic enemy/molotov/smoke risk weights and DebugGraphLayer export.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
from typing import Any


_KNIFE_SPEED_UNITS_PER_SEC: float = 250.0
_ENEMY_NODE_PENALTY: float = 12.0
_ADJACENT_CHOKEPOINT_PENALTY: float = 4.5
_MOLOTOV_PENALTY: float = 35.0
_MOLOTOV_RANGE_UNITS: float = 220.0
_SMOKE_PENALTY: float = 3.5
_SMOKE_RANGE_UNITS: float = 180.0


# ====================================================================
# CUSTOM FROM-SCRATCH DATA STRUCTURES
# ====================================================================

class _QueueNode:
    """Singly linked list node for CustomFIFOQueue."""

    __slots__ = ("value", "next")

    def __init__(self, value: Any) -> None:
        self.value: Any = value
        self.next: _QueueNode | None = None


class CustomFIFOQueue:
    """O(1) singly linked FIFO queue built from scratch for BFS."""

    def __init__(self) -> None:
        self._head: _QueueNode | None = None
        self._tail: _QueueNode | None = None
        self._count: int = 0

    def enqueue(self, item: Any) -> None:
        """Append an item to the rear of the queue in O(1) time."""
        node = _QueueNode(item)
        if self._tail is None:
            self._head = node
            self._tail = node
        else:
            self._tail.next = node
            self._tail = node
        self._count += 1

    def dequeue(self) -> Any:
        """Remove and return the front item in O(1) time."""
        if self._head is None:
            raise IndexError("Cannot dequeue from an empty CustomFIFOQueue")
        node = self._head
        self._head = node.next
        if self._head is None:
            self._tail = None
        self._count -= 1
        return node.value

    def is_empty(self) -> bool:
        """Return True if the queue contains no elements."""
        return self._count == 0

    def size(self) -> int:
        """Return the number of items currently stored in the queue."""
        return self._count


class CustomMinPriorityQueue:
    """Array-backed binary min-heap built from scratch with tie-breaker counters."""

    def __init__(self) -> None:
        self._heap: list[list[Any]] = []
        self._counter: int = 0

    @staticmethod
    def _less_than(entry_a: list[Any], entry_b: list[Any]) -> bool:
        """Compare two heap entries [priority, tie_breaker, item] strictly."""
        if entry_a[0] != entry_b[0]:
            return entry_a[0] < entry_b[0]
        return entry_a[1] < entry_b[1]

    def _sift_up(self, index: int) -> None:
        """Restore min-heap invariant upward from index."""
        while index > 0:
            parent = (index - 1) // 2
            if self._less_than(self._heap[index], self._heap[parent]):
                self._heap[index], self._heap[parent] = self._heap[parent], self._heap[index]
                index = parent
            else:
                break

    def _sift_down(self, index: int) -> None:
        """Restore min-heap invariant downward from index."""
        n = len(self._heap)
        while True:
            left = 2 * index + 1
            right = 2 * index + 2
            smallest = index

            if left < n and self._less_than(self._heap[left], self._heap[smallest]):
                smallest = left
            if right < n and self._less_than(self._heap[right], self._heap[smallest]):
                smallest = right

            if smallest != index:
                self._heap[index], self._heap[smallest] = self._heap[smallest], self._heap[index]
                index = smallest
            else:
                break

    def push(self, priority: float, item: Any) -> None:
        """Insert (priority, item) into the binary min-heap in O(log n) time."""
        self._counter += 1
        self._heap.append([float(priority), self._counter, item])
        self._sift_up(len(self._heap) - 1)

    def pop(self) -> tuple[float, Any]:
        """Remove and return the (priority, item) with minimum priority in O(log n) time."""
        if not self._heap:
            raise IndexError("Cannot pop from an empty CustomMinPriorityQueue")
        top = self._heap[0]
        last = self._heap.pop()
        if self._heap:
            self._heap[0] = last
            self._sift_down(0)
        return (float(top[0]), top[2])

    def is_empty(self) -> bool:
        """Return True when the priority queue is empty."""
        return len(self._heap) == 0

    def size(self) -> int:
        """Return the number of entries in the priority queue."""
        return len(self._heap)


# ====================================================================
# GRAPH MODELS & NAVIGATION ENGINE
# ====================================================================

@dataclass
class GraphNode:
    """Tactical map callout vertex in CS2 world coordinates."""

    node_id: str
    display_name: str
    x: float
    y: float
    zone_group: str
    is_bombsite: str | None = None
    radius_units: float = 180.0
    dynamic_danger: float = 0.0


@dataclass
class GraphEdge:
    """Weighted tactical corridor edge between two map callouts."""

    source_id: str
    target_id: str
    base_time_sec: float
    corridor_type: str = "open"
    risk_penalty: float = 0.0
    is_smoked: bool = False
    is_mollied: bool = False

    @property
    def effective_cost(self) -> float:
        """Return total traversal cost combining base knife time and dynamic risk."""
        total = self.base_time_sec + self.risk_penalty
        return total if total >= 0.1 else 0.1


class MapGraph:
    """Adjacency-list tactical graph with dynamic risk updates, BFS, Dijkstra, and A*."""

    def __init__(self) -> None:
        self.map_name: str = "de_mirage"
        self.nodes: dict[str, GraphNode] = {}
        self.adjacency: dict[str, list[GraphEdge]] = {}

    def add_node(self, node: GraphNode) -> None:
        """Register a GraphNode and initialize its adjacency list."""
        self.nodes[node.node_id] = node
        if node.node_id not in self.adjacency:
            self.adjacency[node.node_id] = []

    def add_edge(
        self,
        source_id: str,
        target_id: str,
        base_time_sec: float,
        corridor_type: str = "open",
        bidirectional: bool = True,
    ) -> None:
        """Add a directed or bidirectional weighted corridor edge."""
        if source_id not in self.nodes or target_id not in self.nodes:
            raise KeyError(f"Both endpoints must exist in graph: {source_id} -> {target_id}")

        self.adjacency[source_id].append(
            GraphEdge(
                source_id=source_id,
                target_id=target_id,
                base_time_sec=float(base_time_sec),
                corridor_type=str(corridor_type),
            )
        )
        if bidirectional:
            self.adjacency[target_id].append(
                GraphEdge(
                    source_id=target_id,
                    target_id=source_id,
                    base_time_sec=float(base_time_sec),
                    corridor_type=str(corridor_type),
                )
            )

    def load_from_json(self, json_path: str | Path) -> None:
        """Load callout nodes and bidirectional edges from a JSON graph definition."""
        path = Path(json_path)
        with path.open("r", encoding="utf-8") as handle:
            raw = json.load(handle)

        self.nodes.clear()
        self.adjacency.clear()
        self.map_name = str(raw.get("map_name", "de_mirage"))

        for n_raw in raw.get("nodes", []):
            node = GraphNode(
                node_id=str(n_raw["node_id"]),
                display_name=str(n_raw.get("display_name", n_raw["node_id"])),
                x=float(n_raw["x"]),
                y=float(n_raw["y"]),
                zone_group=str(n_raw.get("zone_group", "MID")),
                is_bombsite=n_raw.get("is_bombsite"),
                radius_units=float(n_raw.get("radius_units", 180.0)),
            )
            self.add_node(node)

        for e_raw in raw.get("edges", []):
            self.add_edge(
                source_id=str(e_raw["source"]),
                target_id=str(e_raw["target"]),
                base_time_sec=float(e_raw["base_time_sec"]),
                corridor_type=str(e_raw.get("corridor_type", "open")),
                bidirectional=bool(e_raw.get("bidirectional", True)),
            )

    def load_for_map(self, map_name: str, config_dir: str | Path | None = None) -> bool:
        """Load MapGraph for any competitive CS2 map (Mirage full graph or map_callouts.json)."""
        from core.paths import resource_path

        key = str(map_name or "de_mirage").strip().lower()
        cfg_dir = Path(config_dir) if config_dir is not None else resource_path("config")

        if key == "de_mirage":
            mir_path = cfg_dir / "mir_callout_graph.json"
            if mir_path.is_file():
                self.load_from_json(mir_path)
                return True

        callouts_path = cfg_dir / "map_callouts.json"
        if not callouts_path.is_file():
            return False

        with callouts_path.open("r", encoding="utf-8") as handle:
            all_maps = json.load(handle)

        entry = all_maps.get(key)
        if not isinstance(entry, dict) or not entry.get("callouts"):
            return False

        self.nodes.clear()
        self.adjacency.clear()
        self.map_name = key

        role_to_zone = {
            "site": "SITE",
            "mid": "MID",
            "spawn": "SPAWN",
            "choke": "CHOKE",
        }

        for raw_c in entry.get("callouts", []):
            if not isinstance(raw_c, dict):
                continue
            nid = str(raw_c.get("id") or raw_c.get("name", "")).strip().upper().replace(" ", "_")
            if not nid:
                continue
            role = str(raw_c.get("role", "choke")).lower()
            is_site: str | None = None
            if nid == "A_SITE" or (role == "site" and nid.startswith("A")):
                is_site = "A"
            elif nid == "B_SITE" or (role == "site" and nid.startswith("B")):
                is_site = "B"
            self.add_node(
                GraphNode(
                    node_id=nid,
                    display_name=str(raw_c.get("name", nid)),
                    x=float(raw_c.get("x", 0.0)),
                    y=float(raw_c.get("y", 0.0)),
                    zone_group=role_to_zone.get(role, "MID"),
                    is_bombsite=is_site,
                    radius_units=200.0,
                )
            )

        raw_edges = entry.get("edges", [])
        added_pairs: set[tuple[str, str]] = set()
        if isinstance(raw_edges, list) and raw_edges:
            for pair in raw_edges:
                if not isinstance(pair, (list, tuple)) or len(pair) < 2:
                    continue
                u, v = str(pair[0]), str(pair[1])
                if u not in self.nodes or v not in self.nodes or u == v:
                    continue
                canon = (u, v) if u < v else (v, u)
                if canon in added_pairs:
                    continue
                added_pairs.add(canon)
                nu, nv = self.nodes[u], self.nodes[v]
                dist = math.hypot(nu.x - nv.x, nu.y - nv.y)
                t_sec = max(0.8, round(dist / 250.0, 2))
                c_type = "chokepoint" if (nu.zone_group == "CHOKE" or nv.zone_group == "CHOKE") else "open"
                self.add_edge(u, v, base_time_sec=t_sec, corridor_type=c_type, bidirectional=True)
        else:
            # Fallback auto-connect 3 nearest neighbors (inline insertion selection, no built-in sort)
            node_ids = list(self.nodes.keys())
            for u in node_ids:
                nu = self.nodes[u]
                dists: list[tuple[float, str]] = []
                for v in node_ids:
                    if u == v:
                        continue
                    nv = self.nodes[v]
                    d = math.hypot(nu.x - nv.x, nu.y - nv.y)
                    # Insert into top-3 ascending
                    dists.append((d, v))
                    j = len(dists) - 1
                    while j > 0 and dists[j][0] < dists[j - 1][0]:
                        dists[j], dists[j - 1] = dists[j - 1], dists[j]
                        j -= 1
                    if len(dists) > 3:
                        dists.pop()
                for d, v in dists:
                    canon = (u, v) if u < v else (v, u)
                    if canon not in added_pairs:
                        added_pairs.add(canon)
                        self.add_edge(u, v, base_time_sec=max(0.8, round(d / 250.0, 2)), bidirectional=True)

        return len(self.nodes) > 0

    def resolve_world_to_node(self, wx: float, wy: float) -> str:
        """Return the node_id of the closest GraphNode to CS2 world (wx, wy) in O(V)."""
        if not self.nodes:
            raise ValueError("MapGraph contains no nodes")

        closest_id = ""
        closest_dist_sq = math.inf
        for node_id, node in self.nodes.items():
            dx = wx - node.x
            dy = wy - node.y
            dist_sq = dx * dx + dy * dy
            if dist_sq < closest_dist_sq:
                closest_dist_sq = dist_sq
                closest_id = node_id
        return closest_id

    def update_dynamic_risk_weights(self, frame: dict[str, Any], friendly_side: str) -> None:
        """Recalculate dynamic edge risk penalties from live enemy positions and utilities."""
        for node in self.nodes.values():
            node.dynamic_danger = 0.0
        for edge_list in self.adjacency.values():
            for edge in edge_list:
                edge.risk_penalty = 0.0
                edge.is_smoked = False
                edge.is_mollied = False

        if not isinstance(frame, dict) or not self.nodes:
            return

        friendly_norm = friendly_side.strip().upper()
        enemy_node_counts: dict[str, int] = {}

        for player in frame.get("players", []):
            if not isinstance(player, dict) or not player.get("is_alive", True):
                continue
            p_side = str(player.get("side", "")).upper()
            if p_side == friendly_norm or p_side not in ("T", "CT"):
                continue
            nid = self.resolve_world_to_node(float(player.get("x", 0.0)), float(player.get("y", 0.0)))
            enemy_node_counts[nid] = enemy_node_counts.get(nid, 0) + 1
            self.nodes[nid].dynamic_danger += _ENEMY_NODE_PENALTY

        # Identify nodes directly adjacent to enemy-held callouts
        enemy_adjacent_nodes: set[str] = set()
        for enemy_nid in enemy_node_counts:
            for edge in self.adjacency.get(enemy_nid, []):
                if edge.target_id not in enemy_node_counts:
                    enemy_adjacent_nodes.add(edge.target_id)

        # Collect active detonated molotovs and smokes
        molotovs: list[tuple[float, float]] = []
        smokes: list[tuple[float, float]] = []
        for util in frame.get("active_utilities", []):
            if not isinstance(util, dict):
                continue
            if str(util.get("state", "detonated")).lower() != "detonated":
                continue
            u_type = str(util.get("type", "")).lower()
            ux = float(util.get("x", 0.0))
            uy = float(util.get("y", 0.0))
            if u_type == "molotov":
                molotovs.append((ux, uy))
            elif u_type == "smoke":
                smokes.append((ux, uy))

        for src_id, edge_list in self.adjacency.items():
            src_node = self.nodes[src_id]
            for edge in edge_list:
                dst_node = self.nodes[edge.target_id]

                # Enemy occupation penalty on edges entering enemy-held nodes
                if edge.target_id in enemy_node_counts:
                    edge.risk_penalty += _ENEMY_NODE_PENALTY * enemy_node_counts[edge.target_id]
                elif edge.corridor_type == "chokepoint" and (
                    edge.target_id in enemy_adjacent_nodes or src_id in enemy_node_counts
                ):
                    edge.risk_penalty += _ADJACENT_CHOKEPOINT_PENALTY

                mid_x = (src_node.x + dst_node.x) * 0.5
                mid_y = (src_node.y + dst_node.y) * 0.5

                # Molotov lethal fire zone check (midpoint or destination callout)
                for mx, my in molotovs:
                    dist_mid = math.hypot(mid_x - mx, mid_y - my)
                    dist_dst = math.hypot(dst_node.x - mx, dst_node.y - my)
                    if dist_mid <= _MOLOTOV_RANGE_UNITS or dist_dst <= 150.0:
                        edge.is_mollied = True
                        edge.risk_penalty += _MOLOTOV_PENALTY
                        dst_node.dynamic_danger += _MOLOTOV_PENALTY * 0.5
                        break

                # Smoke vision-block penalty check
                for sx, sy in smokes:
                    dist_mid = math.hypot(mid_x - sx, mid_y - sy)
                    dist_dst = math.hypot(dst_node.x - sx, dst_node.y - sy)
                    if dist_mid <= _SMOKE_RANGE_UNITS or dist_dst <= 144.0:
                        edge.is_smoked = True
                        edge.risk_penalty += _SMOKE_PENALTY
                        break

    def _bfs_reachable_within_hops(self, start_node_id: str, max_hops: int) -> set[str]:
        """Return all node_ids reachable from start_node_id within max_hops using CustomFIFOQueue."""
        if start_node_id not in self.nodes:
            return set()
        visited: set[str] = {start_node_id}
        queue = CustomFIFOQueue()
        queue.enqueue((start_node_id, 0))

        while not queue.is_empty():
            current_id, depth = queue.dequeue()
            if depth >= max_hops:
                continue
            for edge in self.adjacency.get(current_id, []):
                if edge.target_id not in visited:
                    visited.add(edge.target_id)
                    queue.enqueue((edge.target_id, depth + 1))
        return visited

    def bfs_connected_clusters(
        self,
        player_node_ids: list[str],
        max_hop_distance: int = 2,
    ) -> list[list[str]]:
        """Group player node_ids into connected tactical clusters within max_hop_distance hops."""
        valid_nodes = [nid for nid in player_node_ids if nid in self.nodes]
        if not valid_nodes:
            return []

        n = len(valid_nodes)
        reachable_by_idx: list[set[str]] = [
            self._bfs_reachable_within_hops(valid_nodes[i], max_hop_distance) for i in range(n)
        ]

        visited_idx: list[bool] = [False] * n
        clusters: list[list[str]] = []

        for start_idx in range(n):
            if visited_idx[start_idx]:
                continue
            cluster: list[str] = []
            queue = CustomFIFOQueue()
            visited_idx[start_idx] = True
            queue.enqueue(start_idx)

            while not queue.is_empty():
                curr_idx = queue.dequeue()
                cluster.append(valid_nodes[curr_idx])
                curr_reach = reachable_by_idx[curr_idx]
                for other_idx in range(n):
                    if not visited_idx[other_idx] and valid_nodes[other_idx] in curr_reach:
                        visited_idx[other_idx] = True
                        queue.enqueue(other_idx)

            clusters.append(cluster)

        return clusters

    def dijkstra_shortest_paths(
        self,
        start_node_id: str,
        use_risk_weights: bool = True,
    ) -> tuple[dict[str, float], dict[str, str | None]]:
        """Compute shortest costs and predecessors from start_node_id in O((V + E) log V)."""
        if start_node_id not in self.nodes:
            raise KeyError(f"Unknown start_node_id: {start_node_id}")

        distances: dict[str, float] = {nid: math.inf for nid in self.nodes}
        predecessors: dict[str, str | None] = {nid: None for nid in self.nodes}
        distances[start_node_id] = 0.0

        pq = CustomMinPriorityQueue()
        pq.push(0.0, start_node_id)

        while not pq.is_empty():
            curr_cost, curr_id = pq.pop()
            if curr_cost > distances[curr_id]:
                continue

            for edge in self.adjacency.get(curr_id, []):
                weight = edge.effective_cost if use_risk_weights else edge.base_time_sec
                new_cost = curr_cost + weight
                if new_cost < distances[edge.target_id]:
                    distances[edge.target_id] = new_cost
                    predecessors[edge.target_id] = curr_id
                    pq.push(new_cost, edge.target_id)

        return (distances, predecessors)

    @staticmethod
    def reconstruct_path(
        predecessors: dict[str, str | None],
        target_node_id: str,
    ) -> list[str]:
        """Reconstruct ordered path from predecessor dictionary to target_node_id."""
        if target_node_id not in predecessors:
            return []
        reversed_path: list[str] = []
        cursor: str | None = target_node_id
        visited_guard: set[str] = set()
        while cursor is not None and cursor not in visited_guard:
            visited_guard.add(cursor)
            reversed_path.append(cursor)
            cursor = predecessors.get(cursor)
        reversed_path.reverse()
        return reversed_path

    def _heuristic(self, node_id: str, goal_node_id: str) -> float:
        """Admissible Euclidean knife-run heuristic h(n) <= true traversal cost."""
        a = self.nodes[node_id]
        b = self.nodes[goal_node_id]
        return math.hypot(a.x - b.x, a.y - b.y) / _KNIFE_SPEED_UNITS_PER_SEC

    def a_star_path(
        self,
        start_node_id: str,
        goal_node_id: str,
        use_risk_weights: bool = True,
    ) -> dict[str, Any]:
        """Compute optimal tactical path via A* search with CustomMinPriorityQueue."""
        if start_node_id not in self.nodes:
            raise KeyError(f"Unknown start_node_id: {start_node_id}")
        if goal_node_id not in self.nodes:
            raise KeyError(f"Unknown goal_node_id: {goal_node_id}")

        g_score: dict[str, float] = {nid: math.inf for nid in self.nodes}
        base_time_score: dict[str, float] = {nid: math.inf for nid in self.nodes}
        came_from: dict[str, str | None] = {nid: None for nid in self.nodes}

        g_score[start_node_id] = 0.0
        base_time_score[start_node_id] = 0.0

        open_set = CustomMinPriorityQueue()
        open_set.push(self._heuristic(start_node_id, goal_node_id), start_node_id)

        closed_set: set[str] = set()
        nodes_explored = 0

        while not open_set.is_empty():
            _, current_id = open_set.pop()
            if current_id in closed_set:
                continue
            closed_set.add(current_id)
            nodes_explored += 1

            if current_id == goal_node_id:
                path = self.reconstruct_path(came_from, goal_node_id)
                waypoints = [(self.nodes[nid].x, self.nodes[nid].y) for nid in path]
                return {
                    "path": path,
                    "total_cost": round(g_score[goal_node_id], 3),
                    "base_time_sec": round(base_time_score[goal_node_id], 3),
                    "nodes_explored": nodes_explored,
                    "waypoints_world": waypoints,
                }

            for edge in self.adjacency.get(current_id, []):
                neighbor_id = edge.target_id
                if neighbor_id in closed_set:
                    continue
                step_cost = edge.effective_cost if use_risk_weights else edge.base_time_sec
                tentative_g = g_score[current_id] + step_cost
                if tentative_g < g_score[neighbor_id]:
                    came_from[neighbor_id] = current_id
                    g_score[neighbor_id] = tentative_g
                    base_time_score[neighbor_id] = base_time_score[current_id] + edge.base_time_sec
                    f_score = tentative_g + self._heuristic(neighbor_id, goal_node_id)
                    open_set.push(f_score, neighbor_id)

        return {
            "path": [],
            "total_cost": math.inf,
            "base_time_sec": math.inf,
            "nodes_explored": nodes_explored,
            "waypoints_world": [],
        }

    def export_debug_overlay_payload(
        self,
        highlighted_path: list[str] | None = None,
        camera: Any = None,
    ) -> dict[str, Any]:
        """Export graph nodes, edges, and highlighted path for DebugGraphLayer."""
        nodes_payload: list[dict[str, Any]] = []
        for node in self.nodes.values():
            entry: dict[str, Any] = {
                "id": node.node_id,
                "display_name": node.display_name,
                "x": node.x,
                "y": node.y,
                "zone_group": node.zone_group,
                "danger": round(node.dynamic_danger, 2),
            }
            if camera is not None and hasattr(camera, "world_to_radar"):
                px, py = camera.world_to_radar(node.x, node.y)
                entry["px"] = px
                entry["py"] = py
            nodes_payload.append(entry)

        # Deduplicate undirected edges, displaying the maximum effective cost of both directions
        edge_costs: dict[tuple[str, str], dict[str, Any]] = {}
        for src_id, edge_list in self.adjacency.items():
            for edge in edge_list:
                a, b = (src_id, edge.target_id) if src_id < edge.target_id else (edge.target_id, src_id)
                key = (a, b)
                existing = edge_costs.get(key)
                eff = round(edge.effective_cost, 2)
                if existing is None or eff > existing["weight"]:
                    edge_costs[key] = {
                        "from": a,
                        "to": b,
                        "weight": eff,
                        "base_time_sec": edge.base_time_sec,
                        "corridor_type": edge.corridor_type,
                        "is_smoked": edge.is_smoked,
                        "is_mollied": edge.is_mollied,
                    }

        return {
            "nodes": nodes_payload,
            "edges": list(edge_costs.values()),
            "highlighted_path": list(highlighted_path) if highlighted_path else [],
        }


# ====================================================================
# STANDALONE VERIFICATION
# ====================================================================

if __name__ == "__main__":
    project_root = Path(__file__).resolve().parent.parent
    graph_json = project_root / "config" / "mir_callout_graph.json"

    graph = MapGraph()
    graph.load_from_json(graph_json)

    assert len(graph.nodes) == 28, f"Expected 28 nodes, got {len(graph.nodes)}"
    for src, edges in graph.adjacency.items():
        assert len(edges) > 0, f"Isolated node found: {src}"
        for e in edges:
            reverse_exists = any(rev.target_id == src for rev in graph.adjacency[e.target_id])
            assert reverse_exists, f"Non-bidirectional edge: {src} -> {e.target_id}"

    # 1. Baseline fastest retake path CT_SPAWN -> A_SITE (no risk)
    baseline = graph.a_star_path("CT_SPAWN", "A_SITE", use_risk_weights=False)
    print(f"[BASELINE A*] CT_SPAWN -> A_SITE: {baseline['path']} (time={baseline['base_time_sec']}s, explored={baseline['nodes_explored']})")

    # 2. Live retake scenario: T AWPer at TICKET_BOOTH + Molotov blocking STAIRS
    retake_frame: dict[str, Any] = {
        "players": [
            {"steam_id": "t1", "name": "broky", "side": "T", "x": -1290.0, "y": -2050.0, "is_alive": True},
            {"steam_id": "ct1", "name": "b1t", "side": "CT", "x": -1760.0, "y": -1880.0, "is_alive": True},
        ],
        "active_utilities": [
            {"id": "m1", "type": "molotov", "x": -760.0, "y": -1420.0, "z": -168.0, "time_left_sec": 5.5, "state": "detonated"},
        ],
    }
    graph.update_dynamic_risk_weights(retake_frame, friendly_side="CT")
    safe_retake = graph.a_star_path("CT_SPAWN", "A_SITE", use_risk_weights=True)
    print(f"[RISK-AWARE A*] CT_SPAWN -> A_SITE: {safe_retake['path']} (cost={safe_retake['total_cost']}, base_time={safe_retake['base_time_sec']}s, explored={safe_retake['nodes_explored']})")

    assert "TICKET_BOOTH" not in safe_retake["path"], "A* should avoid AWPer at TICKET_BOOTH"
    assert "STAIRS" not in safe_retake["path"], "A* should avoid Molotov at STAIRS"
    assert ("JUNGLE" in safe_retake["path"] or "CONNECTOR" in safe_retake["path"]), (
        f"Expected reroute through JUNGLE or CONNECTOR, got {safe_retake['path']}"
    )

    # 3. Verify BFS tactical clustering: 4-man A-execute vs isolated B_APARTMENTS lurker
    t_positions = ["TETRIS", "PALACE_EXIT", "A_SITE", "A_DEFAULT", "B_APARTMENTS"]
    clusters = graph.bfs_connected_clusters(t_positions, max_hop_distance=2)
    print(f"[BFS CLUSTERS] {clusters}")
    cluster_sizes = [len(c) for c in clusters]
    assert 4 in cluster_sizes and 1 in cluster_sizes, f"Expected [4, 1] cluster split, got {clusters}"

    # 4. Verify Dijkstra across all 28 nodes
    dists, preds = graph.dijkstra_shortest_paths("T_SPAWN", use_risk_weights=False)
    assert len(dists) == 28
    for nid, d in dists.items():
        assert math.isfinite(d), f"Node {nid} unreachable from T_SPAWN"
    t_to_b = graph.reconstruct_path(preds, "B_SITE")
    print(f"[DIJKSTRA] T_SPAWN -> B_SITE: {t_to_b} (time={dists['B_SITE']:.2f}s)")

    # 5. Verify DebugGraphLayer export payload
    debug_payload = graph.export_debug_overlay_payload(highlighted_path=safe_retake["path"])
    assert len(debug_payload["nodes"]) == 28
    assert len(debug_payload["edges"]) >= 30
    assert debug_payload["highlighted_path"] == safe_retake["path"]

    print("LEAD PHASE 2B GRAPH ENGINE VERIFIED SUCCESSFULLY")
