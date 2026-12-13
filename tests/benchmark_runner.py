"""CS2 StratLab Phase 3: Complexity Benchmark Suite and Unit Verification Runner.

Implements:
- Scratch-built O(1) linked stack, O(1) linked FIFO queue, and weighted
  adjacency-list map graph fallbacks when teammate modules are absent.
- ComplexityBenchmarkSuite: Empirical latency (time.perf_counter) and peak
  memory (tracemalloc) profiling across N in [1000, 10000, 50000] with CSV
  and JSON report exports.
- TestDataStructuresAndEngines: Comprehensive unittest.TestCase verifying
  Phase 1 data structures, Phase 2 tactical engines, and teammate fallbacks.
"""

import csv
import gc
import json
import math
import os
import random
import sys
import time
import tracemalloc
import unittest
from typing import Any, Callable

sys.setrecursionlimit(100000)

try:
    from core.ds_library import (
        AVLNode,
        AVLTree,
        MinHeap,
        Trie,
        TrieNode,
        binary_search_tick,
        heap_sort,
        merge_sort,
        quick_sort,
    )
    from engines.economy_and_heatmap import EconomyAdvisor, PersonalHeatmapEngine
except ImportError:
    _REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _REPO_ROOT not in sys.path:
        sys.path.insert(0, _REPO_ROOT)
    from core.ds_library import (
        AVLNode,
        AVLTree,
        MinHeap,
        Trie,
        TrieNode,
        binary_search_tick,
        heap_sort,
        merge_sort,
        quick_sort,
    )
    from engines.economy_and_heatmap import EconomyAdvisor, PersonalHeatmapEngine


# =============================================================================
# Component 1: Teammate Fallback Structures & Dynamic Loading
# =============================================================================


class _StackNode:
    """Singly-linked node for O(1) LIFO stack operations."""

    def __init__(self, item: dict[str, Any], next_node: "_StackNode | None" = None) -> None:
        self.item: dict[str, Any] = item
        self.next: _StackNode | None = next_node


class _FallbackActionStack:
    """Scratch-built O(1) linked LIFO stack for undo/redo action tracking."""

    def __init__(self) -> None:
        self._top: _StackNode | None = None
        self._size: int = 0

    def push(self, item: dict[str, Any]) -> None:
        """Push an action dict onto the top of the stack in O(1) time."""
        self._top = _StackNode(item, self._top)
        self._size += 1

    def pop(self) -> dict[str, Any] | None:
        """Remove and return the top action dict in O(1) time, or None."""
        if self._top is None:
            return None
        removed = self._top
        self._top = removed.next
        self._size -= 1
        return removed.item

    def peek(self) -> dict[str, Any] | None:
        """Return the top action dict without removing it, or None."""
        return self._top.item if self._top is not None else None

    def size(self) -> int:
        """Return number of items currently stored on the stack."""
        return self._size

    def is_empty(self) -> bool:
        """Return True if stack has no items."""
        return self._size == 0


class _QueueNode:
    """Singly-linked node for O(1) FIFO queue operations."""

    def __init__(self, item: dict[str, Any]) -> None:
        self.item: dict[str, Any] = item
        self.next: _QueueNode | None = None


class _FallbackTaskQueue:
    """Scratch-built O(1) head/tail linked FIFO queue."""

    def __init__(self) -> None:
        self._head: _QueueNode | None = None
        self._tail: _QueueNode | None = None
        self._size: int = 0

    def enqueue(self, item: dict[str, Any]) -> None:
        """Append an item to the tail of the queue in O(1) time."""
        new_node = _QueueNode(item)
        if self._tail is None:
            self._head = new_node
            self._tail = new_node
        else:
            self._tail.next = new_node
            self._tail = new_node
        self._size += 1

    def dequeue(self) -> dict[str, Any] | None:
        """Remove and return the front item in O(1) time, or None."""
        if self._head is None:
            return None
        removed = self._head
        self._head = removed.next
        if self._head is None:
            self._tail = None
        self._size -= 1
        return removed.item

    def peek(self) -> dict[str, Any] | None:
        """Return the front item without removing it, or None."""
        return self._head.item if self._head is not None else None

    def size(self) -> int:
        """Return number of items currently in the queue."""
        return self._size

    def is_empty(self) -> bool:
        """Return True if queue has no items."""
        return self._size == 0


