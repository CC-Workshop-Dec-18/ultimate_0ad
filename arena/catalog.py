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
    """The R28 catalog built from the patterns above, for when catalog.json is missing."""
    return {
        "source": "R28-stub",
        "note": "Generated without /templates. Replace from the live engine when available.",
        "civs": list(CIVS),
        "units": {
            kind: {civ: pattern.format(civ=civ) for civ in CIVS}
            for kind, pattern in UNIT_PATTERNS.items()
        },
        "structures": {
            kind: {civ: pattern.format(civ=civ) for civ in CIVS}
            for kind, pattern in STRUCTURE_PATTERNS.items()
        },
        "classes": CLASSES,
    }


@lru_cache(maxsize=1)
def load_catalog() -> dict[str, Any]:
    """``arena/catalog.json`` (cached), or the built-in stub if the file is absent."""
    if CATALOG_PATH.is_file():
        return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    return stub_catalog()


def resolve_template(
    catalog: dict[str, Any], section: str, patterns: dict[str, str], civ: str, kind: str
) -> str:
    """Template for ``kind`` in ``catalog[section]`` for ``civ``, else from ``patterns``."""
    table = catalog.get(section, {}).get(kind, {})
    if civ in table:
        return str(table[civ])
    if kind in patterns:
        return patterns[kind].format(civ=civ)
    label = "unit" if section == "units" else "structure"
    raise KeyError(f"unknown {label} kind {kind!r} for civ {civ!r}")


def resolve_unit(civ: str, kind: str) -> str:
    """Engine template for a unit kind, e.g. ``("rome", "spearman")``. ``KeyError`` if unknown."""
    return resolve_template(load_catalog(), "units", UNIT_PATTERNS, civ, kind)


def resolve_structure(civ: str, kind: str) -> str:
    """Engine template for a structure kind, e.g. ``("gaul", "house")``. ``KeyError`` if unknown."""
    return resolve_template(load_catalog(), "structures", STRUCTURE_PATTERNS, civ, kind)


def write_stub(path: Path | None = None) -> Path:
    """Write the stub catalog to ``path`` (default ``arena/catalog.json``); return the path."""
    destination = path or CATALOG_PATH
    destination.write_text(json.dumps(stub_catalog(), indent=2) + "\n", encoding="utf-8")
    return destination
