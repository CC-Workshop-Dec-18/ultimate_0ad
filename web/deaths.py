"""Cumulative killed / lost from real unit deaths.

Runner stats are often left at 0. Spectator standings count units that vanish
(or drop to hp 0) between snapshots, and take a lower bound from the kill log.
Engine coordinates of living units are only used to attribute the nearest enemy
as the killer. Frozen dataclasses; pure `with_snapshot`.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Mapping

_COUNT_RE = re.compile(r"(\d+)")
_SOLDIER_TEAM = re.compile(r"(\d+)\s+(\S+)\s+soldier\(s\)", re.I)
_SOLDIER_BARE = re.compile(r"(\d+)\s+soldier\(s\)", re.I)
STEP_SECONDS = 0.2


def soldiers_phrase(n: int, who: str = "") -> str:
    n = int(n)
    unit = "soldier" if n == 1 else "soldiers"
    who = str(who or "").strip()
    if not who or who.lower() in ("a soldier", "soldier", "soldiers", "someone"):
        return f"{n} {unit}"
    return f"{n} {who} {unit}"


def fix_soldier_plural(text: str) -> str:
    """Turn leftover '1 Mauryas soldier(s)' into '1 Mauryas soldier'."""

    def team(m: re.Match[str]) -> str:
        n = int(m.group(1))
        return f"{m.group(1)} {m.group(2)} {'soldier' if n == 1 else 'soldiers'}"

    def bare(m: re.Match[str]) -> str:
        n = int(m.group(1))
        return f"{m.group(1)} {'soldier' if n == 1 else 'soldiers'}"

    s = _SOLDIER_TEAM.sub(team, str(text or ""))
    return _SOLDIER_BARE.sub(bare, s)


def parse_t(raw: Any) -> float:
    if raw is None or raw == "":
        return 0.0
    try:
        return float(raw)
    except (TypeError, ValueError):
        return 0.0


def snap_t(msg: Mapping[str, Any] | None) -> float:
    """Sim seconds from this frame's clock fields. 0 means unknown, not a restart."""
    msg = msg or {}
    for key in ("t", "t_game", "gameTime", "elapsed"):
        n = parse_t(msg.get(key))
        if n > 0:
            return n
    step = parse_t(msg.get("step"))
    if step > 0:
        return step * STEP_SECONDS
    return 0.0


def sim_t(msg: Mapping[str, Any] | None, *, fallback: float = 0.0) -> float:
    """Game time for the match clock: snap t, else step, else latest event t."""
    n = snap_t(msg)
    if n > 0:
        return n
    best = 0.0
    for key in ("feed", "kills", "events"):
        for e in (msg or {}).get(key) or []:
            if isinstance(e, Mapping):
                best = max(best, parse_t(e.get("t") or e.get("t_game")))
    if best > 0:
        return best
    return float(fallback or 0)


@dataclass(frozen=True)
class DeathCounts:
    killed: int = 0
    lost: int = 0


@dataclass(frozen=True)
class DeathEvent:
    """One unit death this snapshot. `killer` is None if no living enemy remained."""

    victim: int
    killer: int | None


@dataclass(frozen=True)
class DeathBook:
    """Per-match tally. `living` is the last seen living unit id/owner/x/z."""

    match: str = ""
    t: float = 0.0
    counts: tuple[tuple[int, DeathCounts], ...] = ()
    living: tuple[tuple[int, int, float, float], ...] = ()
    dead_ids: frozenset[int] = field(default_factory=frozenset)
    last_events: tuple[DeathEvent, ...] = ()


def new_sim(book_match: str, book_t: float, match: str, t: float) -> bool:
    """True on a new match id, or when sim time jumps backward (restart).

    Missing or zero t is unknown, not a restart — a live snap often omits t
    while kill lines still carry the real game time.
    """
    if str(match or "") != str(book_match or ""):
        return True
    previous = parse_t(book_t)
    incoming = parse_t(t)
    if incoming <= 0 or previous <= 0:
        return False
    return incoming + 0.05 < previous


def counts_of(book: DeathBook, player: int) -> DeathCounts:
    for pid, c in book.counts:
        if pid == player:
            return c
    return DeathCounts()


def living_units(teams: list[Mapping[str, Any]]) -> tuple[tuple[int, int, float, float], ...]:
    """(unit_id, owner, x, z) for units that still have hp."""
    out: list[tuple[int, int, float, float]] = []
    for t in teams:
        try:
            pid = int(t["player"])
        except (KeyError, TypeError, ValueError):
            continue
        for u in t.get("units") or []:
            hp = u.get("hp")
            if hp is not None and float(hp) <= 0:
                continue
            try:
                uid = int(u["id"])
            except (KeyError, TypeError, ValueError):
                continue
            out.append((uid, pid, float(u.get("x") or 0), float(u.get("z") or 0)))
    return tuple(out)


