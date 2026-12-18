"""What things cost and which kinds to use: the single source for every bot. Never redeclare these.

Read from `arena/game_stats.json` (costs, house room) and `arena/catalog.json` (who trains what, from
which phase), both generated from the 0.28.0 templates. Stdlib only: it runs in the bot sandbox.

    arena.cost("house", view.me.civ)          # {"wood": 75} for gaul, {"wood": 150} for rome
    arena.can_afford(view, "barracks")        # from view.me.resources and view.me.civ
    arena.soldier_kind(view.me.civ)           # "javelineer" for rome and iber, else "spearman"
    arena.orders.train(capital.id, arena.WORKER_KIND, 1)
"""

from __future__ import annotations

import json
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping

_HERE = Path(__file__).resolve().parent

# Civic centres train `support_civilian`: train workers with this kind.
WORKER_KIND = "civilian"

# The buildings an economy needs, with their costs per civ in `building_costs(civ)`.
BUILDING_KINDS = ("house", "barracks", "field", "farmstead", "storehouse", "tower")

# Words in a kind or class name that mean "a unit", not a building (to tell an enemy unit from a building).
UNIT_WORDS = (
    "infantry", "cavalry", "champion", "hero", "support", "female", "citizen", "civilian", "worker",
    "siege", "ship", "spearman", "swordsman", "pikeman", "archer", "javelin", "slinger", "elephant",
)

# Cheapest first: the soldier a civ trains from the start is the first of these its civic centre or
# barracks makes in village phase.
_SOLDIER_PREFERENCE = ("spearman", "javelineer", "pikeman", "swordsman", "slinger", "archer")
_SOLDIER_TRAINERS = ("civil_centre", "barracks")


@lru_cache(maxsize=1)
def _game_stats() -> dict[str, Any]:
    return json.loads((_HERE / "game_stats.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _catalog() -> dict[str, Any]:
    return json.loads((_HERE / "catalog.json").read_text(encoding="utf-8"))


def _stats_by_civ(kind: str) -> Mapping[str, Mapping[str, Any]]:
    """{civ: stats} for a unit or structure kind; ValueError naming the known kinds."""
    stats = _game_stats()
    for section in ("units", "structures"):
        rows = (stats.get(section) or {}).get(kind)
        if rows:
            return rows
    known = sorted({*stats.get("units", {}), *stats.get("structures", {})})
    raise ValueError(f"unknown kind {kind!r}; known kinds: {', '.join(known)}")


def _most_common_value(values: list[Any]) -> Any:
    """The value most civs share (ties: the first in civ order)."""
    counts = Counter(json.dumps(value, sort_keys=True) for value in values)
    return json.loads(counts.most_common(1)[0][0])


def cost(kind: str, civ: str | None = None) -> dict[str, int]:
    """What one `kind` (a unit or building kind from the catalog) costs for `civ`, e.g. {"wood": 150}.
    No civ, or a civ that has no such kind: the cost most civs pay. A new dict each call."""
    rows = _stats_by_civ(kind)
    if civ and civ in rows:
        return dict(rows[civ].get("cost") or {})
    return dict(_most_common_value([row.get("cost") or {} for row in rows.values()]))


def can_afford(view: Any, kind: str, count: int = 1, budget: Mapping[str, float] | None = None) -> bool:
    """True if `count` of `kind` fit in `budget` (default: `view.me.resources`), at `view.me.civ`'s prices."""
    resources = view.me.resources if budget is None else budget
    return all(resources.get(resource, 0) >= amount * count for resource, amount in cost(kind, view.me.civ).items())


def house_room(civ: str | None = None) -> int:
    """Population one house adds: 10, or 5 for the civs whose houses cost 75 wood (brit, gaul, iber, maur, ptol)."""
    rows = _stats_by_civ("house")
    if civ and civ in rows:
        return int(rows[civ].get("population_bonus") or 0)
    return int(_most_common_value([row.get("population_bonus") or 0 for row in rows.values()]))


def building_costs(civ: str | None = None) -> dict[str, dict[str, int]]:
    """{kind: cost} for every kind in BUILDING_KINDS, for `civ`."""
    return {kind: cost(kind, civ) for kind in BUILDING_KINDS}


@lru_cache(maxsize=None)
def soldier_kind(civ: str) -> str:
    """The cheap infantry kind `civ` trains from the start (village phase), from catalog.json: "spearman",
    or "javelineer" for rome and iber (their spearman needs town phase). Unknown civ: "spearman"."""
    catalog = _catalog()
    trainers = catalog.get("trainers") or {}
    village_templates: set[str] = set()
    for building in _SOLDIER_TRAINERS:
        trains = (trainers.get(f"structures/{civ}/{building}") or {}).get("trains") or {}
        village_templates |= {template for template, phase in trains.items() if phase == "village"}
    for kind in _SOLDIER_PREFERENCE:
        template = ((catalog.get("units") or {}).get(kind) or {}).get(civ)
        if template in village_templates:
            return kind
    return "spearman"
