"""Team view presented to bots (SPEC section 4.2).

``View`` is a frozen dataclass of named fields. Queries are pure. ``log`` writes
into a runner-owned list (the bot API from SPEC); the update rule is
:func:`logged_lines`. Nothing here talks to 0 A.D. or ``/evaluate``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable

from arena.constants import UNIT_CLASSES
from arena.models import Building, Me, Resources, TeamState, Unit, VisibleEnemy

DEFAULT_LOG_LIMIT = 10


@dataclass(frozen=True)
class PlayerMe:
    """``view.me``: this team's identity, resources, population, and phase."""

    id: int
    civ: str
    team: str
    resources: Resources
    pop: int
    pop_limit: int
    phase: str


@dataclass(frozen=True)
class View:
    """Read-only snapshot a bot sees for one decision tick.

    Fog of war is already applied: :meth:`enemies` never includes hidden units.
    """

    me: PlayerMe
    t: float
    step: int
    diplomacy: dict[int, str]
    stats: dict[str, int | float]
    units_all: tuple[Unit, ...]
    buildings_all: tuple[Building, ...]
    enemies_all: tuple[VisibleEnemy, ...]
    map_resources: tuple[dict[str, Any], ...]
    memory: dict[str, Any]
    log_lines: list[str]
    log_limit: int = DEFAULT_LOG_LIMIT

    @classmethod
    def from_state(
        cls,
        state: TeamState,
        *,
        memory: dict[str, Any] | None = None,
        map_resources: Iterable[dict[str, Any]] | None = None,
        log_limit: int = DEFAULT_LOG_LIMIT,
    ) -> View:
        me = state.me
        return cls(
            me=player_me_from_state(me),
            t=state.t,
            step=state.step,
            diplomacy={int(k): v for k, v in state.diplomacy.items()},
            stats=dict(state.stats),
            units_all=tuple(state.units),
            buildings_all=tuple(state.buildings),
            enemies_all=tuple(state.visible_enemies),
            map_resources=tuple(map_resources or ()),
            memory=memory if memory is not None else {},
            log_lines=[],
            log_limit=log_limit,
        )

    def units(self, cls: str | None = None) -> list[Unit]:
        """Own units. ``cls`` is one of infantry, cavalry, ranged, melee, worker, siege, ship."""
        return list(units_of_class(self.units_all, cls))

    def buildings(self, cls: str | None = None) -> list[Building]:
        """Own buildings. ``cls="civic"`` returns civic centres."""
        return list(buildings_of_class(self.buildings_all, cls))

    def capital(self) -> Building | None:
        """This team's civic centre, or None if it has fallen."""
        civic = buildings_of_class(self.buildings_all, "civic")
        return civic[0] if civic else None

    def idle_workers(self) -> list[Unit]:
        """Own workers with ``idle is True``. If idle is unknown, all workers."""
        return list(idle_workers_of(self.units_all))

    def enemies(self, cls: str | None = None) -> list[VisibleEnemy]:
        """Visible or fogged enemies only. Each has ``.fogged``."""
        return list(units_of_class(self.enemies_all, cls))

    def resources_near(
        self, kind: str, point: tuple[float, float] | Any, radius: float
    ) -> list[dict[str, Any]]:
        """Map resources of ``kind`` within ``radius`` of ``point`` (x, z)."""
        return list(resources_within(self.map_resources, kind, point, radius))

    def log(self, msg: str) -> None:
        """Append a line to the team feed. Rate-limited per decision tick."""
        self.log_lines[:] = list(logged_lines(tuple(self.log_lines), msg, limit=self.log_limit))

    @property
    def logs(self) -> list[str]:
        return list(self.log_lines)


def player_me_from_state(data: Me) -> PlayerMe:
    return PlayerMe(
        id=data.player,
        civ=data.civ,
        team=data.team,
        resources=data.res,
        pop=data.pop,
        pop_limit=data.popLimit,
        phase=data.phase,
    )


def units_of_class(items: Iterable[Any], cls: str | None) -> tuple[Any, ...]:
    items = tuple(items)
    if cls is None:
        return items
    if cls not in UNIT_CLASSES and cls not in {"civic"}:
        raise ValueError(f"unknown class {cls!r}; expected one of {sorted(UNIT_CLASSES)}")
    return tuple(
        item
        for item in items
        if cls in getattr(item, "cls", ()) or cls in getattr(item, "kind", "")
    )


def buildings_of_class(buildings: Iterable[Building], cls: str | None) -> tuple[Building, ...]:
    buildings = tuple(buildings)
    if cls is None:
        return buildings
    if cls == "civic":
        return tuple(
            b
            for b in buildings
            if b.kind == "civic_centre" or "civic" in b.cls or "civil_centre" in b.kind
        )
    return tuple(b for b in buildings if cls in b.cls or cls in b.kind)


def idle_workers_of(units: Iterable[Unit]) -> tuple[Unit, ...]:
    workers = units_of_class(units, "worker")
    flagged = tuple(u for u in workers if u.idle is True)
    if flagged:
        return flagged
    if any(u.idle is False for u in workers):
        return tuple(u for u in workers if u.idle)
    return workers


def resources_within(
    map_resources: Iterable[dict[str, Any]],
    kind: str,
    point: tuple[float, float] | Any,
    radius: float,
) -> tuple[dict[str, Any], ...]:
    x, z = _point(point)
    out = []
    for res in map_resources:
        if kind and res.get("kind") not in (kind, None) and res.get("k") != kind:
            continue
        dx = float(res.get("x", 0)) - x
        dz = float(res.get("z", 0)) - z
        if math.hypot(dx, dz) <= radius:
            out.append(res)
    return tuple(out)


def logged_lines(previous: tuple[str, ...], msg: str, *, limit: int = DEFAULT_LOG_LIMIT) -> tuple[str, ...]:
    """Last log tuple in, next log tuple out. Drops the line when over the rate limit."""
    if len(previous) >= limit:
        return previous
    text = str(msg).strip()[:240]
    if not text:
        return previous
    return previous + (text,)


def _point(point: tuple[float, float] | Any) -> tuple[float, float]:
    if hasattr(point, "x") and hasattr(point, "z"):
        return float(point.x), float(point.z)
    x, z = point
    return float(x), float(z)
