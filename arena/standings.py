"""League standings from ended 2-player headless games. Pure functions, no I/O.

Rules (plans/headless-data-loop.plan.md, section 2.5):

- Only `headless` games decide standings; `live` demo matches are ignored.
- A team is ranked on its *current* version: the highest version it has played.
- Only games where both sides played their current versions count, and only the
  first `quota` of those per pair (oldest first), so queue volume cannot help.
- Each rival gets equal weight: a pair's win rate is shrunk toward 0.5 by `shrink`
  pseudo-games, and a team's score is the plain mean over all rivals.
- A team that has not met the quota against every rival is provisional and ranks
  below every complete team.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from arena.history import MatchRecord

HEADLESS = "headless"


@dataclass(frozen=True)
class StandingsSettings:
    quota: int = 4
    shrink: float = 2.0


@dataclass(frozen=True)
class MatchMeta:
    kind: str = HEADLESS
    tournament_id: str = "default"
    ended_by: str | None = None
    pairing_id: str | None = None
    ended_at: str | None = None


@dataclass(frozen=True)
class GameSide:
    slug: str
    name: str
    version: int
    placement: int
    kills: int
    losses: int
    gathered: int


@dataclass(frozen=True)
class Game:
    match_id: str
    tournament_id: str
    ended_at: str
    ended_by: str | None
    sides: tuple[GameSide, GameSide]
    winner: str | None
    round: int | None = None

    def side_of(self, slug: str) -> GameSide:
        return self.sides[0] if self.sides[0].slug == slug else self.sides[1]

    def other_of(self, slug: str) -> GameSide:
        return self.sides[1] if self.sides[0].slug == slug else self.sides[0]


@dataclass(frozen=True)
class HeadToHead:
    tournament_id: str
    slug: str
    rival: str
    my_version: int
    rival_version: int
    games: int
    wins: int
    losses: int
    draws: int
    pair_rate: float
    kills_for: int
    kills_against: int
    provisional: bool


@dataclass(frozen=True)
class StandingRow:
    tournament_id: str
    rank: int
    slug: str
    name: str
    version: int
    score: float
    wins: int
    losses: int
    draws: int
    games: int
    games_vs_each_min: int
    kill_diff_per_game: float
    provisional: bool


@dataclass(frozen=True)
class VersionRow:
    tournament_id: str
    slug: str
    version: int
    games: int
    wins: int
    losses: int
    draws: int
    win_rate: float
    mean_kills: float
    mean_losses: float
    mean_gathered: float


@dataclass(frozen=True)
class HistoryRow:
    tournament_id: str
    seq: int
    match_id: str
    round: int | None
    ended_at: str
    slug: str
    rank: int
    score: float
    provisional: bool


@dataclass(frozen=True)
class Standings:
    rows: tuple[StandingRow, ...]
    head_to_head: tuple[HeadToHead, ...]
    versions: tuple[VersionRow, ...]


def games_from_records(
    records: Iterable[MatchRecord],
    meta: Mapping[str, MatchMeta],
    version_of_sha: Mapping[str, int],
) -> tuple[Game, ...]:
    """Ended 2-player headless matches as `Game`s; version 0 is the starter bot."""
    out: list[Game] = []
    for rec in records:
        m = meta.get(rec.id)
        if m is None or m.kind != HEADLESS or rec.status != "ended" or len(rec.results) != 2:
            continue
        sides = tuple(
            GameSide(
                slug=r.slug,
                name=r.name,
                version=version_of_sha.get(r.bot_sha or "", 0),
                placement=r.placement,
                kills=r.kills,
                losses=r.losses,
                gathered=r.gathered,
            )
            for r in rec.results
        )
        first = min(sides, key=lambda s: s.placement)
        decided = rec.winner is not None or m.ended_by == "cap"
        winner = first.slug if decided and sides[0].placement != sides[1].placement else None
        out.append(
            Game(
                match_id=rec.id,
                tournament_id=m.tournament_id,
                ended_at=rec.ended_at or m.ended_at or "",
                ended_by=m.ended_by,
                sides=(sides[0], sides[1]),
                winner=winner,
                round=rec.round,
            )
        )
    return tuple(out)


def pair_rate(wins: int, draws: int, games: int, shrink: float) -> float:
    """Win rate with draws as half a win, shrunk toward 0.5 by `shrink` pseudo-games."""
    if games + shrink <= 0:
        return 0.5
    return (wins + 0.5 * draws + 0.5 * shrink) / (games + shrink)


def current_versions(games: Sequence[Game]) -> dict[str, int]:
    cur: dict[str, int] = {}
    for g in games:
        for s in g.sides:
            cur[s.slug] = max(cur.get(s.slug, 0), s.version)
    return cur


def _pair_games(
    games: Sequence[Game], cur: Mapping[str, int], quota: int
) -> dict[frozenset[str], tuple[Game, ...]]:
    by_pair: dict[frozenset[str], list[Game]] = defaultdict(list)
    for g in games:
        if all(cur[s.slug] == s.version for s in g.sides):
            by_pair[frozenset(s.slug for s in g.sides)].append(g)
    return {
        pair: tuple(sorted(gs, key=lambda g: (g.ended_at, g.match_id))[:quota])
        for pair, gs in by_pair.items()
    }


def _count(slug: str, games: Sequence[Game]) -> tuple[int, int, int, int, int]:
    wins = sum(1 for g in games if g.winner == slug)
    draws = sum(1 for g in games if g.winner is None)
    kf = sum(g.side_of(slug).kills for g in games)
    ka = sum(g.other_of(slug).kills for g in games)
    return wins, len(games) - wins - draws, draws, kf, ka


def _standings_for_tournament(
    tournament_id: str, games: Sequence[Game], settings: StandingsSettings
) -> tuple[tuple[StandingRow, ...], tuple[HeadToHead, ...]]:
    cur = current_versions(games)
    teams = sorted(cur)
    names = {s.slug: s.name for g in games for s in g.sides}
    pairs = _pair_games(games, cur, settings.quota)
    h2h: list[HeadToHead] = []
    scored: list[tuple[str, float, tuple[int, int, int], int, int, bool, int]] = []
    for slug in teams:
        rates: list[float] = []
        totals = [0, 0, 0]
        n_games = 0
        kill_diff = 0
        min_games = settings.quota
        for rival in teams:
            if rival == slug:
                continue
            gs = pairs.get(frozenset((slug, rival)), ())
            w, l, d, kf, ka = _count(slug, gs)
            rate = pair_rate(w, d, len(gs), settings.shrink)
            rates.append(rate)
            totals[0] += w
            totals[1] += l
            totals[2] += d
            n_games += len(gs)
            kill_diff += kf - ka
            min_games = min(min_games, len(gs))
            h2h.append(
                HeadToHead(
                    tournament_id, slug, rival, cur[slug], cur[rival], len(gs),
                    w, l, d, rate, kf, ka, len(gs) < settings.quota,
                )
            )
        score = sum(rates) / len(rates) if rates else 0.5
        if not rates:
            min_games = 0
        scored.append(
            (slug, score, (totals[0], totals[1], totals[2]), n_games, kill_diff,
             min_games < settings.quota or not rates, min_games)
        )
    ranked = sorted(
        scored,
        key=lambda r: (r[5], -r[1], -(r[4] / r[3] if r[3] else 0.0), r[0]),
    )
    rows = tuple(
        StandingRow(
            tournament_id=tournament_id,
            rank=i,
            slug=slug,
            name=names[slug],
            version=cur[slug],
            score=score,
            wins=rec[0],
            losses=rec[1],
            draws=rec[2],
            games=n_games,
            games_vs_each_min=min_games,
            kill_diff_per_game=(kd / n_games if n_games else 0.0),
            provisional=provisional,
        )
        for i, (slug, score, rec, n_games, kd, provisional, min_games) in enumerate(ranked, 1)
    )
    return rows, tuple(h2h)


def version_rows(tournament_id: str, games: Sequence[Game]) -> tuple[VersionRow, ...]:
    """Per team and version over every ended headless game (any opponent version)."""
    buckets: dict[tuple[str, int], list[Game]] = defaultdict(list)
    for g in games:
        for s in g.sides:
            buckets[(s.slug, s.version)].append(g)
    out: list[VersionRow] = []
    for (slug, version), gs in sorted(buckets.items()):
        w, l, d, _, _ = _count(slug, gs)
        n = len(gs)
        sides = [g.side_of(slug) for g in gs]
        out.append(
            VersionRow(
                tournament_id, slug, version, n, w, l, d,
                (w + 0.5 * d) / n,
                sum(s.kills for s in sides) / n,
                sum(s.losses for s in sides) / n,
                sum(s.gathered for s in sides) / n,
            )
        )
    return tuple(out)


def compute_standings(
    games: Iterable[Game], settings: StandingsSettings = StandingsSettings()
) -> Standings:
    by_t: dict[str, list[Game]] = defaultdict(list)
    for g in games:
        by_t[g.tournament_id].append(g)
    rows: list[StandingRow] = []
    h2h: list[HeadToHead] = []
    versions: list[VersionRow] = []
    for tid in sorted(by_t):
        r, h = _standings_for_tournament(tid, by_t[tid], settings)
        rows.extend(r)
        h2h.extend(h)
        versions.extend(version_rows(tid, by_t[tid]))
    return Standings(tuple(rows), tuple(h2h), tuple(versions))


def standings_history(
    games: Iterable[Game], settings: StandingsSettings = StandingsSettings()
) -> tuple[HistoryRow, ...]:
    """Standings after each ended game, oldest first, per tournament (for trend charts)."""
    by_t: dict[str, list[Game]] = defaultdict(list)
    for g in games:
        by_t[g.tournament_id].append(g)
    out: list[HistoryRow] = []
    for tid in sorted(by_t):
        ordered = sorted(by_t[tid], key=lambda g: (g.ended_at, g.match_id))
        for seq, game in enumerate(ordered, 1):
            rows, _ = _standings_for_tournament(tid, ordered[:seq], settings)
            out.extend(
                HistoryRow(tid, seq, game.match_id, game.round, game.ended_at,
                           r.slug, r.rank, r.score, r.provisional)
                for r in rows
            )
    return tuple(out)
