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
    """Standings policy: ``quota`` games per pair count; ``shrink`` pseudo-games pull rates to 0.5."""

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
        """The side ``slug`` played."""
        return self.sides[0] if self.sides[0].slug == slug else self.sides[1]

    def other_of(self, slug: str) -> GameSide:
        """The side ``slug`` played against."""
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
    games: list[Game] = []
    for record in records:
        match_meta = meta.get(record.id)
        if (
            match_meta is None
            or match_meta.kind != HEADLESS
            or record.status != "ended"
            or len(record.results) != 2
        ):
            continue
        sides = tuple(
            GameSide(
                slug=result.slug,
                name=result.name,
                version=version_of_sha.get(result.bot_sha or "", 0),
                placement=result.placement,
                kills=result.kills,
                losses=result.losses,
                gathered=result.gathered,
            )
            for result in record.results
        )
        first = min(sides, key=lambda side: side.placement)
        is_decided = record.winner is not None or match_meta.ended_by == "cap"
        winner = first.slug if is_decided and sides[0].placement != sides[1].placement else None
        games.append(
            Game(
                match_id=record.id,
                tournament_id=match_meta.tournament_id,
                ended_at=record.ended_at or match_meta.ended_at or "",
                ended_by=match_meta.ended_by,
                sides=(sides[0], sides[1]),
                winner=winner,
                round=record.round,
            )
        )
    return tuple(games)


def pair_rate(wins: int, draws: int, games: int, shrink: float) -> float:
    """Win rate with draws as half a win, shrunk toward 0.5 by `shrink` pseudo-games."""
    if games + shrink <= 0:
        return 0.5
    return (wins + 0.5 * draws + 0.5 * shrink) / (games + shrink)


def current_versions(games: Sequence[Game]) -> dict[str, int]:
    """Each team's current version: the highest version it has played."""
    current: dict[str, int] = {}
    for game in games:
        for side in game.sides:
            current[side.slug] = max(current.get(side.slug, 0), side.version)
    return current


def _game_order(game: Game) -> tuple[str, str]:
    return (game.ended_at, game.match_id)


def _pair_games(
    games: Sequence[Game], current: Mapping[str, int], quota: int
) -> dict[frozenset[str], tuple[Game, ...]]:
    """Per pair, the oldest ``quota`` games where both sides played their current version."""
    by_pair: dict[frozenset[str], list[Game]] = defaultdict(list)
    for game in games:
        if all(current[side.slug] == side.version for side in game.sides):
            by_pair[frozenset(side.slug for side in game.sides)].append(game)
    return {
        pair: tuple(sorted(pair_games, key=_game_order)[:quota])
        for pair, pair_games in by_pair.items()
    }


def _count(slug: str, games: Sequence[Game]) -> tuple[int, int, int, int, int]:
    """``(wins, losses, draws, kills_for, kills_against)`` for ``slug`` over ``games``."""
    wins = sum(1 for game in games if game.winner == slug)
    draws = sum(1 for game in games if game.winner is None)
    kills_for = sum(game.side_of(slug).kills for game in games)
    kills_against = sum(game.other_of(slug).kills for game in games)
    return wins, len(games) - wins - draws, draws, kills_for, kills_against


@dataclass(frozen=True)
class _TeamScore:
    slug: str
    score: float
    wins: int
    losses: int
    draws: int
    games: int
    kill_diff: int
    is_provisional: bool
    min_games_vs_rival: int

    def rank_key(self) -> tuple[bool, float, float, str]:
        """Complete teams first, then higher score, then kill difference per game, then slug."""
        kill_diff_per_game = self.kill_diff / self.games if self.games else 0.0
        return (self.is_provisional, -self.score, -kill_diff_per_game, self.slug)


