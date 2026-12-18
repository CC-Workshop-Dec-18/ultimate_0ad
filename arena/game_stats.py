"""Unit and building numbers (cost, health, attack, armour, speed, gather rates) from the 0.28.0 templates.

Pure: `template_stats(node)` reads one resolved template (`arena.templates.resolve`); `game_stats(catalog, resolve)`
does it for every kind in `arena/catalog.json`. `tools/gen_game_stats.py` writes the result to
`arena/game_stats.json`, which the web serves as `GET /api/game/stats`.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Mapping

from arena.templates import Node

GAME_STATS_PATH = Path(__file__).resolve().parent / "game_stats.json"
RESOURCES = ("food", "wood", "stone", "metal")
DAMAGE_TYPES = ("Hack", "Pierce", "Crush")
ATTACK_KINDS = ("Melee", "Ranged")


def number(node: Node | None) -> float | None:
    """The node's text as a number (an int when whole), or None."""
    if node is None:
        return None
    try:
        value = float(node.text.strip())
    except ValueError:
        return None
    return int(value) if value.is_integer() else round(value, 3)


def numbers(node: Node | None, names: tuple[str, ...]) -> dict[str, float]:
    """{name.lower(): value} for each child of `node` that holds a non-zero number."""
    out: dict[str, float] = {}
    for name in names:
        value = number(node.find(name) if node else None)
        if value:
            out[name.lower()] = value
    return out


def attack_stats(attack: Node) -> dict[str, Any]:
    out: dict[str, Any] = {"damage": numbers(attack.find("Damage"), DAMAGE_TYPES), "range_m": number(attack.find("MaxRange"))}
    repeat_ms = number(attack.find("RepeatTime"))
    if repeat_ms:
        out["repeat_s"] = round(repeat_ms / 1000, 3)
    splash = attack.find("Splash")
    if splash is not None:
        out["splash"] = numbers(splash.find("Damage"), DAMAGE_TYPES)
    return out


def template_stats(node: Node) -> dict[str, Any]:
    """Pure: the numbers a player plans with, from one resolved template. Missing parts are left out."""
    cost = node.find("Cost")
    out: dict[str, Any] = {
        "cost": numbers(cost.find("Resources") if cost else None, RESOURCES),
        "population": number(node.find("Cost/Population")),
        "build_time_s": number(node.find("Cost/BuildTime")),
        "health": number(node.find("Health/Max")),
        "armour": numbers(node.find("Resistance/Entity/Damage"), DAMAGE_TYPES),
        "speed_m_s": number(node.find("UnitMotion/WalkSpeed")),
        "vision_m": number(node.find("Vision/Range")),
        "population_bonus": number(node.find("Population/Bonus")),
        "garrison": number(node.find("GarrisonHolder/Max")),
    }
    attacks = {kind.lower(): attack_stats(node.find(f"Attack/{kind}")) for kind in ATTACK_KINDS if node.find(f"Attack/{kind}") is not None}
    if attacks:
        out["attack"] = attacks
    rates = node.find("ResourceGatherer/Rates")
    if rates is not None:
        out["gather_per_s"] = {name: value for name, child in rates.children.items() if (value := number(child))}
    return {key: value for key, value in out.items() if value not in (None, {}, 0)}


def game_stats(catalog: Mapping[str, Any], resolve: Callable[[str], Node | None]) -> dict[str, Any]:
    """Pure over `resolve`: {"units"|"structures": {kind: {civ: stats + "template"}}} for the catalog's kinds."""
    out: dict[str, Any] = {"units": {}, "structures": {}}
    for section in ("units", "structures"):
        for kind, by_civ in (catalog.get(section) or {}).items():
            for civ, template in sorted(by_civ.items()):
                node = resolve(template)
                if node is not None:
                    out[section].setdefault(kind, {})[civ] = {"template": template, **template_stats(node)}
    return out


def filter_stats(stats: Mapping[str, Any], civ: str = "", kind: str = "") -> dict[str, Any]:
    """Pure: the stats file narrowed to one civ and/or one kind (empty means all)."""
    out = {key: value for key, value in stats.items() if key not in ("units", "structures")}
    for section in ("units", "structures"):
        out[section] = {
            name: {code: row for code, row in by_civ.items() if not civ or code == civ}
            for name, by_civ in (stats.get(section) or {}).items() if not kind or name == kind
        }
        out[section] = {name: by_civ for name, by_civ in out[section].items() if by_civ}
    return out


@lru_cache(maxsize=1)
def load_game_stats() -> dict[str, Any]:
    """`arena/game_stats.json`, read once; an empty table when the file is missing."""
    if GAME_STATS_PATH.is_file():
        return json.loads(GAME_STATS_PATH.read_text(encoding="utf-8"))
    return {"units": {}, "structures": {}}
