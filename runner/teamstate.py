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


def is_building(ent: Mapping[str, Any], template: str) -> bool:
    classes = ent.get("classes") or ent.get("cls")
    if isinstance(classes, (list, tuple)) and any(
        str(c).lower() in {"structure", "structures", "building"} for c in classes
    ):
        return True
    t = template.lower()
    return any(m in t for m in _BUILDING_MARKERS)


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
    t = template.lower()
    found = [c for c in _CLASS_MARKERS if c in t]
    if building and "civic_centre" in kind_from_template(template):
        if "civic" not in found:
            found.insert(0, "civic")
    if "javelin" in t or "archer" in t or "slinger" in t:
        if "ranged" not in found:
            found.append("ranged")
    if "spear" in t or "sword" in t or "pike" in t:
        if "melee" not in found:
            found.append("melee")
    if "female" in t or "citizen" in t or "civilian" in t:  # R28 support_civilian works too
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
    for pid in players:
        if pid == int(observer) or pid == 0:
            continue
        relation = "neutral"
        if pid < len(enemy) and enemy[pid]:
            relation = "enemy"
        elif pid < len(ally) and ally[pid]:
            relation = "ally"
        elif pid < len(neutral) and neutral[pid]:
            relation = "neutral"
        out[str(pid)] = relation
    return out


def _me(observer: int, players: Mapping[int, Mapping[str, Any]], meta: TeamMeta | None) -> dict[str, Any]:
    p = players.get(int(observer), {})
    res_raw = p.get("resourceCounts") or p.get("res") or {}
    res = {str(k): round(float(v)) for k, v in dict(res_raw).items()} if isinstance(res_raw, Mapping) else {}
    civ = (meta.civ if meta else None) or p.get("civ") or ""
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
        "pop": int(p.get("popCount") or p.get("pop") or 0),
        "popLimit": int(p.get("popLimit") or 0),
        "phase": str(p.get("phase") or "village"),
    }


def _unit_entry(
    eid: int,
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
        "id": eid,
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
    keys = ("enemyUnitsKilled", "unitsLost", "percentMapControlled")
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
    for ev in feed:
        team = ev.get("team", ev.get("player"))
        if not spectator and team not in (None, 0, "all", observer, str(observer)):
            continue
        item = {
            "t": ev.get("t", ev.get("t_game", 0)),
            "kind": ev.get("kind", "game"),
            "text": ev.get("text", ""),
        }
        out.append(item)
    return out


def _record_from_entity(eid: int, ent: Mapping[str, Any]) -> SeenRecord | None:
    pos = entity_position(ent)
    if pos is None:
        return None
    template = str(ent.get("template") or "")
    try:
        owner = int(ent["owner"])
    except (KeyError, TypeError, ValueError):
        return None
    return SeenRecord(
        entity_id=eid,
        owner=owner,
        template=template,
        x=pos[0],
        z=pos[1],
        hp=entity_hp(ent),
        is_building=is_building(ent, template),
    )


def _emit_own(
    observer: int,
    entities: Mapping[int, Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    units: list[dict[str, Any]] = []
    buildings: list[dict[str, Any]] = []
    for eid, ent in entities.items():
        try:
            if int(ent.get("owner", -1)) != int(observer):
                continue
        except (TypeError, ValueError):
            continue
        rec = _record_from_entity(eid, ent)
        if rec is None:
            continue
        entry = _unit_entry(
            rec.entity_id,
            rec.owner,
            rec.template,
            rec.x,
            rec.z,
            rec.hp,
            building=rec.is_building,
        )
        if not rec.is_building:
            # Own units only: AIProxy's `idle` (or unitAIState). Without it view.idle_workers() is empty
            # and no bot economy ever starts.
            entry["idle"] = bool(ent["idle"]) if "idle" in ent else str(ent.get("unitAIState") or "").upper().endswith("IDLE")
        (buildings if rec.is_building else units).append(entry)
    return units, buildings


def _emit_other(
    observer: int,
    eid: int,
    status: Los,
    ent: Mapping[str, Any] | None,
    fog: FogState,
) -> tuple[dict[str, Any] | None, FogState]:
    rec = fog.record_of(observer, eid)
    live = _record_from_entity(eid, ent) if ent is not None else None

    if status == VISIBLE:
        src = live or rec
        if src is None:
            return None, fog
        return (
            _unit_entry(
                src.entity_id,
                src.owner,
                src.template,
                src.x,
                src.z,
                src.hp,
                building=src.is_building,
                fogged=False,
            ),
            fog,
        )

    # Fogged: never use a live position we did not previously see.
    if rec is None:
        if live is not None and live.is_building:
            rec = live
            fog = with_seen(fog, observer, rec)
        else:
            return None, fog
    return (
        _unit_entry(
            rec.entity_id,
            rec.owner,
            rec.template,
            rec.x,
            rec.z,
            rec.hp,
            building=rec.is_building,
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
    for eid, status in revealed.items():
        if status not in (VISIBLE, FOGGED):
            continue
        ent = ents.get(eid)
        owner = None
        if ent is not None:
            try:
                owner = int(ent["owner"])
            except (KeyError, TypeError, ValueError):
                owner = None
        if owner == observer:
            continue
        if owner == 0:
            continue
        entry, fog = _emit_other(observer, eid, status, ent, fog)
        if entry is not None:
            visible_enemies.append(entry)

    payload: dict[str, Any] = {
        "match": match,
        "t": round(float(t), 1),
        "step": int(step),
        "me": _me(observer, plist, meta),
        "diplomacy": diplomacy_for(observer, plist),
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
    for pid in player_ids:
        units, buildings = _emit_own(pid, ents)
        others: list[dict[str, Any]] = []
        for eid, ent in ents.items():
            try:
                owner = int(ent.get("owner", -1))
            except (TypeError, ValueError):
                continue
            if owner in (0, pid):
                continue
            rec = _record_from_entity(eid, ent)
            if rec is None:
                continue
            others.append(
                _unit_entry(
                    rec.entity_id,
                    rec.owner,
                    rec.template,
                    rec.x,
                    rec.z,
                    rec.hp,
                    building=rec.is_building,
                    fogged=False,
                )
            )
        views[str(pid)] = {
            "me": _me(pid, plist, metas.get(pid)),
            "diplomacy": diplomacy_for(pid, plist),
            "units": units,
            "buildings": buildings,
            "visible_enemies": others,
            "stats": _pick_stats(dict(stats_by_player.get(pid) or {})),
        }

    return {
        "match": match,
        "t": round(float(t), 1),
        "step": int(step),
        "spectator": True,
        "players": views,
        "feed": _filter_feed(feed, observer=0, spectator=True),
    }
