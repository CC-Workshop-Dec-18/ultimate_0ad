"""Frozen dataclass contracts for team state, orders, and events (SPEC section 4).

A dataclass is the contract between steps: named fields, frozen=True. Updates are
pure functions — last state in, next state out. Settings are an argument.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Literal, Mapping, Union

from arena.codec import from_jsonable, json_schema, to_jsonable
from arena.constants import (
    ALLOWED_COMMANDS,
    DIPLOMACY_STANCES,
    EVENT_KINDS,
    MAX_ENTITIES_PER_ORDER,
    MAX_ORDERS_PER_TICK,
    MAX_PLAYERS_PER_MATCH,
    UNIT_STANCES,
)

EventKind = Literal["runner", "bot", "game", "diplomacy", "github", "linear", "admin"]
DiplomacyStance = Literal["ally", "neutral", "enemy"]
UnitStance = Literal["aggressive", "defensive", "standground", "passive"]
CommandType = Literal[
    "walk",
    "attack-walk",
    "attack",
    "gather",
    "train",
    "construct",
    "stance",
    "formation",
    "diplomacy",
    "tribute",
    "stop",
    "garrison",
    "ungarrison",
]


@dataclass(frozen=True)
class OrderPolicy:
    """Caps the runner applies to a bot's orders (SPEC 4.3)."""

    max_orders_per_tick: int = MAX_ORDERS_PER_TICK
    max_entities_per_order: int = MAX_ENTITIES_PER_ORDER
    allowed_commands: frozenset[str] = ALLOWED_COMMANDS


@dataclass(frozen=True)
class MatchPolicy:
    """Player-count rule. The 8-player cap lives here, not in the runner loop."""

    max_players_per_match: int = MAX_PLAYERS_PER_MATCH
    min_teams: int = 1


DEFAULT_ORDER_POLICY = OrderPolicy()
DEFAULT_MATCH_POLICY = MatchPolicy()


@dataclass(frozen=True)
class Resources:
    food: float = 0.0
    wood: float = 0.0
    stone: float = 0.0
    metal: float = 0.0


@dataclass(frozen=True)
class Me:
    player: int
    team: str
    civ: str
    res: Resources
    pop: int
    popLimit: int
    phase: str


@dataclass(frozen=True)
class Unit:
    id: int
    kind: str
    x: float
    z: float
    cls: tuple[str, ...] = ()
    hp: float = 1.0
    idle: bool | None = None


@dataclass(frozen=True)
class Building:
    id: int
    kind: str
    x: float
    z: float
    hp: float = 1.0
    cls: tuple[str, ...] = ()


@dataclass(frozen=True)
class VisibleEnemy:
    id: int
    owner: int
    kind: str
    x: float
    z: float
    fogged: bool = False
    cls: tuple[str, ...] = ()
    hp: float | None = None


@dataclass(frozen=True)
class FeedItem:
    t: float
    kind: str
    text: str


@dataclass(frozen=True)
class TeamState:
    """Team view for GET /api/state and the WebSocket snap payload (SPEC 4.4).

    Fog is applied before this object leaves the server.
    """

    match: str
    t: float
    step: int
    me: Me
    diplomacy: dict[str, DiplomacyStance]
    units: tuple[Unit, ...] = ()
    buildings: tuple[Building, ...] = ()
    visible_enemies: tuple[VisibleEnemy, ...] = ()
    stats: dict[str, int | float] = field(default_factory=dict)
    feed: tuple[FeedItem, ...] = ()


@dataclass(frozen=True)
class Event:
    """One row in the events table (SPEC 4.5)."""

    match: str
    t_game: float
    t_wall: float
    kind: EventKind
    text: str
    id: int | None = None
    team: str | None = None
    data_json: dict[str, Any] | None = None


@dataclass(frozen=True)
class WalkOrder:
    x: float
    z: float
    type: Literal["walk"] = "walk"
    entities: tuple[int, ...] = ()
    queued: bool = False


@dataclass(frozen=True)
class AttackWalkOrder:
    x: float
    z: float
    type: Literal["attack-walk"] = "attack-walk"
    entities: tuple[int, ...] = ()
    targetClasses: dict[str, tuple[str, ...]] | None = None
    queued: bool = False
    allowCapture: bool = False


@dataclass(frozen=True)
class AttackOrder:
    target: int
    type: Literal["attack"] = "attack"
    entities: tuple[int, ...] = ()
    queued: bool = False


