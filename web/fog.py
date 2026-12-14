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
    cls: tuple[str, ...]
    t: float


@dataclass(frozen=True)
class FogBook:
    match: str = ""
    t: float = 0.0
    seen: tuple[tuple[tuple[int, int], LastSeen], ...] = ()


def fog_to_json(book: FogBook) -> dict[str, Any]:
    rows = []
    for (obs, uid), row in book.seen:
        rows.append(
            {
                "observer": obs,
                "id": uid,
                "owner": row.owner,
                "kind": row.kind,
                "x": row.x,
                "z": row.z,
                "hp": row.hp,
                "cls": list(row.cls),
                "t": row.t,
            }
        )
    return {"match": book.match, "t": book.t, "seen": rows}


def fog_from_json(raw: Mapping[str, Any] | None) -> FogBook:
    if not raw:
        return FogBook()
    seen: list[tuple[tuple[int, int], LastSeen]] = []
    for row in raw.get("seen") or []:
        if not isinstance(row, Mapping):
            continue
        try:
            obs = int(row["observer"])
            uid = int(row["id"])
        except (KeyError, TypeError, ValueError):
            continue
        hp = row.get("hp")
        try:
            hp_n = float(hp) if hp is not None else None
        except (TypeError, ValueError):
            hp_n = None
        seen.append(
            (
                (obs, uid),
                LastSeen(
                    id=uid,
                    owner=int(row.get("owner") or 0),
                    kind=str(row.get("kind") or "unknown"),
                    x=float(row.get("x") or 0),
                    z=float(row.get("z") or 0),
                    hp=hp_n,
                    cls=tuple(str(c) for c in (row.get("cls") or [])),
                    t=float(row.get("t") or 0),
                ),
            )
        )
    return FogBook(match=str(raw.get("match") or ""), t=float(raw.get("t") or 0), seen=tuple(seen))


def last_seen_for(book: FogBook, player: int) -> dict[int, LastSeen]:
    return {uid: row for (obs, uid), row in book.seen if obs == player}


def _observers(full: Mapping[str, Any]) -> set[int]:
    out: set[int] = set()
    vis = full.get("visibility") or {}
    for key in vis:
        try:
            out.add(int(key))
        except (TypeError, ValueError):
            continue
    for team in full.get("teams") or []:
        try:
            out.add(int(team["player"]))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def _entities(full: Mapping[str, Any]) -> dict[int, tuple[int, Mapping[str, Any]]]:
    out: dict[int, tuple[int, Mapping[str, Any]]] = {}
    for team in full.get("teams") or []:
        try:
            pid = int(team["player"])
        except (KeyError, TypeError, ValueError):
            continue
        for u in list(team.get("units") or []) + list(team.get("buildings") or []):
            if not isinstance(u, Mapping):
                continue
            try:
                uid = int(u["id"])
            except (KeyError, TypeError, ValueError):
                continue
            out[uid] = (pid, u)
    return out


def with_fog(book: FogBook, full: Mapping[str, Any]) -> FogBook:
    """Record live snapshots only while a rival is visible to that observer."""
    match = match_id_of(full) or str(full.get("match") or "")
    t = sim_t(full, fallback=book.t)
    reset = new_sim(book.match, book.t, match, t)
    if reset or not book.match:
        book = FogBook(match=match or book.match, t=t)
    acc = {k: v for k, v in book.seen}
    vis_all = full.get("visibility") or {}
    entities = _entities(full)
    for obs in _observers(full):
        raw = vis_all.get(str(obs))
        if raw is None:
            raw = vis_all.get(obs)
        vis = {str(k): v for k, v in (raw or {}).items()}
        for uid, (owner, u) in entities.items():
            if owner == obs:
                continue
            if vis.get(str(uid)) != "visible":
                continue
            hp = u.get("hp")
            try:
                hp_n = float(hp) if hp is not None else None
            except (TypeError, ValueError):
                hp_n = None
            acc[(obs, uid)] = LastSeen(
                id=uid,
                owner=owner,
                kind=str(u.get("kind") or "unknown"),
                x=float(u.get("x") or 0),
                z=float(u.get("z") or 0),
                hp=hp_n,
                cls=tuple(str(c) for c in (u.get("cls") or [])),
                t=t,
            )
    return FogBook(match=book.match or match, t=t, seen=tuple(sorted(acc.items(), key=lambda r: r[0])))


def fold_fog(full: dict[str, Any], book: FogBook | None = None) -> FogBook:
    """Update `full[FOG_KEY]` and return the book. Safe to call from team_state."""
    prev = book or fog_from_json(full.get(FOG_KEY) if isinstance(full.get(FOG_KEY), Mapping) else None)
    nxt = with_fog(prev, full)
    full[FOG_KEY] = fog_to_json(nxt)
    return nxt
