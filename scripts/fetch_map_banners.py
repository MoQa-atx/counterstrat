"""Fetch real landscape CS2 map showcase banners from Counter-Strike Fandom Wiki.

Saves verified local images under assets/map_banners/<map_key>.jpg for use in
the CS2 StratLab Main Menu Map Grid and Recent Matches list (zero runtime network
requests during UI rendering).
"""

from __future__ import annotations

import json
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from PySide6.QtGui import QGuiApplication, QImage, QPixmap

API_URL = "https://counterstrike.fandom.com/api.php"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
IMAGE_HEADERS = {
    "User-Agent": USER_AGENT,
    "Referer": "https://counterstrike.fandom.com/",
    "Accept": "image/png,image/jpeg,image/*,*/*;q=0.8",
}

# (map_key, wiki_page_title, preferred_keywords)
MAP_TARGETS: list[tuple[str, str, tuple[str, ...]]] = [
    ("de_mirage", "Mirage", ("cs2", "mirage")),
    ("de_inferno", "Inferno", ("cs2", "inferno")),
    ("de_dust2", "Dust_II", ("cs2", "dust2", "dust_ii", "dust")),
    ("de_nuke", "Nuke", ("cs2", "nuke")),
    ("de_vertigo", "Vertigo", ("cs2", "vertigo")),
    ("de_ancient", "Ancient", ("cs2", "ancient")),
    ("de_anubis", "Anubis", ("cs2", "anubis")),
    ("de_overpass", "Overpass", ("cs2", "overpass")),
    ("de_train", "Train", ("cs2", "train")),
]

REJECT_TOKENS = (
    "radar",
    "minimap",
    "overview",
    "callout",
    "icon",
    "logo",
    "pin",
    "patch",
    "badge",
    "flag",
    "spray",
    "graffiti",
    "sticker",
    "collection",
    "coin",
    "souvenir",
    "hud",
    "diagram",
    "map_",
    ".svg",
    ".gif",
    ".ogg",
    ".webm",
)


