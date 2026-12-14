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
    return round(kills / max(losses, 1), 2)


def _avg(values: Sequence[float]) -> float:
    return round(float(mean(values)), 1) if values else 0.0


def _ended(records: Sequence[MatchRecord]) -> tuple[MatchRecord, ...]:
    return tuple(r for r in records if r.status == "ended" and r.results)


def team_season(slug: str, rows: Sequence[tuple[MatchRecord, TeamResult]]) -> TeamSeason:
    results = [r for _, r in rows]
    wins = [m.id for m, r in rows if r.result == "win"]
    kills = sum(r.kills for r in results)
    losses = sum(r.losses for r in results)
    first = results[0]
    return TeamSeason(
        slug=slug, name=first.name, color=first.color,
        matches=len(results), wins=len(wins),
        win_rate=round(len(wins) / len(results), 2),
        mean_placement=_avg([r.placement for r in results]),
        kills=kills, losses=losses, kd=kd_ratio(kills, losses),
        avg_food=_avg([r.food for r in results]), avg_wood=_avg([r.wood for r in results]),
        avg_stone=_avg([r.stone for r in results]), avg_metal=_avg([r.metal for r in results]),
        avg_gathered=_avg([r.gathered for r in results]),
        avg_army=_avg([r.army_peak for r in results]), avg_pop=_avg([r.pop_peak for r in results]),
        cc_destroyed=sum(r.cc_destroyed for r in results), cc_lost=sum(r.cc_lost for r in results),
        match_ids=tuple(m.id for m, _ in rows), win_ids=tuple(wins),
    )


def build_season(records: Sequence[MatchRecord]) -> SeasonStats:
    ended = _ended(records)
    by_team: dict[str, list[tuple[MatchRecord, TeamResult]]] = {}
    for rec in sorted(ended, key=lambda r: (r.round or 0, r.id)):
        for res in rec.results:
            by_team.setdefault(res.slug, []).append((rec, res))
    teams = sorted(
        (team_season(slug, rows) for slug, rows in by_team.items()),
        key=lambda t: (-t.wins, -t.kd, t.mean_placement, t.slug),
    )
    trend: list[RoundTrend] = []
    rounds = sorted({r.round for r in ended if r.round is not None})
    for slug, rows in sorted(by_team.items()):
        for n in rounds:
            rs = [r for m, r in rows if m.round == n]
            if not rs:
                continue
            kills, losses = _avg([r.kills for r in rs]), _avg([r.losses for r in rs])
            trend.append(
                RoundTrend(
                    slug=slug, round=n, matches=len(rs),
                    wins=sum(1 for r in rs if r.result == "win"),
                    mean_placement=_avg([r.placement for r in rs]),
                    kills=kills, losses=losses, kd=kd_ratio(kills, losses),
                    gathered=_avg([r.gathered for r in rs]),
                    army=_avg([r.army_peak for r in rs]), pop=_avg([r.pop_peak for r in rs]),
                )
            )
    return SeasonStats(len(ended), tuple(rounds), tuple(teams), tuple(trend))


def _leader(r: TeamResult | None, value: int | None = None) -> Leader | None:
    if r is None:
        return None
    return Leader(r.slug, r.name, r.color, r.gathered if value is None else value)


def match_highlights(rec: MatchRecord) -> Highlights:
    results = rec.results
    killer = max(results, key=lambda r: (r.kills, -r.placement), default=None)
    gatherer = max(results, key=lambda r: (r.gathered, -r.placement), default=None)
    winner = next((r for r in results if r.slug == rec.winner), None)
    return Highlights(
        winner=_leader(winner, winner.placement if winner else 0),
        duration_s=rec.duration_s,
        top_killer=_leader(killer, killer.kills if killer else 0),
        top_gatherer=_leader(gatherer),
        teams=len(results),
    )
