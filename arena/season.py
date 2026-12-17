"""Season stats across all ended matches, and per-match highlights. Pure functions."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from statistics import mean

from arena.history import MatchRecord, TeamResult


@dataclass(frozen=True)
class TeamSeason:
    slug: str
    name: str
    color: str
    matches: int
    wins: int
    win_rate: float
    mean_placement: float
    kills: int
    losses: int
    kd: float
    avg_food: float
    avg_wood: float
    avg_stone: float
    avg_metal: float
    avg_gathered: float
    avg_army: float
    avg_pop: float
    cc_destroyed: int
    cc_lost: int
    match_ids: tuple[str, ...]
    win_ids: tuple[str, ...]


@dataclass(frozen=True)
class RoundTrend:
    slug: str
    round: int
    matches: int
    wins: int
    mean_placement: float
    kills: float
    losses: float
    kd: float
    gathered: float
    army: float
    pop: float


@dataclass(frozen=True)
class SeasonStats:
    matches: int
    rounds: tuple[int, ...]
    teams: tuple[TeamSeason, ...]
    trend: tuple[RoundTrend, ...]


@dataclass(frozen=True)
class Leader:
    slug: str
    name: str
    color: str
    value: int


@dataclass(frozen=True)
class Highlights:
    winner: Leader | None
    duration_s: float
    top_killer: Leader | None
    top_gatherer: Leader | None
    teams: int


def kd_ratio(kills: float, losses: float) -> float:
    """Kills per loss, rounded to 2 places; zero losses count as one."""
    return round(kills / max(losses, 1), 2)


def _avg(values: Sequence[float]) -> float:
    return round(float(mean(values)), 1) if values else 0.0


def _ended(records: Sequence[MatchRecord]) -> tuple[MatchRecord, ...]:
    return tuple(record for record in records if record.status == "ended" and record.results)


def team_season(slug: str, rows: Sequence[tuple[MatchRecord, TeamResult]]) -> TeamSeason:
    """One team's season totals and averages from its ``(match, result)`` rows."""
    results = [result for _, result in rows]
    wins = [match.id for match, result in rows if result.result == "win"]
    kills = sum(result.kills for result in results)
    losses = sum(result.losses for result in results)
    first = results[0]
    return TeamSeason(
        slug=slug, name=first.name, color=first.color,
        matches=len(results), wins=len(wins),
        win_rate=round(len(wins) / len(results), 2),
        mean_placement=_avg([result.placement for result in results]),
        kills=kills, losses=losses, kd=kd_ratio(kills, losses),
        avg_food=_avg([result.food for result in results]),
        avg_wood=_avg([result.wood for result in results]),
        avg_stone=_avg([result.stone for result in results]),
        avg_metal=_avg([result.metal for result in results]),
        avg_gathered=_avg([result.gathered for result in results]),
        avg_army=_avg([result.army_peak for result in results]),
        avg_pop=_avg([result.pop_peak for result in results]),
        cc_destroyed=sum(result.cc_destroyed for result in results),
        cc_lost=sum(result.cc_lost for result in results),
        match_ids=tuple(match.id for match, _ in rows), win_ids=tuple(wins),
    )


def round_trend(
    slug: str, round_number: int, results: Sequence[TeamResult]
) -> RoundTrend:
    """One team's averages over its matches in one round."""
    kills = _avg([result.kills for result in results])
    losses = _avg([result.losses for result in results])
    return RoundTrend(
        slug=slug, round=round_number, matches=len(results),
        wins=sum(1 for result in results if result.result == "win"),
        mean_placement=_avg([result.placement for result in results]),
        kills=kills, losses=losses, kd=kd_ratio(kills, losses),
        gathered=_avg([result.gathered for result in results]),
        army=_avg([result.army_peak for result in results]),
        pop=_avg([result.pop_peak for result in results]),
    )


def build_season(records: Sequence[MatchRecord]) -> SeasonStats:
    """Season table (by wins, then K/D, then placement) and per-round trends."""
    ended = _ended(records)
    by_team: dict[str, list[tuple[MatchRecord, TeamResult]]] = {}
    for record in sorted(ended, key=lambda record: (record.round or 0, record.id)):
        for result in record.results:
            by_team.setdefault(result.slug, []).append((record, result))
    teams = sorted(
        (team_season(slug, rows) for slug, rows in by_team.items()),
        key=lambda team: (-team.wins, -team.kd, team.mean_placement, team.slug),
    )
    trend: list[RoundTrend] = []
    rounds = sorted({record.round for record in ended if record.round is not None})
    for slug, rows in sorted(by_team.items()):
        for round_number in rounds:
            round_results = [result for match, result in rows if match.round == round_number]
            if round_results:
                trend.append(round_trend(slug, round_number, round_results))
    return SeasonStats(len(ended), tuple(rounds), tuple(teams), tuple(trend))


def _leader(result: TeamResult | None, value: int | None = None) -> Leader | None:
    if result is None:
        return None
    return Leader(result.slug, result.name, result.color, result.gathered if value is None else value)


def match_highlights(record: MatchRecord) -> Highlights:
    """Winner, top killer and top gatherer of one match (ties go to the better placement)."""
    results = record.results
    killer = max(results, key=lambda result: (result.kills, -result.placement), default=None)
    gatherer = max(results, key=lambda result: (result.gathered, -result.placement), default=None)
    winner = next((result for result in results if result.slug == record.winner), None)
    return Highlights(
        winner=_leader(winner, winner.placement if winner else 0),
        duration_s=record.duration_s,
        top_killer=_leader(killer, killer.kills if killer else 0),
        top_gatherer=_leader(gatherer),
        teams=len(results),
    )