@dataclass(frozen=True)
class GatherOrder:
    target: int
    type: Literal["gather"] = "gather"
    entities: tuple[int, ...] = ()
    queued: bool = False


@dataclass(frozen=True)
class TrainOrder:
    type: Literal["train"] = "train"
    entities: tuple[int, ...] = ()
    unit_kind: str | None = None
    template: str | None = None
    count: int = 1


@dataclass(frozen=True)
class ConstructOrder:
    structure_kind: str
    x: float
    z: float
    type: Literal["construct"] = "construct"
    entities: tuple[int, ...] = ()
    template: str | None = None
    angle: float = 0.0


@dataclass(frozen=True)
class StanceOrder:
    stance: UnitStance
    type: Literal["stance"] = "stance"
    entities: tuple[int, ...] = ()


@dataclass(frozen=True)
class FormationOrder:
    name: str
    type: Literal["formation"] = "formation"
    entities: tuple[int, ...] = ()


@dataclass(frozen=True)
class DiplomacyOrder:
    player_id: int
    stance: DiplomacyStance
    type: Literal["diplomacy"] = "diplomacy"
    entities: tuple[int, ...] = ()


@dataclass(frozen=True)
class TributeOrder:
    player_id: int
    amounts: dict[str, float]
    type: Literal["tribute"] = "tribute"
    entities: tuple[int, ...] = ()


@dataclass(frozen=True)
class StopOrder:
    type: Literal["stop"] = "stop"
    entities: tuple[int, ...] = ()


@dataclass(frozen=True)
class GarrisonOrder:
    target: int
    type: Literal["garrison"] = "garrison"
    entities: tuple[int, ...] = ()


@dataclass(frozen=True)
class UngarrisonOrder:
    type: Literal["ungarrison"] = "ungarrison"
    entities: tuple[int, ...] = ()


Order = Union[
    WalkOrder,
    AttackWalkOrder,
    AttackOrder,
    GatherOrder,
    TrainOrder,
    ConstructOrder,
    StanceOrder,
    FormationOrder,
    DiplomacyOrder,
    TributeOrder,
    StopOrder,
    GarrisonOrder,
    UngarrisonOrder,
]

ORDER_BY_TYPE: dict[str, type[Order]] = {
    "walk": WalkOrder,
    "attack-walk": AttackWalkOrder,
    "attack": AttackOrder,
    "gather": GatherOrder,
    "train": TrainOrder,
    "construct": ConstructOrder,
    "stance": StanceOrder,
    "formation": FormationOrder,
    "diplomacy": DiplomacyOrder,
    "tribute": TributeOrder,
    "stop": StopOrder,
    "garrison": GarrisonOrder,
    "ungarrison": UngarrisonOrder,
}


@dataclass(frozen=True)
class MatchTeam:
    slug: str
    name: str
    civ: str
    player_id: int
    color: str
    key: str | None = None
    repo_url: str | None = None
    linear_team_key: str | None = None


@dataclass(frozen=True)
class MatchConfig:
    """Loaded from match/*.json. Player cap is applied by parsed_match_config."""

    id: str
    map: str
    teams: tuple[MatchTeam, ...]
    size: int = 2
    seed: int = 1
    speed: float = 1.0
    decision_interval_steps: int = 5
    spectator_key: str | None = None
    teams_locked: bool = False
    ceasefire_seconds: int = 0
    starting_resources: Resources | None = None


SCHEMA_TYPES: dict[str, Any] = {
    "team_state": TeamState,
    "event": Event,
    "unit": Unit,
    "building": Building,
    "visible_enemy": VisibleEnemy,
    "resources": Resources,
    "match_config": MatchConfig,
}


def is_diplomacy_stance(value: str) -> bool:
    return value in DIPLOMACY_STANCES


def is_event_kind(value: str) -> bool:
    return value in EVENT_KINDS


def is_unit_stance(value: str) -> bool:
    return value in UNIT_STANCES


def is_command_allow_listed(command: str, policy: OrderPolicy = DEFAULT_ORDER_POLICY) -> bool:
    return command in policy.allowed_commands


def is_over_order_cap(order_count: int, policy: OrderPolicy = DEFAULT_ORDER_POLICY) -> bool:
    return order_count > policy.max_orders_per_tick


def is_over_entity_cap(entity_count: int, policy: OrderPolicy = DEFAULT_ORDER_POLICY) -> bool:
    return entity_count > policy.max_entities_per_order


