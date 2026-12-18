"""Fog of war: one batched /evaluate query and last-seen building state.

Runner-only. Bots and HTTP clients must never call `/evaluate`. Core
helpers are frozen dataclasses and pure functions (previous state in,
next state out). The WS2 hook names (`query_visibility`, `team_state`,
`spectator_state`) are the I/O adapter: they hold one `FogState` because
the match loop does not thread last-seen across ticks.

Engine fact (SPEC §1): `GetLosVisibility(ent, player)` returns
`"visible"`, `"fogged"` or `"hidden"`. Hidden is omitted from the map —
absence means hidden.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Callable, Iterable, Literal, Mapping, Sequence

VISIBLE: Literal["visible"] = "visible"
FOGGED: Literal["fogged"] = "fogged"
HIDDEN: Literal["hidden"] = "hidden"

Los = Literal["visible", "fogged"]
VisibilityMap = dict[int, dict[int, Los]]
EvaluateFn = Callable[[str], Any]


class FogQueryError(RuntimeError):
    """Raised when the batched visibility /evaluate returns nothing usable."""


@dataclass(frozen=True)
class SeenRecord:
    """Last-seen snapshot of an entity, stored per observing player."""

    entity_id: int
    owner: int
    template: str
    x: float
    z: float
    hp: float | None
    is_building: bool


def _proxy_seen(
    seen: Mapping[int, Mapping[int, SeenRecord]] | None,
) -> Mapping[int, Mapping[int, SeenRecord]]:
    if not seen:
        return MappingProxyType({})
    return MappingProxyType(
        {
            int(obs): MappingProxyType({int(entity_id): record for entity_id, record in recs.items()})
            for obs, recs in seen.items()
        }
    )


def _proxy_vis(
    vis: Mapping[int, Mapping[int, Los]] | None,
) -> Mapping[int, Mapping[int, Los]]:
    if not vis:
        return MappingProxyType({})
    return MappingProxyType(
        {
            int(p): MappingProxyType({int(e): s for e, s in entities.items() if s in (VISIBLE, FOGGED)})
            for p, entities in vis.items()
        }
    )


@dataclass(frozen=True)
class FogState:
    """Last-seen records plus the last full vis map.

    Tick helpers take this in and return a new instance. Do not mutate
    `seen` / `last_vis`; they are mapping proxies.
    """

    seen: Mapping[int, Mapping[int, SeenRecord]] = field(default_factory=dict)
    last_vis: Mapping[int, Mapping[int, Los]] = field(default_factory=dict)
    match_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "seen", _proxy_seen(self.seen))
        object.__setattr__(self, "last_vis", _proxy_vis(self.last_vis))

    def record_of(self, observer: int, entity_id: int) -> SeenRecord | None:
        return self.seen.get(int(observer), {}).get(int(entity_id))


@dataclass(frozen=True)
class FoggedTeamView:
    """SPEC 4.4 JSON plus the next fog state."""

    payload: dict[str, Any]
    fog: FogState


def with_seen(previous: FogState, observer: int, record: SeenRecord) -> FogState:
    """Return previous fog with one last-seen record replaced."""
    seen = {obs: dict(recs) for obs, recs in previous.seen.items()}
    bucket = dict(seen.get(int(observer), {}))
    bucket[int(record.entity_id)] = record
    seen[int(observer)] = bucket
    return FogState(seen=seen, last_vis=previous.last_vis, match_id=previous.match_id)


def without_missing(previous: FogState, observer: int, live_ids: Iterable[int]) -> FogState:
    """Drop last-seen records whose entity is gone from the snapshot."""
    keep = {int(i) for i in live_ids}
    recs = {entity_id: record for entity_id, record in previous.seen.get(int(observer), {}).items() if entity_id in keep}
    seen = {obs: dict(r) for obs, r in previous.seen.items()}
    seen[int(observer)] = recs
    return FogState(seen=seen, last_vis=previous.last_vis, match_id=previous.match_id)


def with_last_vis(previous: FogState, vis: Mapping[int, Mapping[int, Los]]) -> FogState:
    return FogState(seen=previous.seen, last_vis=vis, match_id=previous.match_id)


def bound_to_match(previous: FogState, match_id: str | None) -> FogState:
    if previous.match_id == match_id:
        return previous
    return FogState(match_id=match_id)


def visibility_iife(player_ids: Sequence[int]) -> str:
    """Batched IIFE: `{player: {entity: "visible"|"fogged"}}`.

    Wrap every `/evaluate` body in an IIFE (SPEC §1). Use `var`, not
    `let` — a second `let` in the shared global scope fails silently.
    Player ids are JSON-encoded ints, never interpolated as raw JS.
    """
    ids = [int(p) for p in player_ids]
    if any(p < 0 for p in ids):
        raise ValueError("player ids must be non-negative")
    arr = json.dumps(ids, separators=(",", ":"))
    return (
        "(function(){"
        "var rm=Engine.QueryInterface(SYSTEM_ENTITY,IID_RangeManager);"
        f"var players={arr};"
        "var o={};"
        "for(var i=0;i<players.length;i++){"
        "var p=players[i];o[p]={};"
        "for(var j=0;j<players.length;j++){"
        "var q=players[j];if(q===p)continue;"
        "var ents=rm.GetEntitiesByPlayer(q);"
        "for(var k=0;k<ents.length;k++){"
        "var e=ents[k];"
        "var v=rm.GetLosVisibility(e,p);"
        "if(v==='visible'||v==='fogged')o[p][e]=v;"
        "}}"
        "}"
        "return o;"
        "})()"
    )


def normalize_visibility(
    raw: Any,
    player_ids: Sequence[int] | None = None,
) -> VisibilityMap:
    """Coerce an /evaluate result into `{player: {entity: visible|fogged}}`.

    Drops `hidden` and any other value. Missing players become `{}`.
    """
    players = [int(p) for p in player_ids] if player_ids is not None else []
    out: VisibilityMap = {p: {} for p in players}
    if raw is None:
        return out
    if not isinstance(raw, Mapping):
        raise FogQueryError(f"visibility result is not an object: {type(raw)!r}")
    for p_key, entities in raw.items():
        try:
            player = int(p_key)
        except (TypeError, ValueError):
            continue
        bucket: dict[int, Los] = out.setdefault(player, {})
        if not isinstance(entities, Mapping):
            continue
        for e_key, status in entities.items():
            try:
                entity_id = int(e_key)
            except (TypeError, ValueError):
                continue
            if status == VISIBLE or status == FOGGED:
                bucket[entity_id] = status
    return out


def _as_evaluate(source: Any) -> EvaluateFn:
    """Accept a runner GameEngine (`.evaluate`) or a bare callable."""
    if source is None:
        raise FogQueryError("/evaluate callable is missing")
    method = getattr(source, "evaluate", None)
    if callable(method):
        return method
    if callable(source):
        return source
    raise FogQueryError("/evaluate callable is missing")


def visibility_from_evaluate(evaluate: Any, player_ids: Sequence[int]) -> VisibilityMap:
    """Pure given `evaluate`'s result: one batched `/evaluate`, no stored state."""
    fn = _as_evaluate(evaluate)
    raw = fn(visibility_iife(player_ids))
    if raw is None:
        raise FogQueryError("visibility /evaluate returned None (wrap scripts in an IIFE)")
    return normalize_visibility(raw, player_ids)


