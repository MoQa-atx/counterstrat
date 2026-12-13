"""Standalone Windows 64-bit GitHub Release builder for CounterStrat.

Generates a tactical vector application icon (assets/app_icon.ico), invokes
PyInstaller in --onedir --windowed mode with all bundled assets, configs,
demoparser2 binaries, and hidden module imports, and packages the output into
release/CounterStrat_v1.0.0_Win64.zip.
"""

from __future__ import annotations

import os
from pathlib import Path
import struct
import subprocess
import sys
import zipfile


ROOT_DIR = Path(__file__).resolve().parent.parent
APP_NAME = "CounterStrat"
VERSION = "1.0.0"
ICON_PATH = ROOT_DIR / "assets" / "app_icon.ico"
DIST_APP_DIR = ROOT_DIR / "dist" / APP_NAME
RELEASE_DIR = ROOT_DIR / "release"
RELEASE_ZIP = RELEASE_DIR / f"{APP_NAME}_v{VERSION}_Win64.zip"

HIDDEN_IMPORTS: tuple[str, ...] = (
    "core",
    "core.ds_library",
    "core.event_bus",
    "core.graph_engine",
    "core.io_and_structures",
    "core.paths",
    "engines",
    "engines.ai_coach_and_scanner",
    "engines.economy_and_heatmap",
    "engines.tactic_board_engine",
    "ui",
    "ui.fonts",
    "ui.icons",
    "ui.map_canvas",
    "ui.panels_and_hud",
    "ui.render_layers",
    "ui.weapon_icons",
)


def _write_ico_from_png_bytes(ico_path: Path, png_blobs: list[tuple[int, bytes]]) -> None:
    """Write a standards-compliant multi-resolution PNG-embedded Windows .ico file."""
    count = len(png_blobs)
    header = struct.pack("<HHH", 0, 1, count)
    offset = 6 + 16 * count
    entries: list[bytes] = []
    payloads: list[bytes] = []
    for size, data in png_blobs:
        dim = 0 if size >= 256 else size
        entries.append(struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset))
        payloads.append(data)
        offset += len(data)
    ico_path.parent.mkdir(parents=True, exist_ok=True)
    ico_path.write_bytes(header + b"".join(entries) + b"".join(payloads))


def generate_app_icon(ico_path: Path) -> Path:
    """Generate a crisp tactical crosshair/radar .ico file via PySide6 QPainter."""
    if ico_path.is_file() and ico_path.stat().st_size > 256:
        return ico_path

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
    from PySide6.QtGui import QBrush, QColor, QGuiApplication, QPainter, QPen, QPixmap

    app = QGuiApplication.instance()
    owns_app = app is None
    if owns_app:
        app = QGuiApplication(sys.argv[:1])

    png_blobs: list[tuple[int, bytes]] = []
    for sz in (256, 64, 48, 32, 16):
        pm = QPixmap(sz, sz)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        s = sz / 64.0
        p.scale(s, s)

        # Obsidian rounded tactical badge
        p.setBrush(QBrush(QColor("#0D1117")))
        p.setPen(QPen(QColor("#2A3548"), 2.2))
        p.drawRoundedRect(QRectF(3.0, 3.0, 58.0, 58.0), 12.0, 12.0)

        # Outer steel-blue radar ring
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor("#4C8BF5"), 2.6))
        p.drawEllipse(QPointF(32.0, 32.0), 19.0, 19.0)

        # Inner tactical ring
        p.setPen(QPen(QColor("#D49B38"), 1.8))
        p.drawEllipse(QPointF(32.0, 32.0), 9.0, 9.0)

        # Precision crosshair ticks
        p.setPen(QPen(QColor("#EDF0F5"), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(32.0, 8.0), QPointF(32.0, 18.0))
        p.drawLine(QPointF(32.0, 46.0), QPointF(32.0, 56.0))
        p.drawLine(QPointF(8.0, 32.0), QPointF(18.0, 32.0))
        p.drawLine(QPointF(46.0, 32.0), QPointF(56.0, 32.0))

        # Center precision dot
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor("#D94B4B")))
        p.drawEllipse(QPointF(32.0, 32.0), 3.0, 3.0)
        p.end()

        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        pm.save(buf, "PNG")
        buf.close()
        png_blobs.append((sz, bytes(ba.data())))

    _write_ico_from_png_bytes(ico_path, png_blobs)
    print(f"[Build] Generated tactical application icon: {ico_path}")
    return ico_path


def run_pyinstaller(icon_path: Path) -> None:
    """Invoke PyInstaller --onedir --windowed to build dist/CounterStrat/CounterStrat.exe."""
    cmd: list[str] = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--onedir",
        "--windowed",
        "--noconfirm",
        "--clean",
        "--name",
        APP_NAME,
        "--icon",
        str(icon_path),
        "--add-data",
        "assets;assets",
        "--add-data",
        "config;config",
        "--collect-all",
        "demoparser2",
    ]
    for mod in HIDDEN_IMPORTS:
        cmd.extend(["--hidden-import", mod])
    cmd.append("main.py")

    print("[Build] Running PyInstaller...")
    subprocess.run(cmd, cwd=str(ROOT_DIR), check=True)

    exe_path = DIST_APP_DIR / f"{APP_NAME}.exe"
    if not exe_path.is_file():
        raise RuntimeError(f"Expected executable not found after build: {exe_path}")
    print(f"[Build] Built executable: {exe_path}")


def package_release_zip() -> Path:
    """Zip dist/CounterStrat/ into release/CounterStrat_v1.0.0_Win64.zip."""
    RELEASE_DIR.mkdir(parents=True, exist_ok=True)
    if RELEASE_ZIP.is_file():
        RELEASE_ZIP.unlink()

    with zipfile.ZipFile(RELEASE_ZIP, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for file_path in DIST_APP_DIR.rglob("*"):
            if file_path.is_file():
                arcname = Path(APP_NAME) / file_path.relative_to(DIST_APP_DIR)
                zf.write(file_path, arcname.as_posix())

    size_mb = RELEASE_ZIP.stat().st_size / (1024.0 * 1024.0)
    print(f"[Build] Packaged release archive: {RELEASE_ZIP} ({size_mb:.2f} MB)")
    return RELEASE_ZIP


def main() -> int:
    icon_path = generate_app_icon(ICON_PATH)
    run_pyinstaller(icon_path)
    package_release_zip()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
