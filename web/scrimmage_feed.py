"""A team's own practice-lane (scrimmage) results, with its own rejects and bot errors per game.

Read from the full database (`team_match_results` with `kind = 'scrimmage'`, plus `events` of kind
`bot` for that team's slot in that match). Only the asking team's rows are ever selected: a team
sees its own rejects, never another team's.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from arena import team_records as tr

DEFAULT_GAMES_SHOWN = 10
MAX_GAMES_SHOWN = 50
MAX_ERRORS_PER_GAME = 20
REJECT_PREFIX = "order rejected:"


@dataclass(frozen=True)
class BotEvent:
    t_game: float
    text: str

    @property
    def is_reject(self) -> bool:
        return self.text.lower().startswith(REJECT_PREFIX)


@dataclass(frozen=True)
class ScrimmageGame:
    match_id: str
    ended_at: str | None
    slot: str
    civ: str | None
    version_no: int
    bot_hash: str | None  # the upload hash this game played (as /api/submit and /api/bot show it); None = starter
    placement: int
    teams_in_match: int
    result: str
    score: float
    eliminated_t: float | None
    duration_s: float | None
    ended_by: str | None
    reject_count: int
    error_count: int
    errors: tuple[BotEvent, ...]


def is_own_row(row: tr.ResultRow, team_id: int | None, slot: str) -> bool:
    """A joined team owns rows with its id; a key with no team owns its slot's house rows."""
    if team_id is not None:
        return row.workshop_team_id == team_id
    return row.workshop_team_id is None and row.slot == slot


def build_scrimmage_games(
    rows: Sequence[tr.ResultRow],
    team_id: int | None,
    slot: str,
    teams_per_match: Mapping[str, int],
    match_facts: Mapping[str, tuple[float | None, str | None]],
    events: Mapping[tuple[str, str], Sequence[BotEvent]],
    limit: int = DEFAULT_GAMES_SHOWN,
) -> tuple[ScrimmageGame, ...]:
    """Newest first. `events` is keyed by (match id, slot played). Pure."""
    numbers = tr.version_numbers(rows)
    own_rows = [row for row in tr.chronological(rows) if row.kind == "scrimmage" and is_own_row(row, team_id, slot)]
    games = []
    for row in reversed(own_rows[-limit:] if limit > 0 else []):
        game_events = tuple(events.get((row.match_id, row.slot), ()))
        duration_s, ended_by = match_facts.get(row.match_id, (None, None))
        games.append(
            ScrimmageGame(
                match_id=row.match_id, ended_at=row.ended_at, slot=row.slot, civ=row.civ,
                version_no=tr.version_of(row, numbers),
                bot_hash=None if tr.is_starter_bot(row.bot_sha256) else row.bot_sha256,
                placement=row.placement,
                teams_in_match=teams_per_match.get(row.match_id, 0), result=row.result, score=row.score,
                eliminated_t=row.eliminated_t, duration_s=duration_s, ended_by=ended_by,
                reject_count=sum(1 for event in game_events if event.is_reject),
                error_count=sum(1 for event in game_events if not event.is_reject),
                errors=game_events[:MAX_ERRORS_PER_GAME],
            )
        )
    return tuple(games)


def game_to_json(game: ScrimmageGame) -> dict[str, Any]:
    out = asdict(game)
    out["errors"] = [{"t": event.t_game, "text": event.text, "is_reject": event.is_reject} for event in game.errors]
    return out


def load_scrimmage_games(db_path: str | Path, team_id: int | None, slot: str, limit: int = DEFAULT_GAMES_SHOWN) -> tuple[ScrimmageGame, ...]:
    """I/O: read-only; an absent database or table means no games yet."""
    path = Path(db_path)
    if not path.is_file():
        return ()
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5.0)
    try:
        if not tr.has_table(connection, "team_match_results"):
            return ()
        rows = tr.load_result_rows(connection)
        own = [row for row in rows if row.kind == "scrimmage" and is_own_row(row, team_id, slot)][-limit:]
        match_ids = sorted({row.match_id for row in own})
        if not match_ids:
            return ()
        marks = ",".join("?" * len(match_ids))
        teams_per_match = {
            match_id: count
            for match_id, count in connection.execute(
                f"SELECT match_id, COUNT(*) FROM team_match_results WHERE match_id IN ({marks}) GROUP BY match_id", match_ids
            )
        }
        match_facts = {
            match_id: (duration_s, ended_by)
            for match_id, duration_s, ended_by in connection.execute(
                f"SELECT id, duration_s, ended_by FROM matches WHERE id IN ({marks})", match_ids
            )
        }
        events: dict[tuple[str, str], list[BotEvent]] = {}
        own_slots = {(row.match_id, row.slot) for row in own}
        for match_id, team, t_game, text in connection.execute(
            f"SELECT match, team, t_game, text FROM events WHERE kind = 'bot' AND match IN ({marks}) ORDER BY t_game",
            match_ids,
        ):
            if (match_id, team) in own_slots:
                events.setdefault((match_id, team), []).append(BotEvent(float(t_game), str(text)))
        return build_scrimmage_games(rows, team_id, slot, teams_per_match, match_facts, events, limit)
    finally:
        connection.close()