class _FallbackMapGraph:
    """Scratch-built weighted adjacency-list graph for tactical navmesh routing."""

    def __init__(self) -> None:
        self.nodes: dict[str, tuple[float, float]] = {}
        self.adj: dict[str, list[tuple[str, float]]] = {}

    def add_node(self, node_id: str, x: float = 0.0, y: float = 0.0) -> None:
        """Register a graph vertex with 2D spatial coordinates."""
        self.nodes[node_id] = (float(x), float(y))
        if node_id not in self.adj:
            self.adj[node_id] = []

    def add_edge(
        self, u: str, v: str, weight: float = 1.0, directed: bool = False
    ) -> None:
        """Add an edge between vertices u and v with positive cost weight."""
        if u not in self.nodes:
            self.add_node(u)
        if v not in self.nodes:
            self.add_node(v)
        w = float(weight)
        self.adj[u].append((v, w))
        if not directed:
            self.adj[v].append((u, w))

    def _reconstruct_path(
        self, parent: dict[str, str | None], goal: str
    ) -> list[str]:
        """Reconstruct path from start to goal using explicit index reversal."""
        reversed_path: list[str] = []
        current: str | None = goal
        while current is not None:
            reversed_path.append(current)
            current = parent.get(current)
        path: list[str] = []
        for idx in range(len(reversed_path) - 1, -1, -1):
            path.append(reversed_path[idx])
        return path

    def bfs(self, start: str, goal: str) -> list[str]:
        """Find minimum-hop path from start to goal using _FallbackTaskQueue."""
        if start not in self.adj or goal not in self.adj:
            return []
        if start == goal:
            return [start]

        queue = _FallbackTaskQueue()
        queue.enqueue({"node": start})
        visited: set[str] = {start}
        parent: dict[str, str | None] = {start: None}

        while not queue.is_empty():
            entry = queue.dequeue()
            if entry is None:
                break
            current = entry["node"]
            if current == goal:
                return self._reconstruct_path(parent, goal)
            for neighbor, _ in self.adj[current]:
                if neighbor not in visited:
                    visited.add(neighbor)
                    parent[neighbor] = current
                    if neighbor == goal:
                        return self._reconstruct_path(parent, goal)
                    queue.enqueue({"node": neighbor})

        return []

    def dijkstra(self, start: str, goal: str) -> tuple[float, list[str]]:
        """Find minimum-weight shortest path using core.ds_library.MinHeap."""
        if start not in self.adj or goal not in self.adj:
            return (math.inf, [])
        if start == goal:
            return (0.0, [start])

        distances: dict[str, float] = {start: 0.0}
        parent: dict[str, str | None] = {start: None}
        heap = MinHeap()
        heap.push(0.0, {"node": start})

        while not heap.is_empty():
            popped = heap.pop()
            if popped is None:
                break
            dist_u, payload = popped
            u = payload["node"]
            if dist_u > distances.get(u, math.inf):
                continue
            if u == goal:
                return (dist_u, self._reconstruct_path(parent, goal))

            for neighbor, weight in self.adj[u]:
                cand_dist = dist_u + weight
                if cand_dist < distances.get(neighbor, math.inf):
                    distances[neighbor] = cand_dist
                    parent[neighbor] = u
                    heap.push(cand_dist, {"node": neighbor})

        return (math.inf, [])

    def a_star(self, start: str, goal: str) -> tuple[float, list[str]]:
        """Find shortest path using Euclidean heuristic and core.ds_library.MinHeap."""
        if start not in self.adj or goal not in self.adj:
            return (math.inf, [])
        if start == goal:
            return (0.0, [start])

        goal_x, goal_y = self.nodes[goal]
        start_x, start_y = self.nodes[start]

        g_score: dict[str, float] = {start: 0.0}
        parent: dict[str, str | None] = {start: None}
        heap = MinHeap()
        heap.push(math.hypot(start_x - goal_x, start_y - goal_y), {"node": start, "g": 0.0})

        while not heap.is_empty():
            popped = heap.pop()
            if popped is None:
                break
            _, payload = popped
            u = payload["node"]
            g_u = payload["g"]
            if g_u > g_score.get(u, math.inf):
                continue
            if u == goal:
                return (g_u, self._reconstruct_path(parent, goal))

            for neighbor, weight in self.adj[u]:
                tentative_g = g_u + weight
                if tentative_g < g_score.get(neighbor, math.inf):
                    g_score[neighbor] = tentative_g
                    parent[neighbor] = u
                    nx, ny = self.nodes[neighbor]
                    f_val = tentative_g + math.hypot(nx - goal_x, ny - goal_y)
                    heap.push(f_val, {"node": neighbor, "g": tentative_g})

        return (math.inf, [])


try:
    from core.io_and_structures import ActionStack as _ExternalActionStack

    if hasattr(_ExternalActionStack, "push") and hasattr(_ExternalActionStack, "pop"):
        ActionStack: Any = _ExternalActionStack
    else:
        ActionStack = _FallbackActionStack
except ImportError:
    ActionStack = _FallbackActionStack

try:
    from core.io_and_structures import TaskQueue as _ExternalTaskQueue

    if hasattr(_ExternalTaskQueue, "enqueue") and hasattr(_ExternalTaskQueue, "dequeue"):
        TaskQueue: Any = _ExternalTaskQueue
    else:
        TaskQueue = _FallbackTaskQueue
except ImportError:
    TaskQueue = _FallbackTaskQueue

try:
    from core.graph_engine import MapGraph as _ExternalMapGraph

    if (
        hasattr(_ExternalMapGraph, "add_node")
        and hasattr(_ExternalMapGraph, "add_edge")
        and hasattr(_ExternalMapGraph, "bfs")
        and hasattr(_ExternalMapGraph, "dijkstra")
        and hasattr(_ExternalMapGraph, "a_star")
    ):
        MapGraph: Any = _ExternalMapGraph
    else:
        MapGraph = _FallbackMapGraph
except ImportError:
    MapGraph = _FallbackMapGraph


# =============================================================================
# Component 2: ComplexityBenchmarkSuite
# =============================================================================


