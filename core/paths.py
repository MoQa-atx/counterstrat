"""Frozen-safe resource and user-data path routing for CounterStrat.

Resolves bundled read-only assets (radars, map banners, fonts, config JSONs)
cleanly both when running from source and inside a PyInstaller --onedir bundle,
and routes all writable user data (recent matches, cache, exports, logs) to
%APPDATA%\\CounterStrat.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys


_LEGACY_APP_DIRS: tuple[str, ...] = ("CS2StratLab", "CS2 StratLab")


def get_bundle_root() -> Path:
    """Return the root directory containing bundled assets/ and config/ folders."""
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass).resolve()
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def resource_path(relative_path: str | Path) -> Path:
    """Resolve a bundled read-only asset or config file relative to bundle root."""
    rel = Path(relative_path)
    if rel.is_absolute():
        return rel
    candidate = get_bundle_root() / rel
    if candidate.exists():
        return candidate
    if getattr(sys, "frozen", False):
        exe_candidate = Path(sys.executable).resolve().parent / rel
        if exe_candidate.exists():
            return exe_candidate
    return candidate


def get_user_data_dir() -> Path:
    """Return writable %APPDATA%\\CounterStrat directory, migrating legacy data if found."""
    appdata = os.environ.get("APPDATA", "").strip()
    if appdata:
        base_dir = Path(appdata)
    else:
        base_dir = Path.home() / "AppData" / "Roaming"

    user_dir = base_dir / "CounterStrat"
    user_dir.mkdir(parents=True, exist_ok=True)

    target_recent = user_dir / "recent_matches.json"
    if not target_recent.is_file():
        for legacy_name in _LEGACY_APP_DIRS:
            legacy_dir = base_dir / legacy_name
            for fname in ("recent_matches.json", "recent_demos.json"):
                legacy_file = legacy_dir / fname
                if legacy_file.is_file():
                    try:
                        shutil.copy2(legacy_file, target_recent)
                        break
                    except OSError:
                        pass
            if target_recent.is_file():
                break

    return user_dir
