"""CS2 StratLab Phase 1: Custom Data Structures and Algorithms Library.

Implements from-scratch AVL tree, prefix Trie, binary Min-Heap, custom sorting
algorithms (3-way median-of-three Quick Sort, Merge Sort, Heap Sort), and
nearest-neighbor binary search without relying on Python built-in sorting,
heap, queue, or binary-search helpers.
"""

import sys

sys.setrecursionlimit(100000)

from typing import Any


class AVLNode:
    """Node in a self-balancing AVL binary search tree.

    Stores a numeric key and a list of payload dictionaries sharing that key.
    """

    def __init__(self, key: float, payload: dict[str, Any]) -> None:
        self.key: float = float(key)
        self.payloads: list[dict[str, Any]] = [payload]
        self.left: AVLNode | None = None
        self.right: AVLNode | None = None
        self.height: int = 1


class AVLTree:
    """Self-balancing AVL Binary Search Tree supporting duplicate keys.

    Keyed by numeric values (e.g., CS2 buy bundle cost), maintaining strict
    O(log N) lookup, insertion, deletion, and O(log N + K) range queries.
    """

    def __init__(self) -> None:
        self.root: AVLNode | None = None
        self._size: int = 0

    def _get_height(self, node: AVLNode | None) -> int:
        """Return the cached height of a node, or 0 if None."""
        return node.height if node is not None else 0

    def _update_height(self, node: AVLNode) -> None:
        """Recompute and store height of a node from its children."""
        left_h = self._get_height(node.left)
        right_h = self._get_height(node.right)
        node.height = 1 + (left_h if left_h >= right_h else right_h)

    def _get_balance(self, node: AVLNode | None) -> int:
        """Return balance factor (left height minus right height)."""
        if node is None:
            return 0
        return self._get_height(node.left) - self._get_height(node.right)

    def _rotate_left(self, x: AVLNode) -> AVLNode:
        """Perform a left rotation around x and return the new subtree root y."""
        y = x.right
        if y is None:
            return x
        t2 = y.left
        y.left = x
        x.right = t2
        self._update_height(x)
        self._update_height(y)
        return y

    def _rotate_right(self, y: AVLNode) -> AVLNode:
        """Perform a right rotation around y and return the new subtree root x."""
        x = y.left
        if x is None:
            return y
        t2 = x.right
        x.right = y
        y.left = t2
        self._update_height(y)
        self._update_height(x)
        return x

    def _rebalance(self, node: AVLNode) -> AVLNode:
        """Update node height and resolve LL, LR, RR, or RL balance violations."""
        self._update_height(node)
        balance = self._get_balance(node)

        if balance > 1:
            if node.left is not None and self._get_balance(node.left) < 0:
                node.left = self._rotate_left(node.left)
            return self._rotate_right(node)

        if balance < -1:
            if node.right is not None and self._get_balance(node.right) > 0:
                node.right = self._rotate_right(node.right)
            return self._rotate_left(node)

        return node

    def _get_min_value_node(self, node: AVLNode) -> AVLNode:
        """Return the leftmost (minimum-key) node in the given subtree."""
        current = node
        while current.left is not None:
            current = current.left
        return current

    def insert(self, key: float, payload: dict[str, Any]) -> None:
        """Insert a payload under float(key), appending if key already exists."""
        self.root = self._insert_recursive(self.root, float(key), payload)

    def _insert_recursive(
        self, node: AVLNode | None, key: float, payload: dict[str, Any]
    ) -> AVLNode:
        """Recursively insert (key, payload) and rebalance on unwind."""
        if node is None:
            self._size += 1
            return AVLNode(key, payload)

        if key < node.key:
            node.left = self._insert_recursive(node.left, key, payload)
        elif key > node.key:
            node.right = self._insert_recursive(node.right, key, payload)
        else:
            node.payloads.append(payload)
            self._size += 1
            return node

        return self._rebalance(node)

    def delete(self, key: float) -> bool:
        """Delete the node matching float(key) and return True if removed."""
        new_root, found, removed_count = self._delete_recursive(self.root, float(key))
        self.root = new_root
        if found:
            self._size -= removed_count
        return found

    def _delete_recursive(
        self, node: AVLNode | None, key: float
    ) -> tuple[AVLNode | None, bool, int]:
        """Recursively delete key, returning (new_node, found, removed_count)."""
        if node is None:
            return None, False, 0

        if key < node.key:
            node.left, found, removed_count = self._delete_recursive(node.left, key)
        elif key > node.key:
            node.right, found, removed_count = self._delete_recursive(node.right, key)
        else:
            removed_count = len(node.payloads)
            if node.left is None:
                return node.right, True, removed_count
            if node.right is None:
                return node.left, True, removed_count

            successor = self._get_min_value_node(node.right)
            node.key = successor.key
            node.payloads = successor.payloads
            # Ignore successor removal count; size must only decrement by the deleted node's payloads.
            node.right, _, _ = self._delete_recursive(node.right, successor.key)
            found = True

        if not found:
            return node, False, 0

        return self._rebalance(node), True, removed_count

    def search(self, key: float) -> list[dict[str, Any]]:
        """Look up payloads matching float(key) in O(log N) time."""
        target = float(key)
        current = self.root
        while current is not None:
            if target < current.key:
                current = current.left
            elif target > current.key:
                current = current.right
            else:
                return list(current.payloads)
        return []

    def range_query(self, min_key: float, max_key: float) -> list[dict[str, Any]]:
        """Return payloads whose keys fall in [min_key, max_key] in ascending order."""
        low = float(min_key)
        high = float(max_key)
        if low > high:
            return []
        results: list[dict[str, Any]] = []
        self._range_query_recursive(self.root, low, high, results)
        return results

    def _range_query_recursive(
        self,
        node: AVLNode | None,
        low: float,
        high: float,
        results: list[dict[str, Any]],
    ) -> None:
        """Traverse only subtrees intersecting [low, high]."""
        if node is None:
            return
        if node.key > low:
            self._range_query_recursive(node.left, low, high, results)
        if low <= node.key <= high:
            results.extend(node.payloads)
        if node.key < high:
            self._range_query_recursive(node.right, low, high, results)

    def in_order_traversal(self) -> list[dict[str, Any]]:
        """Return all stored payloads in ascending key order."""
        results: list[dict[str, Any]] = []
        self._in_order_recursive(self.root, results)
        return results

    def _in_order_recursive(
        self, node: AVLNode | None, results: list[dict[str, Any]]
    ) -> None:
        """Accumulate payloads via left-root-right traversal."""
        if node is None:
            return
        self._in_order_recursive(node.left, results)
        results.extend(node.payloads)
        self._in_order_recursive(node.right, results)

    def size(self) -> int:
        """Return the total count of payload items stored in the tree."""
        return self._size

    def clear(self) -> None:
        """Remove all nodes and reset stored size to zero."""
        self.root = None
        self._size = 0