class ComplexityBenchmarkSuite:
    """Empirical latency and peak memory profiler for CS2 StratLab structures."""

    CSV_HEADERS: list[str] = [
        "structure",
        "operation",
        "n",
        "time_ms",
        "memory_kb",
        "theoretical_time",
        "theoretical_space",
    ]

    MAP_PREFIXES: list[str] = [
        "mirage",
        "inferno",
        "nuke",
        "ancient",
        "anubis",
        "dust2",
        "overpass",
        "vertigo",
    ]

    def __init__(
        self,
        sizes: list[int] | None = None,
        export_dir: str = "exports",
        seed: int = 42,
    ) -> None:
        self.sizes: list[int] = list(sizes) if sizes is not None else [1000, 10000, 50000]
        self.export_dir: str = export_dir
        self.seed: int = seed

    def _measure(self, fn: Callable[[], object]) -> tuple[float, float]:
        """Measure wall-clock time in milliseconds and peak memory in KiB."""
        gc.collect()
        tracemalloc.start()
        t0 = time.perf_counter()
        fn()
        t1 = time.perf_counter()
        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        time_ms = round((t1 - t0) * 1000.0, 4)
        memory_kb = round(peak_bytes / 1024.0, 2)
        return (time_ms, memory_kb)

    def _record(
        self,
        results: list[dict[str, Any]],
        structure: str,
        operation: str,
        n: int,
        time_ms: float,
        memory_kb: float,
        theoretical_time: str,
        theoretical_space: str,
    ) -> None:
        """Append a standardized 7-key benchmark measurement record."""
        results.append(
            {
                "structure": structure,
                "operation": operation,
                "n": int(n),
                "time_ms": float(time_ms),
                "memory_kb": float(memory_kb),
                "theoretical_time": theoretical_time,
                "theoretical_space": theoretical_space,
            }
        )

    def _benchmark_avl(self, n: int, rng: random.Random, results: list[dict[str, Any]]) -> None:
        """Benchmark AVLTree insert, search, range_query, and delete at size n."""
        keys = [float(i) for i in range(n)]
        rng.shuffle(keys)
        payloads = [{"id": i, "cost": keys[i]} for i in range(n)]

        avl_holder: list[AVLTree] = []

        def _do_insert() -> None:
            tree = AVLTree()
            for i in range(n):
                tree.insert(keys[i], payloads[i])
            avl_holder.append(tree)

        t_ms, mem_kb = self._measure(_do_insert)
        self._record(
            results,
            "AVLTree",
            "insert",
            n,
            t_ms,
            mem_kb,
            "O(N log N) bulk / O(log N) per op",
            "O(N)",
        )

        populated = avl_holder[0]
        lookup_count = min(n, 1000)
        lookup_keys = [keys[(i * 17) % n] for i in range(lookup_count)]

        def _do_search() -> None:
            for k in lookup_keys:
                populated.search(k)

        t_ms, mem_kb = self._measure(_do_search)
        self._record(
            results,
            "AVLTree",
            "search",
            n,
            t_ms,
            mem_kb,
            "O(log N)",
            "O(1)",
        )

        span = max(1.0, n * 0.02)
        range_bounds: list[tuple[float, float]] = []
        for idx in range(50):
            low = float((idx * max(1, n // 50)) % max(1, int(n - span)))
            range_bounds.append((low, low + span))

        def _do_range_query() -> None:
            for low, high in range_bounds:
                populated.range_query(low, high)

        t_ms, mem_kb = self._measure(_do_range_query)
        self._record(
            results,
            "AVLTree",
            "range_query",
            n,
            t_ms,
            mem_kb,
            "O(log N + K)",
            "O(K)",
        )

        delete_count = min(n, 1000)
        delete_keys = [keys[i] for i in range(delete_count)]

        def _do_delete() -> None:
            for k in delete_keys:
                populated.delete(k)

        t_ms, mem_kb = self._measure(_do_delete)
        self._record(
            results,
            "AVLTree",
            "delete",
            n,
            t_ms,
            mem_kb,
            "O(log N)",
            "O(log N)",
        )

    def _benchmark_trie(self, n: int, results: list[dict[str, Any]]) -> None:
        """Benchmark Trie insert, autocomplete, and delete at size n."""
        prefix_count = len(self.MAP_PREFIXES)
        words: list[str] = []
        metas: list[dict[str, Any]] = []
        for i in range(n):
            map_name = self.MAP_PREFIXES[i % prefix_count]
            bucket = i % 50
            word = f"{map_name}_{bucket:02d}_{i:05d}"
            words.append(word)
            metas.append({"label": word, "priority": (i % 100) + 1})

        trie_holder: list[Trie] = []

        def _do_insert() -> None:
            trie = Trie()
            for i in range(n):
                trie.insert(words[i], metas[i])
            trie_holder.append(trie)

        t_ms, mem_kb = self._measure(_do_insert)
        self._record(
            results,
            "Trie",
            "insert",
            n,
            t_ms,
            mem_kb,
            "O(N * L) bulk / O(L) per op",
            "O(N * L)",
        )

        populated = trie_holder[0]
        query_prefixes = [
            f"{self.MAP_PREFIXES[i % prefix_count]}_{i % 50:02d}" for i in range(20)
        ]

        def _do_autocomplete() -> None:
            for q_prefix in query_prefixes:
                populated.autocomplete(q_prefix, limit=8)

        t_ms, mem_kb = self._measure(_do_autocomplete)
        self._record(
            results,
            "Trie",
            "autocomplete",
            n,
            t_ms,
            mem_kb,
            "O(P + M log M)",
            "O(M)",
        )

        delete_count = min(n, 1000)
        delete_words = words[:delete_count]

        def _do_delete() -> None:
            for w in delete_words:
                populated.delete(w)

        t_ms, mem_kb = self._measure(_do_delete)
        self._record(
            results,
            "Trie",
            "delete",
            n,
            t_ms,
            mem_kb,
            "O(L)",
            "O(L)",
        )

    def _benchmark_min_heap(
        self, n: int, rng: random.Random, results: list[dict[str, Any]]
    ) -> None:
        """Benchmark MinHeap push, pop, and get_top_k at size n."""
        items: list[tuple[float, dict[str, Any]]] = [
            (rng.uniform(0.0, 10000.0), {"id": i}) for i in range(n)
        ]
        heap_holder: list[MinHeap] = []

        def _do_push() -> None:
            heap = MinHeap()
            for score, payload in items:
                heap.push(score, payload)
            heap_holder.append(heap)

        t_ms, mem_kb = self._measure(_do_push)
        self._record(
            results,
            "MinHeap",
            "push",
            n,
            t_ms,
            mem_kb,
            "O(N log N) bulk / O(log N) per op",
            "O(N)",
        )

        populated = heap_holder[0]

        def _do_pop() -> None:
            while not populated.is_empty():
                populated.pop()

        t_ms, mem_kb = self._measure(_do_pop)
        self._record(
            results,
            "MinHeap",
            "pop",
            n,
            t_ms,
            mem_kb,
            "O(N log N) bulk / O(log N) per op",
            "O(1)",
        )

        def _do_top_k() -> None:
            MinHeap().get_top_k(items, k=10)

        t_ms, mem_kb = self._measure(_do_top_k)
        self._record(
            results,
            "MinHeap",
            "get_top_k",
            n,
            t_ms,
            mem_kb,
            "O(N log k)",
            "O(k)",
        )

    def _benchmark_sorting_and_search(
        self, n: int, rng: random.Random, results: list[dict[str, Any]]
    ) -> None:
        """Benchmark quick_sort, merge_sort, heap_sort, and binary_search_tick."""
        dataset = [{"id": i, "score": rng.uniform(0.0, 10000.0)} for i in range(n)]

        def _do_quick_sort() -> None:
            quick_sort(dataset, key_name="score", descending=True)

        t_ms, mem_kb = self._measure(_do_quick_sort)
        self._record(
            results,
            "Sorting",
            "quick_sort",
            n,
            t_ms,
            mem_kb,
            "O(N log N)",
            "O(log N)",
        )

        def _do_merge_sort() -> None:
            merge_sort(dataset, key_name="score", descending=True)

        t_ms, mem_kb = self._measure(_do_merge_sort)
        self._record(
            results,
            "Sorting",
            "merge_sort",
            n,
            t_ms,
            mem_kb,
            "O(N log N)",
            "O(N)",
        )

        def _do_heap_sort() -> None:
            heap_sort(dataset, key_name="score", descending=True)

        t_ms, mem_kb = self._measure(_do_heap_sort)
        self._record(
            results,
            "Sorting",
            "heap_sort",
            n,
            t_ms,
            mem_kb,
            "O(N log N)",
            "O(N)",
        )

        ticks = [i * 16 for i in range(n)]
        max_tick = ticks[-1] if ticks else 0
        targets = [rng.randint(0, max_tick) for _ in range(1000)]

        def _do_binary_search() -> None:
            for target in targets:
                binary_search_tick(ticks, target)

        t_ms, mem_kb = self._measure(_do_binary_search)
        self._record(
            results,
            "BinarySearch",
            "binary_search_tick",
            n,
            t_ms,
            mem_kb,
            "O(log N)",
            "O(1)",
        )

    def _benchmark_stack_and_queue(self, n: int, results: list[dict[str, Any]]) -> None:
        """Benchmark ActionStack (push/pop) and TaskQueue (enqueue/dequeue)."""
        items = [{"action_id": i} for i in range(n)]

        stack_holder: list[Any] = []

        def _do_stack_push() -> None:
            stack = ActionStack()
            for item in items:
                stack.push(item)
            stack_holder.append(stack)

        t_ms, mem_kb = self._measure(_do_stack_push)
        self._record(
            results,
            "ActionStack",
            "push",
            n,
            t_ms,
            mem_kb,
            "O(N) bulk / O(1) per op",
            "O(N)",
        )

        populated_stack = stack_holder[0]

        def _do_stack_pop() -> None:
            for _ in range(n):
                populated_stack.pop()

        t_ms, mem_kb = self._measure(_do_stack_pop)
        self._record(
            results,
            "ActionStack",
            "pop",
            n,
            t_ms,
            mem_kb,
            "O(N) bulk / O(1) per op",
            "O(1)",
        )

        queue_holder: list[Any] = []

        def _do_queue_enqueue() -> None:
            queue = TaskQueue()
            for item in items:
                queue.enqueue(item)
            queue_holder.append(queue)

        t_ms, mem_kb = self._measure(_do_queue_enqueue)
        self._record(
            results,
            "TaskQueue",
            "enqueue",
            n,
            t_ms,
            mem_kb,
            "O(N) bulk / O(1) per op",
            "O(N)",
        )

        populated_queue = queue_holder[0]

        def _do_queue_dequeue() -> None:
            for _ in range(n):
                populated_queue.dequeue()

        t_ms, mem_kb = self._measure(_do_queue_dequeue)
        self._record(
            results,
            "TaskQueue",
            "dequeue",
            n,
            t_ms,
            mem_kb,
            "O(N) bulk / O(1) per op",
            "O(1)",
        )

    def _benchmark_map_graph(
        self, n: int, rng: random.Random, results: list[dict[str, Any]]
    ) -> None:
        """Benchmark MapGraph bfs, dijkstra, and a_star on a sparse 2D navmesh grid."""
        cols = max(1, math.isqrt(n))
        graph = MapGraph()
        node_ids = [f"n_{i}" for i in range(n)]

        for i in range(n):
            row = i // cols
            col = i % cols
            graph.add_node(node_ids[i], col * 10.0, row * 10.0)

        for i in range(n):
            col = i % cols
            if col + 1 < cols and i + 1 < n:
                w_right = 10.0 + (rng.random() * 5.0)
                graph.add_edge(node_ids[i], node_ids[i + 1], w_right, directed=False)
            if i + cols < n:
                w_down = 10.0 + (rng.random() * 5.0)
                graph.add_edge(node_ids[i], node_ids[i + cols], w_down, directed=False)

        start_node = node_ids[0]
        goal_node = node_ids[n - 1]

        def _do_bfs() -> None:
            graph.bfs(start_node, goal_node)

        t_ms, mem_kb = self._measure(_do_bfs)
        self._record(
            results,
            "MapGraph",
            "bfs",
            n,
            t_ms,
            mem_kb,
            "O(V + E)",
            "O(V)",
        )

        def _do_dijkstra() -> None:
            graph.dijkstra(start_node, goal_node)

        t_ms, mem_kb = self._measure(_do_dijkstra)
        self._record(
            results,
            "MapGraph",
            "dijkstra",
            n,
            t_ms,
            mem_kb,
            "O((V + E) log V)",
            "O(V)",
        )

        def _do_a_star() -> None:
            graph.a_star(start_node, goal_node)

        t_ms, mem_kb = self._measure(_do_a_star)
        self._record(
            results,
            "MapGraph",
            "a_star",
            n,
            t_ms,
            mem_kb,
            "O((V + E) log V)",
            "O(V)",
        )

    def export_csv(
        self, results: list[dict[str, Any]], file_path: str | None = None
    ) -> str:
        """Write benchmark results to CSV and return the output path."""
        target_path = (
            file_path
            if file_path is not None
            else os.path.join(self.export_dir, "benchmark_report.csv")
        )
        parent = os.path.dirname(target_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(target_path, "w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=self.CSV_HEADERS)
            writer.writeheader()
            for row in results:
                writer.writerow(
                    {
                        "structure": row["structure"],
                        "operation": row["operation"],
                        "n": row["n"],
                        "time_ms": row["time_ms"],
                        "memory_kb": row["memory_kb"],
                        "theoretical_time": row["theoretical_time"],
                        "theoretical_space": row["theoretical_space"],
                    }
                )
        return target_path

    def export_json(
        self, results: list[dict[str, Any]], file_path: str | None = None
    ) -> str:
        """Write benchmark results to formatted UTF-8 JSON and return the output path."""
        target_path = (
            file_path
            if file_path is not None
            else os.path.join(self.export_dir, "benchmark_report.json")
        )
        parent = os.path.dirname(target_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(target_path, "w", encoding="utf-8") as fh:
            json.dump(results, fh, indent=2)
        return target_path

    def run_all_benchmarks(self, sizes: list[int] | None = None) -> list[dict[str, Any]]:
        """Execute all syllabus benchmarks across sizes, export CSV/JSON, and return records."""
        active_sizes = list(sizes) if sizes is not None else list(self.sizes)
        results: list[dict[str, Any]] = []

        for n in active_sizes:
            rng = random.Random(self.seed + int(n))
            self._benchmark_avl(n, rng, results)
            self._benchmark_trie(n, results)
            self._benchmark_min_heap(n, rng, results)
            self._benchmark_sorting_and_search(n, rng, results)
            self._benchmark_stack_and_queue(n, results)
            self._benchmark_map_graph(n, rng, results)

        self.export_csv(results)
        self.export_json(results)
        return results

    def format_results_table(self, results: list[dict[str, Any]]) -> str:
        """Format benchmark records into a fixed-width plain ASCII table."""
        headers = [
            "Structure",
            "Operation",
            "N",
            "Time (ms)",
            "Memory (KB)",
            "Theoretical Time",
            "Theoretical Space",
        ]
        rows: list[list[str]] = []
        for r in results:
            rows.append(
                [
                    str(r["structure"]),
                    str(r["operation"]),
                    str(r["n"]),
                    f"{float(r['time_ms']):.4f}",
                    f"{float(r['memory_kb']):.2f}",
                    str(r["theoretical_time"]),
                    str(r["theoretical_space"]),
                ]
            )

        widths = [len(h) for h in headers]
        for row in rows:
            for col_idx, cell in enumerate(row):
                if len(cell) > widths[col_idx]:
                    widths[col_idx] = len(cell)

        sep = "+-" + "-+-".join("-" * w for w in widths) + "-+"
        header_line = (
            "| "
            + " | ".join(headers[i].ljust(widths[i]) for i in range(len(headers)))
            + " |"
        )
        lines = [sep, header_line, sep]
        for row in rows:
            cells: list[str] = []
            for i in range(len(headers)):
                if i in (2, 3, 4):
                    cells.append(row[i].rjust(widths[i]))
                else:
                    cells.append(row[i].ljust(widths[i]))
            lines.append("| " + " | ".join(cells) + " |")
        lines.append(sep)
        return "\n".join(lines)


# =============================================================================
# Component 3: Unit Test Suite
# =============================================================================


class TestDataStructuresAndEngines(unittest.TestCase):
    """Comprehensive edge-case and invariant unit tests for Phases 1, 2, and 3."""

    def _verify_avl_node(self, node: AVLNode | None) -> int:
        """Recursively assert AVL height, balance factor, and strict BST ordering."""
        if node is None:
            return 0
        left_h = self._verify_avl_node(node.left)
        right_h = self._verify_avl_node(node.right)
        if node.left is not None:
            self.assertLess(node.left.key, node.key)
        if node.right is not None:
            self.assertGreater(node.right.key, node.key)
        expected_h = 1 + (left_h if left_h >= right_h else right_h)
        self.assertEqual(node.height, expected_h)
        self.assertLessEqual(abs(left_h - right_h), 1)
        return expected_h

    def test_empty_inputs(self) -> None:
        self.assertEqual(quick_sort([], "k"), [])
        self.assertEqual(merge_sort([], "k"), [])
        self.assertEqual(heap_sort([], "k"), [])
        self.assertEqual(binary_search_tick([], 100), -1)

        avl = AVLTree()
        self.assertEqual(avl.search(1.0), [])
        self.assertFalse(avl.delete(1.0))
        self.assertEqual(avl.range_query(0.0, 10.0), [])
        self.assertEqual(avl.in_order_traversal(), [])
        self.assertEqual(avl.size(), 0)

        trie = Trie()
        self.assertEqual(trie.search_exact("ak47"), [])
        self.assertEqual(trie.autocomplete("ak"), [])
        self.assertFalse(trie.delete("ak47"))

        heap = MinHeap()
        self.assertIsNone(heap.pop())
        self.assertIsNone(heap.peek())
        self.assertTrue(heap.is_empty())
        self.assertEqual(heap.size(), 0)
        self.assertEqual(heap.get_top_k([], 5), [])

        advisor = EconomyAdvisor()
        empty_res = advisor.analyze_team_economy([], 0, "T")
        self.assertEqual(empty_res["team_call"], "FULL_ECO")
        self.assertEqual(empty_res["player_recommendations"], {})
        self.assertEqual(empty_res["drop_suggestions"], [])

    def test_single_element_arrays(self) -> None:
        item = [{"id": 1, "score": 99.5}]
        for sort_fn in (quick_sort, merge_sort, heap_sort):
            out = sort_fn(item, "score", descending=True)
            self.assertEqual(out, [{"id": 1, "score": 99.5}])
            self.assertIsNot(out, item)
            self.assertEqual(item, [{"id": 1, "score": 99.5}])

        self.assertEqual(binary_search_tick([512], 512), 0)
        self.assertEqual(binary_search_tick([512], 100), 0)
        self.assertEqual(binary_search_tick([512], 999), 0)

        avl = AVLTree()
        avl.insert(2700.0, {"weapon": "AK-47"})
        self.assertEqual(avl.size(), 1)
        self.assertEqual(avl.search(2700.0), [{"weapon": "AK-47"}])
        self.assertTrue(avl.delete(2700.0))
        self.assertEqual(avl.size(), 0)

        trie = Trie()
        trie.insert("awp", {"priority": 10})
        self.assertEqual(len(trie.search_exact("awp")), 1)
        self.assertTrue(trie.delete("awp"))
        self.assertEqual(trie.search_exact("awp"), [])

        heap = MinHeap()
        heap.push(3.5, {"id": 1})
        self.assertEqual(heap.size(), 1)
        self.assertEqual(heap.peek(), (3.5, {"id": 1}))
        self.assertEqual(heap.pop(), (3.5, {"id": 1}))
        self.assertTrue(heap.is_empty())

    def test_10000_duplicate_keys(self) -> None:
        dup_items = [{"id": i, "score": 42.0} for i in range(10000)]
        expected_ids = set(range(10000))

        for sort_fn in (quick_sort, merge_sort, heap_sort):
            ordered = sort_fn(dup_items, "score", descending=True)
            self.assertEqual(len(ordered), 10000)
            self.assertEqual({x["id"] for x in ordered}, expected_ids)
            for idx in range(len(ordered) - 1):
                self.assertGreaterEqual(ordered[idx]["score"], ordered[idx + 1]["score"])

        avl = AVLTree()
        for i in range(10000):
            avl.insert(2700.0, {"id": i})
        self.assertEqual(avl.size(), 10000)
        self.assertEqual(len(avl.search(2700.0)), 10000)
        self.assertEqual(len(avl.in_order_traversal()), 10000)

        heap = MinHeap()
        for i in range(10000):
            heap.push(5.0, {"id": i})
        self.assertEqual(heap.size(), 10000)
        popped_count = 0
        while not heap.is_empty():
            popped = heap.pop()
            self.assertIsNotNone(popped)
            if popped is not None:
                self.assertEqual(popped[0], 5.0)
                self.assertEqual(popped[1]["id"], popped_count)
            popped_count += 1
        self.assertEqual(popped_count, 10000)

    def test_avl_balance_invariants_after_deletions(self) -> None:
        avl = AVLTree()
        rng = random.Random(2026)

        # Mixed ascending, descending, and shuffled inserts to exercise LL, RR, LR, RL
        asc_keys = list(range(0, 150))
        desc_keys = list(range(299, 149, -1))
        shuf_keys = list(range(300, 500))
        rng.shuffle(shuf_keys)
        all_keys = asc_keys + desc_keys + shuf_keys

        for k in all_keys:
            avl.insert(float(k), {"key": float(k)})
        self.assertEqual(avl.size(), 500)
        self._verify_avl_node(avl.root)

        # Delete root explicitly plus 249 additional keys covering all BST delete cases
        to_delete: list[int] = []
        if avl.root is not None:
            to_delete.append(int(avl.root.key))
        for candidate in range(0, 500, 2):
            if candidate not in to_delete and len(to_delete) < 250:
                to_delete.append(candidate)

        for k in to_delete:
            self.assertTrue(avl.delete(float(k)))

        self.assertEqual(avl.size(), 250)
        self._verify_avl_node(avl.root)

        deleted_set = set(to_delete)
        for k in range(500):
            found = avl.search(float(k))
            if k in deleted_set:
                self.assertEqual(found, [])
            else:
                self.assertEqual(len(found), 1)
                self.assertEqual(found[0]["key"], float(k))

        ordered_payloads = avl.in_order_traversal()
        self.assertEqual(len(ordered_payloads), 250)
        for idx in range(len(ordered_payloads) - 1):
            self.assertLessEqual(
                ordered_payloads[idx]["key"], ordered_payloads[idx + 1]["key"]
            )

        ranged = avl.range_query(100.0, 200.0)
        expected_range = [
            float(k) for k in range(100, 201) if k not in deleted_set
        ]
        self.assertEqual([item["key"] for item in ranged], expected_range)

    def test_trie_prefix_deletions_and_autocomplete(self) -> None:
        trie = Trie()
        trie.insert("Mirage", {"label": "Mirage", "priority": 80})
        trie.insert("MIR", {"label": "MIR", "priority": 40})
        trie.insert("mirage_a_site", {"label": "Mirage A", "priority": 95})
        trie.insert("mirage_b_site", {"label": "Mirage B", "priority": 70})
        trie.insert("Inferno", {"label": "Inferno", "priority": 60})

        ac = trie.autocomplete("mir", limit=2)
        self.assertEqual(len(ac), 2)
        self.assertEqual([x["label"] for x in ac], ["Mirage A", "Mirage"])

        self.assertTrue(trie.delete("mirage"))
        self.assertEqual(trie.search_exact("mirage"), [])
        self.assertEqual(len(trie.search_exact("mir")), 1)
        self.assertEqual(len(trie.search_exact("mirage_a_site")), 1)
        self.assertEqual(len(trie.search_exact("mirage_b_site")), 1)

        self.assertTrue(trie.delete("mirage_a_site"))
        self.assertTrue(trie.delete("mirage_b_site"))
        self.assertFalse(trie.delete("nonexistent_callout"))

        # Verify unused children beneath "mir" were pruned cleanly
        node: TrieNode = trie.root
        for ch in "mir":
            self.assertIn(ch, node.children)
            node = node.children[ch]
        self.assertTrue(node.is_end)
        self.assertEqual(node.children, {})

    def test_economy_reset_warning_and_drops(self) -> None:
        advisor = EconomyAdvisor()
        self.assertEqual(len(advisor.tree.in_order_traversal()), 26)

        # Low-bank Double-Eco Reset Warning ($1750 avg, loss_streak=0)
        low_t = [
            {"steam_id": f"T{i}", "name": f"T{i}", "side": "T", "money": 1750}
            for i in range(1, 6)
        ]
        res_low = advisor.analyze_team_economy(low_t, loss_streak=0, side="T")
        self.assertTrue(res_low["reset_warning"])
        self.assertNotEqual(res_low["warning_text"], "")
        self.assertEqual(res_low["team_call"], "ECO_SAVE_RESET_GUARD")
        self.assertEqual(res_low["next_loss_bonus"], 1400)
        self.assertEqual(res_low["projected_next_round_avg"], 3150)

        # Mid-bank Double-Eco Reset Warning ($2900 avg, loss_streak=0 -> guarantees >= $4200 next round)
        mid_t = [
            {"steam_id": f"TM{i}", "name": f"TM{i}", "side": "T", "money": 2900}
            for i in range(1, 6)
        ]
        res_mid = advisor.analyze_team_economy(mid_t, loss_streak=0, side="T")
        self.assertTrue(res_mid["reset_warning"])
        self.assertNotEqual(res_mid["warning_text"], "")
        self.assertEqual(res_mid["team_call"], "ECO_SAVE_RESET_GUARD")
        self.assertGreaterEqual(res_mid["projected_next_round_avg"], 4200)

        # Full Buy + CT Weapon Drop ($7500 rich dropper, $2000 poor receiver, loss_streak=2)
        ct_team = [
            {"steam_id": "CT1", "name": "StarAWP", "side": "CT", "money": 7500},
            {"steam_id": "CT2", "name": "BrokeSupport", "side": "CT", "money": 2000},
            {"steam_id": "CT3", "name": "AnchorA", "side": "CT", "money": 4900},
            {"steam_id": "CT4", "name": "AnchorB", "side": "CT", "money": 5200},
            {"steam_id": "CT5", "name": "MidPlayer", "side": "CT", "money": 4700},
        ]
        res_ct = advisor.analyze_team_economy(ct_team, loss_streak=2, side="CT")
        self.assertFalse(res_ct["reset_warning"])
        self.assertGreaterEqual(len(res_ct["drop_suggestions"]), 1)
        self.assertEqual(res_ct["drop_suggestions"][0]["weapon"], "M4A1-S")
        self.assertEqual(res_ct["drop_suggestions"][0]["dropper_id"], "CT1")
        self.assertEqual(res_ct["drop_suggestions"][0]["receiver_id"], "CT2")

    def test_heatmap_128x128_zero_sample_safety_and_modes(self) -> None:
        engine = PersonalHeatmapEngine()

        for mode in ("T_PRESENCE", "CT_PRESENCE", "UTILITY", "COMBAT", "FIRST_20S"):
            res = engine.generate_matrix([], mode)
            grid = res["grid"]
            self.assertEqual(len(grid), 128)
            for row in grid:
                self.assertEqual(len(row), 128)
                for val in row:
                    self.assertEqual(val, 0.0)
            self.assertEqual(res["sample_count"], 0)
            self.assertEqual(res["top_3_zones"], [])
            if mode == "COMBAT":
                self.assertIsNotNone(res["kill_grid"])
                self.assertIsNotNone(res["death_grid"])
                self.assertEqual(len(res["kill_grid"]), 128)
                self.assertEqual(len(res["death_grid"]), 128)
            else:
                self.assertIsNone(res["kill_grid"])
                self.assertIsNone(res["death_grid"])

        # Populated T_PRESENCE across 4 callouts
        samples = [
            {"side": "T", "px": 512.0, "py": 512.0, "callout": "Mid", "is_alive": True},
            {"side": "T", "px": 512.0, "py": 512.0, "callout": "Mid", "is_alive": True},
            {"side": "T", "px": 512.0, "py": 512.0, "callout": "Mid", "is_alive": True},
            {"side": "T", "px": 512.0, "py": 512.0, "callout": "Mid", "is_alive": True},
            {"side": "T", "px": 200.0, "py": 200.0, "callout": "A Ramp", "is_alive": True},
            {"side": "T", "px": 200.0, "py": 200.0, "callout": "A Ramp", "is_alive": True},
            {"side": "T", "px": 200.0, "py": 200.0, "callout": "A Ramp", "is_alive": True},
            {"side": "T", "px": 800.0, "py": 800.0, "callout": "B Apps", "is_alive": True},
            {"side": "T", "px": 800.0, "py": 800.0, "callout": "B Apps", "is_alive": True},
            {"side": "T", "px": 900.0, "py": 120.0, "callout": "Palace", "is_alive": True},
        ]
        res_pop = engine.generate_matrix(samples, "T_PRESENCE")
        peak = 0.0
        for row in res_pop["grid"]:
            for val in row:
                if val > peak:
                    peak = val
        self.assertAlmostEqual(peak, 1.0, places=6)
        self.assertEqual(res_pop["grid"][64][64], 1.0)
        self.assertGreater(res_pop["grid"][64][65], 0.0)
        self.assertGreater(res_pop["grid"][65][64], 0.0)

        top3 = res_pop["top_3_zones"]
        self.assertEqual(len(top3), 3)
        self.assertGreaterEqual(top3[0]["percentage"], top3[1]["percentage"])
        self.assertGreaterEqual(top3[1]["percentage"], top3[2]["percentage"])
        self.assertEqual([z["callout"] for z in top3], ["Mid", "A Ramp", "B Apps"])

        # FIRST_20S mode filtering with sorted_ticks anchor
        ticks = [2000, 2320, 2640, 3280, 4000]
        f20_samples = [
            {"tick": 2000, "px": 100.0, "py": 100.0, "callout": "Spawn"},
            {"tick": 2640, "px": 250.0, "py": 250.0, "callout": "Mid"},
            {"tick": 3280, "px": 400.0, "py": 400.0, "callout": "A Site"},
            {"tick": 4000, "px": 850.0, "py": 850.0, "callout": "Late"},
        ]
        res_f20 = engine.generate_matrix(
            f20_samples, "FIRST_20S", sorted_ticks=ticks, round_start_tick=2002
        )
        self.assertEqual(res_f20["sample_count"], 3)

    def test_teammate_structures_or_fallbacks(self) -> None:
        stack = ActionStack()
        for i in range(10):
            stack.push({"id": i})
        popped_stack: list[int] = []
        for _ in range(10):
            item = stack.pop()
            self.assertIsNotNone(item)
            if item is not None:
                popped_stack.append(item["id"])
        self.assertEqual(popped_stack, [9, 8, 7, 6, 5, 4, 3, 2, 1, 0])

        queue = TaskQueue()
        for i in range(10):
            queue.enqueue({"id": i})
        dequeued: list[int] = []
        for _ in range(10):
            item = queue.dequeue()
            self.assertIsNotNone(item)
            if item is not None:
                dequeued.append(item["id"])
        self.assertEqual(dequeued, [0, 1, 2, 3, 4, 5, 6, 7, 8, 9])

        # Known weighted graph:
        # Direct edge A -> D has 1 hop (cost 50.0), while A -> B -> C -> D has 3 hops (cost 15.0)
        graph = MapGraph()
        graph.add_node("A", 0.0, 0.0)
        graph.add_node("B", 3.0, 4.0)
        graph.add_node("C", 6.0, 8.0)
        graph.add_node("D", 9.0, 12.0)
        graph.add_edge("A", "D", 50.0, directed=False)
        graph.add_edge("A", "B", 5.0, directed=False)
        graph.add_edge("B", "C", 5.0, directed=False)
        graph.add_edge("C", "D", 5.0, directed=False)

        bfs_path = graph.bfs("A", "D")
        self.assertEqual(bfs_path, ["A", "D"])

        dijk_cost, dijk_path = graph.dijkstra("A", "D")
        self.assertAlmostEqual(dijk_cost, 15.0, places=6)
        self.assertEqual(dijk_path, ["A", "B", "C", "D"])

        astar_cost, astar_path = graph.a_star("A", "D")
        self.assertAlmostEqual(astar_cost, 15.0, places=6)
        self.assertEqual(astar_path, ["A", "B", "C", "D"])


if __name__ == "__main__":
    loader = unittest.TestLoader()
    unit_suite = loader.loadTestsFromTestCase(TestDataStructuresAndEngines)
    unit_runner = unittest.TextTestRunner(verbosity=2)
    unit_result = unit_runner.run(unit_suite)
    assert unit_result.wasSuccessful(), "Unit tests failed"

    benchmark_suite = ComplexityBenchmarkSuite(
        sizes=[1000, 10000, 50000], export_dir="exports"
    )
    benchmark_results = benchmark_suite.run_all_benchmarks()

    expected_ops_per_size = 21
    assert len(benchmark_results) == expected_ops_per_size * 3, (
        f"Expected {expected_ops_per_size * 3} rows, got {len(benchmark_results)}"
    )

    required_keys = {
        "structure",
        "operation",
        "n",
        "time_ms",
        "memory_kb",
        "theoretical_time",
        "theoretical_space",
    }
    for row in benchmark_results:
        assert set(row.keys()) == required_keys, f"Invalid keys: {row.keys()}"
        assert row["time_ms"] >= 0.0, f"Negative time_ms: {row['time_ms']}"
        assert row["memory_kb"] >= 0.0, f"Negative memory_kb: {row['memory_kb']}"

    csv_path = os.path.join("exports", "benchmark_report.csv")
    json_path = os.path.join("exports", "benchmark_report.json")
    assert os.path.isfile(csv_path), f"Missing CSV export: {csv_path}"
    assert os.path.isfile(json_path), f"Missing JSON export: {json_path}"

    with open(csv_path, "r", encoding="utf-8", newline="") as fh:
        csv_rows = list(csv.DictReader(fh))
    assert len(csv_rows) == len(benchmark_results), (
        f"CSV row count mismatch: {len(csv_rows)} != {len(benchmark_results)}"
    )

    with open(json_path, "r", encoding="utf-8") as fh:
        json_rows = json.load(fh)
    assert isinstance(json_rows, list) and len(json_rows) == len(benchmark_results), (
        f"JSON row count mismatch: {len(json_rows)} != {len(benchmark_results)}"
    )

    print(benchmark_suite.format_results_table(benchmark_results))
    print("ZOULLES PHASE 3 VERIFIED SUCCESSFULLY")
