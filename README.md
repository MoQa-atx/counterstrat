# CounterStrat

CounterStrat is a desktop Counter-Strike 2 (CS2) 2D Match Replay Analyzer, Deterministic Macro AI Coach, and Interactive Phased Tactic Board built with Python 3.11+ and PySide6 (Qt6).

## Key Features

- **60 FPS Interpolated 2D Match Replay**: Parses real FACEIT, Premier, and HLTV `.dem` files asynchronously in a background worker without freezing the UI, featuring smooth player/yaw/grenade interpolation, live gunfire tracers, in-flight grenade icon badges, and real round progression.
- **HLTV-Style Broadcast HUD & Vector Killfeed**: Live T/CT score header, C4 countdown and defuse indicators, CS2 numbered spectator tokens (`1`-`10`), authentic white vector weapon and modifier silhouettes (Headshot, Wallbang, Through Smoke, No-Scope, Flash Assist), and an authentic `Tab` CS2 scoreboard.
- **Reactive Multi-Map Macro AI Coach & 6-Rule Mistake Scanner**: Uses custom weighted tactical graphs (BFS clustering, Dijkstra site-risk evaluation, risk-weighted A* pathfinding) across all active competitive maps (`de_mirage`, `de_inferno`, `de_dust2`, `de_nuke`, `de_vertigo`, `de_ancient`, `de_anubis`, `de_overpass`, `de_train`).
- **Round Economy Advisor & Personal Heatmaps**: Evaluates team bank, consecutive loss bonus, reset risk, and loadout tiers using a custom from-scratch `AVLTree`, alongside 128x128 positional, utility, and combat heatmaps.
- **Interactive Phased Tactic Board**: Unified editable board supporting freehand pen, directional arrows, sightlines, smoke/molotov/flash/HE throw arcs, C4 placement, spawnable T/CT players, text callouts, eraser, Undo/Redo (`ActionStack`), phased playback (`TaskQueue`), and `STRAT-V1` ShareCodes.

---

## Download & Run (GitHub Releases - No Python Required)

1. Download `CounterStrat_v1.0.0_Win64.zip` from the Releases page of `MoQa-atx/counterstrat`.
2. Extract the entire ZIP archive to a folder on your PC (do not run directly from inside the ZIP).
3. Double-click `CounterStrat\CounterStrat.exe` to launch.

*Windows SmartScreen Note*: Because this standalone release is unsigned, Windows Defender SmartScreen may show a warning on first launch. Click **More info** -> **Run anyway** to start CounterStrat. User data (recent matches and demo cache) is stored cleanly in `%APPDATA%\CounterStrat`.

---

## Run from Source

Requires Python 3.11+ on Windows:

```bat
Launch_CounterStrat.bat
```

`Launch_CounterStrat.bat` automatically creates `.venv`, installs `requirements.txt` on first run, and starts CounterStrat without a console window.

---

## Building a Standalone Release

```powershell
python scripts/build_release.py
```

This generates `assets/app_icon.ico`, builds `dist/CounterStrat/CounterStrat.exe` via PyInstaller (`--onedir --windowed`), and packages `release/CounterStrat_v1.0.0_Win64.zip`.

---

## Keyboard Shortcuts

| Scope | Shortcut | Action |
| :--- | :--- | :--- |
| **Global** | `Ctrl + O` | Open `.dem` Replay |
| **Global** | `Ctrl + W` | Close Demo / Return to Main Menu |
| **Global** | `F11` | Toggle Fullscreen |
| **Global** | `F1` / `?` | Open Keyboard Shortcuts Reference |
| **Camera** | `Wheel` / `+` / `-` | Zoom In / Out |
| **Camera** | `0` / `R` | Reset Camera View |
| **Camera** | `Right / Mid Drag` | Pan Map (`Space + Drag` in Tactic Board) |
| **Replay** | `Space` | Play / Pause (60 FPS) |
| **Replay** | `Left` / `Right` | Step 1 Frame (`Shift + Left/Right`: 5 Seconds) |
| **Replay** | `[` / `]` | Decrease / Increase Playback Speed |
| **Replay** | `Tab` | Authentic CS2 Scoreboard Overlay |
| **Replay** | `M` | Toggle All-Map Callouts Overlay |
| **Replay** | `F` | Switch Floor (`de_nuke` / `de_vertigo`) |
| **Replay** | `A` / `G` / `H` / `S` | AI Coach / Graph X-Ray / Heatmap / Sound Radius |
| **Tactic Board** | `V` / `P` / `A` / `L` | Select / Pen / Arrow / Straight Line |
| **Tactic Board** | `5` / `6` / `7` / `8` / `9` | Smoke / Molotov / Flash / HE / C4 |
| **Tactic Board** | `T` / `C` / `X` / `E` | Spawn T / Spawn CT / Text Note / Eraser |
| **Tactic Board** | `Ctrl + Z` / `Ctrl + Y` | Undo / Redo |
| **Tactic Board** | `Del` / `Ctrl + D` / `Ctrl + S` | Delete / Duplicate / Export ShareCode |

---

## Architecture & From-Scratch Data Structures

CounterStrat is built on a decoupled `LayerStack` (`BaseRenderLayer`), a thread-safe Singleton Qt `EventBus`, and a fault-tolerant `SafeModuleBridge` (`6/6` live modules). Core algorithms and data structures are implemented from scratch without Python's built-in `sorted()`, `list.sort()`, `heapq`, `collections.deque`, `bisect`, `queue.Queue`, or `functools.lru_cache`:

- `core/graph_engine.py`: Custom Adjacency List `MapGraph`, `CustomMinPriorityQueue`, `CustomFIFOQueue`, BFS clustering, Dijkstra, and risk-weighted A*.
- `core/ds_library.py`: Custom `AVLTree`, `Trie`, `MinHeap`, iterative median-of-three `quick_sort`, `merge_sort`, `heap_sort`, and `binary_search_tick`.
- `core/io_and_structures.py`: Custom `ActionStack`, `TaskQueue`, `LRUCache`, and background `DemoLoadWorker` (`QThread`).
