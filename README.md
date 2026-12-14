# CounterStrat

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![PySide6](https://img.shields.io/badge/PySide6-Qt6-41CD52?style=flat-square&logo=qt&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows%20x64-0078D6?style=flat-square)
![Release](https://img.shields.io/badge/Release-v1.0.0-4C8BF5?style=flat-square)

CounterStrat is a desktop Counter-Strike 2 (CS2) 2D match replay analyzer, deterministic macro AI coach, and interactive phased tactic board built with PySide6 (Qt6) and from-scratch data structures.

![CounterStrat Live 2D Replay](docs/screenshots/replay_live.png)

---

## Download & Run (No Python Required)

1. Download **`CounterStrat_v1.0.0_Win64.zip`** from [GitHub Releases](https://github.com/MoQa-atx/counterstrat/releases).
2. Extract the archive to any folder on your PC (do not launch directly from inside the ZIP).
3. Run `CounterStrat\CounterStrat.exe`.

*Windows SmartScreen Note*: Because the standalone binary is unsigned, Windows Defender SmartScreen may prompt on first run. Click **More info -> Run anyway** to launch. User settings, recent matches, and cache data are stored in `%APPDATA%\CounterStrat`.

---

## Core Features

### 60 FPS 2D Replay & Isolated Demo Engine
- **Zero-Freeze Multiprocessing Parser**: Runs `demoparser2` inside an isolated spawned OS process with chunked IPC streaming and zero-copy `Signal(object)` handoff so the Qt GUI thread stays responsive (< 80 ms max stall on 230+ MB `.dem` files).
- **Smooth 60 FPS Interpolation**: Interpolates player positions, shortest-angle yaw cones, mid-air grenade icons with trajectory trails, and bomb/utility timers continuously between sampled ticks.
- **Official CS2 Assets & Direct `QPainter` Killfeed**: Renders official Valve CS2 transparent white weapon and killfeed modifier icons (Headshot, Wallbang, Through Smoke, No-Scope, Flash Assist) directly via `QPainter` with 1:1 `player_death` parity, 10-row rapid-stack support, and `round_start` boundary clearing.
- **14 Classic & FACEIT Maps**: Includes calibrated 1024x1024 radars, Fandom showcase banners, workshop path normalization (`workshop/.../de_cache -> de_cache`), and toggleable callout overlays (`M`) across Mirage, Inferno, Dust II, Nuke, Vertigo, Ancient, Anubis, Overpass, Train, Cache, Cobblestone, Tuscan, Office, and Italy.

### Authentic CS2 Scoreboard & Economy Advisor
- Hold or tap `Tab` to view live CT/T rosters with spectator slot numbers (`[1]`–`[10]`), live cash (`$`), `K/D/A`, `HS%`, `DMG`, `ADR`, team bank/equipment totals, and the 24-round history strip.
- Evaluates round buy calls (`FULL BUY`, `FORCE BUY`, `HALF BUY`, `FULL ECO`), consecutive loss bonus, reset risk, and per-tier loadouts using a custom `AVLTree`.

![CounterStrat CS2 Scoreboard](docs/screenshots/scoreboard.png)

### Graph-Based Macro AI Coach & 6-Rule Mistake Scanner
- Builds weighted tactical `MapGraph` models for every supported map, dynamically weighting enemy angles, active smokes, and lethal molotovs.
- Runs BFS team clustering, Dijkstra site-risk comparison, and risk-weighted A* pathfinding to react to live bomb state, timer pressure, man advantage, dropped C4, and remaining utility inventory.
- Scans match frames against 6 deterministic mistake rules (`UNTRADED_ISOLATED_DEATH`, `BOMB_CARRIER_SOLO_ENTRY`, `WASTED_UTILITY_ON_DEATH`, `TEAM_FLASH_BLUNDER`, `DRY_PEEK_WITHOUT_UTILITY`, `LATE_SITE_ROTATION`).

### Interactive Phased Tactic Board
- Unified editable object model supporting spawnable T/CT players, freehand pen, solid/dashed arrows, sightlines, Smoke/Molotov/Flash/HE throw arcs with accurate CS2 radii, C4 placement, text callouts, eraser, `ActionStack` Undo/Redo, `TaskQueue` phase playback, and `STRAT-V1` ShareCodes.
- Seamless **`Send to Tactic Board`** and **`Back to Replay` (`Alt+Left`)** round-trip preserves the active demo session and exact paused frame without re-parsing.

![CounterStrat Interactive Tactic Board](docs/screenshots/tactic_board.png)

### Main Menu & Quick Navigation
- 14-map Fandom banner grid for one-click Tactic Board launch, prefix-indexed `Trie` quick search, and persistent `LRUCache` Recent Matches history with per-row delete and Clear All.

![CounterStrat Main Menu](docs/screenshots/main_menu.png)

---

## Data Structures & Architecture

All core algorithms and data structures are implemented from scratch without Python's built-in `sorted()`, `list.sort()`, `heapq`, `collections.deque`, `bisect`, `queue.Queue`, or `functools.lru_cache`:

| Module | Custom Data Structure / Algorithm | Application Role |
| :--- | :--- | :--- |
| `core/ds_library.py` | Iterative 3-Way Median-of-Three `quick_sort` | Ordering match kills, scoreboard rosters, and mistake severity |
| `core/ds_library.py` | `binary_search_tick` | O(log N) timeline scrubbing and killfeed range queries |
| `core/ds_library.py` | `AVLTree` | Balanced loadout tier lookup in `EconomyAdvisor` |
| `core/ds_library.py` | `Trie` | Instant prefix autocomplete in Main Menu Quick Search |
| `core/ds_library.py` | `MinHeap`, `merge_sort`, `heap_sort` | Priority ordering and benchmarked sorting suite |
| `core/graph_engine.py` | `MapGraph`, `CustomFIFOQueue`, `CustomMinPriorityQueue` | BFS team clustering, Dijkstra site risk, and risk-weighted A* routing |
| `core/io_and_structures.py` | `ActionStack`, `TaskQueue`, `LRUCache` | Tactic Board Undo/Redo, phased playback queue, and match/recent caching |

---

## Run from Source & Build Release

Requires Python 3.11+ on Windows:

```bat
Launch_CounterStrat.bat
```

Or run manually:

```powershell
pip install -r requirements.txt
python main.py
```

To package a standalone Windows x64 release (`dist/CounterStrat/CounterStrat.exe` and `release/CounterStrat_v1.0.0_Win64.zip`):

```powershell
python scripts/build_release.py
```

---

## Keyboard Shortcuts

| Scope | Shortcut | Action |
| :--- | :--- | :--- |
| **Global** | `Ctrl + O` / `Ctrl + W` | Open `.dem` Replay / Return to Main Menu |
| **Global** | `F11` / `F1` | Toggle Fullscreen / Keyboard Shortcuts Reference |
| **Camera** | `Wheel` / `+` / `-` / `R` | Zoom In / Zoom Out / Reset Camera View |
| **Camera** | `Right / Mid Drag` | Pan Map (`Space + Drag` in Tactic Board) |
| **Replay** | `Space` / `Left` / `Right` | Play-Pause (60 FPS) / Step 1 Frame (`Shift`: 5s) |
| **Replay** | `[` / `]` / `Tab` | Playback Speed / Authentic CS2 Scoreboard |
| **Replay** | `M` / `F` | Toggle Map Callouts / Switch Floor (Nuke, Vertigo) |
| **Replay** | `A` / `G` / `H` / `S` | AI Coach / Graph X-Ray / Heatmap / Sound Radius |
| **Tactic Board** | `Alt + Left` | Back to Active Demo Replay |
| **Tactic Board** | `V` / `P` / `A` / `L` | Select / Freehand Pen / Arrow / Straight Line |
| **Tactic Board** | `5` / `6` / `7` / `8` / `9` | Smoke / Molotov / Flash / HE / C4 |
| **Tactic Board** | `T` / `C` / `X` / `E` | Spawn T / Spawn CT / Text Callout / Eraser |
| **Tactic Board** | `Ctrl + Z` / `Ctrl + Y` / `Del` | Undo / Redo / Delete Selected |

---

## Contributors

- **MoQa** — Lead Architect (Core Engine, Graph/A* Macro AI Coach, 2D Vector Renderer, System Integration & Release)
- **Bero** — Demo Ingestion Pipeline, I/O Structures, Phased Tactic Board & HUD Panels
- **Zoulles** — From-Scratch Data Structures Library, Economy Advisor, Personal Heatmap Engine & Benchmarks
