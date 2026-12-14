"""Fog of war: one batched /evaluate query and a last-seen building cache.

Runner-only. Bots and HTTP clients must never call `/evaluate` or import
the visibility IIFE. The runner calls `query_visibility` on a decision
tick, then `build_team_state` (in `teamstate.py`) before anything leaves
the process.

Engine fact (SPEC §1): `GetLosVisibility(ent, player)` returns
`"visible"`, `"fogged"` or `"hidden"`. Hidden is omitted from the map —
absence means hidden.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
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


class FogCache:
    """Per-observer last-seen records, used for fogged buildings.

    Visible entities update the cache each tick. Fogged buildings are
    emitted from this cache so a later live position never leaks.
    """

    def __init__(self) -> None:
        self._seen: dict[int, dict[int, SeenRecord]] = {}

    def remember(self, observer: int, record: SeenRecord) -> None:
        self._seen.setdefault(int(observer), {})[int(record.entity_id)] = record

    def get(self, observer: int, entity_id: int) -> SeenRecord | None:
        return self._seen.get(int(observer), {}).get(int(entity_id))

    def prune(self, observer: int, keep_ids: Iterable[int]) -> None:
        store = self._seen.get(int(observer))
        if not store:
            return
        keep = {int(i) for i in keep_ids}
        for eid in list(store):
            if eid not in keep:
                del store[eid]

    def observers(self) -> tuple[int, ...]:
        return tuple(self._seen)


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
    for p_key, ents in raw.items():
        try:
            player = int(p_key)
        except (TypeError, ValueError):
            continue
        bucket: dict[int, Los] = out.setdefault(player, {})
        if not isinstance(ents, Mapping):
            continue
        for e_key, status in ents.items():
            try:
                eid = int(e_key)
            except (TypeError, ValueError):
                continue
            if status == VISIBLE or status == FOGGED:
                bucket[eid] = status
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


def query_visibility(evaluate: Any, player_ids: Sequence[int]) -> VisibilityMap:
    """One batched `/evaluate` per decision tick. Runner-owned `evaluate` only.

    `evaluate` is either `game.evaluate` or the game object itself (WS2 passes
    `self.game`). Never expose this to bots or HTTP clients.
    """
    fn = _as_evaluate(evaluate)
    raw = fn(visibility_iife(player_ids))
    if raw is None:
        raise FogQueryError("visibility /evaluate returned None (wrap scripts in an IIFE)")
    vis = normalize_visibility(raw, player_ids)
    _remember_last_vis(vis)
    return vis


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
    ids = [int(p) for p in player_ids]
    out: VisibilityMap = {p: dict(vis.get(p, {})) for p in ids}

    owned: dict[int, list[int]] = {p: [] for p in ids}
    for raw_id, ent in entities.items():
        try:
            eid = int(raw_id)
            owner = int(ent["owner"])
        except (KeyError, TypeError, ValueError):
            continue
        if owner in owned:
            owned[owner].append(eid)

    def prefer(current: Los | None, incoming: Los) -> Los:
        if current == VISIBLE or incoming == VISIBLE:
            return VISIBLE
        return FOGGED

    for p in ids:
        observer = players.get(p, {})
        for q in ids:
            if p == q:
                continue
            other = players.get(q, {})
            if not shares_los(observer, other, q):
                continue
            for eid, status in vis.get(q, {}).items():
                out[p][int(eid)] = prefer(out[p].get(int(eid)), status)
            for eid in owned.get(q, ()):
                out[p][eid] = VISIBLE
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


def entity_position(ent: Mapping[str, Any]) -> tuple[float, float] | None:
    pos = ent.get("position")
    if not isinstance(pos, (list, tuple)) or len(pos) < 2:
        return None
    try:
        return float(pos[0]), float(pos[1])
    except (TypeError, ValueError):
        return None


def entity_hp(ent: Mapping[str, Any]) -> float | None:
    if "hp" in ent and ent["hp"] is not None:
        try:
            return float(ent["hp"])
        except (TypeError, ValueError):
            return None
    hit = ent.get("hitpoints")
    mx = ent.get("maxHitpoints")
    try:
        if hit is not None and mx not in (None, 0):
            return float(hit) / float(mx)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    return None


def remember_visible_entities(
    cache: FogCache,
    *,
    observer: int,
    vis: Mapping[int, Mapping[int, Los]],
    entities: Mapping[Any, Mapping[str, Any]],
    is_building: Callable[[Mapping[str, Any], str], bool],
) -> None:
    """Store last-seen data for the observer's own entities and currently visible others."""
    revealed = vis.get(int(observer), {})
    for raw_id, ent in entities.items():
        try:
            eid = int(raw_id)
            owner = int(ent["owner"])
        except (KeyError, TypeError, ValueError):
            continue
        own = owner == int(observer)
        if not own and revealed.get(eid) != VISIBLE:
            continue
        pos = entity_position(ent)
        if pos is None:
            continue
        template = str(ent.get("template") or "")
        cache.remember(
            observer,
            SeenRecord(
                entity_id=eid,
                owner=owner,
                template=template,
                x=pos[0],
                z=pos[1],
                hp=entity_hp(ent),
                is_building=is_building(ent, template),
            ),
        )


