"""Typography loader for CS2 StratLab (local Inter + JetBrains Mono with safe fallbacks).

Loads official open-source variable TTF fonts from assets/fonts/ via QFontDatabase
and applies clean global typography to QApplication. Falls back automatically to
modern Windows system fonts when font files are absent.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication

_UI_FONT_FAMILY: str = "Segoe UI"
_MONO_FONT_FAMILY: str = "Consolas"
_FONTS_LOADED: bool = False


def get_ui_font_family() -> str:
    """Return the active UI sans-serif font family name."""
    return _UI_FONT_FAMILY


def get_mono_font_family() -> str:
    """Return the active monospace font family name for scores, timers, and stats."""
    return _MONO_FONT_FAMILY


def make_ui_font(point_size: int = 10, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    """Create a styled UI QFont using the loaded primary family."""
    font = QFont(_UI_FONT_FAMILY, int(point_size))
    font.setWeight(weight)
    return font


def make_mono_font(point_size: int = 9, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    """Create a styled tabular monospace QFont for numeric telemetry."""
    font = QFont(_MONO_FONT_FAMILY, int(point_size))
    font.setWeight(weight)
    font.setStyleHint(QFont.StyleHint.Monospace)
    return font


def load_app_fonts(app: QApplication | None = None) -> tuple[str, str]:
    """Load local assets/fonts TTFs into QFontDatabase and apply global app font.

    Returns:
        Tuple of ``(ui_family, mono_family)``.
    """
    global _UI_FONT_FAMILY, _MONO_FONT_FAMILY, _FONTS_LOADED

    if _FONTS_LOADED:
        if app is not None:
            app.setFont(make_ui_font(10))
        return (_UI_FONT_FAMILY, _MONO_FONT_FAMILY)

    root_dir = Path(__file__).resolve().parent.parent
    fonts_dir = root_dir / "assets" / "fonts"

    loaded_ui: str | None = None
    loaded_mono: str | None = None

    if fonts_dir.is_dir():
        for ttf in fonts_dir.iterdir():
            if not ttf.is_file() or ttf.suffix.lower() not in (".ttf", ".otf"):
                continue
            font_id = QFontDatabase.addApplicationFont(str(ttf))
            if font_id < 0:
                continue
            families = QFontDatabase.applicationFontFamilies(font_id)
            for fam in families:
                low = fam.lower()
                if "jetbrains" in low and "mono" in low and loaded_mono is None:
                    loaded_mono = fam
                elif "inter" in low and loaded_ui is None:
                    loaded_ui = fam

    available = set(QFontDatabase.families())
    if loaded_ui is not None:
        _UI_FONT_FAMILY = loaded_ui
    elif "Inter" in available:
        _UI_FONT_FAMILY = "Inter"
    elif "Segoe UI Variable Text" in available:
        _UI_FONT_FAMILY = "Segoe UI Variable Text"
    else:
        _UI_FONT_FAMILY = "Segoe UI"

    if loaded_mono is not None:
        _MONO_FONT_FAMILY = loaded_mono
    elif "JetBrains Mono" in available:
        _MONO_FONT_FAMILY = "JetBrains Mono"
    elif "Cascadia Mono" in available:
        _MONO_FONT_FAMILY = "Cascadia Mono"
    else:
        _MONO_FONT_FAMILY = "Consolas"

    _FONTS_LOADED = True
    if app is not None:
        base_font = make_ui_font(10)
        base_font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        app.setFont(base_font)

    return (_UI_FONT_FAMILY, _MONO_FONT_FAMILY)