class TrieNode:
    """Node in a case-insensitive prefix Trie."""

    def __init__(self) -> None:
        self.children: dict[str, TrieNode] = {}
        self.is_end: bool = False
        self.payloads: list[dict[str, Any]] = []
        self.frequency: int = 0


class Trie:
    """Prefix Search Tree for autocomplete and exact metadata lookup."""

    def __init__(self) -> None:
        self.root: TrieNode = TrieNode()

    def insert(self, word: str, meta_data: dict[str, Any]) -> None:
        """Insert a normalized word and a shallow copy of its metadata."""
        normalized = word.strip().lower()
        if not normalized:
            return

        node = self.root
        for ch in normalized:
            child = node.children.get(ch)
            if child is None:
                child = TrieNode()
                node.children[ch] = child
            node = child

        node.is_end = True
        node.frequency += 1

        entry = dict(meta_data)
        if "priority" not in meta_data and "frequency" not in meta_data:
            entry["_trie_frequency"] = node.frequency
        node.payloads.append(entry)

    def search_exact(self, word: str) -> list[dict[str, Any]]:
        """Return a copy of payloads for an exact normalized word match."""
        normalized = word.strip().lower()
        if not normalized:
            return []

        node = self.root
        for ch in normalized:
            child = node.children.get(ch)
            if child is None:
                return []
            node = child

        if not node.is_end:
            return []
        return list(node.payloads)

    def delete(self, word: str) -> bool:
        """Delete a word and prune any dead ancestor branches bottom-up."""
        normalized = word.strip().lower()
        if not normalized:
            return False
        deleted, _ = self._delete_recursive(self.root, normalized, 0)
        return deleted

    def _delete_recursive(
        self, node: TrieNode, word: str, depth: int
    ) -> tuple[bool, bool]:
        """Recursively delete word at depth, returning (deleted, can_prune_node)."""
        if depth == len(word):
            if not node.is_end:
                return False, False
            node.is_end = False
            node.payloads = []
            node.frequency = 0
            return True, (not node.is_end and len(node.children) == 0)

        ch = word[depth]
        child = node.children.get(ch)
        if child is None:
            return False, False

        deleted, should_prune_child = self._delete_recursive(child, word, depth + 1)
        if not deleted:
            return False, False

        if should_prune_child:
            del node.children[ch]

        return True, (not node.is_end and len(node.children) == 0)

    def autocomplete(self, prefix: str, limit: int = 8) -> list[dict[str, Any]]:
        """Return up to limit ranked payloads matching the given prefix."""
        if limit <= 0:
            return []

        normalized = prefix.strip().lower()
        node = self.root
        if normalized:
            for ch in normalized:
                child = node.children.get(ch)
                if child is None:
                    return []
                node = child

        candidates: list[dict[str, Any]] = []
        self._collect_subtree_payloads(node, candidates)
        if not candidates:
            return []

        has_priority = False
        has_frequency = False
        for item in candidates:
            if "priority" in item:
                has_priority = True
                break
            if "frequency" in item:
                has_frequency = True

        if has_priority:
            sort_key = "priority"
        elif has_frequency:
            sort_key = "frequency"
        else:
            sort_key = "_trie_frequency"

        ranked = quick_sort(candidates, key_name=sort_key, descending=True)
        return ranked[:limit]

    def _collect_subtree_payloads(
        self, start_node: TrieNode, out: list[dict[str, Any]]
    ) -> None:
        """Collect all terminal payloads in the subtree rooted at start_node."""
        stack: list[TrieNode] = [start_node]
        while stack:
            current = stack.pop()
            if current.is_end and current.payloads:
                out.extend(current.payloads)
            for child in current.children.values():
                stack.append(child)


