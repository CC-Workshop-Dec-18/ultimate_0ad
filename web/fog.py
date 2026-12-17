"""Last-seen snapshots for fogged rivals.

Visible enemies use live x/z/hp. Fogged (and units that died unseen) keep the
position, hp, type and time from the last visible sighting. Live values never
leave the process for anything not currently visible.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from web.deaths import match_id_of, new_sim, sim_t

FOG_KEY = "_fog"


@dataclass(frozen=True)
class LastSeen:
    id: int
    owner: int
    kind: str
    x: float
    z: float
    hp: float | None
    classes: tuple[str, ...]
    seen_at_s: float


# (observer player, entity id) -> what that observer last saw.
SightingKey = tuple[int, int]


@dataclass(frozen=True)
class FogBook:
    match_id: str = ""
    game_seconds: float = 0.0
    seen: tuple[tuple[SightingKey, LastSeen], ...] = ()


def fog_to_json(book: FogBook) -> dict[str, Any]:
    rows = [
        {
            "observer": observer,
            "id": entity_id,
            "owner": sighting.owner,
            "kind": sighting.kind,
            "x": sighting.x,
            "z": sighting.z,
            "hp": sighting.hp,
            "cls": list(sighting.classes),
            "t": sighting.seen_at_s,
        }
        for (observer, entity_id), sighting in book.seen
    ]
    return {"match": book.match_id, "t": book.game_seconds, "seen": rows}


def _hit_points(raw: Any) -> float | None:
    try:
        return float(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None


def _sighting(entity_id: int, owner: int, entity: Mapping[str, Any], seen_at_s: float) -> LastSeen:
    return LastSeen(
        id=entity_id,
        owner=owner,
        kind=str(entity.get("kind") or "unknown"),
        x=float(entity.get("x") or 0),
        z=float(entity.get("z") or 0),
        hp=_hit_points(entity.get("hp")),
        classes=tuple(str(class_name) for class_name in (entity.get("cls") or [])),
        seen_at_s=seen_at_s,
    )


def fog_from_json(raw: Mapping[str, Any] | None) -> FogBook:
    if not raw:
        return FogBook()
    seen: list[tuple[SightingKey, LastSeen]] = []
    for row in raw.get("seen") or []:
        if not isinstance(row, Mapping):
            continue
        try:
            observer = int(row["observer"])
            entity_id = int(row["id"])
        except (KeyError, TypeError, ValueError):
            continue
        sighting = _sighting(entity_id, int(row.get("owner") or 0), row, float(row.get("t") or 0))
        seen.append(((observer, entity_id), sighting))
    return FogBook(match_id=str(raw.get("match") or ""), game_seconds=float(raw.get("t") or 0), seen=tuple(seen))


def last_seen_for(book: FogBook, player: int) -> dict[int, LastSeen]:
    return {entity_id: sighting for (observer, entity_id), sighting in book.seen if observer == player}


def _observers(snapshot: Mapping[str, Any]) -> set[int]:
    observers: set[int] = set()
    for player_key in snapshot.get("visibility") or {}:
        try:
            observers.add(int(player_key))
        except (TypeError, ValueError):
            continue
    for team in snapshot.get("teams") or []:
        try:
            observers.add(int(team["player"]))
        except (KeyError, TypeError, ValueError):
            continue
    return observers


def _entities_by_id(snapshot: Mapping[str, Any]) -> dict[int, tuple[int, Mapping[str, Any]]]:
    """entity id -> (owner player, raw unit/building row)."""
    entities: dict[int, tuple[int, Mapping[str, Any]]] = {}
    for team in snapshot.get("teams") or []:
        try:
            owner = int(team["player"])
        except (KeyError, TypeError, ValueError):
            continue
        for entity in list(team.get("units") or []) + list(team.get("buildings") or []):
            if not isinstance(entity, Mapping):
                continue
            try:
                entity_id = int(entity["id"])
            except (KeyError, TypeError, ValueError):
                continue
            entities[entity_id] = (owner, entity)
    return entities


def _visibility_for(snapshot: Mapping[str, Any], observer: int) -> dict[str, Any]:
    all_visibility = snapshot.get("visibility") or {}
    raw = all_visibility.get(str(observer))
    if raw is None:
        raw = all_visibility.get(observer)
    return {str(entity_id): mark for entity_id, mark in (raw or {}).items()}


def with_fog(book: FogBook, snapshot: Mapping[str, Any]) -> FogBook:
    """Record live snapshots only while a rival is visible to that observer."""
    match_id = match_id_of(snapshot) or str(snapshot.get("match") or "")
    game_seconds = sim_t(snapshot, fallback=book.game_seconds)
    is_new_game = new_sim(book.match_id, book.game_seconds, match_id, game_seconds)
    if is_new_game or not book.match_id:
        book = FogBook(match_id=match_id or book.match_id, game_seconds=game_seconds)
    sightings = dict(book.seen)
    entities = _entities_by_id(snapshot)
    for observer in _observers(snapshot):
        visibility = _visibility_for(snapshot, observer)
        for entity_id, (owner, entity) in entities.items():
            if owner == observer or visibility.get(str(entity_id)) != "visible":
                continue
            sightings[(observer, entity_id)] = _sighting(entity_id, owner, entity, game_seconds)
    return FogBook(
        match_id=book.match_id or match_id,
        game_seconds=game_seconds,
        seen=tuple(sorted(sightings.items(), key=lambda item: item[0])),
    )


def fold_fog(snapshot: dict[str, Any], book: FogBook | None = None) -> FogBook:
    """Update `snapshot[FOG_KEY]` and return the book. Safe to call from team_state."""
    stored = snapshot.get(FOG_KEY) if isinstance(snapshot.get(FOG_KEY), Mapping) else None
    previous = book or fog_from_json(stored)
    updated = with_fog(previous, snapshot)
    snapshot[FOG_KEY] = fog_to_json(updated)
    return updated