def query_visibility(evaluate: Any, player_ids: Sequence[int]) -> VisibilityMap:
    """WS2 hook: `fog.query_visibility(game, player_ids)`.

    Stores the vis map on the hook session so `team_state` can apply
    sharedLos from the full per-player result.
    """
    visibility = visibility_from_evaluate(evaluate, player_ids)
    _set_hook(with_last_vis(_hook_fog(), visibility))
    return visibility


def _flag_list(player: Mapping[str, Any], key: str) -> Sequence[Any]:
    value = player.get(key) or []
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return value
    return []


def is_mutual_ally(player: Mapping[str, Any], other_id: int) -> bool:
    allies = _flag_list(player, "isMutualAlly")
    if other_id < len(allies) and allies[other_id]:
        return True
    if "isMutualAlly" not in player:
        allies = _flag_list(player, "isAlly")
        return bool(other_id < len(allies) and allies[other_id])
    return False


def shares_los(
    observer: Mapping[str, Any],
    other: Mapping[str, Any],
    other_id: int,
) -> bool:
    """Allied shared vision only when the engine reports sharedLos on both."""
    if not observer.get("sharedLos") or not other.get("sharedLos"):
        return False
    return is_mutual_ally(observer, other_id)


def apply_shared_los(
    vis: Mapping[int, Mapping[int, Los]],
    *,
    player_ids: Sequence[int],
    players: Mapping[int, Mapping[str, Any]],
    entities: Mapping[Any, Mapping[str, Any]],
) -> VisibilityMap:
    """Union what mutual allies see when both have `sharedLos`.

    The batched IIFE skips each player's own entities. Shared-LOS allies
    still see each other's units, so those ids are marked visible here.
    Direct allies only — alliance is not treated as transitive.
    """
    ids = [int(player_id) for player_id in player_ids]
    out: VisibilityMap = {player_id: dict(vis.get(player_id, {})) for player_id in ids}

    owned: dict[int, list[int]] = {player_id: [] for player_id in ids}
    for raw_id, entity in entities.items():
        try:
            entity_id = int(raw_id)
            owner = int(entity["owner"])
        except (KeyError, TypeError, ValueError):
            continue
        if owner in owned:
            owned[owner].append(entity_id)

    def prefer(current: Los | None, incoming: Los) -> Los:
        if current == VISIBLE or incoming == VISIBLE:
            return VISIBLE
        return FOGGED

    for player_id in ids:
        observer = players.get(player_id, {})
        for q in ids:
            if player_id == q:
                continue
            other = players.get(q, {})
            if not shares_los(observer, other, q):
                continue
            for entity_id, status in vis.get(q, {}).items():
                out[player_id][int(entity_id)] = prefer(out[player_id].get(int(entity_id)), status)
            for entity_id in owned.get(q, ()):
                out[player_id][entity_id] = VISIBLE
    return out


