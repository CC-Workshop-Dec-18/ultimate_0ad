"""Team-view SDK. Built from the SPEC 4.4 team state (plus optional map resources).

A ``View`` is what ``act(view)`` receives each decision tick. Every value type
here is a frozen dataclass; the only mutable parts are ``view.memory`` (your
JSON-serializable scratchpad, kept until reload) and the per-tick log buffer
behind ``view.log``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

from arena.nodes import (
    ResourceNode,
    distance_squared_xz,
    in_radius as nodes_in_radius,
    nearest as nearest_node,
    of_kind as nodes_of_kind,
    point_xz,
    richest as richest_node,
)

LOG_MAX_PER_TICK = 8
LOG_MAX_LEN = 200

CAPITAL_KINDS = ("civic_centre", "civic", "civil_centre")
WORKER_KINDS = frozenset({"worker", "civilian"})
CIVIC_KINDS = frozenset({"civic", "civic_centre", "civil_centre"})


def as_class_tuple(value: Any) -> tuple[str, ...]:
    """Normalize a class list from the wire (``None``, one string, or a list) to a tuple."""
    if not value:
        return ()
    if isinstance(value, str):
        return (value,)
    return tuple(str(item) for item in value)


def clean_log_line(message: Any, max_chars: int = LOG_MAX_LEN) -> str:
    """One feed line: newlines flattened, trimmed, cut to ``max_chars`` with an ellipsis."""
    text = str(message).replace("\n", " ").strip()
    if len(text) > max_chars:
        text = text[: max_chars - 1] + "…"
    return text


@dataclass(frozen=True)
class Entity:
    """One unit or building: yours, a visible enemy's, or a map resource.

    ``cls`` holds lowercase classes (``"infantry"``, ``"ranged"``, ``"worker"`` ...); ``classes`` is
    the same tuple under a clearer name. ``hp`` is 0..1 of full health.
    """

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
    foundation: bool = False  # own structures only: still being built (hp is full on a foundation)
    build_progress: float = 1.0  # 0..1 while a foundation, 1.0 when finished

    @property
    def is_complete(self) -> bool:
        """False for one of your foundations that is still being built."""
        return not self.foundation

    @property
    def classes(self) -> tuple[str, ...]:
        """Alias of ``cls``: the classes this entity has."""
        return self.cls

    def has_class(self, cls: str) -> bool:
        """True if ``cls`` is this entity's kind, one of its classes, or an SDK alias
        (``"worker"`` for civilians, ``"civic"`` for civic centres). ``None`` matches all."""
        if cls is None:
            return True
        if self.kind == cls or cls in self.cls:
            return True
        if cls == "worker" and self.kind in WORKER_KINDS:
            return True
        if cls == "civic" and self.kind in CIVIC_KINDS:
            return True
        return False

    @classmethod
    def from_dict(cls, raw: dict[str, Any], *, default_owner: int | None = None) -> Entity:
        """Build from one wire entity; accepts ``kind``/``type`` and ``cls``/``classes``."""
        raw_hp = raw.get("hp")
        raw_owner = raw.get("owner")
        return cls(
            id=int(raw["id"]),
            kind=str(raw.get("kind") or raw.get("type") or ""),
            cls=as_class_tuple(raw.get("cls") or raw.get("classes")),
            x=float(raw.get("x") or 0.0),
            z=float(raw.get("z") or 0.0),
            hp=float(raw_hp if raw_hp is not None else 1.0),
            owner=int(raw_owner) if raw_owner is not None else default_owner,
            fogged=bool(raw.get("fogged", False)),
            idle=bool(raw.get("idle", False)),
            template=str(raw.get("template") or ""),
            foundation=bool(raw.get("foundation", False)),
            build_progress=float(raw.get("build_progress", 0.0 if raw.get("foundation") else 1.0)),
        )


@dataclass(frozen=True)
class Me:
    """Your player: id, civ, stockpile, population and phase. ``population`` and
    ``population_limit`` are aliases of ``pop`` and ``pop_limit``."""

    id: int
    civ: str
    resources: dict[str, float]
    pop: int
    pop_limit: int
    phase: str
    team: str | None = None

    @property
    def population(self) -> int:
        """Alias of ``pop``: units that count against the population cap."""
        return self.pop

    @property
    def population_limit(self) -> int:
        """Alias of ``pop_limit``: the current population cap."""
        return self.pop_limit

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Me:
        """Build from the wire ``me`` object; accepts ``player``/``id``, ``res``/``resources``."""
        resources = dict(raw.get("resources") or raw.get("res") or {})
        return cls(
            id=int(raw.get("player") or raw.get("id") or 1),
            civ=str(raw.get("civ") or "rome"),
            resources={str(name): float(amount) for name, amount in resources.items()},
            pop=int(raw.get("pop") or 0),
            pop_limit=int(raw.get("popLimit") or raw.get("pop_limit") or 0),
            phase=str(raw.get("phase") or "village"),
            team=raw.get("team"),
        )


@dataclass(frozen=True)
class PlayerInfo:
    """Another player in the match: who they are and where you stand with each other.

    Stances are one-way in 0 A.D.: ``stance`` is yours toward them (what ``arena.orders.diplomacy``
    sets), ``toward_me`` is theirs toward you. An alliance only holds when both say ``"ally"``
    (``mutual_ally``). ``state`` is ``"active"``, ``"defeated"`` or ``"won"``.
    """

    id: int
    team: str
    name: str
    civ: str = ""
    stance: str = "enemy"
    toward_me: str = "enemy"
    state: str = "active"

    @property
    def mutual_ally(self) -> bool:
        return self.stance == "ally" and self.toward_me == "ally"

    @property
    def is_in(self) -> bool:
        """Still playing (not defeated)."""
        return self.state != "defeated"

    def __getitem__(self, key: str) -> Any:
        """``view.players[3]["team"]`` works as well as ``view.players[3].team``."""
        return getattr(self, key)

    @classmethod
    def from_dict(cls, player_id: int, raw: dict[str, Any], my_stance: str | None = None) -> PlayerInfo:
        return cls(
            id=int(player_id),
            team=str(raw.get("team") or player_id),
            name=str(raw.get("name") or raw.get("team") or f"Player {player_id}"),
            civ=str(raw.get("civ") or ""),
            stance=str(raw.get("stance") or my_stance or "enemy"),
            toward_me=str(raw.get("toward_me") or "enemy"),
            state=str(raw.get("state") or "active"),
        )


def players_from_state(state: dict[str, Any]) -> tuple[PlayerInfo, ...]:
    """The runner's ``players`` roster; without one (older runners), ids from ``diplomacy`` only."""
    diplomacy = {str(k): str(v) for k, v in (state.get("diplomacy") or {}).items()}
    raw = state.get("players")
    found: list[PlayerInfo] = []
    if isinstance(raw, dict):
        for key, entry in raw.items():
            if str(key).isdigit() and isinstance(entry, dict):
                found.append(PlayerInfo.from_dict(int(key), entry, diplomacy.get(str(key))))
    known = {player.id for player in found}
    for key, stance in diplomacy.items():
        if key.isdigit() and int(key) not in known:
            found.append(PlayerInfo(id=int(key), team=key, name=f"Player {key}", stance=stance))
    return tuple(sorted(found, key=lambda player: player.id))


