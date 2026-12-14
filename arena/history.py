"""Match history model: frozen dataclasses and pure derivation.

No I/O here. `arena.history_db` loads rows into `RawMatch` and stores the
`MatchRecord` this module returns.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

RESOURCES = ("food", "wood", "stone", "metal")
MILITARY_CLASSES = frozenset({"melee", "ranged", "siege", "champion", "cavalry", "hero"})
# Only in-game public facts become key events; bot/github/linear/runner rows can
# name a team's strategy, so they never reach history.
KEY_EVENT_KINDS = frozenset({"game", "diplomacy", "admin"})
CIVIC_CENTRE = "civic_centre"


@dataclass(frozen=True)
class RawTeam:
    slug: str
    name: str
    color: str
    civ: str
    player_id: int
    bot_sha: str | None


@dataclass(frozen=True)
class RawSample:
    t_game: float
    slug: str
    data: Mapping[str, Any]


@dataclass(frozen=True)
class RawEvent:
    t_game: float
    team: str | None
    kind: str
    text: str
    data: Mapping[str, Any]


@dataclass(frozen=True)
class RawMatch:
    id: str
    map: str | None
    round: int | None
    status: str
    seed: int | None
    started_at: str | None
    ended_at: str | None
    winner: str | None
    teams: tuple[RawTeam, ...]
    stats: tuple[RawSample, ...]
    snapshots: tuple[RawSample, ...]
    events: tuple[RawEvent, ...]


@dataclass(frozen=True)
class SeriesPoint:
    t: float
    food: int
    wood: int
    stone: int
    metal: int
    pop: int
    army: int
    buildings: int
    kills: int
    losses: int
    cc_destroyed: int
    cc_lost: int

    @property
    def gathered(self) -> int:
        return self.food + self.wood + self.stone + self.metal


@dataclass(frozen=True)
class KeyEvent:
    t: float
    team: str | None
    kind: str
    text: str


@dataclass(frozen=True)
class TeamResult:
    slug: str
    name: str
    color: str
    civ: str
    placement: int
    result: str
    bot_sha: str | None
    kills: int
    losses: int
    food: int
    wood: int
    stone: int
    metal: int
    pop_peak: int
    army_peak: int
    buildings_peak: int
    cc_destroyed: int
    cc_lost: int

    @property
    def gathered(self) -> int:
        return self.food + self.wood + self.stone + self.metal


@dataclass(frozen=True)
class MatchRecord:
    id: str
    map: str | None
    round: int | None
    status: str
    seed: int | None
    started_at: str | None
    ended_at: str | None
    duration_s: float
    winner: str | None
    results: tuple[TeamResult, ...]
    series: Mapping[str, tuple[SeriesPoint, ...]] = field(default_factory=dict)
    events: tuple[KeyEvent, ...] = ()


@dataclass(frozen=True)
class MatchSummary:
    id: str
    map: str | None
    round: int | None
    status: str
    ended_at: str | None
    duration_s: float
    winner: str | None
    teams: tuple[str, ...]


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def is_military(cls: Sequence[str] | None) -> bool:
    return bool(MILITARY_CLASSES.intersection(cls or ()))


def count_army(units: Sequence[Mapping[str, Any]]) -> int:
    return sum(1 for u in units if is_military(u.get("cls")))


def _nearest_sample(
    samples: Sequence[RawSample], t_game: float
) -> RawSample | None:
    best: RawSample | None = None
    for s in samples:
        if s.t_game <= t_game and (best is None or s.t_game >= best.t_game):
            best = s
    return best


def cc_events(events: Sequence[RawEvent]) -> tuple[RawEvent, ...]:
    return tuple(
        e
        for e in events
        if e.kind == "game" and e.data.get("building") == CIVIC_CENTRE
    )


def cc_credit(
    event: RawEvent, slugs: Sequence[str]
) -> str | None:
    """Who gets credit for a destroyed civic centre: explicit `by`, else the
    only other team in a two-team match, else nobody."""
    by = event.data.get("by")
    if isinstance(by, str) and by in slugs and by != event.team:
        return by
    others = [s for s in slugs if s != event.team]
    return others[0] if len(others) == 1 else None


def build_series(
    raw: RawMatch, slug: str
) -> tuple[SeriesPoint, ...]:
    stats = sorted((s for s in raw.stats if s.slug == slug), key=lambda s: s.t_game)
    snaps = [s for s in raw.snapshots if s.slug == slug]
    slugs = [t.slug for t in raw.teams]
    ccs = cc_events(raw.events)
    points: list[SeriesPoint] = []
    for sample in stats:
        d = sample.data
        gathered = d.get("resourcesGathered") or {}
        snap = _nearest_sample(snaps, sample.t_game)
        sd = snap.data if snap else {}
        me = sd.get("me") or {}
        units = sd.get("units") or []
        pop = d.get("pop", me.get("pop", len(units)))
        army = d.get("army", count_army(units))
        buildings = d.get("buildings", len(sd.get("buildings") or []))
        lost = sum(
            1 for e in ccs if e.team == slug and e.t_game <= sample.t_game
        )
        taken = sum(
            1
            for e in ccs
            if e.t_game <= sample.t_game and cc_credit(e, slugs) == slug
        )
        points.append(
            SeriesPoint(
                t=float(sample.t_game),
                food=_int(gathered.get("food")),
                wood=_int(gathered.get("wood")),
                stone=_int(gathered.get("stone")),
                metal=_int(gathered.get("metal")),
                pop=_int(pop),
                army=_int(army),
                buildings=_int(buildings),
                kills=_int(d.get("enemyUnitsKilled")),
                losses=_int(d.get("unitsLost")),
                cc_destroyed=taken,
                cc_lost=lost,
            )
        )
    return tuple(points)


def is_eliminated(points: Sequence[SeriesPoint]) -> bool:
    return bool(points) and points[-1].pop == 0 and points[-1].cc_lost > 0


def placement_order(
    slugs: Sequence[str],
    series: Mapping[str, Sequence[SeriesPoint]],
    winner: str | None,
) -> tuple[str, ...]:
    """Winner first; then teams still standing, then by final pop and kills."""

    def key(slug: str) -> tuple[int, int, int, int, str]:
        pts = series.get(slug) or ()
        last = pts[-1] if pts else None
        return (
            0 if slug == winner else 1,
            1 if is_eliminated(pts) else 0,
            -(last.pop if last else 0),
            -(last.kills if last else 0),
            slug,
        )

    return tuple(sorted(slugs, key=key))


def build_results(
    raw: RawMatch, series: Mapping[str, Sequence[SeriesPoint]]
) -> tuple[TeamResult, ...]:
    order = placement_order([t.slug for t in raw.teams], series, raw.winner)
    by_slug = {t.slug: t for t in raw.teams}
    out: list[TeamResult] = []
    for place, slug in enumerate(order, start=1):
        team = by_slug[slug]
        pts = series.get(slug) or ()
        last = pts[-1] if pts else None
        result = (
            "win"
            if slug == raw.winner
            else "eliminated" if is_eliminated(pts) else "loss"
        )
        out.append(
            TeamResult(
                slug=slug,
                name=team.name,
                color=team.color,
                civ=team.civ,
                placement=place,
                result=result,
                bot_sha=team.bot_sha,
                kills=last.kills if last else 0,
                losses=last.losses if last else 0,
                food=last.food if last else 0,
                wood=last.wood if last else 0,
                stone=last.stone if last else 0,
                metal=last.metal if last else 0,
                pop_peak=max((p.pop for p in pts), default=0),
                army_peak=max((p.army for p in pts), default=0),
                buildings_peak=max((p.buildings for p in pts), default=0),
                cc_destroyed=last.cc_destroyed if last else 0,
                cc_lost=last.cc_lost if last else 0,
            )
        )
    return tuple(out)


def display_names(text: str, names: Mapping[str, str]) -> str:
    """Swap team slugs in event text for display names (longest slug first)."""
    for slug in sorted(names, key=len, reverse=True):
        text = re.sub(rf"\b{re.escape(slug)}\b", names[slug], text, flags=re.IGNORECASE)
    return text


def build_key_events(
    raw: RawMatch, series: Mapping[str, Sequence[SeriesPoint]]
) -> tuple[KeyEvent, ...]:
    names = {t.slug: t.name for t in raw.teams}
    events = [
        KeyEvent(e.t_game, e.team, e.kind, display_names(e.text, names))
        for e in raw.events
        if e.kind in KEY_EVENT_KINDS
    ]
    first_blood = min(
        (
            (p.t, slug)
            for slug, pts in series.items()
            for p in pts
            if p.kills > 0
        ),
        default=None,
    )
    if first_blood:
        t, slug = first_blood
        events.append(
            KeyEvent(t, slug, "derived", f"First blood: {names.get(slug, slug)} gets the first kill")
        )
    return tuple(sorted(events, key=lambda e: (e.t, e.kind, e.text)))


def build_match_record(raw: RawMatch) -> MatchRecord:
    series = {t.slug: build_series(raw, t.slug) for t in raw.teams}
    duration = max(
        (p.t for pts in series.values() for p in pts),
        default=0.0,
    )
    return MatchRecord(
        id=raw.id,
        map=raw.map,
        round=raw.round,
        status=raw.status,
        seed=raw.seed,
        started_at=raw.started_at,
        ended_at=raw.ended_at,
        duration_s=duration,
        winner=raw.winner,
        results=build_results(raw, series),
        series=series,
        events=build_key_events(raw, series),
    )


def summarize(record: MatchRecord) -> MatchSummary:
    return MatchSummary(
        id=record.id,
        map=record.map,
        round=record.round,
        status=record.status,
        ended_at=record.ended_at,
        duration_s=record.duration_s,
        winner=record.winner,
        teams=tuple(r.slug for r in record.results),
    )