def _bump(acc: dict[int, DeathCounts], player: int, *, killed: int = 0, lost: int = 0) -> None:
    cur = acc.get(player, DeathCounts())
    acc[player] = DeathCounts(killed=cur.killed + killed, lost=cur.lost + lost)


def _nearest_enemy(
    living: tuple[tuple[int, int, float, float], ...], owner: int, x: float, z: float
) -> int | None:
    best_pid: int | None = None
    best_d = math.inf
    for _uid, pid, ex, ez in living:
        if pid == owner:
            continue
        d = math.hypot(ex - x, ez - z)
        if d < best_d or (d == best_d and best_pid is not None and pid < best_pid):
            best_d = d
            best_pid = pid
    return best_pid


def _count_in_text(text: str) -> int:
    m = _COUNT_RE.search(text or "")
    if not m:
        return 1
    n = int(m.group(1))
    return n if n > 0 else 1


def _player_index(teams: list[Mapping[str, Any]]) -> dict[str, int]:
    idx: dict[str, int] = {}
    for t in teams:
        try:
            pid = int(t["player"])
        except (KeyError, TypeError, ValueError):
            continue
        for key in (t.get("team"), t.get("slug"), t.get("name")):
            if key:
                idx[str(key).lower()] = pid
    return idx


def kill_log_counts(
    teams: list[Mapping[str, Any]],
    kills: list[Mapping[str, Any]] | None,
    feed: list[Mapping[str, Any]] | None,
) -> dict[int, DeathCounts]:
    """Lower bound from the kill list, or kill feed lines if that list is empty."""
    idx = _player_index(teams)
    acc: dict[int, DeathCounts] = {}
    events: list[Mapping[str, Any]]
    if kills:
        events = list(kills)
        source = "kills"
    else:
        events = [e for e in (feed or []) if str(e.get("kind") or "") == "kill"]
        source = "feed"
    for k in events:
        n = _count_in_text(str(k.get("text") or ""))
        killer = idx.get(str(k.get("killer") or k.get("team") or "").lower())
        victim = idx.get(str(k.get("victim") or "").lower())
        if victim is None and source == "feed":
            text = str(k.get("text") or "").lower()
            for name, pid in idx.items():
                if name and name in text and pid != killer:
                    victim = pid
                    break
        if killer is not None:
            _bump(acc, killer, killed=n)
        if victim is not None:
            _bump(acc, victim, lost=n)
    return acc


def with_snapshot(
    book: DeathBook,
    teams: list[Mapping[str, Any]],
    match: str = "",
    t: float = 0.0,
) -> DeathBook:
    """Fold this snapshot's living units into the book. First sighting is not a death."""
    match = str(match or "")
    t = parse_t(t)
    if t <= 0:
        t = parse_t(book.t)
    if new_sim(book.match, book.t, match, t):
        book = DeathBook(match=match, t=t)
    if not teams:
        return book
    curr = living_units(list(teams))
    curr_ids = {uid for uid, _o, _x, _z in curr}
    acc = {pid: c for pid, c in book.counts}
    dead = set(book.dead_ids)
    events: list[DeathEvent] = []
    for uid, owner, x, z in book.living:
        if uid in curr_ids or uid in dead:
            continue
        _bump(acc, owner, lost=1)
        dead.add(uid)
        killer = _nearest_enemy(curr, owner, x, z)
        if killer is not None:
            _bump(acc, killer, killed=1)
        events.append(DeathEvent(victim=owner, killer=killer))
    for team in teams:
        try:
            pid = int(team["player"])
        except (KeyError, TypeError, ValueError):
            continue
        for u in team.get("units") or []:
            hp = u.get("hp")
            if hp is None or float(hp) > 0:
                continue
            try:
                uid = int(u["id"])
            except (KeyError, TypeError, ValueError):
                continue
            if uid in dead:
                continue
            _bump(acc, pid, lost=1)
            dead.add(uid)
            killer = _nearest_enemy(curr, pid, float(u.get("x") or 0), float(u.get("z") or 0))
            if killer is not None:
                _bump(acc, killer, killed=1)
            events.append(DeathEvent(victim=pid, killer=killer))
    ranked = tuple(sorted(acc.items()))
    return DeathBook(
        match=match,
        t=t,
        counts=ranked,
        living=curr,
        dead_ids=frozenset(dead),
        last_events=tuple(events),
    )


def _stat_int(stats: Mapping[str, Any], *keys: str) -> int:
    for k in keys:
        if k in stats and stats[k] is not None:
            try:
                return int(stats[k])
            except (TypeError, ValueError):
                continue
    return 0


