"""One-time utility to extract official CS2 radar PNGs from local Steam installation.

Searches standard Windows Steam library directories and Steam's libraryfolders.vdf
to locate Counter-Strike 2 (game/csgo), copies loose 1024px radar PNGs if present,
and extracts either 1024px PNGs or Source 2 RGBA8888/LZ4 *_radar_psd.vtex_c textures
from pak01_dir.vpk into cs2_stratlab/assets/maps/.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
from typing import Any

from PySide6.QtGui import QImage


TARGET_RADAR_FILES: tuple[str, ...] = (
    "de_mirage_radar.png",
    "de_inferno_radar.png",
    "de_dust2_radar.png",
    "de_nuke_radar.png",
    "de_nuke_lower_radar.png",
    "de_vertigo_radar.png",
    "de_vertigo_lower_radar.png",
    "de_ancient_radar.png",
    "de_anubis_radar.png",
    "de_overpass_radar.png",
    "de_train_radar.png",
    "de_train_lower_radar.png",
)

VPK_RADAR_PNG_PREFIX = "panorama/images/map_icons/screenshots/1024px/"
VPK_OVERHEAD_PREFIX = "panorama/images/overheadmaps/"


def _parse_library_folders_vdf(vdf_path: Path) -> list[Path]:
    """Extract Steam library root paths from libraryfolders.vdf."""
    roots: list[Path] = []
    if not vdf_path.is_file():
        return roots
    try:
        text = vdf_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return roots

    for match in re.finditer(r'"path"\s+"([^"]+)"', text):
        raw_path = match.group(1).replace("\\\\", "\\")
        candidate = Path(raw_path)
        if candidate.is_dir():
            roots.append(candidate)
    return roots


def find_cs2_csgo_dir() -> Path | None:
    """Locate the Counter-Strike 2 game/csgo directory across Steam libraries."""
    candidate_steam_roots: list[Path] = [
        Path(r"C:\Program Files (x86)\Steam"),
        Path(r"C:\Program Files\Steam"),
        Path(r"D:\Steam"),
        Path(r"D:\SteamLibrary"),
        Path(r"E:\Steam"),
        Path(r"E:\SteamLibrary"),
        Path(r"F:\SteamLibrary"),
        Path(r"G:\SteamLibrary"),
    ]

    vdf_candidates: list[Path] = [
        Path(r"C:\Program Files (x86)\Steam\steamapps\libraryfolders.vdf"),
        Path(r"C:\Program Files\Steam\steamapps\libraryfolders.vdf"),
        Path(r"D:\Steam\steamapps\libraryfolders.vdf"),
    ]
    for vdf in vdf_candidates:
        for parsed_root in _parse_library_folders_vdf(vdf):
            if parsed_root not in candidate_steam_roots:
                candidate_steam_roots.append(parsed_root)

    for root in candidate_steam_roots:
        csgo_dir = root / "steamapps" / "common" / "Counter-Strike Global Offensive" / "game" / "csgo"
        if csgo_dir.is_dir():
            return csgo_dir
    return None


def _ensure_vpk_module() -> Any:
    """Import the vpk package, installing it via pip if missing."""
    try:
        import vpk  # type: ignore[import-not-found]
        return vpk
    except ImportError:
        print("[INFO] Installing 'vpk' Python package...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "vpk"])
        import vpk  # type: ignore[import-not-found]
        return vpk


def _lz4_block_decompress(src: bytes) -> bytearray:
    """Decompress a raw LZ4 block into a bytearray."""
    out = bytearray()
    idx = 0
    length = len(src)
    while idx < length:
        token = src[idx]
        idx += 1

        lit_len = token >> 4
        if lit_len == 15:
            while idx < length:
                extra = src[idx]
                idx += 1
                lit_len += extra
                if extra != 255:
                    break
        out.extend(src[idx : idx + lit_len])
        idx += lit_len
        if idx >= length:
            break

        offset = src[idx] | (src[idx + 1] << 8)
        idx += 2
        if offset == 0:
            break

        match_len = (token & 0x0F) + 4
        if match_len == 19:
            while idx < length:
                extra = src[idx]
                idx += 1
                match_len += extra
                if extra != 255:
                    break

        start = len(out) - offset
        for k in range(match_len):
            out.append(out[start + k])
    return out


def _decode_vtex_c_to_png(vtex_bytes: bytes, output_png: Path) -> bool:
    """Decode a Source 2 overheadmap .vtex_c (RGBA8888 raw/LZ4 or embedded PNG) to PNG."""
    png_offset = vtex_bytes.find(b"\x89PNG\r\n\x1a\n")
    if png_offset >= 0:
        output_png.write_bytes(vtex_bytes[png_offset:])
        return True

    if len(vtex_bytes) < 24:
        return False

    file_size, _hdr_ver, _res_ver, blk_off, blk_cnt = struct.unpack_from("<IHHII", vtex_bytes, 0)
    pos = 8 + blk_off
    width = 1024
    height = 1024
    payload_offset = file_size

    for _ in range(blk_cnt):
        if pos + 12 > len(vtex_bytes):
            break
        btype = vtex_bytes[pos : pos + 4].decode("ascii", errors="replace")
        rel_off, bsize = struct.unpack_from("<II", vtex_bytes, pos + 4)
        abs_off = pos + 4 + rel_off
        if btype == "DATA" and abs_off + 36 <= len(vtex_bytes):
            (
                _ver,
                _flags,
                _rr,
                _rg,
                _rb,
                _ra,
                w,
                h,
                _d,
                _fmt,
                _mips,
                _pic_res,
                _extra_off,
                _extra_cnt,
            ) = struct.unpack_from("<HHffffHHHBBIII", vtex_bytes, abs_off)
            width = int(w)
            height = int(h)
            payload_offset = abs_off + bsize
        pos += 12

    if payload_offset >= len(vtex_bytes):
        return False

    expected_rgba_size = width * height * 4
    raw_tail = vtex_bytes[payload_offset:]
    if len(raw_tail) == expected_rgba_size:
        rgba = raw_tail
    else:
        rgba = bytes(_lz4_block_decompress(raw_tail))

    if len(rgba) < expected_rgba_size:
        return False

    image = QImage(rgba, width, height, width * 4, QImage.Format.Format_RGBA8888)
    return bool(image.save(str(output_png), "PNG"))


def _extract_loose_radars(csgo_dir: Path, output_dir: Path) -> list[str]:
    """Copy loose 1024px *_radar.png files if present on disk."""
    extracted: list[str] = []
    loose_dir = csgo_dir / "panorama" / "images" / "map_icons" / "screenshots" / "1024px"
    if not loose_dir.is_dir():
        return extracted

    for filename in TARGET_RADAR_FILES:
        src = loose_dir / filename
        if src.is_file():
            dst = output_dir / filename
            shutil.copy2(src, dst)
            extracted.append(filename)
            print(f"[LOOSE] Copied {filename} -> {dst}")
    return extracted


def _extract_from_vpk(csgo_dir: Path, output_dir: Path, already_found: set[str]) -> list[str]:
    """Extract missing radars from game/csgo/pak01_dir.vpk (PNG or Source 2 vtex_c)."""
    vpk_path = csgo_dir / "pak01_dir.vpk"
    if not vpk_path.is_file():
        print(f"[WARNING] pak01_dir.vpk not found at {vpk_path}")
        return []

    vpk_mod = _ensure_vpk_module()
    print(f"[INFO] Opening VPK archive: {vpk_path}")
    pak = vpk_mod.open(str(vpk_path))

    extracted: list[str] = []
    target_set = set(TARGET_RADAR_FILES)
    vtex_map: dict[str, str] = {}
    for fname in TARGET_RADAR_FILES:
        stem = fname[:-4]  # strip .png
        vtex_map[f"{VPK_OVERHEAD_PREFIX}{stem}_psd.vtex_c"] = fname

    for internal_path in pak:
        norm = str(internal_path).replace("\\", "/")
        lower = norm.lower()

        # Priority 1: direct 1024px PNG
        if lower.startswith(VPK_RADAR_PNG_PREFIX):
            fname = Path(norm).name
            if fname in target_set and fname not in already_found:
                dst = output_dir / fname
                data = pak.get_file(internal_path).read()
                dst.write_bytes(data)
                extracted.append(fname)
                already_found.add(fname)
                print(f"[VPK-PNG] Extracted {norm} -> {dst} ({len(data)} bytes)")
                continue

        # Priority 2: Source 2 overheadmaps/*_radar_psd.vtex_c
        if lower in vtex_map:
            fname = vtex_map[lower]
            if fname not in already_found:
                dst = output_dir / fname
                raw_vtex = pak.get_file(internal_path).read()
                if _decode_vtex_c_to_png(raw_vtex, dst):
                    extracted.append(fname)
                    already_found.add(fname)
                    print(f"[VPK-VTEX] Decoded {norm} -> {dst} ({dst.stat().st_size} bytes)")
                else:
                    print(f"[WARNING] Failed to decode {norm}")

    return extracted


def _sync_maps_config(project_root: Path) -> None:
    """Ensure config/maps_config.json points to extracted PNG assets."""
    config_path = project_root / "config" / "maps_config.json"
    if not config_path.is_file():
        print(f"[WARNING] maps_config.json not found at {config_path}")
        return

    with config_path.open("r", encoding="utf-8") as handle:
        config_data: dict[str, dict[str, Any]] = json.load(handle)

    updated = False
    for map_key, entry in config_data.items():
        expected_upper = f"assets/maps/{map_key}_radar.png"
        if entry.get("radar_image") != expected_upper:
            entry["radar_image"] = expected_upper
            updated = True
        if entry.get("has_z_split"):
            expected_lower = f"assets/maps/{map_key}_lower_radar.png"
            if entry.get("lower_radar_image") != expected_lower:
                entry["lower_radar_image"] = expected_lower
                updated = True

    if updated:
        with config_path.open("w", encoding="utf-8") as handle:
            json.dump(config_data, handle, indent=2)
            handle.write("\n")
        print(f"[INFO] Updated radar paths in {config_path}")
    else:
        print(f"[INFO] Verified radar paths in {config_path} (already up to date)")


def main() -> int:
    """Run radar discovery, extraction, and config synchronization."""
    project_root = Path(__file__).resolve().parent.parent
    output_dir = project_root / "assets" / "maps"
    output_dir.mkdir(parents=True, exist_ok=True)

    csgo_dir = find_cs2_csgo_dir()
    if csgo_dir is None:
        print("[ERROR] Could not locate local CS2 installation (game/csgo).")
        return 1

    print(f"[INFO] Located CS2 directory: {csgo_dir}")
    extracted = _extract_loose_radars(csgo_dir, output_dir)
    found_set = set(extracted)

    if len(found_set) < len(TARGET_RADAR_FILES):
        vpk_extracted = _extract_from_vpk(csgo_dir, output_dir, found_set)
        extracted.extend(vpk_extracted)

    _sync_maps_config(project_root)
    print(f"[SUMMARY] Extracted {len(extracted)}/{len(TARGET_RADAR_FILES)} radar PNGs into {output_dir}")
    return 0 if len(extracted) == len(TARGET_RADAR_FILES) else 2


if __name__ == "__main__":
    raise SystemExit(main())
