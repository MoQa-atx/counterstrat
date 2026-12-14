"""Extract official Counter-Strike 2 transparent white weapon & killfeed icons.

Priority 1: Extracts authentic Panorama .vsvg_c / .svg equipment icons directly
from the local Steam CS2 installation (game/csgo/pak01_dir.vpk), carving the
embedded <svg>...</svg> XML payload and rasterizing via PySide6.QtSvg into
pure white (#FFFFFF) tightly cropped 96px-tall transparent PNGs under
assets/weapon_icons/.

Priority 2: Falls back to SteamDatabase/GameTracking-CS2 raw GitHub SVGs when
local CS2 VPK is unavailable or lacks a specific key.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import sys
import urllib.request

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QByteArray, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer


ROOT_DIR = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT_DIR / "assets" / "weapon_icons"
TARGET_HEIGHT = 96

# Canonical output key -> ordered candidate VPK stems inside panorama/images/icons/equipment/
ICON_KEY_CANDIDATES: dict[str, tuple[str, ...]] = {
    # Rifles & Snipers
    "ak47": ("ak47",),
    "m4a1": ("m4a1",),
    "m4a1_silencer": ("m4a1_silencer",),
    "awp": ("awp",),
    "ssg08": ("ssg08",),
    "galilar": ("galilar",),
    "famas": ("famas",),
    "aug": ("aug",),
    "sg556": ("sg556",),
    "scar20": ("scar20",),
    "g3sg1": ("g3sg1",),
    # SMGs
    "mp9": ("mp9",),
    "mac10": ("mac10",),
    "mp7": ("mp7",),
    "mp5sd": ("mp5sd",),
    "ump45": ("ump45",),
    "p90": ("p90",),
    "bizon": ("bizon",),
    # Heavy
    "xm1014": ("xm1014",),
    "nova": ("nova",),
    "mag7": ("mag7",),
    "sawedoff": ("sawedoff",),
    "negev": ("negev",),
    "m249": ("m249",),
    # Pistols
    "deagle": ("deagle",),
    "usp_silencer": ("usp_silencer",),
    "glock": ("glock",),
    "hkp2000": ("hkp2000",),
    "p250": ("p250",),
    "fiveseven": ("fiveseven",),
    "tec9": ("tec9",),
    "cz75a": ("cz75a",),
    "elite": ("elite",),
    "revolver": ("revolver",),
    # Utility & Gear
    "knife": ("knife", "knife_default_ct", "bayonet"),
    "knife_t": ("knife_t", "knife"),
    "taser": ("taser",),
    "hegrenade": ("hegrenade",),
    "flashbang": ("flashbang",),
    "smokegrenade": ("smokegrenade",),
    "molotov": ("molotov",),
    "incgrenade": ("incgrenade",),
    "inferno": ("inferno", "molotov"),
    "decoy": ("decoy",),
    "c4": ("c4",),
    "planted_c4": ("planted_c4", "c4"),
    "defuser": ("defuser",),
    "kevlar": ("kevlar",),
    "assaultsuit": ("assaultsuit", "kevlar"),
    # Killfeed Modifiers
    "headshot": ("icon_headshot", "headshot"),
    "penetrated": ("penetrate", "penetrated"),
    "thru_smoke": ("smoke_kill", "thru_smoke"),
    "noscope": ("noscope",),
    "attacker_blind": ("blind_kill", "attacker_blind"),
    "assisted_flash": ("flashkill", "blind_kill", "flashbang"),
}

_GITHUB_SVG_BASE = (
    "https://raw.githubusercontent.com/SteamDatabase/GameTracking-CS2/master/"
    "game/csgo/pak01_dir/panorama/images/icons/equipment"
)


def _find_cs2_vpk() -> Path | None:
    """Locate local CS2 pak01_dir.vpk across standard Steam libraries."""
    candidates: list[Path] = [
        Path(r"C:\Program Files (x86)\Steam\steamapps\common\Counter-Strike Global Offensive\game\csgo\pak01_dir.vpk"),
        Path(r"C:\Program Files\Steam\steamapps\common\Counter-Strike Global Offensive\game\csgo\pak01_dir.vpk"),
        Path(r"D:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\game\csgo\pak01_dir.vpk"),
        Path(r"E:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\game\csgo\pak01_dir.vpk"),
    ]
    vdf = Path(r"C:\Program Files (x86)\Steam\steamapps\libraryfolders.vdf")
    if vdf.is_file():
        try:
            text = vdf.read_text(encoding="utf-8", errors="ignore")
            for match in re.findall(r'"path"\s+"([^"]+)"', text):
                lib = Path(match.replace("\\\\", "\\"))
                candidates.append(lib / "steamapps" / "common" / "Counter-Strike Global Offensive" / "game" / "csgo" / "pak01_dir.vpk")
        except OSError:
            pass
    for c in candidates:
        if c.is_file():
            return c
    return None


def _carve_svg_bytes(raw_bytes: bytes) -> bytes | None:
    """Carve exact <svg ...>...</svg> UTF-8 XML payload out of Source 2 .vsvg_c binary."""
    start = raw_bytes.find(b"<svg")
    if start < 0:
        return None
    end = raw_bytes.rfind(b"</svg>")
    if end < 0 or end <= start:
        return None
    return raw_bytes[start : end + 6]


def _render_svg_to_white_png(svg_bytes: bytes, out_path: Path, target_h: int = TARGET_HEIGHT) -> bool:
    """Rasterize SVG bytes into a tightly cropped pure-white (#FFFFFF) transparent PNG."""
    renderer = QSvgRenderer(QByteArray(svg_bytes))
    if not renderer.isValid():
        return False

    default_sz = renderer.defaultSize()
    vw = max(16.0, float(default_sz.width())) if default_sz.width() > 0 else 64.0
    vh = max(16.0, float(default_sz.height())) if default_sz.height() > 0 else 32.0

    # Render at generous working height first, then tightly crop and normalize height
    work_h = max(128, target_h * 2)
    work_w = max(32, int(round(work_h * (vw / vh))))

    img = QImage(work_w, work_h, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    painter = QPainter(img)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    renderer.render(painter, QRectF(0.0, 0.0, float(work_w), float(work_h)))
    painter.end()

    # Tint all non-transparent pixels to pure crisp white (#FFFFFF) preserving exact alpha
    white_img = QImage(work_w, work_h, QImage.Format.Format_ARGB32)
    white_img.fill(Qt.GlobalColor.transparent)
    wp = QPainter(white_img)
    wp.drawImage(0, 0, img)
    wp.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    wp.fillRect(0, 0, work_w, work_h, QColor(255, 255, 255, 255))
    wp.end()

    # Tight bounding box crop around non-transparent pixels
    min_x, min_y = work_w, work_h
    max_x, max_y = -1, -1
    for y in range(work_h):
        for x in range(work_w):
            if (white_img.pixel(x, y) >> 24) & 0xFF > 8:
                if x < min_x:
                    min_x = x
                if x > max_x:
                    max_x = x
                if y < min_y:
                    min_y = y
                if y > max_y:
                    max_y = y

    if max_x < min_x or max_y < min_y:
        return False

    pad = 2
    crop_rect = QRect(
        max(0, min_x - pad),
        max(0, min_y - pad),
        min(work_w - max(0, min_x - pad), (max_x - min_x + 1) + pad * 2),
        min(work_h - max(0, min_y - pad), (max_y - min_y + 1) + pad * 2),
    )
    cropped = white_img.copy(crop_rect)
    final_img = cropped.scaledToHeight(target_h, Qt.TransformationMode.SmoothTransformation)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    return bool(final_img.save(str(out_path), "PNG"))


def _download_github_svg(stem: str) -> bytes | None:
    """Fallback download of official CS2 SVG from SteamDatabase/GameTracking-CS2."""
    url = f"{_GITHUB_SVG_BASE}/{stem}.svg"
    req = urllib.request.Request(url, headers={"User-Agent": "CounterStrat/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = resp.read()
            if b"<svg" in data:
                return _carve_svg_bytes(data) or data
    except Exception:
        return None
    return None


def main() -> int:
    _app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    vpk_path = _find_cs2_vpk()
    vpk_index: dict[str, str] = {}
    pak = None
    if vpk_path is not None:
        try:
            import vpk  # type: ignore[import-not-found]
            pak = vpk.open(str(vpk_path))
            prefixes = (
                "panorama/images/icons/equipment/",
                "panorama/images/hud/deathnotice/",
            )
            for entry in pak:
                low = entry.lower()
                if any(low.startswith(p) for p in prefixes) and (low.endswith(".vsvg_c") or low.endswith(".svg")):
                    stem = Path(low).name
                    if stem.endswith(".vsvg_c"):
                        stem = stem[:-7]
                    elif stem.endswith(".svg"):
                        stem = stem[:-4]
                    vpk_index[stem] = entry
            print(f"[WeaponIcons] Indexed {len(vpk_index)} equipment SVGs from VPK: {vpk_path}")
        except Exception as exc:
            print(f"[WeaponIcons] VPK open warning: {exc}")
            pak = None

    vpk_count = 0
    online_count = 0
    missing: list[str] = []

    for key, candidates in ICON_KEY_CANDIDATES.items():
        out_png = OUT_DIR / f"{key}.png"
        svg_bytes: bytes | None = None
        source = ""

        # Priority 1: Local CS2 VPK
        if pak is not None:
            for stem in candidates:
                vpk_entry = vpk_index.get(stem)
                if vpk_entry is not None:
                    try:
                        raw = pak.get_file(vpk_entry).read()
                        carved = _carve_svg_bytes(raw)
                        if carved is not None:
                            svg_bytes = carved
                            source = "VPK"
                            break
                    except Exception:
                        continue

        # Priority 2: Online SteamDatabase/GameTracking-CS2 fallback
        if svg_bytes is None:
            for stem in candidates:
                dl = _download_github_svg(stem)
                if dl is not None:
                    svg_bytes = dl
                    source = "ONLINE"
                    break

        if svg_bytes is not None and _render_svg_to_white_png(svg_bytes, out_png, TARGET_HEIGHT):
            if source == "VPK":
                vpk_count += 1
            else:
                online_count += 1
        else:
            missing.append(key)

    print(f"[WeaponIcons] Extracted {vpk_count} from VPK, {online_count} from online, {len(missing)} missing.")
    if missing:
        print(f"[WeaponIcons] Missing keys: {missing}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
