"""Team-view SDK. Built from the SPEC 4.4 team state (plus optional map resources)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

from arena.nodes import ResourceNode, in_radius as _in_radius, nearest as _nearest, of_kind as _of_kind, richest as _richest

LOG_MAX_PER_TICK = 8
LOG_MAX_LEN = 200


def _as_tuple(value: Any) -> tuple[str, ...]:
    if not value:
        return ()
    if isinstance(value, str):
        return (value,)
    return tuple(str(x) for x in value)


def _xy(point: Any) -> tuple[float, float]:
    if isinstance(point, Entity):
        return (point.x, point.z)
    if isinstance(point, dict):
        return (float(point["x"]), float(point["z"]))
    if isinstance(point, (tuple, list)) and len(point) >= 2:
        return (float(point[0]), float(point[1]))
    raise TypeError(f"expected a point, got {type(point)!r}")


@dataclass(frozen=True)
class Entity:
    id: int
    kind: str
    cls: tuple[str, ...] = ()
    x: float = 0.0
    z: float = 0.0
    hp: float = 1.0
    owner: int | None = None
    fogged: bool = False
    idle: bool = False
    template: str = ""

    def has_class(self, cls: str) -> bool:
        if cls is None:
            return True
        if self.kind == cls:
            return True
        if cls in self.cls:
            return True
        # SDK aliases used by starter bots and SPEC 4.2.
        if cls == "worker" and self.kind in {"worker", "civilian"}:
            return True
        if cls == "civic" and self.kind in {"civic", "civic_centre", "civil_centre"}:
            return True
        return False

    @classmethod
    def from_dict(cls, raw: dict[str, Any], *, default_owner: int | None = None) -> Entity:
        kind = str(raw.get("kind") or raw.get("type") or "")
        classes = _as_tuple(raw.get("cls") or raw.get("classes"))
        return cls(
            id=int(raw["id"]),
            kind=kind,
            cls=classes,
            x=float(raw.get("x") or 0.0),
            z=float(raw.get("z") or 0.0),
            hp=float(raw.get("hp") if raw.get("hp") is not None else 1.0),
            owner=int(raw["owner"]) if raw.get("owner") is not None else default_owner,
            fogged=bool(raw.get("fogged", False)),
            idle=bool(raw.get("idle", False)),
            template=str(raw.get("template") or ""),
        )


@dataclass(frozen=True)
class Me:
    id: int
    civ: str
    resources: dict[str, float]
    pop: int
    pop_limit: int
    phase: str
    team: str | None = None


@dataclass(frozen=True)
class View:
    """What a bot sees on a decision tick. Fog is already applied by the runner."""

    me: Me
    t: float
    diplomacy: dict[int, str]
    stats: dict[str, Any]
    memory: dict[str, Any] = field(default_factory=dict)
    match: str | None = None
    step: int | None = None
    _units: tuple[Entity, ...] = ()
    _buildings: tuple[Entity, ...] = ()
    _enemies: tuple[Entity, ...] = ()
    _resources: tuple[Entity, ...] = ()
    _nodes: tuple[ResourceNode, ...] = ()
    _logs: list[str] = field(default_factory=list)

    @classmethod
    def from_state(cls, state: dict[str, Any]) -> View:
        me_raw = state.get("me") or {}
        resources = dict(me_raw.get("resources") or me_raw.get("res") or {})
        player_id = int(me_raw.get("player") or me_raw.get("id") or 1)
        me = Me(
            id=player_id,
            civ=str(me_raw.get("civ") or "rome"),
            resources={str(k): float(v) for k, v in resources.items()},
            pop=int(me_raw.get("pop") or 0),
            pop_limit=int(me_raw.get("popLimit") or me_raw.get("pop_limit") or 0),
            phase=str(me_raw.get("phase") or "village"),
            team=me_raw.get("team"),
        )
        diplo_raw = state.get("diplomacy") or {}
        diplomacy = {int(k): str(v) for k, v in diplo_raw.items()}
        units = tuple(Entity.from_dict(u, default_owner=player_id) for u in state.get("units") or [])
        buildings = tuple(
            Entity.from_dict(b, default_owner=player_id) for b in state.get("buildings") or []
        )
        enemies = tuple(
            Entity.from_dict(e) for e in state.get("visible_enemies") or state.get("enemies") or []
        )
        resources_map = tuple(
            Entity.from_dict(r)
            for r in state.get("map_resources") or state.get("resources") or []
        )
        nodes = tuple(ResourceNode.from_dict(n) for n in state.get("nodes") or [])
        t = state.get("t")
        if t is None:
            t = (state.get("timeElapsed") or 0) / 1000.0
        return cls(
            me=me,
            t=float(t),
            diplomacy=diplomacy,
            stats=dict(state.get("stats") or {}),
            memory=state.get("memory") if isinstance(state.get("memory"), dict) else {},
            match=state.get("match"),
            step=int(state["step"]) if state.get("step") is not None else None,
            _units=units,
            _buildings=buildings,
            _enemies=enemies,
            _resources=resources_map,
            _nodes=nodes,
        )

    def units(self, cls: str | None = None) -> list[Entity]:
        if cls is None:
            return list(self._units)
        return [u for u in self._units if u.has_class(cls)]

    def buildings(self, cls: str | None = None) -> list[Entity]:
        if cls is None:
            return list(self._buildings)
        return [b for b in self._buildings if b.has_class(cls)]

    def capital(self) -> Entity | None:
        for key in ("civic_centre", "civic", "civil_centre"):
            found = self.buildings(key)
            if found:
                return found[0]
        return None

    def idle_workers(self) -> list[Entity]:
        return [u for u in self.units("worker") if u.idle]

    def enemies(self, cls: str | None = None) -> list[Entity]:
        if cls is None:
            return list(self._enemies)
        return [e for e in self._enemies if e.has_class(cls)]

    def resources_near(
        self,
        kind: str,
        point: Any,
        radius: float,
    ) -> list[Entity]:
        px, pz = _xy(point)
        r2 = float(radius) * float(radius)
        out: list[Entity] = []
        if not self._resources and self._nodes:
            # The runner sends fogged `nodes`, not `map_resources`: answer from explored nodes.
            near = [n for n in _of_kind(self._nodes, kind) if (n.x - px) ** 2 + (n.z - pz) ** 2 <= r2]
            near.sort(key=lambda n: (n.x - px) ** 2 + (n.z - pz) ** 2)
            return near  # type: ignore[return-value]  # ResourceNode has id/x/z/kind like Entity
        for res in self._resources:
            if kind and not res.has_class(kind) and res.kind != kind:
                continue
            dx = res.x - px
            dz = res.z - pz
            if dx * dx + dz * dz <= r2:
                out.append(res)
        return out

    def nodes(self, kind: str | None = None) -> list[ResourceNode]:
        """Explored, not-known-depleted resource nodes. Kinds: wood/tree, food, berry,
        fish, game, stone, metal."""
        return _of_kind(self._nodes, kind)

    def nearest(self, kind: str | None, point: Any) -> ResourceNode | None:
        return _nearest(self._nodes, kind, point)

    def in_radius(self, kind: str | None, point: Any, radius: float) -> list[ResourceNode]:
        return _in_radius(self._nodes, kind, point, radius)

    def richest(
        self, kind: str | None, point: Any | None = None, radius: float | None = None
    ) -> ResourceNode | None:
        return _richest(self._nodes, kind, point, radius)

    def log(self, msg: str) -> None:
        if len(self._logs) >= LOG_MAX_PER_TICK:
            return
        text = str(msg).replace("\n", " ").strip()
        if len(text) > LOG_MAX_LEN:
            text = text[: LOG_MAX_LEN - 1] + "…"
        if text:
            self._logs.append(text)

    def owned_ids(self) -> set[int]:
        return {e.id for e in self._units} | {e.id for e in self._buildings}

    def visible_enemy_ids(self) -> set[int]:
        return {e.id for e in self._enemies if not e.fogged}


def entity_ids(units: Entity | int | Iterable[Entity | int] | None) -> list[int]:
    if units is None:
        return []
    if isinstance(units, (Entity, int)):
        seq: Sequence[Entity | int] = (units,)
    else:
        seq = list(units)
    out: list[int] = []
    for item in seq:
        out.append(int(item if isinstance(item, int) else item.id))
    return out