class MinHeap:
    """Array-backed Binary Min-Heap with deterministic FIFO tie-breaking."""

    def __init__(self) -> None:
        self._data: list[list[Any]] = []
        self._counter: int = 0

    def _parent(self, idx: int) -> int:
        """Return parent index for node at idx."""
        return (idx - 1) // 2

    def _left(self, idx: int) -> int:
        """Return left child index for node at idx."""
        return 2 * idx + 1

    def _right(self, idx: int) -> int:
        """Return right child index for node at idx."""
        return 2 * idx + 2

    def _sift_up(self, idx: int) -> None:
        """Restore min-heap invariant upward from idx."""
        while idx > 0:
            parent = self._parent(idx)
            cur_entry = self._data[idx]
            par_entry = self._data[parent]
            # Compare (score, tie_breaker) so dict payloads are never compared.
            if (cur_entry[0], cur_entry[1]) < (par_entry[0], par_entry[1]):
                self._data[idx] = par_entry
                self._data[parent] = cur_entry
                idx = parent
            else:
                break

    def _sift_down(self, idx: int) -> None:
        """Restore min-heap invariant downward from idx."""
        n = len(self._data)
        while True:
            smallest = idx
            left = self._left(idx)
            right = self._right(idx)

            if left < n:
                left_entry = self._data[left]
                best_entry = self._data[smallest]
                if (left_entry[0], left_entry[1]) < (best_entry[0], best_entry[1]):
                    smallest = left

            if right < n:
                right_entry = self._data[right]
                best_entry = self._data[smallest]
                if (right_entry[0], right_entry[1]) < (best_entry[0], best_entry[1]):
                    smallest = right

            if smallest == idx:
                break

            self._data[idx], self._data[smallest] = (
                self._data[smallest],
                self._data[idx],
            )
            idx = smallest

    def push(self, score: float, payload: dict[str, Any]) -> None:
        """Insert (score, payload) into the min-heap."""
        self._data.append([float(score), self._counter, payload])
        self._counter += 1
        self._sift_up(len(self._data) - 1)

    def pop(self) -> tuple[float, dict[str, Any]] | None:
        """Remove and return the minimum (score, payload), or None if empty."""
        if not self._data:
            return None
        root = self._data[0]
        last = self._data.pop()
        if self._data:
            self._data[0] = last
            self._sift_down(0)
        return (root[0], root[2])

    def peek(self) -> tuple[float, dict[str, Any]] | None:
        """Return the minimum (score, payload) without removing it, or None."""
        if not self._data:
            return None
        return (self._data[0][0], self._data[0][2])

    def size(self) -> int:
        """Return number of elements currently in the heap."""
        return len(self._data)

    def is_empty(self) -> bool:
        """Return True if the heap contains no elements."""
        return len(self._data) == 0

    def get_top_k(
        self, items: list[tuple[float, dict[str, Any]]], k: int
    ) -> list[dict[str, Any]]:
        """Return the top k highest-scoring payloads in descending score order."""
        if k <= 0 or not items:
            return []

        bounded = MinHeap()
        for score, payload in items:
            f_score = float(score)
            if bounded.size() < k:
                bounded.push(f_score, payload)
            else:
                min_entry = bounded.peek()
                if min_entry is not None and f_score > min_entry[0]:
                    bounded.pop()
                    bounded.push(f_score, payload)

        ascending: list[dict[str, Any]] = []
        while not bounded.is_empty():
            popped = bounded.pop()
            if popped is not None:
                ascending.append(popped[1])

        result: list[dict[str, Any]] = []
        for idx in range(len(ascending) - 1, -1, -1):
            result.append(ascending[idx])
        return result