def overlay_stats(
    teams: list[dict[str, Any]],
    book: DeathBook,
    *,
    kills: list[Mapping[str, Any]] | None = None,
    feed: list[Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Write the best known killed/lost onto each team's stats (never shrink)."""
    logged = kill_log_counts(teams, kills, feed)
    out: list[dict[str, Any]] = []
    for t in teams:
        row = dict(t)
        try:
            pid = int(t["player"])
        except (KeyError, TypeError, ValueError):
            out.append(row)
            continue
        stats = dict(t.get("stats") or {})
        d = counts_of(book, pid)
        log = logged.get(pid, DeathCounts())
        stats["enemyUnitsKilled"] = max(
            _stat_int(stats, "enemyUnitsKilled", "unitsKilled", "killed"),
            d.killed,
            log.killed,
        )
        stats["unitsLost"] = max(
            _stat_int(stats, "unitsLost", "units_lost", "lost"),
            d.lost,
            log.lost,
        )
        row["stats"] = stats
        out.append(row)
    return out


def kills_from_events(
    events: tuple[DeathEvent, ...] | list[DeathEvent],
    teams: list[Mapping[str, Any]],
    t: float,
) -> list[dict[str, Any]]:
    """Ticker lines for deaths this tick, coalesced by killer → victim."""
    names: dict[int, tuple[str, str]] = {}
    for team in teams:
        try:
            pid = int(team["player"])
        except (KeyError, TypeError, ValueError):
            continue
        names[pid] = (str(team.get("team") or ""), str(team.get("name") or team.get("team") or "Unknown"))
    grouped = Counter((e.killer, e.victim) for e in events)
    out: list[dict[str, Any]] = []
    for (killer, victim), n in grouped.items():
        ks, kn = names.get(killer, ("", "Someone")) if killer is not None else ("", "Someone")
        vs, vn = names.get(victim, ("", "a soldier"))
        out.append(
            {
                "t": t,
                "killer": ks,
                "victim": vs,
                "text": f"{kn} killed {soldiers_phrase(n, vn)}",
            }
        )
    return out


def kills_from_counts(
    book: DeathBook,
    teams: list[Mapping[str, Any]],
    t: float,
) -> list[dict[str, Any]]:
    """Feed lines from the tally when the kill log was empty (late join / missed snaps)."""
    names: dict[int, tuple[str, str]] = {}
    for team in teams:
        try:
            pid = int(team["player"])
        except (KeyError, TypeError, ValueError):
            continue
        names[pid] = (str(team.get("team") or ""), str(team.get("name") or team.get("team") or "Unknown"))
    out: list[dict[str, Any]] = []
    for pid, c in book.counts:
        if c.killed <= 0:
            continue
        ks, kn = names.get(pid, ("", "Someone"))
        out.append(
            {
                "t": t,
                "killer": ks,
                "victim": "",
                "text": f"{kn} killed {soldiers_phrase(c.killed)}",
            }
        )
    return out


def merge_kills(
    existing: list[Mapping[str, Any]] | None,
    events: tuple[DeathEvent, ...] | list[DeathEvent],
    teams: list[Mapping[str, Any]],
    t: float,
) -> list[dict[str, Any]]:
    extra = kills_from_events(events, teams, t)
    def _row(k: Mapping[str, Any]) -> dict[str, Any]:
        row = dict(k)
        if row.get("text"):
            row["text"] = fix_soldier_plural(str(row["text"]))
        return row

    if not extra:
        return [_row(k) for k in (existing or [])][:40]
    seen = {(k.get("text"), k.get("t")) for k in extra}
    kept = [_row(k) for k in (existing or []) if (k.get("text"), k.get("t")) not in seen]
    return ([_row(k) for k in extra] + kept)[:40]


def book_to_json(book: DeathBook) -> dict[str, Any]:
    return {
        "match": book.match,
        "t": book.t,
        "counts": [[pid, {"killed": c.killed, "lost": c.lost}] for pid, c in book.counts],
        "living": [list(row) for row in book.living],
        "dead_ids": sorted(book.dead_ids),
    }


def book_from_json(raw: Mapping[str, Any] | None) -> DeathBook:
    if not raw:
        return DeathBook()
    counts: list[tuple[int, DeathCounts]] = []
    for pid, c in raw.get("counts") or []:
        blob = c if isinstance(c, Mapping) else {}
        counts.append(
            (int(pid), DeathCounts(int(blob.get("killed") or 0), int(blob.get("lost") or 0)))
        )
    living: list[tuple[int, int, float, float]] = []
    for row in raw.get("living") or []:
        if len(row) < 4:
            continue
        living.append((int(row[0]), int(row[1]), float(row[2]), float(row[3])))
    dead = frozenset(int(x) for x in (raw.get("dead_ids") or []))
    return DeathBook(
        match=str(raw.get("match") or ""),
        t=float(raw.get("t") or 0),
        counts=tuple(counts),
        living=tuple(living),
        dead_ids=dead,
    )
