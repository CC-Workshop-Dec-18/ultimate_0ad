"""Team and spectator state (SPEC §4.4). Fog is applied before return.

WS2 calls `query_visibility` then these builders. Nothing in this module
talks to `/evaluate`, HTTP, or bot sandboxes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from runner.fog import (
    FOGGED,
    VISIBLE,
    FogState,
    FoggedTeamView,
    Los,
    SeenRecord,
    assert_no_hidden_leaks,
    entity_hp,
    entity_position,
    prune_missing,
    remember_visible_entities,
    with_seen,
)

# Heuristic until WS3's catalog.json lands. Not a substitute for templates.
_CIV_PREFIXES = (
    "athen_",
    "brit_",
    "cart_",
    "gaul_",
    "germ_",
    "han_",
    "iber_",
    "kush_",
    "mace_",
    "maur_",
    "pers_",
    "ptol_",
    "rome_",
    "sele_",
    "spart_",
)

_BUILDING_MARKERS = ("structures/", "civil_centre", "civic_centre", "fortress", "wallset")
_CLASS_MARKERS = (
    "infantry",
    "cavalry",
    "ranged",
    "melee",
    "worker",
    "siege",
    "ship",
    "champion",
    "hero",
    "support",
    "female",
    "citizen",
    "civic",
)


@dataclass(frozen=True)
class TeamMeta:
    """Match-config identity for one faction. WS0/WS2 supply this."""

    player: int
    slug: str
    civ: str
    name: str = ""


def foundation_fields(entity: Mapping[str, Any], template: str) -> dict[str, Any]:
    """Own structures only: `{"foundation": True, "build_progress": 0..1}` while still being built.

    A foundation has full hitpoints in the engine, so hp alone cannot tell it from a finished
    building. AIProxy reports `foundationProgress` (0-100) and the template is `foundation|...`.
    """
    progress = entity.get("foundationProgress")
    if progress is None and not template.startswith("foundation|"):
        return {}
    try:
        fraction = max(0.0, min(1.0, float(progress or 0) / 100.0))
    except (TypeError, ValueError):
        fraction = 0.0
    return {"foundation": True, "build_progress": round(fraction, 3)}


def is_building(entity: Mapping[str, Any], template: str) -> bool:
    classes = entity.get("classes") or entity.get("cls")
    if isinstance(classes, (list, tuple)) and any(
        str(c).lower() in {"structure", "structures", "building"} for c in classes
    ):
        return True
    lowered_template = template.lower()
    return any(m in lowered_template for m in _BUILDING_MARKERS)


def kind_from_template(template: str) -> str:
    name = template.rsplit("/", 1)[-1]
    for prefix in _CIV_PREFIXES:
        if name.startswith(prefix):
            name = name[len(prefix) :]
            break
    if name in {"civil_centre", "civilcentre"}:
        return "civic_centre"
    return name


def classes_from_template(template: str, *, building: bool) -> list[str]:
    lowered_template = template.lower()
    found = [c for c in _CLASS_MARKERS if c in lowered_template]
    if building and "civic_centre" in kind_from_template(template):
        if "civic" not in found:
            found.insert(0, "civic")
    if "javelin" in lowered_template or "archer" in lowered_template or "slinger" in lowered_template:
        if "ranged" not in found:
            found.append("ranged")
    if "spear" in lowered_template or "sword" in lowered_template or "pike" in lowered_template:
        if "melee" not in found:
            found.append("melee")
    if "female" in lowered_template or "citizen" in lowered_template or "civilian" in lowered_template:  # R28 support_civilian works too
        if "worker" not in found:
            found.append("worker")
    return found


def _coord(value: float) -> int:
    return int(round(value))


def _player_map(players: Mapping[Any, Mapping[str, Any]] | Sequence[Mapping[str, Any]]) -> dict[int, dict[str, Any]]:
    """Engine `players` is a list indexed by player id (0 = gaia)."""
    if isinstance(players, Mapping):
        out: dict[int, dict[str, Any]] = {}
        for k, v in players.items():
            try:
                out[int(k)] = dict(v)
            except (TypeError, ValueError):
                continue
        return out
    return {i: dict(p) for i, p in enumerate(players) if isinstance(p, Mapping)}


def _entities(raw: Mapping[Any, Mapping[str, Any]]) -> dict[int, dict[str, Any]]:
    out: dict[int, dict[str, Any]] = {}
    for k, v in raw.items():
        try:
            out[int(k)] = dict(v)
        except (TypeError, ValueError):
            continue
    return out


def diplomacy_for(observer: int, players: Mapping[int, Mapping[str, Any]]) -> dict[str, str]:
    me = players.get(int(observer), {})
    out: dict[str, str] = {}
    ally = me.get("isAlly") or []
    enemy = me.get("isEnemy") or []
    neutral = me.get("isNeutral") or []
    for player_id in players:
        if player_id == int(observer) or player_id == 0:
            continue
        relation = "neutral"
        if player_id < len(enemy) and enemy[player_id]:
            relation = "enemy"
        elif player_id < len(ally) and ally[player_id]:
            relation = "ally"
        elif player_id < len(neutral) and neutral[player_id]:
            relation = "neutral"
        out[str(player_id)] = relation
    return out


def _stance(row: Mapping[str, Any], other: int) -> str:
    def flag(key: str) -> bool:
        values = row.get(key) or []
        return 0 <= other < len(values) and bool(values[other])

    return "enemy" if flag("isEnemy") else "ally" if flag("isAlly") else "neutral"


def players_for(observer: int, players: Mapping[int, Mapping[str, Any]], roster: Mapping[int, TeamMeta]) -> dict[str, dict[str, Any]]:
    """Every other player by id: who they are, my stance toward them, theirs toward me (stances are one-way),
    and whether they are still in. All of it is public in 0 A.D. (the diplomacy panel), so no fog applies."""
    me = players.get(int(observer), {})
    out: dict[str, dict[str, Any]] = {}
    for player_id in sorted(set(players) | set(roster)):
        if player_id in (0, int(observer)):
            continue
        row = players.get(player_id, {})
        meta = roster.get(player_id)
        civ = (meta.civ if meta else "") or str(row.get("civ") or "")
        out[str(player_id)] = {
            "team": meta.slug if meta else str(player_id),
            "name": (meta.name or meta.slug.title()) if meta else str(row.get("name") or f"Player {player_id}"),
            "civ": civ,
            "stance": _stance(me, player_id),
            "toward_me": _stance(row, int(observer)),
            "state": str(row.get("state") or "active"),
        }
    return out


def _me(observer: int, players: Mapping[int, Mapping[str, Any]], meta: TeamMeta | None) -> dict[str, Any]:
    player_row = players.get(int(observer), {})
    res_raw = player_row.get("resourceCounts") or player_row.get("res") or {}
    res = {str(k): round(float(v)) for k, v in dict(res_raw).items()} if isinstance(res_raw, Mapping) else {}
    civ = (meta.civ if meta else None) or player_row.get("civ") or ""
    slug = (meta.slug if meta else None) or civ or str(observer)
    return {
        "player": int(observer),
        "team": slug,
        "civ": civ,
        "res": {
            "food": int(res.get("food", 0)),
            "wood": int(res.get("wood", 0)),
            "stone": int(res.get("stone", 0)),
            "metal": int(res.get("metal", 0)),
        },
        "pop": int(player_row.get("popCount") or player_row.get("pop") or 0),
        "popLimit": int(player_row.get("popLimit") or 0),
        "phase": str(player_row.get("phase") or "village"),
    }


def _unit_entry(
    entity_id: int,
    owner: int,
    template: str,
    x: float,
    z: float,
    hp: float | None,
    *,
    building: bool,
    fogged: bool | None = None,
) -> dict[str, Any]:
    kind = kind_from_template(template)
    entry: dict[str, Any] = {
        "id": entity_id,
        "kind": kind,
        "x": _coord(x),
        "z": _coord(z),
    }
    if not building:
        entry["cls"] = classes_from_template(template, building=False)
    else:
        cls = classes_from_template(template, building=True)
        if cls:
            entry["cls"] = cls
    if hp is not None:
        entry["hp"] = round(float(hp), 3)
    if fogged is not None:
        entry["owner"] = owner
        entry["fogged"] = bool(fogged)
    return entry


def _pick_stats(raw: Mapping[str, Any] | None) -> dict[str, Any]:
    if not raw:
        return {}
    keys = (
        "enemyUnitsKilled", "unitsLost", "percentMapControlled", "enemyBuildingsDestroyed", "buildingsLost",
        "infantryKilled", "civiliansKilled", "civicCentresDestroyed",
    )
    out = {k: raw[k] for k in keys if k in raw}
    return out


def _filter_feed(
    feed: Sequence[Mapping[str, Any]] | None,
    observer: int,
    *,
    spectator: bool,
) -> list[dict[str, Any]]:
    if not feed:
        return []
    out: list[dict[str, Any]] = []
    for event in feed:
        team = event.get("team", event.get("player"))
        if not spectator and team not in (None, 0, "all", observer, str(observer)):
            continue
        item = {
            "t": event.get("t", event.get("t_game", 0)),
            "kind": event.get("kind", "game"),
            "text": event.get("text", ""),
        }
        out.append(item)
    return out


def _record_from_entity(entity_id: int, entity: Mapping[str, Any]) -> SeenRecord | None:
    position = entity_position(entity)
    if position is None:
        return None
    template = str(entity.get("template") or "")
    try:
        owner = int(entity["owner"])
    except (KeyError, TypeError, ValueError):
        return None
    return SeenRecord(
        entity_id=entity_id,
        owner=owner,
        template=template,
        x=position[0],
        z=position[1],
        hp=entity_hp(entity),
        is_building=is_building(entity, template),
    )


def _emit_own(
    observer: int,
    entities: Mapping[int, Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    units: list[dict[str, Any]] = []
    buildings: list[dict[str, Any]] = []
    for entity_id, entity in entities.items():
        try:
            if int(entity.get("owner", -1)) != int(observer):
                continue
        except (TypeError, ValueError):
            continue
        record = _record_from_entity(entity_id, entity)
        if record is None:
            continue
        entry = _unit_entry(
            record.entity_id,
            record.owner,
            record.template,
            record.x,
            record.z,
            record.hp,
            building=record.is_building,
        )
        if not record.is_building:
            # Own units only: AIProxy's `idle` (or unitAIState). Without it view.idle_workers() is empty
            # and no bot economy ever starts.
            entry["idle"] = bool(entity["idle"]) if "idle" in entity else str(entity.get("unitAIState") or "").upper().endswith("IDLE")
        else:
            entry.update(foundation_fields(entity, record.template))
        (buildings if record.is_building else units).append(entry)
    return units, buildings


def _emit_other(
    observer: int,
    entity_id: int,
    status: Los,
    entity: Mapping[str, Any] | None,
    fog: FogState,
) -> tuple[dict[str, Any] | None, FogState]:
    record = fog.record_of(observer, entity_id)
    live = _record_from_entity(entity_id, entity) if entity is not None else None

    if status == VISIBLE:
        source = live or record
        if source is None:
            return None, fog
        return (
            _unit_entry(
                source.entity_id,
                source.owner,
                source.template,
                source.x,
                source.z,
                source.hp,
                building=source.is_building,
                fogged=False,
            ),
            fog,
        )

    # Fogged: never use a live position we did not previously see.
    if record is None:
        if live is not None and live.is_building:
            record = live
            fog = with_seen(fog, observer, record)
        else:
            return None, fog
    return (
        _unit_entry(
            record.entity_id,
            record.owner,
            record.template,
            record.x,
            record.z,
            record.hp,
            building=record.is_building,
            fogged=True,
        ),
        fog,
    )


def build_team_state(
    *,
    match: str,
    t: float,
    step: int,
    observer: int,
    entities: Mapping[Any, Mapping[str, Any]],
    players: Mapping[Any, Mapping[str, Any]] | Sequence[Mapping[str, Any]],
    vis: Mapping[int, Mapping[int, Los]],
    fog: FogState,
    meta: TeamMeta | None = None,
    stats: Mapping[str, Any] | None = None,
    feed: Sequence[Mapping[str, Any]] | None = None,
    enforce_leaks: bool = True,
    roster: Mapping[int, TeamMeta] | None = None,
) -> FoggedTeamView:
    """Next team JSON and fog state. Fog applied before any I/O."""
    observer = int(observer)
    ents = _entities(entities)
    plist = _player_map(players)

    fog = remember_visible_entities(
        fog,
        observer=observer,
        vis=vis,
        entities=ents,
        is_building=is_building,
    )
    fog = prune_missing(fog, observer, ents)

    units, buildings = _emit_own(observer, ents)
    visible_enemies: list[dict[str, Any]] = []
    revealed = vis.get(observer, {})
    for entity_id, status in revealed.items():
        if status not in (VISIBLE, FOGGED):
            continue
        entity = ents.get(entity_id)
        owner = None
        if entity is not None:
            try:
                owner = int(entity["owner"])
            except (KeyError, TypeError, ValueError):
                owner = None
        if owner == observer:
            continue
        if owner == 0:
            continue
        entry, fog = _emit_other(observer, entity_id, status, entity, fog)
        if entry is not None:
            visible_enemies.append(entry)

    payload: dict[str, Any] = {
        "match": match,
        "t": round(float(t), 1),
        "step": int(step),
        "me": _me(observer, plist, meta),
        "diplomacy": diplomacy_for(observer, plist),
        "players": players_for(observer, plist, roster or {}),
        "units": units,
        "buildings": buildings,
        "visible_enemies": visible_enemies,
        "stats": _pick_stats(dict(stats) if stats else None),
        "feed": _filter_feed(feed, observer, spectator=False),
    }
    if enforce_leaks:
        assert_no_hidden_leaks(payload, observer=observer, vis=vis)
    return FoggedTeamView(payload=payload, fog=fog)


def build_spectator_state(
    *,
    match: str,
    t: float,
    step: int,
    entities: Mapping[Any, Mapping[str, Any]],
    players: Mapping[Any, Mapping[str, Any]] | Sequence[Mapping[str, Any]],
    metas: Mapping[int, TeamMeta] | None = None,
    stats_by_player: Mapping[int, Mapping[str, Any]] | None = None,
    feed: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Omniscient payload. The spectator key gets everything (SPEC §4.4)."""
    ents = _entities(entities)
    plist = _player_map(players)
    metas = metas or {}
    stats_by_player = stats_by_player or {}
    player_ids = sorted(p for p in plist if p != 0)

    views: dict[str, Any] = {}
    for player_id in player_ids:
        units, buildings = _emit_own(player_id, ents)
        others: list[dict[str, Any]] = []
        for entity_id, entity in ents.items():
            try:
                owner = int(entity.get("owner", -1))
            except (TypeError, ValueError):
                continue
            if owner in (0, player_id):
                continue
            record = _record_from_entity(entity_id, entity)
            if record is None:
                continue
            others.append(
                _unit_entry(
                    record.entity_id,
                    record.owner,
                    record.template,
                    record.x,
                    record.z,
                    record.hp,
                    building=record.is_building,
                    fogged=False,
                )
            )
        views[str(player_id)] = {
            "me": _me(player_id, plist, metas.get(player_id)),
            "diplomacy": diplomacy_for(player_id, plist),
            "units": units,
            "buildings": buildings,
            "visible_enemies": others,
            "stats": _pick_stats(dict(stats_by_player.get(player_id) or {})),
        }

    return {
        "match": match,
        "t": round(float(t), 1),
        "step": int(step),
        "spectator": True,
        "players": views,
        "feed": _filter_feed(feed, observer=0, spectator=True),
    }