def los_of(
    vis: Mapping[int, Mapping[int, Los]],
    observer: int,
    entity_id: int,
) -> Los | None:
    """Return visible/fogged, or None if hidden (absent)."""
    status = vis.get(int(observer), {}).get(int(entity_id))
    if status == VISIBLE or status == FOGGED:
        return status
    return None


def entity_position(entity: Mapping[str, Any]) -> tuple[float, float] | None:
    position = entity.get("position")
    if not isinstance(position, (list, tuple)) or len(position) < 2:
        return None
    try:
        return float(position[0]), float(position[1])
    except (TypeError, ValueError):
        return None


def entity_hp(entity: Mapping[str, Any]) -> float | None:
    if "hp" in entity and entity["hp"] is not None:
        try:
            return float(entity["hp"])
        except (TypeError, ValueError):
            return None
    hit = entity.get("hitpoints")
    mx = entity.get("maxHitpoints")
    try:
        if hit is not None and mx not in (None, 0):
            return float(hit) / float(mx)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    return None


def remember_visible_entities(
    previous: FogState,
    *,
    observer: int,
    vis: Mapping[int, Mapping[int, Los]],
    entities: Mapping[Any, Mapping[str, Any]],
    is_building: Callable[[Mapping[str, Any], str], bool],
) -> FogState:
    """Next fog with last-seen data for own entities and currently visible others."""
    state = previous
    revealed = vis.get(int(observer), {})
    for raw_id, entity in entities.items():
        try:
            entity_id = int(raw_id)
            owner = int(entity["owner"])
        except (KeyError, TypeError, ValueError):
            continue
        own = owner == int(observer)
        if not own and revealed.get(entity_id) != VISIBLE:
            continue
        position = entity_position(entity)
        if position is None:
            continue
        template = str(entity.get("template") or "")
        state = with_seen(
            state,
            observer,
            SeenRecord(
                entity_id=entity_id,
                owner=owner,
                template=template,
                x=position[0],
                z=position[1],
                hp=entity_hp(entity),
                is_building=is_building(entity, template),
            ),
        )
    return state


def prune_missing(
    previous: FogState,
    observer: int,
    entities: Mapping[Any, Mapping[str, Any]],
) -> FogState:
    live: set[int] = set()
    for raw_id in entities:
        try:
            live.add(int(raw_id))
        except (TypeError, ValueError):
            continue
    return without_missing(previous, observer, live)


