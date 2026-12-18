"""Match chronicle: everything that happens, not movement ticks.

Frozen EventBook. Kills, trains, gathers, rejects, diplomacy, victory.
Feed and standings read this list. Walking never becomes a line.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from web.deaths import drop_superseded_losses, fix_soldier_plural, is_kill_credit_line, near_kill_row, project_kill_ledger, recase_team_names, sim_t, soldiers_phrase
from arena.stances import stance_text
from web.feed import team_may_see_feed
from web.labels import labeled_role
from web.rejects import collected_rejects, feed_item_for_reject

EVENT_KINDS = frozenset({"kill", "train", "gather", "reject", "diplomacy", "victory"})
FEED_KINDS = frozenset({"kill", "reject", "victory", "github"})
GATHER_MIN = 40.0


@dataclass(frozen=True)
class ArenaEvent:
    """One thing that happened. SPEC-shaped enough for /api/state and /logs."""

    id: str
    match: str
    t: float
    kind: str
    text: str
    team: str | None = None
    player: int | None = None
    data: tuple[tuple[str, str], ...] = ()
    step: int | None = None


@dataclass(frozen=True)
class EventBook:
    match: str = ""
    t: float = 0.0
    seq: int = 0
    unit_ids: frozenset[int] = field(default_factory=frozenset)
    res: tuple[tuple[int, float, float, float, float], ...] = ()
    diplomacy: tuple[tuple[int, tuple[tuple[str, str], ...]], ...] = ()
    reject_keys: frozenset[str] = field(default_factory=frozenset)
    victories: frozenset[str] = field(default_factory=frozenset)
    pending_gather: tuple[tuple[int, str, float], ...] = ()
    events: tuple[ArenaEvent, ...] = ()


def event_to_json(item: ArenaEvent) -> dict[str, Any]:
    return {
        "id": item.id,
        "match": item.match,
        "t": item.t,
        "kind": item.kind,
        "text": fix_soldier_plural(item.text),
        "team": item.team,
        "player": item.player,
        "data": dict(item.data),
        "step": item.step,
        "rejected": item.kind == "reject",
    }


def feed_item_for_event(item: ArenaEvent) -> dict[str, Any]:
    row = event_to_json(item)
    if item.kind == "reject":
        row["source"] = dict(item.data).get("source") or "order"
        row["error"] = dict(item.data).get("error") or item.text
    return row


def _pid(team: Mapping[str, Any]) -> int | None:
    try:
        return int(team["player"])
    except (KeyError, TypeError, ValueError):
        return None


def _slug(team: Mapping[str, Any]) -> str:
    return str(team.get("team") or team.get("slug") or team.get("name") or "")


def _name(team: Mapping[str, Any]) -> str:
    return str(team.get("name") or team.get("team") or "Unknown")


def _unit_ids(teams: list[Mapping[str, Any]]) -> frozenset[int]:
    out: set[int] = set()
    for t in teams:
        for u in t.get("units") or []:
            hp = u.get("hp")
            if hp is not None and float(hp) <= 0:
                continue
            try:
                out.add(int(u["id"]))
            except (KeyError, TypeError, ValueError):
                continue
    return frozenset(out)


def _res_row(teams: list[Mapping[str, Any]]) -> tuple[tuple[int, float, float, float, float], ...]:
    rows: list[tuple[int, float, float, float, float]] = []
    for t in teams:
        pid = _pid(t)
        if pid is None:
            continue
        r = t.get("res") or {}
        rows.append(
            (
                pid,
                float(r.get("food") or 0),
                float(r.get("wood") or 0),
                float(r.get("stone") or 0),
                float(r.get("metal") or 0),
            )
        )
    return tuple(rows)


def _dip_row(teams: list[Mapping[str, Any]]) -> tuple[tuple[int, tuple[tuple[str, str], ...]], ...]:
    rows = []
    for t in teams:
        pid = _pid(t)
        if pid is None:
            continue
        dip = t.get("diplomacy") or {}
        pairs = tuple(sorted((str(k), str(v)) for k, v in dip.items()))
        rows.append((pid, pairs))
    return tuple(rows)


def _index(teams: list[Mapping[str, Any]]) -> dict[int, Mapping[str, Any]]:
    out: dict[int, Mapping[str, Any]] = {}
    for t in teams:
        pid = _pid(t)
        if pid is not None:
            out[pid] = t
    return out


def _kind_label(unit: Mapping[str, Any]) -> str:
    role = labeled_role(str(unit.get("kind") or ""), list(unit.get("cls") or []))
    if role == "civilian":
        return "civilian"
    kind = str(unit.get("kind") or "soldier").replace("_", " ")
    return kind


def _push(
    acc: list[ArenaEvent],
    book: EventBook,
    match: str,
    *,
    kind: str,
    text: str,
    t: float,
    team: str | None = None,
    player: int | None = None,
    data: Mapping[str, Any] | None = None,
    step: int | None = None,
) -> None:
    pid = player
    if pid is not None and not isinstance(pid, int):
        try:
            pid = int(pid)
        except (TypeError, ValueError):
            pid = None
    n = book.seq + len(acc) + 1
    acc.append(
        ArenaEvent(
            id=f"{match}-{n}-{kind}",
            match=match,
            t=t,
            kind=kind,
            text=text,
            team=team,
            player=pid,
            data=tuple((str(k), str(v)) for k, v in (data or {}).items()),
            step=step,
        )
    )


def with_snapshot(
    book: EventBook,
    snap: Mapping[str, Any],
    death_events: tuple[Any, ...] | list[Any] = (),
) -> EventBook:
    """Fold this snap into the chronicle. First sighting is not a train or a death."""
    match = str(snap.get("match") or "")
    t = sim_t(snap, fallback=book.t)
    if match != book.match or (book.t > 0 and t > 0 and t + 0.05 < book.t):
        book = EventBook(match=match, t=t)
    teams = list(snap.get("teams") or [])
    if not teams:
        return book
    step = int(snap.get("step") or 0)
    idx = _index(teams)
    acc: list[ArenaEvent] = []
    first = not book.unit_ids and not book.res

    have_kill = {(e.text, float(e.t)) for e in book.events if e.kind == "kill"}
    known_rows: list[dict[str, Any]] = []
    for e in book.events:
        if e.kind != "kill":
            continue
        data = dict(e.data)
        known_rows.append(
            {
                "t": e.t,
                "text": e.text,
                "killer": data.get("killer") or e.team or "",
                "victim": data.get("victim") or "",
            }
        )

    def _note(text: str, kt: float, killer: str, victim: str) -> bool:
        row = {"t": kt, "text": text, "killer": killer, "victim": victim}
        if (text, kt) in have_kill or near_kill_row(known_rows, row):
            return False
        have_kill.add((text, kt))
        known_rows.append(row)
        return True

    for raw in snap.get("kills") or []:
        if not isinstance(raw, Mapping):
            continue
        text = recase_team_names(str(raw.get("text") or ""), teams)
        kt = float(raw.get("t") or t)
        killer = str(raw.get("killer") or raw.get("team") or "")
        victim = str(raw.get("victim") or "")
        if not text or not _note(text, kt, killer, victim):
            continue
        _push(
            acc,
            book,
            match,
            kind="kill",
            text=text,
            t=kt,
            team=killer or None,
            player=raw.get("player") if raw.get("player") is not None else None,
            data={"victim": victim, "killer": killer},
            step=step,
        )
    if death_events:
        grouped: dict[tuple[int | None, int], int] = {}
        for ev in death_events:
            key = (getattr(ev, "killer", None), getattr(ev, "victim", None))
            grouped[key] = grouped.get(key, 0) + 1
        for (killer, victim), n in grouped.items():
            kt = idx.get(killer) if killer is not None else None
            vt = idx.get(victim) if victim is not None else None
            kn = _name(kt) if kt else ""
            vn = _name(vt) if vt else "a soldier"
            ks = _slug(kt) if kt else None
            vs = _slug(vt) if vt else None
            if killer is None or kt is None:
                text = f"{soldiers_phrase(n, vn)} lost"
                team_slug = vs
                killer_slug = ""
            else:
                text = f"{kn} killed {soldiers_phrase(n, vn)}"
                team_slug = ks
                killer_slug = ks or ""
            text = recase_team_names(text, teams)
            if not _note(text, float(t), killer_slug or "", vs or ""):
                continue
            _push(
                acc,
                book,
                match,
                kind="kill",
                text=text,
                t=t,
                team=team_slug,
                player=killer if killer is not None else victim,
                data={"victim": vs or "", "killer": killer_slug, "n": n, "loss": killer is None},
                step=step,
            )

    curr_ids = _unit_ids(teams)
    if not first:
        new_ids = curr_ids - book.unit_ids
        if new_ids:
            for team in teams:
                pid = _pid(team)
                spawned = []
                for u in team.get("units") or []:
                    try:
                        uid = int(u["id"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    if uid in new_ids and (u.get("hp") is None or float(u.get("hp") or 0) > 0):
                        spawned.append(u)
                if not spawned:
                    continue
                labels: dict[str, int] = {}
                for u in spawned:
                    labels[_kind_label(u)] = labels.get(_kind_label(u), 0) + 1
                bits = ", ".join(f"{n} {k}" for k, n in labels.items())
                _push(
                    acc,
                    book,
                    match,
                    kind="train",
                    text=f"{_name(team)} trained {bits}",
                    t=t,
                    team=_slug(team),
                    player=pid,
                    data={"n": len(spawned)},
                    step=step,
                )

    curr_res = _res_row(teams)
    prev_res = {row[0]: row[1:] for row in book.res}
    pending = {(pid, res): amt for pid, res, amt in book.pending_gather}
    if not first:
        for pid, food, wood, stone, metal in curr_res:
            old = prev_res.get(pid, (0.0, 0.0, 0.0, 0.0))
            for res, now, was in (
                ("food", food, old[0]),
                ("wood", wood, old[1]),
                ("stone", stone, old[2]),
                ("metal", metal, old[3]),
            ):
                delta = now - was
                if delta <= 0.05:
                    continue
                pending[(pid, res)] = pending.get((pid, res), 0.0) + delta
    flushed: list[tuple[int, str]] = []
    for (pid, res), amt in list(pending.items()):
        if amt < GATHER_MIN:
            continue
        team = idx.get(pid)
        if team is None:
            continue
        _push(
            acc,
            book,
            match,
            kind="gather",
            text=f"{_name(team)} gathered {int(amt)} {res}",
            t=t,
            team=_slug(team),
            player=pid,
            data={"resource": res, "amount": int(amt)},
            step=step,
        )
        flushed.append((pid, res))
    for key in flushed:
        pending.pop(key, None)

    curr_dip = _dip_row(teams)
    prev_dip = {pid: dict(pairs) for pid, pairs in book.diplomacy}
    if not first:
        for pid, pairs in curr_dip:
            before = prev_dip.get(pid, {})
            after = dict(pairs)
            for other, st in after.items():
                if before.get(other) == st:
                    continue
                team = idx.get(pid)
                other_t = idx.get(int(other)) if str(other).isdigit() else None
                other_n = _name(other_t) if other_t else f"player {other}"
                prev = before.get(other, "unknown")
                _push(
                    acc,
                    book,
                    match,
                    kind="diplomacy",
                    text=stance_text(_name(team) if team else "Team", other_n, prev, st),
                    t=t,
                    team=_slug(team) if team else None,
                    player=pid,
                    data={"other": other, "stance": st},
                    step=step,
                )

    seen = set(book.reject_keys)
    for item in collected_rejects(snap):
        key = f"{item.player}:{item.source}:{item.sha or ''}:{item.error}:{item.step}"
        if key in seen:
            continue
        seen.add(key)
        feed = feed_item_for_reject(item)
        _push(
            acc,
            book,
            match,
            kind="reject",
            text=str(feed.get("text") or item.error),
            t=item.t,
            team=item.team,
            player=item.player,
            data={"source": item.source, "error": item.error},
            step=item.step,
        )

    wins = set(book.victories)
    for team in teams:
        st = str(team.get("state") or "")
        slug = _slug(team)
        if st == "won" and slug not in wins:
            wins.add(slug)
            _push(
                acc,
                book,
                match,
                kind="victory",
                text=f"{_name(team)} wins",
                t=t,
                team=slug,
                player=_pid(team),
                step=step,
            )
    for raw in snap.get("feed") or []:
        if not isinstance(raw, Mapping) or str(raw.get("kind") or "") != "victory":
            continue
        slug = str(raw.get("team") or "")
        text = str(raw.get("text") or "")
        mark = slug or text
        if not mark or mark in wins:
            continue
        wins.add(mark)
        _push(
            acc,
            book,
            match,
            kind="victory",
            text=text or f"{slug} wins",
            t=float(raw.get("t") or t),
            team=slug or None,
            player=raw.get("player") if raw.get("player") is not None else None,
            step=step,
        )

    pending_t = tuple((pid, res, amt) for (pid, res), amt in pending.items())
    seq = book.seq + len(acc)
    merged = list(acc) + list(book.events)
    kill_like = [e for e in merged if e.kind == "kill" or is_kill_credit_line(e.text)]
    other = [e for e in merged if e.kind != "kill" and not is_kill_credit_line(e.text)]
    _, _, kill_events = project_kill_ledger(
        [],
        [],
        [event_to_json(e) for e in kill_like],
        teams,
        t,
        match=match,
        fill_gaps=False,
    )
    rebuilt: list[ArenaEvent] = []
    for raw in kill_events:
        pid = raw.get("player")
        try:
            pid_i = int(pid) if pid not in (None, "") else None
        except (TypeError, ValueError):
            pid_i = None
        step_n = raw.get("step")
        try:
            step_i = int(step_n) if step_n not in (None, "") else step
        except (TypeError, ValueError):
            step_i = step
        data = raw.get("data") or {}
        if not isinstance(data, dict):
            data = {}
        rebuilt.append(
            ArenaEvent(
                id=str(raw.get("id") or f"{match}-{len(rebuilt)+1}-kill"),
                match=match,
                t=float(raw.get("t") or t),
                kind="kill",
                text=str(raw.get("text") or ""),
                team=raw.get("team"),
                player=pid_i,
                data=tuple(sorted((str(k), str(v)) for k, v in data.items())),
                step=step_i,
            )
        )
    events = tuple(drop_superseded_losses(rebuilt + other))
    return EventBook(
        match=match,
        t=t,
        seq=seq,
        unit_ids=curr_ids,
        res=curr_res,
        diplomacy=curr_dip,
        reject_keys=frozenset(seen),
        victories=frozenset(wins),
        pending_gather=pending_t,
        events=events[:240],
    )


def events_for_player(
    events: tuple[ArenaEvent, ...] | list[ArenaEvent],
    player: int,
    slug: str,
    name: str = "",
    *,
    match_ended: bool = False,
) -> list[ArenaEvent]:
    """Own events plus match-end victory. Rival-on-rival fights stay off the team's log."""
    out: list[ArenaEvent] = []
    for e in events:
        data = dict(e.data)
        raw = {
            "kind": e.kind,
            "text": e.text,
            "team": e.team,
            "player": e.player,
            "killer": data.get("killer") or e.team,
            "victim": data.get("victim"),
            "data": data,
            "rejected": e.kind == "reject",
            "source": data.get("source"),
        }
        if team_may_see_feed(raw, player, slug, name, match_ended=match_ended):
            out.append(e)
    return out


def feed_from_events(events: tuple[ArenaEvent, ...] | list[ArenaEvent]) -> list[dict[str, Any]]:
    return [feed_item_for_event(e) for e in events if e.kind in FEED_KINDS]