def _safe_key(item: dict[str, Any], key_name: str) -> float:
    """Safely extract a numeric key from a dictionary, defaulting to 0.0."""
    val = item.get(key_name, 0.0)
    if val is None:
        return 0.0
    if isinstance(val, bool):
        return 1.0 if val else 0.0
    if isinstance(val, (int, float)):
        return float(val)
    try:
        return float(val)
    except (TypeError, ValueError):
        return 0.0


def quick_sort(
    items: list[dict[str, Any]], key_name: str, descending: bool = True
) -> list[dict[str, Any]]:
    """Return a new list ordered by key_name using iterative 3-way median-of-three Quick Sort."""
    n = len(items)
    if n <= 1:
        return list(items)

    # Precompute keys once in O(N) and sort parallel arrays using an explicit stack
    result = list(items)
    keys = [_safe_key(item, key_name) for item in result]
    stack: list[tuple[int, int]] = [(0, n - 1)]

    while stack:
        lo, hi = stack.pop()
        if lo >= hi:
            continue

        # Small subarray insertion sort for low constant-factor overhead
        if hi - lo <= 16:
            for i in range(lo + 1, hi + 1):
                cur_item = result[i]
                cur_key = keys[i]
                j = i - 1
                if descending:
                    while j >= lo and keys[j] < cur_key:
                        result[j + 1] = result[j]
                        keys[j + 1] = keys[j]
                        j -= 1
                else:
                    while j >= lo and keys[j] > cur_key:
                        result[j + 1] = result[j]
                        keys[j + 1] = keys[j]
                        j -= 1
                result[j + 1] = cur_item
                keys[j + 1] = cur_key
            continue

        # Median-of-three pivot selection prevents O(N^2) on sorted demo ticks
        mid = (lo + hi) // 2
        a, b, c = keys[lo], keys[mid], keys[hi]
        if (a <= b <= c) or (c <= b <= a):
            pivot_key = b
        elif (b <= a <= c) or (c <= a <= b):
            pivot_key = a
        else:
            pivot_key = c

        # 3-way Dutch National Flag partition
        lt = lo
        gt = hi
        i = lo
        if descending:
            while i <= gt:
                ki = keys[i]
                if ki > pivot_key:
                    result[lt], result[i] = result[i], result[lt]
                    keys[lt], keys[i] = keys[i], keys[lt]
                    lt += 1
                    i += 1
                elif ki < pivot_key:
                    result[i], result[gt] = result[gt], result[i]
                    keys[i], keys[gt] = keys[gt], keys[i]
                    gt -= 1
                else:
                    i += 1
        else:
            while i <= gt:
                ki = keys[i]
                if ki < pivot_key:
                    result[lt], result[i] = result[i], result[lt]
                    keys[lt], keys[i] = keys[i], keys[lt]
                    lt += 1
                    i += 1
                elif ki > pivot_key:
                    result[i], result[gt] = result[gt], result[i]
                    keys[i], keys[gt] = keys[gt], keys[i]
                    gt -= 1
                else:
                    i += 1

        # Push larger partition first to keep explicit stack depth O(log N)
        left_size = (lt - 1) - lo
        right_size = hi - (gt + 1)
        if left_size > right_size:
            if lt - 1 > lo:
                stack.append((lo, lt - 1))
            if hi > gt + 1:
                stack.append((gt + 1, hi))
        else:
            if hi > gt + 1:
                stack.append((gt + 1, hi))
            if lt - 1 > lo:
                stack.append((lo, lt - 1))

    return result


