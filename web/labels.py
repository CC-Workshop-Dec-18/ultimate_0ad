"""Map and army labels: frozen dataclasses, pure counters.

Terrain, unit types, civilians, and resource names are the contract the
pages render. Rival totals stay out — callers pass only the entities the
viewer is allowed to see.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Iterable, Literal, Mapping

Role = Literal[
    "tree",
    "rock",
    "food",
    "stone",
    "metal",
    "civic",
    "building",
    "infantry",
    "cavalry",
    "civilian",
    "siege",
    "ship",
    "fogged",
    "unknown",
]
Group = Literal["terrain", "building", "unit"]

BUILDING_KINDS = frozenset(
    {"civic_centre", "house", "barracks", "farmstead", "storehouse", "wall", "tower", "fortress", "temple"}
)
CIVILIAN_KINDS = frozenset({"citizen", "female_citizen", "female", "infantry_citizen", "support"})


@dataclass(frozen=True)
class LegendItem:
    role: Role
    label: str
    group: Group
    hint: str


@dataclass(frozen=True)
class ResourceLabel:
    id: str
    label: str


@dataclass(frozen=True)
class ForceCounts:
    infantry: int = 0
    cavalry: int = 0
    civilians: int = 0
    siege: int = 0
    ships: int = 0
    civic: int = 0
    buildings: int = 0


RESOURCE_LABELS: tuple[ResourceLabel, ...] = (
    ResourceLabel("food", "Food"),
    ResourceLabel("wood", "Wood"),
    ResourceLabel("stone", "Stone"),
    ResourceLabel("metal", "Metal"),
)

MAP_LEGEND: tuple[LegendItem, ...] = (
    LegendItem("tree", "Trees", "terrain", "wood; 2.5D canopy"),
    LegendItem("food", "Food", "terrain", "berry bushes"),
    LegendItem("stone", "Stone", "terrain", "outcrops"),
    LegendItem("metal", "Metal", "terrain", "ore"),
    LegendItem("civic", "Civic centre", "building", "tall hall"),
    LegendItem("building", "Houses & barracks", "building", "iso house"),
    LegendItem("infantry", "Infantry", "unit", "spearman sprite"),
    LegendItem("cavalry", "Cavalry", "unit", "rider sprite"),
    LegendItem("civilian", "Civilians", "unit", "worker sprite"),
    LegendItem("fogged", "Last seen in fog", "unit", "faded sprite"),
)

ROLE_LABELS = {item.role: item.label for item in MAP_LEGEND}
ROLE_LABELS["siege"] = "Siege"
ROLE_LABELS["ships"] = "Ships"
ROLE_LABELS["unknown"] = "Unknown"


def _cls(ent: Any) -> tuple[str, ...]:
    raw = getattr(ent, "cls", None)
    if raw is None and isinstance(ent, Mapping):
        raw = ent.get("cls")
    return tuple(raw or ())


def _kind(ent: Any) -> str:
    raw = getattr(ent, "kind", None)
    if raw is None and isinstance(ent, Mapping):
        raw = ent.get("kind")
    return str(raw or "").lower()


def labeled_role(kind: str, cls: Iterable[str] = ()) -> Role:
    """One role name for a unit or building, used by the legend and counters."""
    k = (kind or "").lower()
    c = {x.lower() for x in cls}
    if k == "civic_centre" or "civic" in c:
        return "civic"
    if k in BUILDING_KINDS or "building" in c:
        return "building"
    if "worker" in c or k in CIVILIAN_KINDS:
        return "civilian"
    if "cavalry" in c or k.startswith("cavalry"):
        return "cavalry"
    if "siege" in c or "siege" in k:
        return "siege"
    if "ship" in c or "ship" in k or "boat" in k:
        return "ship"
    if "infantry" in c or k in {"swordsman", "spearman", "skirmisher", "archer", "javelinist", "slinger"}:
        return "infantry"
    if k in {"tree", "rock", "food", "stone", "metal"}:
        return k  # type: ignore[return-value]
    if k:
        return "infantry"
    return "unknown"


def is_civilian(kind: str, cls: Iterable[str] = ()) -> bool:
    return labeled_role(kind, cls) == "civilian"


def is_cavalry(kind: str, cls: Iterable[str] = ()) -> bool:
    return labeled_role(kind, cls) == "cavalry"


def with_count(previous: ForceCounts, role: Role) -> ForceCounts:
    """Last counts in, same counts with one more entity of this role."""
    if role == "infantry":
        return replace(previous, infantry=previous.infantry + 1)
    if role == "cavalry":
        return replace(previous, cavalry=previous.cavalry + 1)
    if role == "civilian":
        return replace(previous, civilians=previous.civilians + 1)
    if role == "siege":
        return replace(previous, siege=previous.siege + 1)
    if role == "ship":
        return replace(previous, ships=previous.ships + 1)
    if role == "civic":
        return replace(previous, civic=previous.civic + 1)
    if role == "building":
        return replace(previous, buildings=previous.buildings + 1)
    return previous


def counted_force(units: Iterable[Any] = (), buildings: Iterable[Any] = ()) -> ForceCounts:
    acc = ForceCounts()
    for ent in list(units) + list(buildings):
        acc = with_count(acc, labeled_role(_kind(ent), _cls(ent)))
    return acc


def counted_seen(enemies: Iterable[Any] = ()) -> tuple[ForceCounts, int]:
    """Visible (not fogged) enemy force, plus how many are last-seen-in-fog."""
    visible = ForceCounts()
    fogged = 0
    for ent in enemies:
        fog = getattr(ent, "fogged", None)
        if fog is None and isinstance(ent, Mapping):
            fog = ent.get("fogged")
        if fog:
            fogged += 1
            continue
        visible = with_count(visible, labeled_role(_kind(ent), _cls(ent)))
    return visible, fogged


def civic_xz(buildings: Iterable[Any] = ()) -> tuple[float, float] | None:
    """World (x, z) of the first civic centre, or None."""
    for ent in buildings or []:
        if labeled_role(_kind(ent), _cls(ent)) != "civic":
            continue
        if isinstance(ent, Mapping):
            return (float(ent.get("x") or 0), float(ent.get("z") or 0))
        return (float(getattr(ent, "x", 0) or 0), float(getattr(ent, "z", 0) or 0))
    return None


def collect_hq_badges(
    teams: Iterable[Any] = (),
    *,
    player: int | None = None,
) -> list[dict[str, Any]]:
    """One infantry+civilian chip per team, anchored at its civic centre.

    Spectator (player is None) gets every team. A team view gets only that
    player's badge — never rival counts, even if their HQ is in sight.
    """
    out: list[dict[str, Any]] = []
    for team in teams or []:
        if not isinstance(team, Mapping):
            continue
        try:
            pid = int(team["player"])
        except (KeyError, TypeError, ValueError):
            continue
        if player is not None and pid != player:
            continue
        xz = civic_xz(team.get("buildings") or [])
        if xz is None:
            continue
        counts = counted_force(team.get("units") or [])
        out.append(
            {
                "player": pid,
                "name": str(team.get("name") or team.get("nation") or team.get("slot") or team.get("team") or ""),
                "color": str(team.get("color") or "#888"),
                "x": xz[0],
                "z": xz[1],
                "infantry": counts.infantry,
                "civilians": counts.civilians,
            }
        )
    return out


def force_to_json(counts: ForceCounts) -> dict[str, int]:
    return {
        "infantry": counts.infantry,
        "cavalry": counts.cavalry,
        "civilians": counts.civilians,
        "siege": counts.siege,
        "ships": counts.ships,
        "civic": counts.civic,
        "buildings": counts.buildings,
    }


def legend_to_json() -> list[dict[str, str]]:
    return [{"role": i.role, "label": i.label, "group": i.group, "hint": i.hint} for i in MAP_LEGEND]


def resource_labels_to_json() -> list[dict[str, str]]:
    return [{"id": r.id, "label": r.label} for r in RESOURCE_LABELS]


def _count_label(n: int, one: str, many: str) -> str:
    return one if n == 1 else many


def force_lines(counts: ForceCounts, *, always_unit_types: bool = True) -> tuple[str, ...]:
    """Human lines like '14 Infantry'. Infantry/cavalry/civilians stay visible at 0."""
    pairs = (
        (counts.infantry, "Infantry", "Infantry", True),
        (counts.cavalry, "Cavalry", "Cavalry", True),
        (counts.civilians, "Civilian", "Civilians", True),
        (counts.siege, "Siege", "Siege", False),
        (counts.ships, "Ship", "Ships", False),
        (counts.civic, "Civic centre", "Civic centres", False),
        (counts.buildings, "Building", "Buildings", False),
    )
    lines = tuple(
        f"{n} {_count_label(n, one, many)}"
        for n, one, many, keep in pairs
        if n or (always_unit_types and keep)
    )
    return lines or ("None",)