def game_seconds_of(state: dict[str, Any]) -> float:
    """Game time in seconds: ``t`` if present, else ``timeElapsed`` milliseconds."""
    seconds = state.get("t")
    if seconds is None:
        seconds = (state.get("timeElapsed") or 0) / 1000.0
    return float(seconds)


def starts_from_state(raw: Any) -> tuple[tuple[int, float, float], ...]:
    """``{"2": {"x": .., "z": ..}}`` from the runner → ``((2, x, z), ...)``; anything malformed is skipped."""
    found: list[tuple[int, float, float]] = []
    for player, point in (raw or {}).items() if isinstance(raw, dict) else ():
        try:
            found.append((int(player), float(point["x"]), float(point["z"])))
        except (KeyError, TypeError, ValueError):
            continue
    return tuple(sorted(found))


@dataclass(frozen=True)
class View:
    """What a bot sees on a decision tick. Fog is already applied by the runner.

    ``t`` is game seconds (``game_seconds`` is its alias); ``me`` is your player;
    ``diplomacy`` maps player id to ``"ally"``/``"neutral"``/``"enemy"``.
    """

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
    _starts: tuple[tuple[int, float, float], ...] = ()
    _players: tuple[PlayerInfo, ...] = ()
    _logs: list[str] = field(default_factory=list)

    @property
    def game_seconds(self) -> float:
        """Alias of ``t``: seconds of game time since the match started."""
        return self.t

    @classmethod
    def from_state(cls, state: dict[str, Any]) -> View:
        """Parse one SPEC 4.4 team-state dict (what the runner sends each tick)."""
        me = Me.from_dict(state.get("me") or {})
        raw_diplomacy = state.get("diplomacy") or {}
        raw_memory = state.get("memory")
        raw_step = state.get("step")
        return cls(
            me=me,
            t=game_seconds_of(state),
            diplomacy={int(player): str(status) for player, status in raw_diplomacy.items()},
            stats=dict(state.get("stats") or {}),
            memory=raw_memory if isinstance(raw_memory, dict) else {},
            match=state.get("match"),
            step=int(raw_step) if raw_step is not None else None,
            _units=tuple(
                Entity.from_dict(raw, default_owner=me.id) for raw in state.get("units") or []
            ),
            _buildings=tuple(
                Entity.from_dict(raw, default_owner=me.id) for raw in state.get("buildings") or []
            ),
            _enemies=tuple(
                Entity.from_dict(raw)
                for raw in state.get("visible_enemies") or state.get("enemies") or []
            ),
            _resources=tuple(
                Entity.from_dict(raw)
                for raw in state.get("map_resources") or state.get("resources") or []
            ),
            _nodes=tuple(ResourceNode.from_dict(raw) for raw in state.get("nodes") or []),
            _starts=starts_from_state(state.get("starts")),
            _players=players_from_state(state),
        )

    # --- other players and diplomacy ---------------------------------------
    @property
    def players(self) -> dict[int, PlayerInfo]:
        """Every other player by id: ``view.players[3].team == "rome"``, ``.name``, ``.civ``,
        ``.stance`` (yours toward them), ``.toward_me`` (theirs toward you), ``.state``."""
        return {player.id: player for player in self._players}

    def player_id(self, name: str) -> int | None:
        """The id of the player whose team slug or name is ``name`` (any case): ``view.player_id("persia")``."""
        wanted = str(name).strip().lower()
        for player in self._players:
            if wanted in (player.team.lower(), player.name.lower()):
                return player.id
        return None

    def stance_toward_me(self, player_id: int) -> str:
        """How ``player_id`` stands toward you: ``"ally"``, ``"neutral"`` or ``"enemy"`` (one-way)."""
        player = self.players.get(int(player_id))
        return player.toward_me if player else "enemy"

    def allies(self) -> list[int]:
        """Players you have set to ``"ally"`` (they may not have answered: see ``mutual_allies``)."""
        return [player for player, status in sorted(self.diplomacy.items()) if status == "ally"]

    def mutual_allies(self) -> list[int]:
        """Players allied both ways: their units and yours will not fight."""
        return [player.id for player in self._players if player.mutual_ally and player.is_in]

    def allies_mutual(self) -> list[int]:
        """Alias of ``mutual_allies``."""
        return self.mutual_allies()

    def units(self, cls: str | None = None) -> list[Entity]:
        """Your units, optionally only those matching ``Entity.has_class(cls)``."""
        return [unit for unit in self._units if cls is None or unit.has_class(cls)]

    def buildings(self, cls: str | None = None) -> list[Entity]:
        """Your buildings, optionally only those matching ``Entity.has_class(cls)``."""
        return [building for building in self._buildings if cls is None or building.has_class(cls)]

    def capital(self) -> Entity | None:
        """Your first finished civic centre (else a civic centre foundation), or ``None``."""
        for kind in CAPITAL_KINDS:
            found = self.buildings(kind)
            finished = [building for building in found if building.is_complete]
            if finished or found:
                return (finished or found)[0]
        return None

    def idle_workers(self) -> list[Entity]:
        """Your workers with no current order."""
        return [worker for worker in self.units("worker") if worker.idle]

    def starts(self) -> dict[int, tuple[float, float]]:
        """Every player's start position, ``{player_id: (x, z)}``: public map facts, fog or not.

        The start is the player's first civic centre, so an enemy's capital is there until they move.
        """
        return {player: (x, z) for player, x, z in self._starts}

    def my_start(self) -> tuple[float, float] | None:
        """Your own start position ``(x, z)``, or ``None`` if the runner sent none."""
        return self.starts().get(self.me.id)

    def enemy_starts(self) -> list[tuple[float, float]]:
        """Start positions of the players you are at war with, nearest to your start first.

        Scout or attack-move there when ``enemies()`` is empty: their civic centre began there.
        """
        enemies = [player for player, status in self.diplomacy.items() if status == "enemy"]
        found = [self.starts()[player] for player in enemies if player in self.starts()]
        home = self.my_start()
        if home is not None:
            found.sort(key=lambda point: distance_squared_xz(point, home))
        return found

    def enemies(self, cls: str | None = None) -> list[Entity]:
        """Other players' entities your team can see (or last saw, when ``fogged``), except those
        of players you have set to ``"ally"``: they are not targets while you call them friends."""
        friends = set(self.allies())
        return [
            enemy for enemy in self._enemies
            if (cls is None or enemy.has_class(cls)) and enemy.owner not in friends
        ]

    def resources_near(self, kind: str, point: Any, radius: float) -> list[Entity | ResourceNode]:
        """Resources of ``kind`` within ``radius`` of ``point``. Prefer ``in_radius``.

        Answers from map-resource entities when the state has them; the runner sends
        fogged ``nodes`` instead, and then this returns explored nodes, nearest first.
        """
        center = point_xz(point)
        radius_squared = float(radius) * float(radius)
        if not self._resources and self._nodes:
            near_nodes = [
                node
                for node in nodes_of_kind(self._nodes, kind)
                if distance_squared_xz((node.x, node.z), center) <= radius_squared
            ]
            return sorted(near_nodes, key=lambda node: distance_squared_xz((node.x, node.z), center))
        return [
            resource
            for resource in self._resources
            if (not kind or resource.has_class(kind) or resource.kind == kind)
            and distance_squared_xz((resource.x, resource.z), center) <= radius_squared
        ]

    def nodes(self, kind: str | None = None) -> list[ResourceNode]:
        """Explored, not-known-depleted resource nodes. Kinds: wood/tree, food, berry,
        fish, game, stone/rock, metal; ``None`` for all."""
        return nodes_of_kind(self._nodes, kind)

    def nearest(self, kind: str | None, point: Any) -> ResourceNode | None:
        """Closest live node of ``kind`` to ``point`` (an entity, ``(x, z)`` or ``{"x", "z"}``)."""
        return nearest_node(self._nodes, kind, point)

    def in_radius(self, kind: str | None, point: Any, radius: float) -> list[ResourceNode]:
        """Live nodes of ``kind`` within ``radius`` of ``point``, nearest first."""
        return nodes_in_radius(self._nodes, kind, point, radius)

    def richest(
        self, kind: str | None, point: Any | None = None, radius: float | None = None
    ) -> ResourceNode | None:
        """Node with the most known amount left, optionally within ``radius`` of ``point``."""
        return richest_node(self._nodes, kind, point, radius)

    def log(self, msg: str) -> None:
        """Add one line to your team feed. At most 8 lines per tick, 200 chars each."""
        if len(self._logs) >= LOG_MAX_PER_TICK:
            return
        text = clean_log_line(msg)
        if text:
            self._logs.append(text)

    def owned_ids(self) -> set[int]:
        """Ids of every unit and building you own; the only ids orders may command."""
        return {entity.id for entity in self._units} | {entity.id for entity in self._buildings}

    def visible_enemy_ids(self) -> set[int]:
        """Ids of enemies in sight right now; the only legal ``attack`` targets."""
        return {enemy.id for enemy in self._enemies if not enemy.fogged}


def entity_ids(units: Entity | int | Iterable[Entity | int] | None) -> list[int]:
    """Ids from one entity or id, an iterable of them, or ``None`` (empty)."""
    if units is None:
        return []
    items: Sequence[Entity | int] = (units,) if isinstance(units, (Entity, int)) else list(units)
    return [int(item if isinstance(item, int) else item.id) for item in items]