def prune_cache(
    cache: FogCache,
    observer: int,
    entities: Mapping[Any, Mapping[str, Any]],
) -> None:
    """Drop records whose entity no longer exists in the snapshot."""
    live: set[int] = set()
    for raw_id in entities:
        try:
            live.add(int(raw_id))
        except (TypeError, ValueError):
            continue
    cache.prune(observer, live)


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
            eid = int(entry["id"])
            owner = int(entry["owner"]) if "owner" in entry else int(observer)
        except (KeyError, TypeError, ValueError):
            return
        if own or owner == int(observer):
            return
        status = allowed.get(eid)
        if status not in (VISIBLE, FOGGED):
            leaked.append(eid)
        if entry.get("hidden") is True or entry.get("los") == HIDDEN:
            leaked.append(eid)

    for u in payload.get("units") or ():
        if isinstance(u, Mapping):
            check(u, own=True)
    for b in payload.get("buildings") or ():
        if isinstance(b, Mapping):
            check(b, own=True)
    for e in payload.get("visible_enemies") or ():
        if isinstance(e, Mapping):
            check(e, own=False)

    if leaked:
        raise AssertionError(
            f"hidden enemy entities leaked to player {observer}: {sorted(set(leaked))}"
        )


# --- WS2 hooks (loop.py imports these names from runner.fog) -----------------

_CACHE = FogCache()
_LAST_VIS: VisibilityMap = {}
_MATCH_ID: Any = None


def reset_fog() -> None:
    """Clear last-seen and last vis. Call on match reset if the runner wants a fresh cache."""
    global _CACHE, _LAST_VIS, _MATCH_ID
    _CACHE = FogCache()
    _LAST_VIS = {}
    _MATCH_ID = None


def _remember_last_vis(vis: VisibilityMap) -> None:
    global _LAST_VIS
    _LAST_VIS = {p: dict(ents) for p, ents in vis.items()}


def _bind_match(config: Any) -> None:
    global _MATCH_ID, _CACHE, _LAST_VIS
    match_id = getattr(config, "id", None)
    if match_id != _MATCH_ID:
        _MATCH_ID = match_id
        _CACHE = FogCache()
        _LAST_VIS = {}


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


def _coerce_vis(
    vis: Mapping[Any, Any] | None,
    observer: int,
    player_ids: Sequence[int],
) -> VisibilityMap:
    if vis is None:
        if _LAST_VIS:
            return {p: dict(_LAST_VIS.get(p, {})) for p in player_ids}
        return {int(p): {} for p in player_ids}
    if vis and all(isinstance(v, Mapping) for v in vis.values()):
        return normalize_visibility(vis, player_ids)
    wrapped = {int(observer): dict(vis)}
    full = normalize_visibility(wrapped, player_ids)
    for p, ents in _LAST_VIS.items():
        if p != int(observer):
            full.setdefault(int(p), dict(ents))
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


def team_state(
    raw: Mapping[str, Any],
    player_id: int,
    config: Any,
    vis: Mapping[Any, Any] | None = None,
) -> dict[str, Any]:
    """WS2 hook: `fog.team_state(raw, player_id, config, vis)`."""
    from runner.teamstate import build_team_state

    _bind_match(config)
    player_ids = _player_ids(config, raw)
    vis_map = _coerce_vis(vis, int(player_id), player_ids)
    vis_map = apply_shared_los(
        vis_map,
        player_ids=player_ids,
        players=_players_from_raw(raw),
        entities=raw.get("entities") or {},
    )
    t_ms = raw.get("timeElapsed") or 0
    return build_team_state(
        match=str(getattr(config, "id", "A")),
        t=float(t_ms) / 1000.0,
        step=int(raw.get("step") or 0),
        observer=int(player_id),
        entities=raw.get("entities") or {},
        players=raw.get("players") or {},
        vis=vis_map,
        cache=_CACHE,
        meta=_meta_for(config, int(player_id)),
        stats=None,
        feed=None,
    )


def spectator_state(raw: Mapping[str, Any], config: Any) -> dict[str, Any]:
    """WS2 hook: `fog.spectator_state(raw, config)`. Omniscient; no fog."""
    from runner.teamstate import TeamMeta, build_spectator_state

    _bind_match(config)
    metas = {}
    for team in getattr(config, "teams", None) or ():
        pid = int(team.player_id)
        metas[pid] = TeamMeta(
            player=pid,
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