def _standings_for_tournament(
    tournament_id: str, games: Sequence[Game], settings: StandingsSettings
) -> tuple[tuple[StandingRow, ...], tuple[HeadToHead, ...]]:
    current = current_versions(games)
    teams = sorted(current)
    names = {side.slug: side.name for game in games for side in game.sides}
    pairs = _pair_games(games, current, settings.quota)
    head_to_head: list[HeadToHead] = []
    scored: list[_TeamScore] = []
    for slug in teams:
        rates: list[float] = []
        total_wins = total_losses = total_draws = 0
        game_count = 0
        kill_diff = 0
        min_games = settings.quota
        for rival in teams:
            if rival == slug:
                continue
            pair_games = pairs.get(frozenset((slug, rival)), ())
            wins, losses, draws, kills_for, kills_against = _count(slug, pair_games)
            rate = pair_rate(wins, draws, len(pair_games), settings.shrink)
            rates.append(rate)
            total_wins += wins
            total_losses += losses
            total_draws += draws
            game_count += len(pair_games)
            kill_diff += kills_for - kills_against
            min_games = min(min_games, len(pair_games))
            head_to_head.append(
                HeadToHead(
                    tournament_id, slug, rival, current[slug], current[rival], len(pair_games),
                    wins, losses, draws, rate, kills_for, kills_against,
                    len(pair_games) < settings.quota,
                )
            )
        score = sum(rates) / len(rates) if rates else 0.5
        if not rates:
            min_games = 0
        scored.append(
            _TeamScore(
                slug, score, total_wins, total_losses, total_draws, game_count, kill_diff,
                min_games < settings.quota or not rates, min_games,
            )
        )
    ranked = sorted(scored, key=_TeamScore.rank_key)
    rows = tuple(
        StandingRow(
            tournament_id=tournament_id,
            rank=rank,
            slug=team.slug,
            name=names[team.slug],
            version=current[team.slug],
            score=team.score,
            wins=team.wins,
            losses=team.losses,
            draws=team.draws,
            games=team.games,
            games_vs_each_min=team.min_games_vs_rival,
            kill_diff_per_game=(team.kill_diff / team.games if team.games else 0.0),
            provisional=team.is_provisional,
        )
        for rank, team in enumerate(ranked, 1)
    )
    return rows, tuple(head_to_head)


def version_rows(tournament_id: str, games: Sequence[Game]) -> tuple[VersionRow, ...]:
    """Per team and version over every ended headless game (any opponent version)."""
    buckets: dict[tuple[str, int], list[Game]] = defaultdict(list)
    for game in games:
        for side in game.sides:
            buckets[(side.slug, side.version)].append(game)
    rows: list[VersionRow] = []
    for (slug, version), version_games in sorted(buckets.items()):
        wins, losses, draws, _, _ = _count(slug, version_games)
        game_count = len(version_games)
        sides = [game.side_of(slug) for game in version_games]
        rows.append(
            VersionRow(
                tournament_id, slug, version, game_count, wins, losses, draws,
                (wins + 0.5 * draws) / game_count,
                sum(side.kills for side in sides) / game_count,
                sum(side.losses for side in sides) / game_count,
                sum(side.gathered for side in sides) / game_count,
            )
        )
    return tuple(rows)


def _by_tournament(games: Iterable[Game]) -> dict[str, list[Game]]:
    grouped: dict[str, list[Game]] = defaultdict(list)
    for game in games:
        grouped[game.tournament_id].append(game)
    return grouped


def compute_standings(
    games: Iterable[Game], settings: StandingsSettings = StandingsSettings()
) -> Standings:
    """Leaderboard, head-to-head and per-version rows for every tournament in ``games``."""
    by_tournament = _by_tournament(games)
    rows: list[StandingRow] = []
    head_to_head: list[HeadToHead] = []
    versions: list[VersionRow] = []
    for tournament_id in sorted(by_tournament):
        tournament_rows, tournament_head_to_head = _standings_for_tournament(
            tournament_id, by_tournament[tournament_id], settings
        )
        rows.extend(tournament_rows)
        head_to_head.extend(tournament_head_to_head)
        versions.extend(version_rows(tournament_id, by_tournament[tournament_id]))
    return Standings(tuple(rows), tuple(head_to_head), tuple(versions))


def standings_history(
    games: Iterable[Game], settings: StandingsSettings = StandingsSettings()
) -> tuple[HistoryRow, ...]:
    """Standings after each ended game, oldest first, per tournament (for trend charts)."""
    by_tournament = _by_tournament(games)
    history: list[HistoryRow] = []
    for tournament_id in sorted(by_tournament):
        ordered = sorted(by_tournament[tournament_id], key=_game_order)
        for seq, game in enumerate(ordered, 1):
            rows, _ = _standings_for_tournament(tournament_id, ordered[:seq], settings)
            history.extend(
                HistoryRow(tournament_id, seq, game.match_id, game.round, game.ended_at,
                           row.slug, row.rank, row.score, row.provisional)
                for row in rows
            )
    return tuple(history)
