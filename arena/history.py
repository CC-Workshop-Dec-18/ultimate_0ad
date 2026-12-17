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
    """One stats sample for one team. ``t`` is game seconds; ``cc_*`` count civic centres."""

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
        """Total resources gathered so far."""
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
        """Total resources gathered over the match."""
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
    """True if any of the classes in ``cls`` is a military class."""
    return bool(MILITARY_CLASSES.intersection(cls or ()))


def count_army(units: Sequence[Mapping[str, Any]]) -> int:
    """How many of ``units`` are military."""
    return sum(1 for unit in units if is_military(unit.get("cls")))


def _nearest_sample(
    samples: Sequence[RawSample], t_game: float
) -> RawSample | None:
    best: RawSample | None = None
    for sample in samples:
        if sample.t_game <= t_game and (best is None or sample.t_game >= best.t_game):
            best = sample
    return best


def cc_events(events: Sequence[RawEvent]) -> tuple[RawEvent, ...]:
    """Game events about a civic centre (destroyed or captured)."""
    return tuple(
        event
        for event in events
        if event.kind == "game" and event.data.get("building") == CIVIC_CENTRE
    )


def cc_credit(
    event: RawEvent, slugs: Sequence[str]
) -> str | None:
    """Who gets credit for a destroyed civic centre: explicit `by`, else the
    only other team in a two-team match, else nobody."""
    credited = event.data.get("by")
    if isinstance(credited, str) and credited in slugs and credited != event.team:
        return credited
    others = [slug for slug in slugs if slug != event.team]
    return others[0] if len(others) == 1 else None


def build_series(
    raw: RawMatch, slug: str
) -> tuple[SeriesPoint, ...]:
    """One point per stats sample for ``slug``, filled in from the nearest earlier snapshot."""
    stats = sorted(
        (sample for sample in raw.stats if sample.slug == slug), key=lambda sample: sample.t_game
    )
    snapshots = [sample for sample in raw.snapshots if sample.slug == slug]
    slugs = [team.slug for team in raw.teams]
    civic_centre_events = cc_events(raw.events)
    points: list[SeriesPoint] = []
    for sample in stats:
        stats_data = sample.data
        gathered = stats_data.get("resourcesGathered") or {}
        snapshot = _nearest_sample(snapshots, sample.t_game)
        snapshot_data = snapshot.data if snapshot else {}
        me = snapshot_data.get("me") or {}
        units = snapshot_data.get("units") or []
        pop = stats_data.get("pop", me.get("pop", len(units)))
        army = stats_data.get("army", count_army(units))
        buildings = stats_data.get("buildings", len(snapshot_data.get("buildings") or []))
        lost = sum(
            1
            for event in civic_centre_events
            if event.team == slug and event.t_game <= sample.t_game
        )
        taken = sum(
            1
            for event in civic_centre_events
            if event.t_game <= sample.t_game and cc_credit(event, slugs) == slug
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
                kills=_int(stats_data.get("enemyUnitsKilled")),
                losses=_int(stats_data.get("unitsLost")),
                cc_destroyed=taken,
                cc_lost=lost,
            )
        )
    return tuple(points)


def is_eliminated(points: Sequence[SeriesPoint]) -> bool:
    """Out of the match: no population left and at least one civic centre lost."""
    return bool(points) and points[-1].pop == 0 and points[-1].cc_lost > 0


def placement_order(
    slugs: Sequence[str],
    series: Mapping[str, Sequence[SeriesPoint]],
    winner: str | None,
) -> tuple[str, ...]:
    """Winner first; then teams still standing, then by final pop and kills."""

    def rank(slug: str) -> tuple[int, int, int, int, str]:
        points = series.get(slug) or ()
        last = points[-1] if points else None
        return (
            0 if slug == winner else 1,
            1 if is_eliminated(points) else 0,
            -(last.pop if last else 0),
            -(last.kills if last else 0),
            slug,
        )

    return tuple(sorted(slugs, key=rank))


def build_results(
    raw: RawMatch, series: Mapping[str, Sequence[SeriesPoint]]
) -> tuple[TeamResult, ...]:
    """One result per team, in placement order, from each team's final series point."""
    order = placement_order([team.slug for team in raw.teams], series, raw.winner)
    by_slug = {team.slug: team for team in raw.teams}
    results: list[TeamResult] = []
    for place, slug in enumerate(order, start=1):
        team = by_slug[slug]
        points = series.get(slug) or ()
        last = points[-1] if points else None
        result = (
            "win"
            if slug == raw.winner
            else "eliminated" if is_eliminated(points) else "loss"
        )
        results.append(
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
                pop_peak=max((point.pop for point in points), default=0),
                army_peak=max((point.army for point in points), default=0),
                buildings_peak=max((point.buildings for point in points), default=0),
                cc_destroyed=last.cc_destroyed if last else 0,
                cc_lost=last.cc_lost if last else 0,
            )
        )
    return tuple(results)


def display_names(text: str, names: Mapping[str, str]) -> str:
    """Swap team slugs in event text for display names (longest slug first)."""
    for slug in sorted(names, key=len, reverse=True):
        text = re.sub(rf"\b{re.escape(slug)}\b", names[slug], text, flags=re.IGNORECASE)
    return text


def build_key_events(
    raw: RawMatch, series: Mapping[str, Sequence[SeriesPoint]]
) -> tuple[KeyEvent, ...]:
    """Public in-game events (slugs shown as team names) plus a derived first-blood event."""
    names = {team.slug: team.name for team in raw.teams}
    events = [
        KeyEvent(event.t_game, event.team, event.kind, display_names(event.text, names))
        for event in raw.events
        if event.kind in KEY_EVENT_KINDS
    ]
    first_blood = min(
        (
            (point.t, slug)
            for slug, points in series.items()
            for point in points
            if point.kills > 0
        ),
        default=None,
    )
    if first_blood:
        first_kill_seconds, slug = first_blood
        events.append(
            KeyEvent(
                first_kill_seconds,
                slug,
                "derived",
                f"First blood: {names.get(slug, slug)} gets the first kill",
            )
        )
    return tuple(sorted(events, key=lambda event: (event.t, event.kind, event.text)))


def build_match_record(raw: RawMatch) -> MatchRecord:
    """Derive the stored record (series, results, key events) from raw rows."""
    series = {team.slug: build_series(raw, team.slug) for team in raw.teams}
    duration = max(
        (point.t for points in series.values() for point in points),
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
    """The list-page view of a record."""
    return MatchSummary(
        id=record.id,
        map=record.map,
        round=record.round,
        status=record.status,
        ended_at=record.ended_at,
        duration_s=record.duration_s,
        winner=record.winner,
        teams=tuple(result.slug for result in record.results),
    )
