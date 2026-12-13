"""CS2 StratLab Phase 2: Economy Advisor and Personal Heatmap Engine.

Implements:
- EconomyAdvisor: AVL-tree-backed 26-bundle CS2 buy catalog with CSV
  persistence, double-eco reset guard, rifle drop detection, and round
  economy chart aggregation.
- PersonalHeatmapEngine: 128x128 radar presence, utility, combat, and
  first-20-seconds density generator using pure-Python 2-pass 3x3 Gaussian
  smoothing, MinHeap top-k callout extraction, HeapSort ranking, and
  binary_search_tick anchoring.
"""

import csv
import math
import os
import sys
from typing import Any

sys.setrecursionlimit(100000)

try:
    from core.ds_library import (
        AVLTree,
        MinHeap,
        binary_search_tick,
        heap_sort,
        quick_sort,
    )
except ImportError:
    _REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _REPO_ROOT not in sys.path:
        sys.path.insert(0, _REPO_ROOT)
    from core.ds_library import (
        AVLTree,
        MinHeap,
        binary_search_tick,
        heap_sort,
        quick_sort,
    )


class EconomyAdvisor:
    """Deterministic CS2 team economy advisor backed by an AVLTree buy catalog."""

    CSV_HEADERS: list[str] = [
        "bundle_id",
        "name",
        "side",
        "cost",
        "tier",
        "primary",
        "secondary",
        "armor",
        "utility",
        "has_kit",
        "impact_score",
    ]

    WEAPON_AND_GEAR_COSTS: dict[str, int] = {
        # Default / starter pistols
        "glock": 0,
        "glock-18": 0,
        "glock18": 0,
        "usp_silencer": 0,
        "usp-s": 0,
        "usps": 0,
        "hkp2000": 0,
        "p2000": 0,
        "default": 0,
        "knife": 0,
        "c4": 0,
        "none": 0,
        # Upgraded pistols
        "p250": 300,
        "elite": 300,
        "dual berettas": 300,
        "dual_berettas": 300,
        "tec9": 500,
        "tec-9": 500,
        "fiveseven": 500,
        "five-seven": 500,
        "cz75": 500,
        "cz75a": 500,
        "cz75-auto": 500,
        "revolver": 600,
        "r8": 600,
        "r8 revolver": 600,
        "deagle": 700,
        "desert eagle": 700,
        "desert_eagle": 700,
        # SMGs
        "mac10": 1050,
        "mac-10": 1050,
        "mp9": 1250,
        "ump45": 1200,
        "ump-45": 1200,
        "bizon": 1400,
        "pp-bizon": 1400,
        "mp7": 1500,
        "mp5sd": 1500,
        "mp5-sd": 1500,
        "p90": 2350,
        # Shotguns & Heavy
        "nova": 1050,
        "sawedoff": 1100,
        "sawed-off": 1100,
        "mag7": 1300,
        "mag-7": 1300,
        "xm1014": 2000,
        "negev": 1700,
        "m249": 5200,
        # Rifles & Snipers
        "ssg08": 1700,
        "ssg 08": 1700,
        "scout": 1700,
        "galilar": 1800,
        "galil": 1800,
        "galil ar": 1800,
        "famas": 2050,
        "ak47": 2700,
        "ak-47": 2700,
        "m4a1_s": 2900,
        "m4a1-s": 2900,
        "m4a1_silencer": 2900,
        "m4a1s": 2900,
        "sg556": 3000,
        "sg553": 3000,
        "sg 553": 3000,
        "m4a4": 3100,
        "aug": 3300,
        "awp": 4750,
        "g3sg1": 5000,
        "scar20": 5000,
        "scar-20": 5000,
        # Armor & Equipment
        "kevlar": 650,
        "kevlar+helmet": 1000,
        "helmet": 350,
        "defuser": 400,
        "defuse kit": 400,
        "defuse_kit": 400,
        "kit": 400,
        "zeus": 200,
        "taser": 200,
        # Utility Grenades
        "decoy": 50,
        "flash": 200,
        "flashbang": 200,
        "smoke": 300,
        "smokegrenade": 300,
        "he": 300,
        "hegrenade": 300,
        "molotov": 400,
        "incendiary": 500,
        "incgrenade": 500,
    }

    def __init__(self, catalog_csv_path: str | None = None) -> None:
        self.tree: AVLTree = AVLTree()
        loaded = False
        if catalog_csv_path is not None and os.path.isfile(catalog_csv_path):
            loaded = self.load_catalog_from_csv(catalog_csv_path)
        if not loaded:
            self._populate_default_catalog()

    def _build_default_bundles(self) -> list[dict[str, Any]]:
        """Return the 26-bundle authentic CS2 economic catalog."""
        return [
            # 1. Full Eco ($0) - 2 bundles (exercises duplicate AVL key 0)
            {
                "bundle_id": "ECO_BOTH_SAVE_01",
                "name": "Pure Save Default Pistol",
                "side": "BOTH",
                "cost": 0,
                "tier": "FULL_ECO",
                "primary": "None",
                "secondary": "Default",
                "armor": "None",
                "utility": [],
                "has_kit": False,
                "impact_score": 10.0,
            },
            {
                "bundle_id": "ECO_CT_ANCHOR_02",
                "name": "CT Anchor Default Pistol Save",
                "side": "CT",
                "cost": 0,
                "tier": "FULL_ECO",
                "primary": "None",
                "secondary": "USP-S",
                "armor": "None",
                "utility": [],
                "has_kit": False,
                "impact_score": 12.0,
            },
            # 2. Pistol Utility ($650 - $800) - 3 bundles
            {
                "bundle_id": "PISTOL_BOTH_KEVLAR_03",
                "name": "Pistol Round Kevlar Vest",
                "side": "BOTH",
                "cost": 650,
                "tier": "PISTOL_UTIL",
                "primary": "None",
                "secondary": "Default",
                "armor": "Kevlar",
                "utility": [],
                "has_kit": False,
                "impact_score": 24.0,
            },
            {
                "bundle_id": "PISTOL_T_P250_UTIL_04",
                "name": "T P250 + Smoke + Flash",
                "side": "T",
                "cost": 800,
                "tier": "PISTOL_UTIL",
                "primary": "None",
                "secondary": "P250",
                "armor": "None",
                "utility": ["Smoke", "Flash"],
                "has_kit": False,
                "impact_score": 27.5,
            },
            {
                "bundle_id": "PISTOL_CT_KIT_UTIL_05",
                "name": "CT Defuse Kit + Double Flash",
                "side": "CT",
                "cost": 800,
                "tier": "PISTOL_UTIL",
                "primary": "None",
                "secondary": "USP-S",
                "armor": "None",
                "utility": ["Flash", "Flash"],
                "has_kit": True,
                "impact_score": 28.5,
            },
            # 3. Half-Buy ($1000 - $1700) - 4 bundles
            {
                "bundle_id": "HALF_BOTH_P250_06",
                "name": "P250 + Kevlar + Decoy",
                "side": "BOTH",
                "cost": 1000,
                "tier": "HALF_BUY",
                "primary": "None",
                "secondary": "P250",
                "armor": "Kevlar",
                "utility": ["Decoy"],
                "has_kit": False,
                "impact_score": 33.0,
            },
            {
                "bundle_id": "HALF_BOTH_DEAGLE_07",
                "name": "Desert Eagle + Kevlar",
                "side": "BOTH",
                "cost": 1350,
                "tier": "HALF_BUY",
                "primary": "None",
                "secondary": "Desert Eagle",
                "armor": "Kevlar",
                "utility": [],
                "has_kit": False,
                "impact_score": 42.0,
            },
            {
                "bundle_id": "HALF_T_TEC9_HELM_08",
                "name": "T Tec-9 + Kevlar+Helmet",
                "side": "T",
                "cost": 1500,
                "tier": "HALF_BUY",
                "primary": "None",
                "secondary": "Tec-9",
                "armor": "Kevlar+Helmet",
                "utility": [],
                "has_kit": False,
                "impact_score": 45.0,
            },
            {
                "bundle_id": "HALF_CT_57_UTIL_09",
                "name": "CT Five-SeveN + Kevlar + Smoke + Flash",
                "side": "CT",
                "cost": 1650,
                "tier": "HALF_BUY",
                "primary": "None",
                "secondary": "Five-SeveN",
                "armor": "Kevlar",
                "utility": ["Smoke", "Flash"],
                "has_kit": False,
                "impact_score": 48.5,
            },
            # 4. Anti-Eco SMG ($2250 - $2900) - 4 bundles
            {
                "bundle_id": "SMG_T_MAC10_LITE_10",
                "name": "T MAC-10 + Kevlar+Helmet + Flash",
                "side": "T",
                "cost": 2250,
                "tier": "ANTI_ECO_SMG",
                "primary": "MAC-10",
                "secondary": "Glock-18",
                "armor": "Kevlar+Helmet",
                "utility": ["Flash"],
                "has_kit": False,
                "impact_score": 56.0,
            },
            {
                "bundle_id": "SMG_CT_MP9_SMOKE_11",
                "name": "CT MP9 + Kevlar+Helmet + Smoke",
                "side": "CT",
                "cost": 2550,
                "tier": "ANTI_ECO_SMG",
                "primary": "MP9",
                "secondary": "USP-S",
                "armor": "Kevlar+Helmet",
                "utility": ["Smoke"],
                "has_kit": False,
                "impact_score": 61.0,
            },
            {
                "bundle_id": "SMG_T_MAC10_UTIL_12",
                "name": "T MAC-10 + Kevlar+Helmet + Smoke + 2x Flash",
                "side": "T",
                "cost": 2750,
                "tier": "ANTI_ECO_SMG",
                "primary": "MAC-10",
                "secondary": "Glock-18",
                "armor": "Kevlar+Helmet",
                "utility": ["Smoke", "Flash", "Flash"],
                "has_kit": False,
                "impact_score": 64.5,
            },
            {
                "bundle_id": "SMG_CT_MP9_KIT_13",
                "name": "CT MP9 + Kevlar + Kit + Smoke + HE",
                "side": "CT",
                "cost": 2900,
                "tier": "ANTI_ECO_SMG",
                "primary": "MP9",
                "secondary": "USP-S",
                "armor": "Kevlar",
                "utility": ["Smoke", "HE"],
                "has_kit": True,
                "impact_score": 66.5,
            },
            # 5. Force Buy ($3100 - $3700) - 4 bundles
            {
                "bundle_id": "FORCE_T_GALIL_CORE_14",
                "name": "T Galil AR + Kevlar+Helmet + Smoke",
                "side": "T",
                "cost": 3100,
                "tier": "FORCE_BUY",
                "primary": "Galil AR",
                "secondary": "Glock-18",
                "armor": "Kevlar+Helmet",
                "utility": ["Smoke"],
                "has_kit": False,
                "impact_score": 71.0,
            },
            {
                "bundle_id": "FORCE_CT_FAMAS_CORE_15",
                "name": "CT FAMAS + Kevlar + Smoke + Flash",
                "side": "CT",
                "cost": 3200,
                "tier": "FORCE_BUY",
                "primary": "FAMAS",
                "secondary": "USP-S",
                "armor": "Kevlar",
                "utility": ["Smoke", "Flash"],
                "has_kit": False,
                "impact_score": 72.5,
            },
            {
                "bundle_id": "FORCE_T_GALIL_UTIL_16",
                "name": "T Galil AR + Kevlar+Helmet + Smoke + 2x Flash",
                "side": "T",
                "cost": 3500,
                "tier": "FORCE_BUY",
                "primary": "Galil AR",
                "secondary": "Glock-18",
                "armor": "Kevlar+Helmet",
                "utility": ["Smoke", "Flash", "Flash"],
                "has_kit": False,
                "impact_score": 76.0,
            },
            {
                "bundle_id": "FORCE_CT_FAMAS_KIT_17",
                "name": "CT FAMAS + Kevlar + Kit + Smoke + HE",
                "side": "CT",
                "cost": 3700,
                "tier": "FORCE_BUY",
                "primary": "FAMAS",
                "secondary": "USP-S",
                "armor": "Kevlar",
                "utility": ["Smoke", "HE"],
                "has_kit": True,
                "impact_score": 77.5,
            },
            # 6. Full Buy ($4100 - $5200) - 6 bundles
            {
                "bundle_id": "FULL_T_AK_CORE_18",
                "name": "T AK-47 + Kevlar+Helmet + Smoke + Flash",
                "side": "T",
                "cost": 4200,
                "tier": "FULL_BUY",
                "primary": "AK-47",
                "secondary": "Glock-18",
                "armor": "Kevlar+Helmet",
                "utility": ["Smoke", "Flash"],
                "has_kit": False,
                "impact_score": 86.0,
            },
            {
                "bundle_id": "FULL_CT_M4A1S_CORE_19",
                "name": "CT M4A1-S + Kevlar + Smoke + Flash + HE",
                "side": "CT",
                "cost": 4350,
                "tier": "FULL_BUY",
                "primary": "M4A1-S",
                "secondary": "USP-S",
                "armor": "Kevlar",
                "utility": ["Smoke", "Flash", "HE"],
                "has_kit": False,
                "impact_score": 87.0,
            },
            {
                "bundle_id": "FULL_T_AK_KEVLAR_20",
                "name": "T AK-47 + Kevlar + Full Utility",
                "side": "T",
                "cost": 4450,
                "tier": "FULL_BUY",
                "primary": "AK-47",
                "secondary": "Glock-18",
                "armor": "Kevlar",
                "utility": ["Smoke", "Flash", "Flash", "Molotov"],
                "has_kit": False,
                "impact_score": 88.5,
            },
            {
                "bundle_id": "FULL_T_AK_EXEC_21",
                "name": "T AK-47 + Kevlar+Helmet + Full Execute Utility",
                "side": "T",
                "cost": 4800,
                "tier": "FULL_BUY",
                "primary": "AK-47",
                "secondary": "Glock-18",
                "armor": "Kevlar+Helmet",
                "utility": ["Smoke", "Flash", "Flash", "Molotov"],
                "has_kit": False,
                "impact_score": 93.0,
            },
            {
                "bundle_id": "FULL_CT_M4A1S_KIT_22",
                "name": "CT M4A1-S + Kevlar+Helmet + Kit + Smoke + Flash + HE",
                "side": "CT",
                "cost": 5100,
                "tier": "FULL_BUY",
                "primary": "M4A1-S",
                "secondary": "USP-S",
                "armor": "Kevlar+Helmet",
                "utility": ["Smoke", "Flash", "HE"],
                "has_kit": True,
                "impact_score": 94.0,
            },
            {
                "bundle_id": "FULL_CT_M4A4_KIT_23",
                "name": "CT M4A4 + Kevlar+Helmet + Kit + Smoke + 2x Flash",
                "side": "CT",
                "cost": 5200,
                "tier": "FULL_BUY",
                "primary": "M4A4",
                "secondary": "USP-S",
                "armor": "Kevlar+Helmet",
                "utility": ["Smoke", "Flash", "Flash"],
                "has_kit": True,
                "impact_score": 94.5,
            },
            # 7. Sniper AWP Setup ($5750 - $6500) - 3 bundles
            {
                "bundle_id": "AWP_BOTH_LIGHT_24",
                "name": "Light AWP + Kevlar+Helmet",
                "side": "BOTH",
                "cost": 5750,
                "tier": "SNIPER_AWP",
                "primary": "AWP",
                "secondary": "Default",
                "armor": "Kevlar+Helmet",
                "utility": [],
                "has_kit": False,
                "impact_score": 95.5,
            },
            {
                "bundle_id": "AWP_T_EXEC_25",
                "name": "T AWP + Kevlar+Helmet + Smoke + Flash",
                "side": "T",
                "cost": 6250,
                "tier": "SNIPER_AWP",
                "primary": "AWP",
                "secondary": "Glock-18",
                "armor": "Kevlar+Helmet",
                "utility": ["Smoke", "Flash"],
                "has_kit": False,
                "impact_score": 98.0,
            },
            {
                "bundle_id": "AWP_CT_ANCHOR_26",
                "name": "CT AWP + Kevlar + Kit + Smoke + 2x Flash",
                "side": "CT",
                "cost": 6500,
                "tier": "SNIPER_AWP",
                "primary": "AWP",
                "secondary": "USP-S",
                "armor": "Kevlar",
                "utility": ["Smoke", "Flash", "Flash"],
                "has_kit": True,
                "impact_score": 99.5,
            },
        ]

    def _populate_default_catalog(self) -> None:
        """Clear the AVL tree and populate all 26 default CS2 bundles."""
        self.tree.clear()
        for bundle in self._build_default_bundles():
            self.tree.insert(bundle["cost"], bundle)

    def _fallback_eco_bundle(self, target_side: str) -> dict[str, Any]:
        """Return a guaranteed $0 Full Eco bundle dictionary."""
        return {
            "bundle_id": "ECO_FALLBACK_00",
            "name": "Pure Save Default Pistol",
            "side": target_side,
            "cost": 0,
            "tier": "FULL_ECO",
            "primary": "None",
            "secondary": "USP-S" if target_side == "CT" else "Glock-18",
            "armor": "None",
            "utility": [],
            "has_kit": False,
            "impact_score": 10.0,
        }

    def export_catalog_to_csv(self, file_path: str) -> bool:
        """Export all AVL-stored bundles to CSV in ascending cost order."""
        if not file_path:
            return False
        try:
            parent_dir = os.path.dirname(file_path)
            if parent_dir:
                os.makedirs(parent_dir, exist_ok=True)
            bundles = self.tree.in_order_traversal()
            with open(file_path, "w", encoding="utf-8", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=list(self.CSV_HEADERS))
                writer.writeheader()
                for bundle in bundles:
                    util_list = bundle.get("utility", [])
                    util_str = "|".join(str(u) for u in util_list) if util_list else ""
                    writer.writerow(
                        {
                            "bundle_id": str(bundle.get("bundle_id", "")),
                            "name": str(bundle.get("name", "")),
                            "side": str(bundle.get("side", "BOTH")),
                            "cost": int(bundle.get("cost", 0)),
                            "tier": str(bundle.get("tier", "FULL_ECO")),
                            "primary": str(bundle.get("primary", "None")),
                            "secondary": str(bundle.get("secondary", "Default")),
                            "armor": str(bundle.get("armor", "None")),
                            "utility": util_str,
                            "has_kit": bool(bundle.get("has_kit", False)),
                            "impact_score": float(bundle.get("impact_score", 0.0)),
                        }
                    )
            return True
        except OSError:
            return False

    def load_catalog_from_csv(self, file_path: str) -> bool:
        """Load bundle catalog from CSV and atomically replace AVL tree entries."""
        if not file_path or not os.path.isfile(file_path):
            return False
        parsed_bundles: list[dict[str, Any]] = []
        try:
            with open(file_path, "r", encoding="utf-8", newline="") as fh:
                reader = csv.DictReader(fh)
                for row in reader:
                    if not row:
                        continue
                    bundle_id = str(row.get("bundle_id", "")).strip()
                    name = str(row.get("name", "")).strip()
                    if not bundle_id or not name:
                        continue
                    raw_side = str(row.get("side", "BOTH")).strip().upper()
                    side = raw_side if raw_side in ("T", "CT", "BOTH") else "BOTH"
                    cost = int(float(str(row.get("cost", "0")).strip()))
                    tier = str(row.get("tier", "FULL_ECO")).strip().upper() or "FULL_ECO"
                    primary = str(row.get("primary", "None")).strip() or "None"
                    secondary = str(row.get("secondary", "Default")).strip() or "Default"
                    armor = str(row.get("armor", "None")).strip() or "None"
                    raw_util = str(row.get("utility", "")).strip()
                    utility = [u.strip() for u in raw_util.split("|") if u.strip()]
                    raw_kit = str(row.get("has_kit", "false")).strip().lower()
                    has_kit = raw_kit in ("true", "1", "yes")
                    impact_score = float(str(row.get("impact_score", "0.0")).strip())

                    parsed_bundles.append(
                        {
                            "bundle_id": bundle_id,
                            "name": name,
                            "side": side,
                            "cost": cost,
                            "tier": tier,
                            "primary": primary,
                            "secondary": secondary,
                            "armor": armor,
                            "utility": utility,
                            "has_kit": has_kit,
                            "impact_score": impact_score,
                        }
                    )
        except (OSError, csv.Error, ValueError, KeyError, TypeError):
            return False

        if not parsed_bundles:
            return False

        self.tree.clear()
        for bundle in parsed_bundles:
            self.tree.insert(bundle["cost"], bundle)
        return True

    def _select_best_bundle(self, max_spend: int, target_side: str) -> dict[str, Any]:
        """Select highest-impact side-compatible bundle within [0, max_spend]."""
        budget = max(0, int(max_spend))
        candidates = self.tree.range_query(0, budget)
        filtered = [
            bundle
            for bundle in candidates
            if bundle.get("side") in (target_side, "BOTH")
        ]
        if not filtered:
            return self._fallback_eco_bundle(target_side)
        ranked = quick_sort(filtered, key_name="impact_score", descending=True)
        return ranked[0]

    def analyze_team_economy(
        self, players_states: list[dict[str, Any]], loss_streak: int, side: str
    ) -> dict[str, Any]:
        """Compute team call, double-eco reset guard, rifle drops, and per-player buys."""
        raw_side = side.strip().upper() if isinstance(side, str) else "T"
        target_side = raw_side if raw_side in ("T", "CT") else "T"

        clamped_streak = min(max(int(loss_streak), 0), 4)
        next_loss_bonus = 1400 + 500 * clamped_streak

        team_players: list[dict[str, Any]] = []
        for idx, player in enumerate(players_states or []):
            if not isinstance(player, dict):
                continue
            p_side_raw = player.get("side")
            if p_side_raw is None or str(p_side_raw).strip() == "":
                p_side = target_side
            else:
                p_side = str(p_side_raw).strip().upper()
            if p_side != target_side:
                continue

            steam_id = str(
                player.get("steam_id") or player.get("name") or f"player_{idx}"
            )
            name = str(player.get("name") or steam_id)
            money = max(0, int(player.get("money", 0)))
            team_players.append(
                {
                    "steam_id": steam_id,
                    "name": name,
                    "money": money,
                }
            )

        if not team_players:
            return {
                "team_call": "FULL_ECO",
                "reset_warning": False,
                "warning_text": "",
                "next_loss_bonus": next_loss_bonus,
                "projected_next_round_avg": next_loss_bonus,
                "drop_suggestions": [],
                "player_recommendations": {},
            }

        player_count = len(team_players)
        full_buy_threshold = 3950 if target_side == "T" else 4300

        total_money = 0
        total_naive_remaining = 0
        naive_bundles: dict[str, dict[str, Any]] = {}
        for p in team_players:
            money = p["money"]
            total_money += money
            naive_bundle = self._select_best_bundle(money, target_side)
            naive_bundles[p["steam_id"]] = naive_bundle
            total_naive_remaining += max(0, money - int(naive_bundle["cost"]))

        team_avg_money = total_money / player_count
        avg_naive_remaining = total_naive_remaining / player_count

        reset_warning = (team_avg_money < full_buy_threshold) and (
            (avg_naive_remaining + next_loss_bonus) < 2050
        )

        if reset_warning:
            warning_text = (
                f"DOUBLE-ECO RESET WARNING: Team average (${int(round(team_avg_money))}) "
                f"is below {target_side} full-buy threshold (${full_buy_threshold}) and "
                f"spending now leaves projected next-round funds below $2050 "
                f"(loss bonus: ${next_loss_bonus}). Cap spending to guarantee a "
                f"$4400+ Full Buy next round."
            )
            min_save_required = max(0, 4200 - next_loss_bonus)
        else:
            warning_text = ""
            min_save_required = 0

        player_recommendations: dict[str, dict[str, Any]] = {}
        total_projected_next = 0

        for p in team_players:
            steam_id = p["steam_id"]
            money = p["money"]
            if reset_warning:
                max_allowed_spend = max(0, money - min_save_required)
                recommended = self._select_best_bundle(max_allowed_spend, target_side)
            else:
                max_allowed_spend = money
                recommended = naive_bundles[steam_id]

            spent = int(recommended.get("cost", 0))
            remaining = money - spent
            projected_next_round = remaining + next_loss_bonus
            total_projected_next += projected_next_round

            bundle_copy = dict(recommended)
            bundle_copy["utility"] = list(recommended.get("utility", []))

            player_recommendations[steam_id] = {
                "steam_id": steam_id,
                "name": p["name"],
                "current_money": money,
                "max_allowed_spend": max_allowed_spend,
                "recommended_bundle": bundle_copy,
                "spent": spent,
                "remaining_money": remaining,
                "projected_next_round_money": projected_next_round,
                "tier": str(recommended.get("tier", "FULL_ECO")),
            }

        # Weapon Drop Opportunity Detection
        rich_candidates = [p for p in team_players if p["money"] >= 5800]
        poor_candidates = [p for p in team_players if p["money"] < 2900]

        rich_ordered = quick_sort(rich_candidates, key_name="money", descending=True)
        poor_ordered = quick_sort(poor_candidates, key_name="money", descending=False)

        drop_weapon = "AK-47" if target_side == "T" else "M4A1-S"
        drop_cost = 2700 if target_side == "T" else 2900
        self_buy_reserve = 3100

        drop_suggestions: list[dict[str, Any]] = []
        poor_idx = 0
        poor_len = len(poor_ordered)

        for dropper in rich_ordered:
            surplus = dropper["money"] - self_buy_reserve
            while surplus >= drop_cost and poor_idx < poor_len:
                receiver = poor_ordered[poor_idx]
                drop_suggestions.append(
                    {
                        "dropper_id": dropper["steam_id"],
                        "dropper_name": dropper["name"],
                        "receiver_id": receiver["steam_id"],
                        "receiver_name": receiver["name"],
                        "weapon": drop_weapon,
                    }
                )
                surplus -= drop_cost
                poor_idx += 1

        if reset_warning:
            team_call = "ECO_SAVE_RESET_GUARD"
        elif team_avg_money >= full_buy_threshold:
            team_call = "FULL_BUY"
        elif team_avg_money >= 2900:
            team_call = "FORCE_BUY"
        elif team_avg_money >= 1500:
            team_call = "HALF_BUY"
        else:
            team_call = "FULL_ECO"

        projected_next_round_avg = int(round(total_projected_next / player_count))

        return {
            "team_call": team_call,
            "reset_warning": reset_warning,
            "warning_text": warning_text,
            "next_loss_bonus": next_loss_bonus,
            "projected_next_round_avg": projected_next_round_avg,
            "drop_suggestions": drop_suggestions,
            "player_recommendations": player_recommendations,
        }

    def evaluate_round_economy(
        self,
        players_states: list[dict[str, Any]],
        loss_streak: int,
        side: str,
        opponent_avg_money: float | None = None,
        round_num: int = 1,
    ) -> dict[str, Any]:
        """Evaluate complete round economy using AVLTree bundles, loss streaks, and reset risk."""
        raw_side = side.strip().upper() if isinstance(side, str) else "T"
        target_side = raw_side if raw_side in ("T", "CT") else "T"
        clamped_streak = min(max(int(loss_streak), 0), 4)
        loss_bonus = 1400 + 500 * clamped_streak

        base = self.analyze_team_economy(players_states, loss_streak=clamped_streak, side=target_side)

        side_players: list[dict[str, Any]] = []
        for p in players_states or []:
            if not isinstance(p, dict):
                continue
            ps = str(p.get("side", target_side)).strip().upper()
            if ps == target_side:
                side_players.append(p)

        cashes = [max(0, int(p.get("money", 0))) for p in side_players]
        team_bank = sum(cashes)
        avg_cash = int(round(team_bank / len(cashes))) if cashes else 0
        min_cash = min(cashes) if cashes else 0
        max_cash = max(cashes) if cashes else 0

        # Estimate current team equipment value so live mid-round or bonus rounds classify accurately
        equip_val = 0
        for p in side_players:
            seen_items: set[str] = set()
            inv = p.get("inventory")
            if isinstance(inv, list):
                for it in inv:
                    s_it = str(it).strip()
                    if s_it and s_it.lower() not in seen_items:
                        seen_items.add(s_it.lower())
                        equip_val += self._lookup_item_cost(s_it)
            aw = str(p.get("active_weapon", "")).strip()
            if aw and aw.lower() not in seen_items:
                equip_val += self._lookup_item_cost(aw)
            if bool(p.get("has_helmet", False)):
                equip_val += 1000
            elif int(p.get("armor", 0)) > 0:
                equip_val += 650
            if bool(p.get("has_defuser", False)):
                equip_val += 400

        avg_equip = int(round(equip_val / len(side_players))) if side_players else 0
        combined_avg = avg_cash + avg_equip
        full_thresh = 3950 if target_side == "T" else 4300
        raw_call = str(base.get("team_call", "FULL_ECO"))
        reset_warn = bool(base.get("reset_warning", False))

        if int(round_num) in (1, 13):
            buy_call = "HALF BUY" if avg_cash >= 650 else "FULL ECO"
        elif opponent_avg_money is not None and opponent_avg_money < 2100.0 and combined_avg >= 3200:
            buy_call = "BONUS / ANTI-ECO"
        elif reset_warn and avg_equip < 2200:
            buy_call = "FULL ECO"
        elif raw_call == "FULL_BUY" or combined_avg >= full_thresh:
            buy_call = "FULL BUY"
        elif raw_call == "FORCE_BUY" or combined_avg >= 2850:
            buy_call = "FORCE BUY"
        elif raw_call == "HALF_BUY" or combined_avg >= 1500:
            buy_call = "HALF BUY"
        else:
            buy_call = "FULL ECO"

        # Compute reset risk level
        proj_avg = int(base.get("projected_next_round_avg", loss_bonus))
        if reset_warn and avg_equip < 2200:
            reset_risk = "HIGH"
        elif buy_call in ("FORCE BUY", "HALF BUY") and proj_avg < 3600:
            reset_risk = "MEDIUM"
        else:
            reset_risk = "LOW"

        # Query AVLTree for representative budget tier loadouts
        player_recs = base.get("player_recommendations", {})
        next_mins: list[int] = []
        recommended_loadout: list[dict[str, Any]] = []
        seen_bundles: set[str] = set()
        for rec in player_recs.values():
            if not isinstance(rec, dict):
                continue
            next_mins.append(int(rec.get("projected_next_round_money", loss_bonus)))
            bundle = rec.get("recommended_bundle", {})
            if isinstance(bundle, dict):
                bname = str(bundle.get("name", ""))
                if bname and bname not in seen_bundles:
                    seen_bundles.add(bname)
                    recommended_loadout.append(
                        {
                            "bundle_name": bname,
                            "tier": str(bundle.get("tier", "FULL_ECO")),
                            "cost": int(bundle.get("cost", 0)),
                            "primary": str(bundle.get("primary", "None")),
                            "secondary": str(bundle.get("secondary", "Default")),
                            "armor": str(bundle.get("armor", "None")),
                            "utility": list(bundle.get("utility", [])),
                            "has_kit": bool(bundle.get("has_kit", False)),
                        }
                    )
        if not recommended_loadout:
            rep_bundle = self._select_best_bundle(avg_cash, target_side)
            recommended_loadout.append(
                {
                    "bundle_name": str(rep_bundle.get("name", "Default Save")),
                    "tier": str(rep_bundle.get("tier", "FULL_ECO")),
                    "cost": int(rep_bundle.get("cost", 0)),
                    "primary": str(rep_bundle.get("primary", "None")),
                    "secondary": str(rep_bundle.get("secondary", "Default")),
                    "armor": str(rep_bundle.get("armor", "None")),
                    "utility": list(rep_bundle.get("utility", [])),
                    "has_kit": bool(rep_bundle.get("has_kit", False)),
                }
            )
        recommended_loadout = quick_sort(recommended_loadout, key_name="cost", descending=True)

        next_round_projected_min = (
            min(next_mins) * len(side_players)
            if next_mins
            else (min_cash + loss_bonus) * max(1, len(side_players))
        )

        # Build concise tactical rationale referencing cash, loss bonus, and opponent pressure
        opp_note = ""
        if opponent_avg_money is not None:
            if opponent_avg_money < 2100.0:
                opp_note = f" Opponent avg cash is low (${int(round(opponent_avg_money)):,}); expect eco/force."
            elif opponent_avg_money >= 4200.0:
                opp_note = f" Opponent can full buy (avg ${int(round(opponent_avg_money)):,})."
        drops = base.get("drop_suggestions", [])
        drop_note = ""
        if isinstance(drops, list) and drops:
            d0 = drops[0]
            drop_note = f" Drop suggested: {d0['dropper_name']} -> {d0['receiver_name']} ({d0['weapon']})."

        if buy_call == "FULL ECO" and reset_risk == "HIGH":
            rationale = (
                f"Avg cash ${avg_cash:,} below full-buy threshold (${full_thresh:,}) with loss bonus "
                f"${loss_bonus:,} (streak {clamped_streak}). Save to guarantee full rifles next round.{opp_note}"
            )
        elif buy_call == "BONUS / ANTI-ECO":
            rationale = (
                f"Strong buy advantage (avg cash ${avg_cash:,}, equip ${avg_equip:,}) vs weakened opponent. "
                f"Play tight anti-eco spacing and preserve utility.{opp_note}{drop_note}"
            )
        elif buy_call == "FULL BUY":
            rationale = (
                f"Healthy bank (${team_bank:,}, avg ${avg_cash:,}, equip ${avg_equip:,}). "
                f"Loss bonus sits at ${loss_bonus:,} (streak {clamped_streak}).{opp_note}{drop_note}"
            )
        elif buy_call == "FORCE BUY":
            rationale = (
                f"Marginal economy (avg ${avg_cash:,}, loss bonus ${loss_bonus:,} at streak {clamped_streak}). "
                f"Upgraded rifles/SMGs viable if contesting momentum.{opp_note}{drop_note}"
            )
        else:
            rationale = (
                f"Limited funds (avg ${avg_cash:,}, min ${min_cash:,}). Invest lightly up to save cap "
                f"with ${loss_bonus:,} loss bonus (streak {clamped_streak}) securing next round.{opp_note}"
            )

        return {
            "side": target_side,
            "round_num": int(round_num),
            "buy_call": buy_call,
            "team_call": raw_call,
            "reset_risk": reset_risk,
            "reset_warning": reset_warn,
            "rationale": rationale,
            "confidence_note": rationale,
            "team_bank": team_bank,
            "team_equip": equip_val,
            "avg_cash": avg_cash,
            "min_cash": min_cash,
            "max_cash": max_cash,
            "loss_streak": clamped_streak,
            "loss_bonus": loss_bonus,
            "next_loss_bonus": loss_bonus,
            "next_round_projected_min": next_round_projected_min,
            "projected_next_round_avg": proj_avg,
            "recommended_loadout": recommended_loadout,
            "drop_suggestions": drops,
            "player_recommendations": player_recs,
        }

    def _lookup_item_cost(self, item_name: str) -> int:
        """Resolve CS2 weapon or gear dollar cost from normalized name."""
        if not item_name:
            return 0
        norm = item_name.strip().lower()
        if norm.startswith("weapon_"):
            norm = norm[7:]
        if norm.startswith("item_"):
            norm = norm[5:]
        if norm in self.WEAPON_AND_GEAR_COSTS:
            return self.WEAPON_AND_GEAR_COSTS[norm]
        compact = norm.replace("-", "").replace("_", "").replace(" ", "")
        return self.WEAPON_AND_GEAR_COSTS.get(compact, 0)

    def _classify_round_buy(self, round_num: int, team_equip_value: int) -> str:
        """Classify side round equipment value into CS2 buy tier label."""
        if round_num in (1, 13):
            return "PISTOL"
        if team_equip_value >= 20000:
            return "FULL_BUY"
        if team_equip_value >= 12000:
            return "FORCE_BUY"
        if team_equip_value >= 5500:
            return "HALF_BUY"
        return "ECO"

    def build_round_economy_chart_data(
        self, rounds_history: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Build chronological T/CT equipment and bank series for economy charts."""
        processed_rounds: list[dict[str, Any]] = []

        for idx, entry in enumerate(rounds_history or []):
            if not isinstance(entry, dict):
                continue
            round_num = int(entry.get("round_num", idx + 1))

            if isinstance(entry.get("players"), list):
                t_equip = 0
                ct_equip = 0
                t_money = 0
                ct_money = 0

                for player in entry["players"]:
                    if not isinstance(player, dict):
                        continue
                    p_side = str(player.get("side", "")).strip().upper()
                    if p_side not in ("T", "CT"):
                        continue

                    equip_val = 0
                    seen_items: set[str] = set()
                    inventory = player.get("inventory")
                    if isinstance(inventory, list):
                        for item in inventory:
                            item_str = str(item).strip()
                            if not item_str:
                                continue
                            equip_val += self._lookup_item_cost(item_str)
                            seen_items.add(item_str.lower())

                    active_weapon = str(player.get("active_weapon", "")).strip()
                    if active_weapon and active_weapon.lower() not in seen_items:
                        equip_val += self._lookup_item_cost(active_weapon)

                    armor_val = int(player.get("armor", 0))
                    has_helmet = bool(player.get("has_helmet", False))
                    if has_helmet:
                        equip_val += 1000
                    elif armor_val > 0:
                        equip_val += 650

                    if bool(player.get("has_defuser", False)):
                        equip_val += 400

                    p_money = max(0, int(player.get("money", 0)))
                    if p_side == "T":
                        t_equip += equip_val
                        t_money += p_money
                    else:
                        ct_equip += equip_val
                        ct_money += p_money
            else:
                t_equip = max(0, int(entry.get("t_equip_value", 0)))
                ct_equip = max(0, int(entry.get("ct_equip_value", 0)))
                t_money = max(0, int(entry.get("t_money", entry.get("t_team_money", 0))))
                ct_money = max(
                    0, int(entry.get("ct_money", entry.get("ct_team_money", 0)))
                )

            t_buy_type = self._classify_round_buy(round_num, t_equip)
            ct_buy_type = self._classify_round_buy(round_num, ct_equip)

            processed_rounds.append(
                {
                    "round_num": round_num,
                    "t_equip_value": t_equip,
                    "ct_equip_value": ct_equip,
                    "t_team_money": t_money,
                    "ct_team_money": ct_money,
                    "t_buy_type": t_buy_type,
                    "ct_buy_type": ct_buy_type,
                }
            )

        ordered_rounds = quick_sort(
            processed_rounds, key_name="round_num", descending=False
        )

        return {
            "round_numbers": [r["round_num"] for r in ordered_rounds],
            "t_equip_values": [r["t_equip_value"] for r in ordered_rounds],
            "ct_equip_values": [r["ct_equip_value"] for r in ordered_rounds],
            "t_team_money": [r["t_team_money"] for r in ordered_rounds],
            "ct_team_money": [r["ct_team_money"] for r in ordered_rounds],
            "t_buy_types": [r["t_buy_type"] for r in ordered_rounds],
            "ct_buy_types": [r["ct_buy_type"] for r in ordered_rounds],
            "rounds": ordered_rounds,
        }


class PersonalHeatmapEngine:
    """Pure-Python 128x128 spatial heatmap and callout frequency engine."""

    GRID_SIZE: int = 128
    RADAR_SIZE: float = 1024.0
    CELL_SIZE: int = 8
    TICK_RATE: float = 64.0

    UTILITY_KEYWORDS: set[str] = {
        "utility",
        "grenade",
        "smoke",
        "smokegrenade",
        "molotov",
        "incendiary",
        "incgrenade",
        "flash",
        "flashbang",
        "he",
        "hegrenade",
        "decoy",
    }

    COMBAT_KEYWORDS: set[str] = {
        "kill",
        "death",
        "player_death",
        "player_hurt",
        "combat",
    }

    def __init__(self, map_config: dict[str, Any] | None = None) -> None:
        self.map_config: dict[str, Any] | None = (
            dict(map_config) if map_config is not None else None
        )

    def _empty_grid(self) -> list[list[float]]:
        """Create a fresh zeroed 128x128 float grid."""
        size = self.GRID_SIZE
        return [[0.0] * size for _ in range(size)]

    def _parse_float(self, val: Any) -> float | None:
        """Convert value to a finite float or return None."""
        if val is None or isinstance(val, bool):
            return None
        try:
            num = float(val)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(num):
            return None
        return num

    def _extract_xy(
        self, sample: dict[str, Any], prefer_detonation: bool = False
    ) -> tuple[float, float] | None:
        """Extract raw (x, y) coordinate pair from a sample dictionary."""
        key_pairs: list[tuple[str, str]]
        if prefer_detonation:
            key_pairs = [
                ("land_x", "land_y"),
                ("detonation_x", "detonation_y"),
                ("end_x", "end_y"),
                ("px", "py"),
                ("x", "y"),
            ]
        else:
            key_pairs = [
                ("px", "py"),
                ("x", "y"),
            ]

        for kx, ky in key_pairs:
            if kx in sample and ky in sample:
                vx = self._parse_float(sample.get(kx))
                vy = self._parse_float(sample.get(ky))
                if vx is not None and vy is not None:
                    return (vx, vy)
        return None

    def _extract_throw_xy(
        self, sample: dict[str, Any], fallback_xy: tuple[float, float]
    ) -> tuple[float, float]:
        """Extract throw origin coordinate pair, falling back to fallback_xy."""
        for kx, ky in (("throw_x", "throw_y"), ("start_x", "start_y"), ("px", "py"), ("x", "y")):
            if kx in sample and ky in sample:
                vx = self._parse_float(sample.get(kx))
                vy = self._parse_float(sample.get(ky))
                if vx is not None and vy is not None:
                    return (vx, vy)
        return fallback_xy

    def _normalize_coordinates(
        self, raw_coords: list[tuple[float, float]]
    ) -> list[tuple[float, float]]:
        """Project raw coordinates into [0.0, 1024.0] radar space automatically."""
        if not raw_coords:
            return []

        all_in_radar = True
        for x_val, y_val in raw_coords:
            if x_val < 0.0 or x_val > self.RADAR_SIZE or y_val < 0.0 or y_val > self.RADAR_SIZE:
                all_in_radar = False
                break

        if all_in_radar:
            return raw_coords

        if self.map_config is not None:
            pos_x = self._parse_float(self.map_config.get("pos_x"))
            pos_y = self._parse_float(self.map_config.get("pos_y"))
            scale = self._parse_float(self.map_config.get("scale"))
            if pos_x is not None and pos_y is not None and scale is not None and scale > 0.0:
                projected: list[tuple[float, float]] = []
                for wx, wy in raw_coords:
                    px = (wx - pos_x) / scale
                    py = (pos_y - wy) / scale
                    if px < 0.0:
                        px = 0.0
                    elif px > self.RADAR_SIZE:
                        px = self.RADAR_SIZE
                    if py < 0.0:
                        py = 0.0
                    elif py > self.RADAR_SIZE:
                        py = self.RADAR_SIZE
                    projected.append((px, py))
                return projected

        min_x = raw_coords[0][0]
        max_x = min_x
        min_y = raw_coords[0][1]
        max_y = min_y
        for wx, wy in raw_coords:
            if wx < min_x:
                min_x = wx
            elif wx > max_x:
                max_x = wx
            if wy < min_y:
                min_y = wy
            elif wy > max_y:
                max_y = wy

        span_x = max_x - min_x
        span_y = max_y - min_y
        normalized: list[tuple[float, float]] = []
        for wx, wy in raw_coords:
            px = 512.0 if span_x == 0.0 else ((wx - min_x) / span_x) * self.RADAR_SIZE
            py = 512.0 if span_y == 0.0 else ((wy - min_y) / span_y) * self.RADAR_SIZE
            if px < 0.0:
                px = 0.0
            elif px > self.RADAR_SIZE:
                px = self.RADAR_SIZE
            if py < 0.0:
                py = 0.0
            elif py > self.RADAR_SIZE:
                py = self.RADAR_SIZE
            normalized.append((px, py))
        return normalized

    def _to_grid_cell(self, px: float, py: float) -> tuple[int, int]:
        """Map radar pixel coordinates (px, py) to exact grid indices (gx, gy)."""
        gx = min(127, max(0, int(px // 8)))
        gy = min(127, max(0, int(py // 8)))
        return gx, gy

    def _apply_gaussian_blur(
        self, grid: list[list[float]], passes: int = 2
    ) -> list[list[float]]:
        """Apply pure-Python multi-pass 3x3 Gaussian blur ([1,2,1]/[2,4,2]/[1,2,1]/16)."""
        size = self.GRID_SIZE
        last = size - 1
        inv_16 = 0.0625
        current = grid

        for _ in range(max(0, int(passes))):
            nxt: list[list[float]] = [[0.0] * size for _ in range(size)]
            for y in range(size):
                r_prev = current[y - 1] if y > 0 else current[0]
                r_curr = current[y]
                r_next = current[y + 1] if y < last else current[last]
                out_row = nxt[y]

                # Left border (x = 0) with edge clamping
                out_row[0] = (
                    r_prev[0] * 3.0
                    + r_prev[1]
                    + r_curr[0] * 6.0
                    + r_curr[1] * 2.0
                    + r_next[0] * 3.0
                    + r_next[1]
                ) * inv_16

                # Interior cells (1 .. 126)
                for x in range(1, last):
                    xm = x - 1
                    xp = x + 1
                    out_row[x] = (
                        r_prev[xm]
                        + r_prev[x] * 2.0
                        + r_prev[xp]
                        + r_curr[xm] * 2.0
                        + r_curr[x] * 4.0
                        + r_curr[xp] * 2.0
                        + r_next[xm]
                        + r_next[x] * 2.0
                        + r_next[xp]
                    ) * inv_16

                # Right border (x = 127) with edge clamping
                out_row[last] = (
                    r_prev[last - 1]
                    + r_prev[last] * 3.0
                    + r_curr[last - 1] * 2.0
                    + r_curr[last] * 6.0
                    + r_next[last - 1]
                    + r_next[last] * 3.0
                ) * inv_16

            current = nxt

        return current

    def _normalize_grid(self, grid: list[list[float]]) -> list[list[float]]:
        """Normalize a 128x128 density grid into [0.0, 1.0] with zero-division guard."""
        max_val = 0.0
        for row in grid:
            for val in row:
                if val > max_val:
                    max_val = val

        if max_val <= 0.0:
            return grid

        inv_max = 1.0 / max_val
        size = self.GRID_SIZE
        normalized: list[list[float]] = []
        for y in range(size):
            src_row = grid[y]
            dst_row = [0.0] * size
            for x in range(size):
                scaled = src_row[x] * inv_max
                if scaled < 0.0:
                    scaled = 0.0
                elif scaled > 1.0:
                    scaled = 1.0
                dst_row[x] = scaled
            normalized.append(dst_row)
        return normalized

    def _extract_top_3_zones(
        self, samples: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Extract and rank top 3 callout zones using MinHeap and heap_sort."""
        callout_counts: dict[str, int] = {}
        total_labeled = 0

        for sample in samples:
            raw_callout = sample.get("callout")
            if not raw_callout:
                raw_callout = sample.get("node_id")
            if isinstance(raw_callout, str):
                cleaned = raw_callout.strip()
                if cleaned:
                    callout_counts[cleaned] = callout_counts.get(cleaned, 0) + 1
                    total_labeled += 1

        if total_labeled == 0:
            return []

        zone_items: list[tuple[float, dict[str, Any]]] = []
        for callout_name, count in callout_counts.items():
            pct = round((count / total_labeled) * 100.0, 2)
            zone_items.append(
                (
                    pct,
                    {
                        "callout": callout_name,
                        "count": count,
                        "percentage": pct,
                    },
                )
            )

        top_zones = MinHeap().get_top_k(zone_items, k=3)
        return heap_sort(top_zones, key_name="percentage", descending=True)

    def _build_utility_lineups(
        self,
        samples: list[dict[str, Any]],
        norm_land_coords: list[tuple[float, float]],
    ) -> list[dict[str, Any]]:
        """Aggregate recurring utility throws and rank descending by count via heap_sort."""
        raw_throw_coords: list[tuple[float, float]] = []
        for idx, sample in enumerate(samples):
            raw_throw_coords.append(self._extract_throw_xy(sample, norm_land_coords[idx]))
        norm_throw_coords = self._normalize_coordinates(raw_throw_coords)

        buckets: dict[tuple[str, str, int, int, int, int], dict[str, Any]] = {}
        for idx, sample in enumerate(samples):
            u_type = (
                str(
                    sample.get("utility_type")
                    or sample.get("type")
                    or sample.get("event_type")
                    or "utility"
                )
                .strip()
                .lower()
            )
            callout = str(
                sample.get("callout") or sample.get("node_id") or "Unknown"
            ).strip()
            tx, ty = norm_throw_coords[idx]
            lx, ly = norm_land_coords[idx]

            bucket_key = (
                u_type,
                callout,
                int(round(tx / 16.0)),
                int(round(ty / 16.0)),
                int(round(lx / 16.0)),
                int(round(ly / 16.0)),
            )
            bucket = buckets.get(bucket_key)
            if bucket is None:
                buckets[bucket_key] = {
                    "utility_type": u_type,
                    "callout": callout,
                    "sum_tx": tx,
                    "sum_ty": ty,
                    "sum_lx": lx,
                    "sum_ly": ly,
                    "count": 1,
                }
            else:
                bucket["sum_tx"] += tx
                bucket["sum_ty"] += ty
                bucket["sum_lx"] += lx
                bucket["sum_ly"] += ly
                bucket["count"] += 1

        lineups: list[dict[str, Any]] = []
        for bucket in buckets.values():
            cnt = bucket["count"]
            lineups.append(
                {
                    "utility_type": bucket["utility_type"],
                    "callout": bucket["callout"],
                    "throw_x": round(bucket["sum_tx"] / cnt, 2),
                    "throw_y": round(bucket["sum_ty"] / cnt, 2),
                    "land_x": round(bucket["sum_lx"] / cnt, 2),
                    "land_y": round(bucket["sum_ly"] / cnt, 2),
                    "count": cnt,
                }
            )

        return heap_sort(lineups, key_name="count", descending=True)

    def generate_matrix(
        self,
        player_samples: list[dict[str, Any]],
        mode: str,
        sorted_ticks: list[int] | None = None,
        round_start_tick: int = 0,
    ) -> dict[str, Any]:
        """Generate a normalized 128x128 heatmap matrix and tactical summaries."""
        normalized_mode = (
            mode.strip().upper() if isinstance(mode, str) and mode.strip() else "T_PRESENCE"
        )
        is_combat = normalized_mode == "COMBAT"

        if not player_samples:
            return {
                "mode": normalized_mode,
                "grid": self._empty_grid(),
                "kill_grid": self._empty_grid() if is_combat else None,
                "death_grid": self._empty_grid() if is_combat else None,
                "top_3_zones": [],
                "utility_lineups": [],
                "sample_count": 0,
            }

        resolved_start_tick = int(round_start_tick)
        has_tick_index = bool(sorted_ticks)
        if normalized_mode == "FIRST_20S" and sorted_ticks:
            start_idx = binary_search_tick(sorted_ticks, int(round_start_tick))
            if start_idx >= 0:
                resolved_start_tick = sorted_ticks[start_idx]

        filtered_samples: list[dict[str, Any]] = []
        raw_coords: list[tuple[float, float]] = []

        for sample in player_samples:
            if not isinstance(sample, dict):
                continue

            if normalized_mode == "T_PRESENCE":
                if str(sample.get("side", "")).strip().upper() != "T":
                    continue
                if sample.get("is_alive", True) is False:
                    continue
                xy = self._extract_xy(sample, prefer_detonation=False)
                if xy is None:
                    continue
                filtered_samples.append(sample)
                raw_coords.append(xy)

            elif normalized_mode == "CT_PRESENCE":
                if str(sample.get("side", "")).strip().upper() != "CT":
                    continue
                if sample.get("is_alive", True) is False:
                    continue
                xy = self._extract_xy(sample, prefer_detonation=False)
                if xy is None:
                    continue
                filtered_samples.append(sample)
                raw_coords.append(xy)

            elif normalized_mode == "UTILITY":
                ev_type = str(sample.get("event_type", "")).strip().lower()
                s_type = str(sample.get("type", "")).strip().lower()
                u_type = str(sample.get("utility_type", "")).strip().lower()
                if (
                    ev_type not in self.UTILITY_KEYWORDS
                    and s_type not in self.UTILITY_KEYWORDS
                    and not u_type
                ):
                    continue
                xy = self._extract_xy(sample, prefer_detonation=True)
                if xy is None:
                    continue
                filtered_samples.append(sample)
                raw_coords.append(xy)

            elif normalized_mode == "COMBAT":
                ev_type = str(sample.get("event_type", "")).strip().lower()
                s_type = str(sample.get("type", "")).strip().lower()
                is_kill_flag = bool(sample.get("is_kill", False))
                is_death_flag = bool(sample.get("is_death", False))
                if (
                    ev_type not in self.COMBAT_KEYWORDS
                    and s_type not in self.COMBAT_KEYWORDS
                    and not is_kill_flag
                    and not is_death_flag
                ):
                    continue
                xy = self._extract_xy(sample, prefer_detonation=False)
                if xy is None:
                    continue
                filtered_samples.append(sample)
                raw_coords.append(xy)

            elif normalized_mode == "FIRST_20S":
                if sample.get("is_alive", True) is False:
                    continue
                elapsed_sec: float | None = None
                if "round_time_sec" in sample and sample["round_time_sec"] is not None:
                    elapsed_sec = self._parse_float(sample["round_time_sec"])
                elif "tick" in sample and sample["tick"] is not None:
                    sample_tick_num = self._parse_float(sample["tick"])
                    if sample_tick_num is not None:
                        if has_tick_index and sample_tick_num < resolved_start_tick:
                            continue
                        elapsed_sec = (
                            sample_tick_num - resolved_start_tick
                        ) / self.TICK_RATE
                if elapsed_sec is None or elapsed_sec < 0.0 or elapsed_sec > 20.0:
                    continue
                xy = self._extract_xy(sample, prefer_detonation=False)
                if xy is None:
                    continue
                filtered_samples.append(sample)
                raw_coords.append(xy)

            else:
                xy = self._extract_xy(sample, prefer_detonation=False)
                if xy is None:
                    continue
                filtered_samples.append(sample)
                raw_coords.append(xy)

        if not filtered_samples:
            return {
                "mode": normalized_mode,
                "grid": self._empty_grid(),
                "kill_grid": self._empty_grid() if is_combat else None,
                "death_grid": self._empty_grid() if is_combat else None,
                "top_3_zones": [],
                "utility_lineups": [],
                "sample_count": 0,
            }

        norm_coords = self._normalize_coordinates(raw_coords)
        grid = self._empty_grid()
        kill_grid = self._empty_grid() if is_combat else None
        death_grid = self._empty_grid() if is_combat else None

        for idx, sample in enumerate(filtered_samples):
            px, py = norm_coords[idx]
            gx, gy = self._to_grid_cell(px, py)
            w_parsed = self._parse_float(sample.get("weight", 1.0))
            weight = w_parsed if (w_parsed is not None and w_parsed > 0.0) else 1.0
            grid[gy][gx] += weight

            if is_combat and kill_grid is not None and death_grid is not None:
                ev_type = str(sample.get("event_type", "")).strip().lower()
                s_type = str(sample.get("type", "")).strip().lower()
                is_kill = (
                    bool(sample.get("is_kill", False))
                    or ev_type == "kill"
                    or s_type == "kill"
                )
                is_death = (
                    bool(sample.get("is_death", False))
                    or ev_type in ("death", "player_death")
                    or s_type in ("death", "player_death")
                )
                if is_kill:
                    kill_grid[gy][gx] += weight
                if is_death:
                    death_grid[gy][gx] += weight

        grid = self._normalize_grid(self._apply_gaussian_blur(grid, passes=2))
        if is_combat and kill_grid is not None and death_grid is not None:
            kill_grid = self._normalize_grid(
                self._apply_gaussian_blur(kill_grid, passes=2)
            )
            death_grid = self._normalize_grid(
                self._apply_gaussian_blur(death_grid, passes=2)
            )

        top_3_zones = self._extract_top_3_zones(filtered_samples)
        utility_lineups = (
            self._build_utility_lineups(filtered_samples, norm_coords)
            if normalized_mode == "UTILITY"
            else []
        )

        return {
            "mode": normalized_mode,
            "grid": grid,
            "kill_grid": kill_grid,
            "death_grid": death_grid,
            "top_3_zones": top_3_zones,
            "utility_lineups": utility_lineups,
            "sample_count": len(filtered_samples),
        }


if __name__ == "__main__":
    import time

    def _max_grid_value(matrix: list[list[float]]) -> float:
        peak = 0.0
        for row in matrix:
            for v in row:
                if v > peak:
                    peak = v
        return peak

    # 1. Catalog & CSV Roundtrip
    advisor = EconomyAdvisor()
    default_bundles = advisor.tree.in_order_traversal()
    assert len(default_bundles) == 26, f"Expected 26 bundles, got {len(default_bundles)}"

    temp_csv = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "_tmp_phase2_catalog_test.csv"
    )
    try:
        assert advisor.export_catalog_to_csv(temp_csv) is True
        reloaded_advisor = EconomyAdvisor(catalog_csv_path=temp_csv)
        reloaded_bundles = reloaded_advisor.tree.in_order_traversal()
        assert len(reloaded_bundles) == 26, (
            f"Expected 26 reloaded bundles, got {len(reloaded_bundles)}"
        )
    finally:
        if os.path.exists(temp_csv):
            os.remove(temp_csv)

    # 2. EconomyAdvisor Scenarios & Latency
    # 2a. Low-bank Double-Eco Reset Warning (~$1800 avg, loss_streak=0)
    low_t_players = [
        {"steam_id": f"T{i}", "name": f"T_Player_{i}", "side": "T", "money": 1800}
        for i in range(1, 6)
    ]
    res_low = advisor.analyze_team_economy(low_t_players, loss_streak=0, side="T")
    assert res_low["reset_warning"] is True
    assert res_low["warning_text"] != ""
    assert res_low["team_call"] == "ECO_SAVE_RESET_GUARD"
    assert res_low["next_loss_bonus"] == 1400
    for rec in res_low["player_recommendations"].values():
        assert rec["max_allowed_spend"] == 0
        assert rec["spent"] == 0
    assert res_low["projected_next_round_avg"] == 3200

    # 2b. Mid-bank Double-Eco Reset Warning ($2900 avg, loss_streak=0 -> guarantees >= $4200 next round)
    mid_t_players = [
        {"steam_id": f"TM{i}", "name": f"TM_Player_{i}", "side": "T", "money": 2900}
        for i in range(1, 6)
    ]
    res_mid = advisor.analyze_team_economy(mid_t_players, loss_streak=0, side="T")
    assert res_mid["reset_warning"] is True
    assert res_mid["warning_text"] != ""
    for rec in res_mid["player_recommendations"].values():
        assert rec["max_allowed_spend"] <= 100
    assert res_mid["projected_next_round_avg"] >= 4200

    # 2c. Full Buy & CT Weapon Drop Trigger
    ct_players = [
        {"steam_id": "CT1", "name": "RichAWPer", "side": "CT", "money": 7200},
        {"steam_id": "CT2", "name": "BrokeAnchor", "side": "CT", "money": 2100},
        {"steam_id": "CT3", "name": "MidRifler", "side": "CT", "money": 4800},
        {"steam_id": "CT4", "name": "SiteAnchor", "side": "CT", "money": 5100},
        {"steam_id": "CT5", "name": "Rotator", "side": "CT", "money": 4600},
    ]
    t0 = time.perf_counter()
    res_ct = advisor.analyze_team_economy(ct_players, loss_streak=1, side="CT")
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 5.0, f"analyze_team_economy took {elapsed_ms:.3f} ms (>= 5.0 ms)"
    assert res_ct["reset_warning"] is False
    assert res_ct["warning_text"] == ""
    assert res_ct["team_call"] == "FULL_BUY"
    assert len(res_ct["drop_suggestions"]) >= 1
    first_drop = res_ct["drop_suggestions"][0]
    assert first_drop["dropper_id"] == "CT1"
    assert first_drop["receiver_id"] == "CT2"
    assert first_drop["weapon"] == "M4A1-S"

    # 2d. Empty Team Guard
    res_empty = advisor.analyze_team_economy([], loss_streak=0, side="T")
    assert res_empty["player_recommendations"] == {}
    assert res_empty["drop_suggestions"] == []

    # 2e. Chart Data Builder (both Shape A and Shape B)
    chart_history = [
        {
            "round_num": 2,
            "t_equip_value": 23500,
            "ct_equip_value": 13200,
            "t_money": 8500,
            "ct_money": 3200,
        },
        {
            "round_num": 1,
            "players": [
                {
                    "side": "T",
                    "money": 150,
                    "active_weapon": "glock",
                    "inventory": ["glock"],
                    "armor": 100,
                    "has_helmet": False,
                    "has_defuser": False,
                },
                {
                    "side": "CT",
                    "money": 400,
                    "active_weapon": "usp-s",
                    "inventory": ["usp-s"],
                    "armor": 0,
                    "has_helmet": False,
                    "has_defuser": True,
                },
            ],
        },
    ]
    chart = advisor.build_round_economy_chart_data(chart_history)
    assert chart["round_numbers"] == [1, 2]
    assert len(chart["t_equip_values"]) == 2
    assert len(chart["ct_equip_values"]) == 2
    assert chart["t_buy_types"] == ["PISTOL", "FULL_BUY"]
    assert chart["ct_buy_types"] == ["PISTOL", "FORCE_BUY"]

    # 3. PersonalHeatmapEngine Scenarios
    engine = PersonalHeatmapEngine()

    # 3a. Zero-Sample Safety
    zero_t = engine.generate_matrix([], "T_PRESENCE")
    assert len(zero_t["grid"]) == 128 and len(zero_t["grid"][0]) == 128
    assert _max_grid_value(zero_t["grid"]) == 0.0
    assert zero_t["kill_grid"] is None and zero_t["death_grid"] is None
    assert zero_t["sample_count"] == 0

    zero_combat = engine.generate_matrix([], "COMBAT")
    assert zero_combat["kill_grid"] is not None and zero_combat["death_grid"] is not None
    assert _max_grid_value(zero_combat["kill_grid"]) == 0.0
    assert _max_grid_value(zero_combat["death_grid"]) == 0.0
    assert zero_combat["sample_count"] == 0

    # 3b. Presence & Gaussian Smoothing + Top-3 Zones
    t_presence_samples = [
        {"side": "T", "px": 512.0, "py": 512.0, "callout": "Mid Window", "is_alive": True},
        {"side": "T", "px": 514.0, "py": 513.0, "callout": "Mid Window", "is_alive": True},
        {"side": "T", "px": 512.0, "py": 512.0, "callout": "Mid Window", "is_alive": True},
        {"side": "T", "px": 512.0, "py": 512.0, "callout": "Mid Window", "is_alive": True},
        {"side": "T", "px": 200.0, "py": 300.0, "callout": "A Ramp", "is_alive": True},
        {"side": "T", "px": 205.0, "py": 305.0, "callout": "A Ramp", "is_alive": True},
        {"side": "T", "px": 202.0, "py": 302.0, "callout": "A Ramp", "is_alive": True},
        {"side": "T", "px": 800.0, "py": 700.0, "callout": "B Apps", "is_alive": True},
        {"side": "T", "px": 804.0, "py": 704.0, "callout": "B Apps", "is_alive": True},
        {"side": "T", "px": 900.0, "py": 100.0, "callout": "Palace", "is_alive": True},
    ]
    res_t = engine.generate_matrix(t_presence_samples, "T_PRESENCE")
    assert len(res_t["grid"]) == 128 and len(res_t["grid"][0]) == 128
    assert abs(_max_grid_value(res_t["grid"]) - 1.0) < 1e-6
    # Hot spot at cell (64, 64) should spread into immediate neighbors after 2-pass blur
    assert res_t["grid"][64][64] == 1.0
    assert res_t["grid"][64][65] > 0.0 and res_t["grid"][65][64] > 0.0
    assert res_t["kill_grid"] is None and res_t["death_grid"] is None
    assert len(res_t["top_3_zones"]) == 3
    assert [z["callout"] for z in res_t["top_3_zones"]] == ["Mid Window", "A Ramp", "B Apps"]
    assert (
        res_t["top_3_zones"][0]["percentage"]
        >= res_t["top_3_zones"][1]["percentage"]
        >= res_t["top_3_zones"][2]["percentage"]
    )

    # 3c. World Coordinate Auto-Normalization
    ct_world_samples = [
        {"side": "CT", "x": -2400.0, "y": -1100.0, "node_id": "CT Spawn", "is_alive": True},
        {"side": "CT", "x": 1500.0, "y": 1400.0, "node_id": "A Site", "is_alive": True},
        {"side": "CT", "x": -350.0, "y": 200.0, "node_id": "Jungle", "is_alive": True},
    ]
    res_ct_world = engine.generate_matrix(ct_world_samples, "CT_PRESENCE")
    assert len(res_ct_world["grid"]) == 128 and len(res_ct_world["grid"][0]) == 128
    assert abs(_max_grid_value(res_ct_world["grid"]) - 1.0) < 1e-6
    assert res_ct_world["sample_count"] == 3

    # 3d. COMBAT Mode
    combat_samples = [
        {"event_type": "kill", "px": 300.0, "py": 400.0, "callout": "A Site"},
        {"event_type": "kill", "px": 304.0, "py": 402.0, "callout": "A Site"},
        {"event_type": "death", "px": 700.0, "py": 600.0, "callout": "B Site"},
    ]
    res_combat = engine.generate_matrix(combat_samples, "COMBAT")
    assert res_combat["kill_grid"] is not None and res_combat["death_grid"] is not None
    assert abs(_max_grid_value(res_combat["grid"]) - 1.0) < 1e-6
    assert abs(_max_grid_value(res_combat["kill_grid"]) - 1.0) < 1e-6
    assert abs(_max_grid_value(res_combat["death_grid"]) - 1.0) < 1e-6
    assert res_combat["sample_count"] == 3

    # 3e. UTILITY Mode
    util_samples = [
        {
            "event_type": "utility",
            "utility_type": "smoke",
            "throw_x": 120.0,
            "throw_y": 820.0,
            "land_x": 480.0,
            "land_y": 420.0,
            "callout": "Window Smoke",
        },
        {
            "event_type": "utility",
            "utility_type": "smoke",
            "throw_x": 122.0,
            "throw_y": 818.0,
            "land_x": 482.0,
            "land_y": 421.0,
            "callout": "Window Smoke",
        },
        {
            "event_type": "utility",
            "utility_type": "molotov",
            "throw_x": 200.0,
            "throw_y": 600.0,
            "land_x": 350.0,
            "land_y": 400.0,
            "callout": "Default Plant",
        },
    ]
    res_util = engine.generate_matrix(util_samples, "UTILITY")
    assert len(res_util["utility_lineups"]) >= 2
    assert res_util["utility_lineups"][0]["callout"] == "Window Smoke"
    assert res_util["utility_lineups"][0]["count"] == 2

    # 3f. FIRST_20S Mode with binary_search_tick anchoring
    tick_timeline = [1000, 1128, 1640, 2280, 3000]
    first20_samples = [
        {"tick": 1000, "px": 100.0, "py": 100.0, "callout": "T Spawn"},
        {"tick": 1640, "px": 300.0, "py": 300.0, "callout": "Mid"},  # +10.0s
        {"tick": 2280, "px": 500.0, "py": 500.0, "callout": "Connector"},  # +20.0s
        {"tick": 3000, "px": 900.0, "py": 900.0, "callout": "CT Spawn"},  # +31.25s (excluded)
    ]
    res_f20 = engine.generate_matrix(
        first20_samples,
        "FIRST_20S",
        sorted_ticks=tick_timeline,
        round_start_tick=1005,
    )
    assert res_f20["sample_count"] == 3
    assert abs(_max_grid_value(res_f20["grid"]) - 1.0) < 1e-6

    print("ZOULLES PHASE 2 VERIFIED SUCCESSFULLY")