def assert_no_hidden_leaks(
    payload: Mapping[str, Any],
    *,
    observer: int,
    vis: Mapping[int, Mapping[int, Los]],
    spectator: bool = False,
) -> None:
    """Invariant: a team payload never contains an enemy marked hidden.

    Spectator payloads skip this check (they are omniscient by contract).
    """
    if spectator or payload.get("spectator"):
        return
    allowed = vis.get(int(observer), {})
    leaked: list[int] = []

    def check(entry: Mapping[str, Any], *, own: bool) -> None:
        try:
            entity_id = int(entry["id"])
            owner = int(entry["owner"]) if "owner" in entry else int(observer)
        except (KeyError, TypeError, ValueError):
            return
        if own or owner == int(observer):
            return
        status = allowed.get(entity_id)
        if status not in (VISIBLE, FOGGED):
            leaked.append(entity_id)
        if entry.get("hidden") is True or entry.get("los") == HIDDEN:
            leaked.append(entity_id)

    for u in payload.get("units") or ():
        if isinstance(u, Mapping):
            check(u, own=True)
    for building in payload.get("buildings") or ():
        if isinstance(building, Mapping):
            check(building, own=True)
    for e in payload.get("visible_enemies") or ():
        if isinstance(e, Mapping):
            check(e, own=False)

    if leaked:
        raise AssertionError(
            f"hidden enemy entities leaked to player {observer}: {sorted(set(leaked))}"
        )


# --- WS2 hook session: the only stored FogState (loop does not thread it) ---

_HOOK = FogState()


def _hook_fog() -> FogState:
    return _HOOK


def _set_hook(next_state: FogState) -> None:
    global _HOOK
    _HOOK = next_state


def reset_fog() -> None:
    """Replace the WS2 hook session with an empty FogState."""
    _set_hook(FogState())


def _players_from_raw(raw: Mapping[str, Any]) -> dict[int, dict[str, Any]]:
    players = raw.get("players") or []
    if isinstance(players, Mapping):
        out: dict[int, dict[str, Any]] = {}
        for k, v in players.items():
            try:
                out[int(k)] = dict(v)
            except (TypeError, ValueError):
                continue
        return out
    return {i: dict(p) for i, p in enumerate(players) if isinstance(p, Mapping)}


def _player_ids(config: Any, raw: Mapping[str, Any]) -> list[int]:
    teams = getattr(config, "teams", None)
    if teams:
        return [int(t.player_id) for t in teams]
    return [p for p in _players_from_raw(raw) if p != 0]


def coerce_vis(
    vis: Mapping[Any, Any] | None,
    observer: int,
    player_ids: Sequence[int],
    previous: FogState,
) -> VisibilityMap:
    """Build a full vis map from a WS2 per-player slice or a nested map."""
    if vis is None:
        if previous.last_vis:
            return {p: dict(previous.last_vis.get(p, {})) for p in player_ids}
        return {int(p): {} for p in player_ids}
    if vis and all(isinstance(v, Mapping) for v in vis.values()):
        return normalize_visibility(vis, player_ids)
    wrapped = {int(observer): dict(vis)}
    full = normalize_visibility(wrapped, player_ids)
    for p, entities in previous.last_vis.items():
        if p != int(observer):
            full.setdefault(int(p), dict(entities))
    return full


def _meta_for(config: Any, player_id: int) -> Any:
    from runner.teamstate import TeamMeta

    teams = getattr(config, "teams", None) or ()
    for team in teams:
        if int(getattr(team, "player_id", -1)) == int(player_id):
            return TeamMeta(
                player=int(player_id),
                slug=str(getattr(team, "slug", player_id)),
                civ=str(getattr(team, "civ", "")),
                name=str(getattr(team, "name", "")),
            )
    return TeamMeta(player=int(player_id), slug=str(player_id), civ="")


# Every player's start (its first civic centre), per match: public map facts, given to every team so
# scouting can never miss (the maps are symmetric). Kept from the first tick each player has a CC.
_STARTS: dict[str, dict[int, tuple[float, float]]] = {}
MAX_REMEMBERED_MATCHES = 16


def start_positions(entities: Mapping[Any, Mapping[str, Any]], player_ids: Sequence[int]) -> dict[int, tuple[float, float]]:
    """Each player's civic centre with the lowest entity id (its starting one), as (x, z). Pure."""
    found: dict[int, tuple[int, tuple[float, float]]] = {}
    for raw_id, entity in entities.items():
        template = str(entity.get("template") or "").lower()
        if "civil_centre" not in template and "civic_centre" not in template or template.startswith("foundation"):
            continue
        try:
            owner, entity_id = int(entity.get("owner", -1)), int(raw_id)
        except (TypeError, ValueError):
            continue
        position = entity_position(entity)
        if owner in player_ids and position is not None and (owner not in found or entity_id < found[owner][0]):
            found[owner] = (entity_id, (round(float(position[0]), 1), round(float(position[1]), 1)))
    return {owner: position for owner, (_, position) in found.items()}