def is_over_player_cap(team_count: int, policy: MatchPolicy = DEFAULT_MATCH_POLICY) -> bool:
    return team_count > policy.max_players_per_match


def is_entity_owned(entity_id: int, owned_entity_ids: set[int]) -> bool:
    return entity_id in owned_entity_ids


def is_attack_target_visible(target_id: int, visible_enemy_ids: set[int]) -> bool:
    return target_id in visible_enemy_ids


def with_feed_item(previous: TeamState, item: FeedItem) -> TeamState:
    """Last team state in, same state with one more feed line out."""
    return replace(previous, feed=previous.feed + (item,))


def parsed_team_state(data: Mapping[str, Any]) -> TeamState:
    state = from_jsonable(TeamState, data)
    for stance in state.diplomacy.values():
        if not is_diplomacy_stance(stance):
            raise ValueError(f"invalid diplomacy stance {stance!r}")
    return state


def parsed_event(data: Mapping[str, Any]) -> Event:
    event = from_jsonable(Event, data)
    if not is_event_kind(event.kind):
        raise ValueError(f"invalid event kind {event.kind!r}")
    return event


def parsed_match_config(
    data: Mapping[str, Any], policy: MatchPolicy = DEFAULT_MATCH_POLICY
) -> MatchConfig:
    cfg = from_jsonable(MatchConfig, data)
    if len(cfg.teams) < policy.min_teams:
        raise ValueError("a match needs at least one team")
    if is_over_player_cap(len(cfg.teams), policy):
        raise ValueError(
            f"at most {policy.max_players_per_match} players per match (0 A.D. engine cap)"
        )
    slugs = [team.slug for team in cfg.teams]
    if len(slugs) != len(set(slugs)):
        raise ValueError("team slugs must be unique")
    return cfg


def parsed_order(data: Mapping[str, Any] | Order, policy: OrderPolicy = DEFAULT_ORDER_POLICY) -> Order:
    if dataclasses_is_order(data):
        order = data  # type: ignore[assignment]
    else:
        if not isinstance(data, Mapping):
            raise TypeError("order must be a mapping or Order dataclass")
        cmd = data.get("type")
        if not isinstance(cmd, str) or not is_command_allow_listed(cmd, policy):
            raise ValueError(f"command {cmd!r} is not allow-listed")
        cls = ORDER_BY_TYPE[cmd]
        payload = dict(data)
        if "entities" in payload and isinstance(payload["entities"], list):
            payload["entities"] = tuple(payload["entities"])
        if cmd == "attack-walk" and isinstance(payload.get("targetClasses"), dict):
            payload["targetClasses"] = {
                k: tuple(v) if isinstance(v, list) else v
                for k, v in payload["targetClasses"].items()
            }
        order = from_jsonable(cls, payload)
    entities = getattr(order, "entities", ()) or ()
    if is_over_entity_cap(len(entities), policy):
        raise ValueError(f"at most {policy.max_entities_per_order} entity ids per order")
    stance = getattr(order, "stance", None)
    if isinstance(order, StanceOrder) and not is_unit_stance(stance):
        raise ValueError(f"invalid unit stance {stance!r}")
    if isinstance(order, DiplomacyOrder) and not is_diplomacy_stance(order.stance):
        raise ValueError(f"invalid diplomacy stance {order.stance!r}")
    return order


def dataclasses_is_order(value: object) -> bool:
    return isinstance(value, tuple(ORDER_BY_TYPE.values()))


def team_state_to_json(state: TeamState) -> dict[str, Any]:
    return to_jsonable(state)


def event_to_json(event: Event) -> dict[str, Any]:
    return to_jsonable(event)


def match_config_to_json(cfg: MatchConfig) -> dict[str, Any]:
    return to_jsonable(cfg)


def order_schema() -> dict[str, Any]:
    defs: dict[str, Any] = {}
    refs: list[dict[str, str]] = []
    for cls in ORDER_BY_TYPE.values():
        piece = json_schema(cls, title=cls.__name__)
        defs.update(piece.get("$defs") or {})
        refs.append({"$ref": f"#/$defs/{cls.__name__}"})
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "Order",
        "oneOf": refs,
        "$defs": defs,
    }


def _schema_builder(cls: type) -> Any:
    return lambda: json_schema(cls, title=cls.__name__)


SCHEMA_BUILDERS: dict[str, Any] = {
    **{name: _schema_builder(cls) for name, cls in SCHEMA_TYPES.items()},
    "order": order_schema,
}