def _merge(
    left: list[dict[str, Any]],
    right: list[dict[str, Any]],
    key_name: str,
    descending: bool,
) -> list[dict[str, Any]]:
    """Stably merge two pre-ordered lists by key_name."""
    merged: list[dict[str, Any]] = []
    i = 0
    j = 0
    len_left = len(left)
    len_right = len(right)

    while i < len_left and j < len_right:
        left_key = _safe_key(left[i], key_name)
        right_key = _safe_key(right[j], key_name)
        if descending:
            if left_key >= right_key:
                merged.append(left[i])
                i += 1
            else:
                merged.append(right[j])
                j += 1
        else:
            if left_key <= right_key:
                merged.append(left[i])
                i += 1
            else:
                merged.append(right[j])
                j += 1

    while i < len_left:
        merged.append(left[i])
        i += 1

    while j < len_right:
        merged.append(right[j])
        j += 1

    return merged


def merge_sort(
    items: list[dict[str, Any]], key_name: str, descending: bool = True
) -> list[dict[str, Any]]:
    """Return a new stably ordered list using divide-and-conquer Merge Sort."""
    n = len(items)
    if n <= 1:
        return list(items)

    mid = n // 2
    left = merge_sort(items[:mid], key_name, descending)
    right = merge_sort(items[mid:], key_name, descending)
    return _merge(left, right, key_name, descending)


def _heap_sift_down(
    arr: list[dict[str, Any]],
    heap_size: int,
    root_idx: int,
    key_name: str,
    is_max_heap: bool,
) -> None:
    """Restore heap invariant in-place for heap_sort over arr[0:heap_size]."""
    idx = root_idx
    while True:
        best = idx
        left = 2 * idx + 1
        right = 2 * idx + 2
        best_key = _safe_key(arr[best], key_name)

        if left < heap_size:
            left_key = _safe_key(arr[left], key_name)
            if (is_max_heap and left_key > best_key) or (
                not is_max_heap and left_key < best_key
            ):
                best = left
                best_key = left_key

        if right < heap_size:
            right_key = _safe_key(arr[right], key_name)
            if (is_max_heap and right_key > best_key) or (
                not is_max_heap and right_key < best_key
            ):
                best = right

        if best == idx:
            break

        arr[idx], arr[best] = arr[best], arr[idx]
        idx = best