def remembered_starts(match_id: str, entities: Mapping[Any, Mapping[str, Any]], player_ids: Sequence[int]) -> dict[int, tuple[float, float]]:
    known = _STARTS.get(match_id)
    if known is None:
        if len(_STARTS) >= MAX_REMEMBERED_MATCHES:
            _STARTS.clear()
        known = _STARTS[match_id] = {}
    if any(player not in known for player in player_ids):
        for player, position in start_positions(entities, player_ids).items():
            known.setdefault(player, position)
    return known


def team_state(
    raw: Mapping[str, Any],
    player_id: int,
    config: Any,
    vis: Mapping[Any, Any] | None = None,
) -> dict[str, Any]:
    """WS2 hook: `fog.team_state(raw, player_id, config, vis)`."""
    from runner.teamstate import build_team_state

    fog = bound_to_match(_hook_fog(), str(getattr(config, "id", None)))
    player_ids = _player_ids(config, raw)
    vis_map = coerce_vis(vis, int(player_id), player_ids, fog)
    vis_map = apply_shared_los(
        vis_map,
        player_ids=player_ids,
        players=_players_from_raw(raw),
        entities=raw.get("entities") or {},
    )
    t_ms = raw.get("timeElapsed") or 0
    tick = build_team_state(
        match=str(getattr(config, "id", "A")),
        t=float(t_ms) / 1000.0,
        step=int(raw.get("step") or 0),
        observer=int(player_id),
        entities=raw.get("entities") or {},
        players=raw.get("players") or {},
        vis=vis_map,
        fog=fog,
        meta=_meta_for(config, int(player_id)),
        stats=None,
        feed=None,
        roster={int(p): _meta_for(config, int(p)) for p in player_ids},
    )
    _set_hook(with_last_vis(tick.fog, vis_map))
    starts = remembered_starts(str(getattr(config, "id", "A")), raw.get("entities") or {}, [int(p) for p in player_ids])
    return {**tick.payload, "starts": {str(player): {"x": x, "z": z} for player, (x, z) in sorted(starts.items())}}


def spectator_state(raw: Mapping[str, Any], config: Any) -> dict[str, Any]:
    """WS2 hook: `fog.spectator_state(raw, config)`. Omniscient; no fog."""
    from runner.teamstate import TeamMeta, build_spectator_state

    _set_hook(bound_to_match(_hook_fog(), str(getattr(config, "id", None))))
    metas = {}
    for team in getattr(config, "teams", None) or ():
        player_id = int(team.player_id)
        metas[player_id] = TeamMeta(
            player=player_id,
            slug=str(team.slug),
            civ=str(team.civ),
            name=str(getattr(team, "name", "")),
        )
    t_ms = raw.get("timeElapsed") or 0
    payload = build_spectator_state(
        match=str(getattr(config, "id", "A")),
        t=float(t_ms) / 1000.0,
        step=int(raw.get("step") or 0),
        entities=raw.get("entities") or {},
        players=raw.get("players") or {},
        metas=metas,
    )
    if "mapSize" in raw:
        payload["mapSize"] = raw["mapSize"]
    return payload


def published_visibility(
    visibility_by_player: Mapping[int, Mapping[int, Los]],
    raw: Mapping[str, Any],
    player_ids: Sequence[int],
) -> dict[str, dict[str, Los]]:
    """The per-team fog the web needs to build team views: `{observer: {entity id: visible|fogged}}`.

    Same engine LOS the bots get, with allied shared vision applied. JSON keys are strings.
    The spectator envelope's per-player `visible_enemies` are omniscient, so the web must use this.
    """
    shared = apply_shared_los(
        visibility_by_player,
        player_ids=player_ids,
        players=_players_from_raw(raw),
        entities=raw.get("entities") or {},
    )
    return {str(observer): {str(entity_id): mark for entity_id, mark in marks.items()} for observer, marks in shared.items()}

