"""Unit-kind → per-civ template map.

``arena/catalog.json`` is an R28-shaped stub (15 civs including ``germ``,
civilian workers instead of female_citizen). Replace it by generating from
the engine ``/templates`` endpoint when a live game is available.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

CATALOG_PATH = Path(__file__).resolve().parent / "catalog.json"

CIVS = (
    "athen",
    "brit",
    "cart",
    "gaul",
    "germ",
    "han",
    "iber",
    "kush",
    "mace",
    "maur",
    "pers",
    "ptol",
    "rome",
    "sele",
    "spart",
)

UNIT_PATTERNS = {
    "worker": "units/{civ}/civilian",
    "civilian": "units/{civ}/civilian",
    "spearman": "units/{civ}/infantry_spearman_b",
    "swordsman": "units/{civ}/infantry_swordsman_b",
    "pikeman": "units/{civ}/infantry_pikeman_b",
    "javelineer": "units/{civ}/infantry_javelineer_b",
    "slinger": "units/{civ}/infantry_slinger_b",
    "archer": "units/{civ}/infantry_archer_b",
    "cavalry": "units/{civ}/cavalry_spearman_b",
    "cavalry_spearman": "units/{civ}/cavalry_spearman_b",
    "cavalry_swordsman": "units/{civ}/cavalry_swordsman_b",
    "cavalry_javelineer": "units/{civ}/cavalry_javelineer_b",
    "cavalry_archer": "units/{civ}/cavalry_archer_b",
    "ram": "units/{civ}/siege_ram",
    "siege": "units/{civ}/siege_ram",
    "champion": "units/{civ}/champion_infantry",
}

STRUCTURE_PATTERNS = {
    "civic_centre": "structures/{civ}/civil_centre",
    "civic": "structures/{civ}/civil_centre",
    "house": "structures/{civ}/house",
    "barracks": "structures/{civ}/barracks",
    "farmstead": "structures/{civ}/farmstead",
    "field": "structures/{civ}/field",
    "storehouse": "structures/{civ}/storehouse",
    "blacksmith": "structures/{civ}/blacksmith",
    "temple": "structures/{civ}/temple",
    "market": "structures/{civ}/market",
    "tower": "structures/{civ}/defense_tower",
    "fortress": "structures/{civ}/fortress",
    "dock": "structures/{civ}/dock",
    "corral": "structures/{civ}/corral",
    "wall": "structures/{civ}/wallset_stone",
}

CLASSES = {
    "infantry": ["spearman", "swordsman", "pikeman", "javelineer", "slinger", "archer"],
    "cavalry": [
        "cavalry",
        "cavalry_spearman",
        "cavalry_swordsman",
        "cavalry_javelineer",
        "cavalry_archer",
    ],
    "ranged": ["javelineer", "slinger", "archer", "cavalry_javelineer", "cavalry_archer"],
    "melee": ["spearman", "swordsman", "pikeman", "cavalry_spearman", "cavalry_swordsman"],
    "worker": ["worker", "civilian"],
    "siege": ["ram", "siege"],
    "ship": [],
    "civic": ["civic_centre", "civic"],
}


def stub_catalog() -> dict[str, Any]:
    return {
        "source": "R28-stub",
        "note": "Generated without /templates. Replace from the live engine when available.",
        "civs": list(CIVS),
        "units": {
            kind: {civ: pat.format(civ=civ) for civ in CIVS} for kind, pat in UNIT_PATTERNS.items()
        },
        "structures": {
            kind: {civ: pat.format(civ=civ) for civ in CIVS}
            for kind, pat in STRUCTURE_PATTERNS.items()
        },
        "classes": CLASSES,
    }


@lru_cache(maxsize=1)
def load_catalog() -> dict[str, Any]:
    if CATALOG_PATH.is_file():
        return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    return stub_catalog()


def resolve_unit(civ: str, kind: str) -> str:
    catalog = load_catalog()
    table = catalog.get("units", {}).get(kind, {})
    if civ in table:
        return str(table[civ])
    if kind in UNIT_PATTERNS:
        return UNIT_PATTERNS[kind].format(civ=civ)
    raise KeyError(f"unknown unit kind {kind!r} for civ {civ!r}")


def resolve_structure(civ: str, kind: str) -> str:
    catalog = load_catalog()
    table = catalog.get("structures", {}).get(kind, {})
    if civ in table:
        return str(table[civ])
    if kind in STRUCTURE_PATTERNS:
        return STRUCTURE_PATTERNS[kind].format(civ=civ)
    raise KeyError(f"unknown structure kind {kind!r} for civ {civ!r}")


def write_stub(path: Path | None = None) -> Path:
    dest = path or CATALOG_PATH
    dest.write_text(json.dumps(stub_catalog(), indent=2) + "\n", encoding="utf-8")
    return dest


# --- generated from the real engine templates (0.28.0 public.zip) -------------------------
# First existing template wins, so every kind resolves to something trainable for every civ.
UNIT_CANDIDATES: dict[str, tuple[str, ...]] = {
    "worker": ("support_female_citizen", "support_civilian"),
    "civilian": ("support_civilian", "support_female_citizen"),
    "female": ("support_female_citizen", "support_civilian"),
    "spearman": ("infantry_spearman_b", "infantry_pikeman_b", "infantry_spearman_merc_b", "infantry_swordsman_b"),
    "swordsman": ("infantry_swordsman_b", "infantry_swordsman_merc_b", "infantry_spearman_b", "infantry_pikeman_b"),
    "pikeman": ("infantry_pikeman_b", "infantry_spearman_b"),
    "javelineer": ("infantry_javelineer_b", "infantry_slinger_b", "infantry_archer_b"),
    "slinger": ("infantry_slinger_b", "infantry_javelineer_b", "infantry_archer_b"),
    "archer": ("infantry_archer_b", "infantry_javelineer_b", "infantry_slinger_b"),
    "cavalry": ("cavalry_spearman_b", "cavalry_javelineer_b", "cavalry_swordsman_b", "cavalry_archer_b"),
    "cavalry_spearman": ("cavalry_spearman_b", "cavalry_spearman_merc_b", "cavalry_swordsman_b", "cavalry_javelineer_b", "cavalry_archer_b"),
    "cavalry_swordsman": ("cavalry_swordsman_b", "cavalry_spearman_b", "cavalry_spearman_merc_b", "cavalry_javelineer_b", "cavalry_archer_b"),
    "cavalry_javelineer": ("cavalry_javelineer_b", "cavalry_javelineer_merc_b", "cavalry_archer_b", "cavalry_spearman_b"),
    "cavalry_archer": ("cavalry_archer_b", "cavalry_javelineer_b"),
    "ram": ("siege_ram",),
    "siege": ("siege_ram", "siege_lithobolos_packed", "siege_scorpio_packed"),
    "champion": ("champion_infantry_spearman", "champion_infantry_swordsman", "champion_infantry_pikeman",
                 "champion_infantry", "champion_infantry_archer", "champion_infantry_javelineer"),
}


def catalog_from_templates(names: set[str], source: str = "0.28.0 public.zip") -> dict[str, Any]:
    """Build the catalog from real template names like `units/gaul/infantry_spearman_b`."""
    civs = [c for c in CIVS if any(n.startswith(f"units/{c}/") for n in names)]
    units: dict[str, dict[str, str]] = {}
    for kind, cands in UNIT_CANDIDATES.items():
        row = {}
        for civ in civs:
            hit = next((f"units/{civ}/{c}" for c in cands if f"units/{civ}/{c}" in names), None)
            if hit is None and kind == "champion":
                hit = next((n for n in sorted(names) if n.startswith(f"units/{civ}/champion_infantry")), None)
            if hit:
                row[civ] = hit
        units[kind] = row
    structures: dict[str, dict[str, str]] = {}
    renamed = {"blacksmith": "structures/{civ}/forge"}  # R28 name
    for kind, pat in STRUCTURE_PATTERNS.items():
        pats = (pat, renamed[kind]) if kind in renamed else (pat,)
        structures[kind] = {
            civ: hit for civ in civs
            if (hit := next((q.format(civ=civ) for q in pats if q.format(civ=civ) in names), None))
        }
    structures["forge"] = structures.get("blacksmith", {})
    classes = {**CLASSES, "worker": ["worker", "civilian", "female"]}
    return {
        "source": f"R28 {source}",
        "note": "Generated by tools/gen_catalog.py from the engine's template list; every entry exists.",
        "civs": civs,
        "units": units,
        "structures": structures,
        "classes": classes,
    }