def heap_sort(
    items: list[dict[str, Any]], key_name: str, descending: bool = True
) -> list[dict[str, Any]]:
    """Return a new ordered list using in-place binary Heap Sort on a copy."""
    arr = list(items)
    n = len(arr)
    if n <= 1:
        return arr

    # Max-heap extraction puts largest at the end (ascending); min-heap puts smallest at the end (descending).
    is_max_heap = not descending

    for start_idx in range((n // 2) - 1, -1, -1):
        _heap_sift_down(arr, n, start_idx, key_name, is_max_heap)

    for end_idx in range(n - 1, 0, -1):
        arr[0], arr[end_idx] = arr[end_idx], arr[0]
        _heap_sift_down(arr, end_idx, 0, key_name, is_max_heap)

    return arr


def binary_search_tick(sorted_ticks: list[int], target_tick: int) -> int:
    """Locate exact or nearest tick index in ascending sorted_ticks in O(log N)."""
    if not sorted_ticks:
        return -1
    if target_tick <= sorted_ticks[0]:
        return 0
    if target_tick >= sorted_ticks[-1]:
        return len(sorted_ticks) - 1

    low = 0
    high = len(sorted_ticks) - 1

    while low <= high:
        mid = low + (high - low) // 2
        mid_val = sorted_ticks[mid]
        if mid_val == target_tick:
            return mid
        if mid_val < target_tick:
            low = mid + 1
        else:
            high = mid - 1

    dist_floor = abs(target_tick - sorted_ticks[high])
    dist_ceil = abs(sorted_ticks[low] - target_tick)
    if dist_floor <= dist_ceil:
        return high
    return low


if __name__ == "__main__":
    import ast
    import random

    def _audit_forbidden_builtins(file_path: str) -> None:
        with open(file_path, "r", encoding="utf-8") as fh:
            source = fh.read()

        forbidden_word_sorted = "sort" + "ed"
        forbidden_word_bisect = "bi" + "sect"
        forbidden_word_heapq = "heap" + "q"
        forbidden_word_deque = "de" + "que"
        forbidden_method_sort = "." + "sort" + "("

        assert forbidden_method_sort not in source, "Forbidden list sort method usage found in source"

        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name not in (
                        forbidden_word_bisect,
                        forbidden_word_heapq,
                        "collections",
                    ), f"Forbidden import: {alias.name}"
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                assert mod not in (
                    forbidden_word_bisect,
                    forbidden_word_heapq,
                ), f"Forbidden import-from: {mod}"
                if mod == "collections":
                    for alias in node.names:
                        assert alias.name != forbidden_word_deque, "Forbidden queue import"
            elif isinstance(node, ast.Name):
                assert node.id not in (
                    forbidden_word_sorted,
                    forbidden_word_bisect,
                    forbidden_word_heapq,
                    forbidden_word_deque,
                ), f"Forbidden identifier: {node.id}"
            elif isinstance(node, ast.Attribute):
                assert node.attr != "sort", "Forbidden sort attribute access"

    def _verify_avl_invariants(tree: AVLTree) -> list[float]:
        keys: list[float] = []

        def _walk(node: AVLNode | None) -> int:
            if node is None:
                return 0
            left_h = _walk(node.left)
            if node.left is not None:
                assert node.left.key < node.key, "BST invariant violated on left child"
            keys.append(node.key)
            right_h = _walk(node.right)
            if node.right is not None:
                assert node.right.key > node.key, "BST invariant violated on right child"

            expected_h = 1 + (left_h if left_h >= right_h else right_h)
            assert node.height == expected_h, f"Height mismatch at key {node.key}"
            assert abs(left_h - right_h) <= 1, f"AVL balance violated at key {node.key}"
            return expected_h

        _walk(tree.root)
        return keys

    def _test_avl() -> None:
        avl = AVLTree()
        assert avl.size() == 0
        assert avl.search(4100) == []
        assert avl.delete(4100) is False

        # Duplicate key preservation
        avl.insert(4100, {"name": "AK-47 + Kevlar"})
        avl.insert(4100, {"name": "M4A1-S + Defuse"})
        avl.insert(4100, {"name": "Galil + Full Util"})
        assert avl.size() == 3
        found_4100 = avl.search(4100)
        assert len(found_4100) == 3
        assert [p["name"] for p in found_4100] == [
            "AK-47 + Kevlar",
            "M4A1-S + Defuse",
            "Galil + Full Util",
        ]

        # Range query correctness and ordering
        for cost in [1200, 2000, 2700, 3100, 3900, 4500, 4750, 5200]:
            avl.insert(cost, {"cost": cost})
        ranged = avl.range_query(2000, 4500)
        ranged_costs = [item.get("cost", 4100) for item in ranged]
        assert ranged_costs == [2000, 2700, 3100, 3900, 4100, 4100, 4100, 4500]
        assert avl.range_query(5000, 2000) == []

        # Deletion cases: leaf, single-child, two-children internal and root
        assert avl.delete(1200) is True  # leaf
        _verify_avl_invariants(avl)
        assert avl.delete(4100) is True  # removes all 3 duplicate payloads
        assert avl.size() == 7
        assert avl.search(4100) == []
        _verify_avl_invariants(avl)

        # Explicit 2-children root deletion test
        root_tree = AVLTree()
        for k in [20, 10, 30, 5, 15, 25, 35, 27]:
            root_tree.insert(k, {"k": k})
        assert root_tree.root is not None and root_tree.root.key == 20.0
        assert root_tree.delete(20) is True  # root with 2 children
        assert root_tree.size() == 7
        assert root_tree.search(20) == []
        assert _verify_avl_invariants(root_tree) == [5.0, 10.0, 15.0, 25.0, 27.0, 30.0, 35.0]
        # Single-child deletion (node 25 has right child 27)
        assert root_tree.delete(25) is True
        assert _verify_avl_invariants(root_tree) == [5.0, 10.0, 15.0, 27.0, 30.0, 35.0]
        assert root_tree.delete(999) is False

        # 50,000-key stress test (ascending insert + partial deletion + invariant check)
        stress = AVLTree()
        for idx in range(50000):
            stress.insert(idx, {"id": idx})
        assert stress.size() == 50000
        assert stress.search(49999) == [{"id": 49999}]
        for idx in range(0, 50000, 2):
            assert stress.delete(idx) is True
        assert stress.size() == 25000
        keys = _verify_avl_invariants(stress)
        assert len(keys) == 25000
        assert keys[0] == 1.0 and keys[-1] == 49999.0
        stress.clear()
        assert stress.size() == 0
        assert stress.root is None

    def _test_trie() -> None:
        trie = Trie()
        assert trie.search_exact("mirage") == []
        assert trie.delete("mirage") is False

        trie.insert("  Mirage A-Execute  ", {"label": "Mirage A-Execute", "priority": 90})
        trie.insert("mirage mid smoke", {"label": "Mirage Mid Smoke", "priority": 50})
        trie.insert("Mirage B-Split", {"label": "Mirage B-Split", "priority": 75})
        trie.insert("mirage", {"label": "Mirage Map", "priority": 100})
        trie.insert("mira", {"label": "Mira Player", "priority": 10})

        exact = trie.search_exact("MIRAGE")
        assert len(exact) == 1 and exact[0]["label"] == "Mirage Map"
        assert trie.search_exact("mir") == []

        # Autocomplete limit and priority ranking
        ac_top2 = trie.autocomplete("MIR", limit=2)
        assert [item["label"] for item in ac_top2] == ["Mirage Map", "Mirage A-Execute"]
        ac_all = trie.autocomplete("mirage", limit=8)
        assert [item["label"] for item in ac_all] == [
            "Mirage Map",
            "Mirage A-Execute",
            "Mirage B-Split",
            "Mirage Mid Smoke",
        ]
        assert trie.autocomplete("unknown", limit=8) == []
        assert trie.autocomplete("mir", limit=0) == []

        # Frequency fallback ranking when priority is omitted
        freq_trie = Trie()
        freq_trie.insert("ak47", {"item": "ak47"})
        freq_trie.insert("awp", {"item": "awp"})
        freq_trie.insert("awp", {"item": "awp"})
        freq_trie.insert("awp", {"item": "awp"})
        freq_res = freq_trie.autocomplete("a", limit=5)
        assert freq_res[0]["item"] == "awp"

        # Deletion and branch pruning without breaking shared prefixes
        assert trie.delete("mirage mid smoke") is True
        assert trie.search_exact("mirage mid smoke") == []
        # Ensure "mirage" and "mira" still work
        assert len(trie.search_exact("mirage")) == 1
        assert len(trie.search_exact("mira")) == 1
        # Verify "m" branch under "mirage " was pruned while "a" and "b" remain
        mirage_node = trie.root
        for ch in "mirage":
            mirage_node = mirage_node.children[ch]
        assert " " in mirage_node.children
        space_node = mirage_node.children[" "]
        assert "m" not in space_node.children
        assert "a" in space_node.children and "b" in space_node.children
        # Verify an exclusive child branch prunes all the way back to "mirage"
        trie.insert("mirage_orphan", {"label": "Orphan"})
        assert "_" in mirage_node.children
        assert trie.delete("mirage_orphan") is True
        assert "_" not in mirage_node.children
        # Verify deleting "mira" leaves "mirage" intact
        assert trie.delete("mira") is True
        assert trie.search_exact("mira") == []
        assert len(trie.search_exact("mirage")) == 1

    def _test_min_heap() -> None:
        heap = MinHeap()
        assert heap.is_empty() is True
        assert heap.pop() is None
        assert heap.peek() is None

        # Equal-score dict tie-breaking without TypeError
        heap.push(10.0, {"a": 1})
        heap.push(10.0, {"b": 2})
        heap.push(5.0, {"c": 3})
        heap.push(10.0, {"d": 4})

        assert heap.size() == 4
        assert heap.peek() == (5.0, {"c": 3})
        assert heap.pop() == (5.0, {"c": 3})
        assert heap.pop() == (10.0, {"a": 1})
        assert heap.pop() == (10.0, {"b": 2})
        assert heap.pop() == (10.0, {"d": 4})
        assert heap.is_empty() is True

        # get_top_k verification
        zones = [
            (12.4, {"zone": "B Apps"}),
            (41.8, {"zone": "A Ramp"}),
            (8.2, {"zone": "Underpass"}),
            (27.5, {"zone": "Mid Window"}),
            (35.0, {"zone": "CT Spawn"}),
        ]
        top3 = heap.get_top_k(zones, 3)
        assert [z["zone"] for z in top3] == ["A Ramp", "CT Spawn", "Mid Window"]
        assert heap.get_top_k(zones, 0) == []
        assert heap.get_top_k([], 3) == []

    def _test_sorting_and_search() -> None:
        # Edge cases: empty and single element
        for fn in (quick_sort, merge_sort, heap_sort):
            assert fn([], "score", descending=True) == []
            assert fn([], "score", descending=False) == []
            single = [{"id": 1, "score": 42}]
            assert fn(single, "score", descending=True) == [{"id": 1, "score": 42}]
            assert fn(single, "score", descending=False) == [{"id": 1, "score": 42}]

        # 10,000 items with heavy duplicate keys
        rng = random.Random(1337)
        dataset = [
            {"id": idx, "score": float(rng.choice([0, 10, 25, 50, 50, 75, 100, 100]))}
            for idx in range(10000)
        ]
        snapshot = list(dataset)

        for desc in (True, False):
            q_res = quick_sort(dataset, "score", descending=desc)
            m_res = merge_sort(dataset, "score", descending=desc)
            h_res = heap_sort(dataset, "score", descending=desc)

            assert dataset == snapshot, "Sorting mutated input list"
            q_scores = [x["score"] for x in q_res]
            m_scores = [x["score"] for x in m_res]
            h_scores = [x["score"] for x in h_res]
            assert q_scores == m_scores == h_scores

            for idx in range(len(q_scores) - 1):
                if desc:
                    assert q_scores[idx] >= q_scores[idx + 1]
                else:
                    assert q_scores[idx] <= q_scores[idx + 1]

        # binary_search_tick verification
        assert binary_search_tick([], 100) == -1
        ticks = [64, 128, 256, 512, 1024]
        assert binary_search_tick(ticks, 0) == 0
        assert binary_search_tick(ticks, 64) == 0
        assert binary_search_tick(ticks, 1024) == 4
        assert binary_search_tick(ticks, 9999) == 4
        assert binary_search_tick(ticks, 256) == 2
        assert binary_search_tick(ticks, 150) == 1  # closer to 128 than 256
        assert binary_search_tick(ticks, 240) == 2  # closer to 256 than 128
        # Equidistant tie (96 is 32 away from 64 and 128) -> floor index 0
        assert binary_search_tick(ticks, 96) == 0

    _audit_forbidden_builtins(__file__)
    _test_avl()
    _test_trie()
    _test_min_heap()
    _test_sorting_and_search()
    print("ZOULLES PHASE 1 VERIFIED SUCCESSFULLY")