def _http_get_json(params: dict[str, Any]) -> dict[str, Any]:
    query = urllib.parse.urlencode(params)
    req = urllib.request.Request(f"{API_URL}?{query}", headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _http_download_bytes(url: str) -> bytes:
    target = url
    if "static.wikia.nocookie.net" in target and "format=original" not in target:
        sep = "&" if "?" in target else "?"
        target = f"{target}{sep}format=original"
    req = urllib.request.Request(target, headers=IMAGE_HEADERS)
    with urllib.request.urlopen(req, timeout=25) as resp:
        return resp.read()


def _insertion_sort_candidates(items: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """Sort (score, value) descending using inline insertion sort (no built-in sort)."""
    out = list(items)
    for i in range(1, len(out)):
        cur = out[i]
        j = i - 1
        while j >= 0 and out[j][0] < cur[0]:
            out[j + 1] = out[j]
            j -= 1
        out[j + 1] = cur
    return out


def _score_filename(title: str, keywords: tuple[str, ...]) -> int:
    low = title.lower()
    for bad in REJECT_TOKENS:
        if bad in low:
            return -1000
    if not (low.endswith(".png") or low.endswith(".jpg") or low.endswith(".jpeg") or low.endswith(".webp")):
        return -1000
    score = 10
    if "cs2" in low:
        score += 120
    if "loading" in low or "banner" in low or "thumbnail" in low or "thumb" in low:
        score += 45
    if "de_" in low:
        score += 35
    if "csgo" in low:
        score += 15
    if "css" in low or "cz" in low or "1.6" in low or "beta" in low or "old" in low or "2012" in low or "2013" in low:
        score -= 60
    for kw in keywords:
        if kw in low:
            score += 25
    return score


def _collect_candidate_urls(wiki_title: str, keywords: tuple[str, ...]) -> list[tuple[int, str]]:
    candidates: list[tuple[int, str]] = []
    seen_urls: set[str] = set()

    # 1. Query pageimages (usually the main infobox CS2 showcase image) + page image list
    data = _http_get_json(
        {
            "action": "query",
            "titles": wiki_title,
            "prop": "pageimages|images",
            "pithumbsize": 1024,
            "imlimit": 50,
            "redirects": 1,
            "format": "json",
        }
    )
    pages = data.get("query", {}).get("pages", {})
    file_titles: list[tuple[int, str]] = []

    for page in pages.values():
        if not isinstance(page, dict):
            continue
        thumb = page.get("thumbnail")
        if isinstance(thumb, dict) and thumb.get("source"):
            src = str(thumb["source"])
            if src not in seen_urls:
                seen_urls.add(src)
                candidates.append((250, src))
        for img in page.get("images", []):
            if not isinstance(img, dict):
                continue
            ftitle = str(img.get("title", ""))
            sc = _score_filename(ftitle, keywords)
            if sc > 0:
                file_titles.append((sc, ftitle))

    ranked_files = _insertion_sort_candidates(file_titles)[:12]
    if ranked_files:
        titles_param = "|".join(ft for _sc, ft in ranked_files)
        score_by_title = {ft: sc for sc, ft in ranked_files}
        info_data = _http_get_json(
            {
                "action": "query",
                "titles": titles_param,
                "prop": "imageinfo",
                "iiprop": "url|size",
                "iiurlwidth": 1024,
                "format": "json",
            }
        )
        for fpage in info_data.get("query", {}).get("pages", {}).values():
            if not isinstance(fpage, dict):
                continue
            ftitle = str(fpage.get("title", ""))
            base_sc = score_by_title.get(ftitle, 50)
            iinfo = fpage.get("imageinfo", [])
            if not isinstance(iinfo, list) or not iinfo:
                continue
            rec = iinfo[0]
            w = int(rec.get("width", 0))
            h = int(rec.get("height", 0))
            if w < 400 or h < 200 or w < h:
                continue
            ratio = w / max(1.0, float(h))
            if ratio < 1.2 or ratio > 2.6:
                continue
            url = str(rec.get("thumburl") or rec.get("url") or "")
            if url and url not in seen_urls:
                seen_urls.add(url)
                candidates.append((base_sc + (40 if w >= 960 else 10), url))

    return _insertion_sort_candidates(candidates)


def fetch_all_banners(output_dir: Path) -> int:
    output_dir.mkdir(parents=True, exist_ok=True)
    ok_count = 0

    for map_key, wiki_title, keywords in MAP_TARGETS:
        saved = False
        try:
            candidates = _collect_candidate_urls(wiki_title, keywords)
        except Exception as exc:
            print(f"[ERROR] {map_key} ({wiki_title}): API query failed: {exc}")
            continue

        for score, url in candidates:
            try:
                raw = _http_download_bytes(url)
                img = QImage()
                if not img.loadFromData(raw):
                    continue
                w, h = img.width(), img.height()
                if w < 400 or h < 200 or w < h:
                    continue
                # Save cleanly as JPEG (92 quality) at max width 1024px for crisp fast UI loading
                if w > 1024:
                    img = img.scaledToWidth(1024)
                dest = output_dir / f"{map_key}.jpg"
                if img.save(str(dest), "JPG", 92):
                    pm_check = QPixmap(str(dest))
                    if pm_check.isNull() or pm_check.width() < 400:
                        continue
                    size_kb = dest.stat().st_size / 1024.0
                    print(
                        f"[OK] {map_key:<12} -> {dest.name:<18} "
                        f"{pm_check.width()}x{pm_check.height()} ({size_kb:.1f} KB, score={score})"
                    )
                    saved = True
                    ok_count += 1
                    break
            except Exception:
                continue

        if not saved:
            print(f"[FAIL] {map_key} ({wiki_title}): No valid landscape banner found.")

    print(f"Fetched {ok_count}/{len(MAP_TARGETS)} CS Fandom map banners into {output_dir}")
    return ok_count


def main() -> int:
    _app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    root = Path(__file__).resolve().parent.parent
    out_dir = root / "assets" / "map_banners"
    fetched = fetch_all_banners(out_dir)
    return 0 if fetched >= 7 else 1


if __name__ == "__main__":
    raise SystemExit(main())
