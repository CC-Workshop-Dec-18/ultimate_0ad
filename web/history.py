"""History pages and JSON for retros. Visibility comes from `arena.visibility`.

Team keys see every team's results and stats for ended matches (the comparison
view); they never get another team's bot hash, code, prompts or strategy before
the final reveal, and nothing at all about a live match. Spectator and admin
keys see everything.
"""

from __future__ import annotations

import asyncio
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse, JSONResponse

from arena import briefing as br
from arena import history_db as hdb
from arena.season import build_season, match_highlights
from arena.history import MatchRecord, MatchSummary, TeamResult
from arena.visibility import Viewer, can_see_bot_sha, can_see_match, visible_record
from web.config import KeyRecord, Settings, roster_color
from web.keys import viewer_of
from web.security import request_key

TEMPLATES = Path(__file__).resolve().parent / "templates"


@dataclass(frozen=True)
class StandingChip:
    slug: str
    name: str
    color: str
    placement: int
    result: str
    kills: int = 0
    losses: int = 0
    gathered: int = 0
    pop_peak: int = 0
    army_peak: int = 0


@dataclass(frozen=True)
class MatchCard:
    id: str
    round: int | None
    map: str | None
    status: str
    ended_at: str | None
    duration_s: float
    winner: str | None
    standings: tuple[StandingChip, ...]
    teams: tuple[str, ...]


@dataclass(frozen=True)
class TeamMatchRow:
    match_id: str
    round: int | None
    map: str | None
    ended_at: str | None
    placement: int
    of: int
    result: str
    kills: int
    losses: int
    gathered: int
    pop_peak: int
    army_peak: int
    cc_destroyed: int
    bot_sha: str | None


@dataclass(frozen=True)
class RoundRow:
    round: int
    matches: int
    wins: int
    rank: int
    of: int
    metrics: dict[str, br.MetricRow]


@dataclass(frozen=True)
class TeamHistory:
    slug: str
    name: str
    color: str
    civ: str
    matches: tuple[TeamMatchRow, ...]
    rounds: tuple[RoundRow, ...]


def viewer_for(key_record: KeyRecord) -> Viewer:
    return Viewer(key_record.role, key_record.slug if key_record.role == "team" else "")


def card_from_record(match_record: MatchRecord) -> MatchCard:
    return MatchCard(
        id=match_record.id,
        round=match_record.round,
        map=match_record.map,
        status=match_record.status,
        ended_at=match_record.ended_at,
        duration_s=match_record.duration_s,
        winner=match_record.winner,
        standings=tuple(
            StandingChip(
                result.slug, result.name, result.color, result.placement, result.result,
                result.kills, result.losses, result.gathered, result.pop_peak, result.army_peak,
            )
            for result in match_record.results
        ),
        teams=tuple(result.slug for result in match_record.results),
    )


def card_from_summary(summary: MatchSummary) -> MatchCard:
    return MatchCard(
        summary.id, summary.round, summary.map, summary.status, summary.ended_at,
        summary.duration_s, summary.winner, (), summary.teams,
    )


def team_history(
    slug: str, records: Sequence[MatchRecord], viewer: Viewer, is_revealed: bool
) -> TeamHistory | None:
    """One team across every ended match the viewer may see; bot hashes only once revealed."""
    match_rows: list[TeamMatchRow] = []
    identity: TeamResult | None = None
    for match_record in records:
        if not can_see_match(viewer, match_record.status):
            continue
        own_result = next((result for result in match_record.results if result.slug == slug), None)
        if own_result is None:
            continue
        identity = identity or own_result
        match_rows.append(
            TeamMatchRow(
                match_id=match_record.id, round=match_record.round, map=match_record.map, ended_at=match_record.ended_at,
                placement=own_result.placement, of=len(match_record.results), result=own_result.result,
                kills=own_result.kills, losses=own_result.losses, gathered=own_result.gathered,
                pop_peak=own_result.pop_peak, army_peak=own_result.army_peak,
                cc_destroyed=own_result.cc_destroyed,
                bot_sha=own_result.bot_sha if can_see_bot_sha(viewer, slug, is_revealed) else None,
            )
        )
    if identity is None:
        return None
    round_rows: list[RoundRow] = []
    ended_round_numbers = sorted({record.round for record in records if record.round is not None and record.status == "ended"})
    for round_number in ended_round_numbers:
        round_field = br.collect_round(records, round_number)
        own_round = next((team for team in round_field if team.slug == slug), None)
        if own_round is None:
            continue
        metric_rows = br.metric_rows(slug, round_field)
        placement_metric = next(metric_row for metric_row in metric_rows if metric_row.metric == "placement")
        round_rows.append(
            RoundRow(
                round=round_number,
                matches=len(own_round.results),
                wins=sum(1 for result in own_round.results if result.result == "win"),
                rank=placement_metric.rank,
                of=placement_metric.of,
                metrics={metric_row.metric: metric_row for metric_row in metric_rows},
            )
        )
    return TeamHistory(
        slug=slug, name=identity.name, color=identity.color, civ=identity.civ,
        matches=tuple(match_rows), rounds=tuple(round_rows),
    )


def people_by_match(connection: sqlite3.Connection | None, match_ids: Sequence[str]) -> dict[str, dict[str, dict[str, object]]]:
    """match id -> slot -> the team of people that played it (id, name, members). Empty before migration 005."""
    from arena import team_records as tr

    if connection is None or not match_ids or not tr.has_table(connection, "team_match_results"):
        return {}
    teams = tr.load_teams(connection)
    out: dict[str, dict[str, dict[str, object]]] = {}
    for chunk_start in range(0, len(match_ids), 500):
        chunk = list(match_ids[chunk_start:chunk_start + 500])
        marks = ",".join("?" * len(chunk))
        for match_id, slot, team_id in connection.execute(
            f"SELECT match_id, slot, workshop_team_id FROM team_match_results WHERE match_id IN ({marks}) AND workshop_team_id IS NOT NULL",
            chunk,
        ):
            team = teams.get(int(team_id))
            if team is not None:
                out.setdefault(match_id, {})[slot] = {"team_id": team.id, "name": team.name, "members": list(team.members)}
    return out


# Kills and losses per team: the same columns the standings and the round reveal read
# (team_match_results, filled from the engine or from snapshots), not the death ledger.
KILL_COLUMNS = ("units_killed", "units_lost")


def kill_counts_by_match(
    connection: sqlite3.Connection | None, match_ids: Sequence[str]
) -> dict[str, dict[str, tuple[int | None, int | None]]]:
    """match id -> slot -> (units killed, units lost); None where it was not measured."""
    from arena import team_records as tr

    if connection is None or not match_ids or not tr.has_table(connection, "team_match_results"):
        return {}
    out: dict[str, dict[str, tuple[int | None, int | None]]] = {}
    for chunk_start in range(0, len(match_ids), 500):
        chunk = list(match_ids[chunk_start:chunk_start + 500])
        marks = ",".join("?" * len(chunk))
        for match_id, slot, killed, lost in connection.execute(
            f"SELECT match_id, slot, {', '.join(KILL_COLUMNS)} FROM team_match_results WHERE match_id IN ({marks})", chunk,
        ):
            out.setdefault(match_id, {})[slot] = (killed, lost)
    return out


def with_kill_counts(record: MatchRecord, counts: Mapping[str, tuple[int | None, int | None]]) -> MatchRecord:
    """The record with each team's kills and losses from `counts` where they were measured."""
    if not counts:
        return record

    def counted(result: TeamResult) -> TeamResult:
        killed, lost = counts.get(result.slug, (None, None))
        return replace(
            result,
            kills=result.kills if killed is None else int(killed),
            losses=result.losses if lost is None else int(lost),
        )

    return replace(record, results=tuple(counted(result) for result in record.results))


def with_kills_from_results(connection: sqlite3.Connection | None, records: Sequence[MatchRecord]) -> list[MatchRecord]:
    counts = kill_counts_by_match(connection, [record.id for record in records])
    return [with_kill_counts(record, counts.get(record.id, {})) for record in records]


def with_roster_colors(record: MatchRecord) -> MatchRecord:
    """Pure: the record with each team's colour from the roster, not the colour stored when it was played."""
    return replace(record, results=tuple(replace(result, color=roster_color(result.slug, result.color) or result.color) for result in record.results))


def served_records(connection: sqlite3.Connection | None, records: Sequence[MatchRecord]) -> list[MatchRecord]:
    """Records as the API serves them: measured kills and losses, and today's team colours."""
    return [with_roster_colors(record) for record in with_kills_from_results(connection, records)]


def current_tournament_match_ids(db_path: str | Path) -> frozenset[str] | None:
    """The match ids of the newest tournament that has matches, or None (no tournaments: keep every match).

    Round numbers restart in each tournament: without this the team page briefed round 4 of the
    previous tournament while the current one had played only round 1.
    """
    path = Path(db_path)
    if not path.is_file():
        return None
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5.0)
    try:
        newest = connection.execute(
            "SELECT t.id FROM tournaments t WHERE EXISTS (SELECT 1 FROM matches m WHERE m.tournament_id = t.id) "
            "ORDER BY COALESCE(t.started_at, t.created_at) DESC, t.rowid DESC LIMIT 1"
        ).fetchone()
        if newest is None:
            return None
        rows = connection.execute("SELECT id FROM matches WHERE tournament_id = ?", (newest[0],)).fetchall()
        return frozenset(str(row[0]) for row in rows)
    except sqlite3.Error:
        return None
    finally:
        connection.close()


def in_tournament(records: Sequence[MatchRecord], match_ids: frozenset[str] | None) -> tuple[MatchRecord, ...]:
    """Only the records of one tournament (all of them when match_ids is None). Pure."""
    return tuple(records) if match_ids is None else tuple(record for record in records if record.id in match_ids)


def choose_briefing_slug(key_record: KeyRecord, requested_slug: str) -> str | None:
    """A team key only ever gets its own briefing; spectator/admin name a team."""
    if key_record.role == "team":
        return key_record.slug
    return requested_slug or None


@contextmanager
def open_history(settings: Settings) -> Iterator[sqlite3.Connection | None]:
    path = Path(settings.history_db) if settings.history_db else None
    if path is None or not path.exists():
        yield None
        return
    from arena.db import connect

    connection = connect(path)
    try:
        yield connection
    finally:
        connection.close()


# ---- cached listings ---------------------------------------------------------
#
# Every history listing loads every match record (results, series, events): ~10 ms per match, and
# about 30 people poll it. Build it once per change of the history tables, in a worker thread, so
# the event loop (and /api/state) never waits on it.

# Cheap reads that change whenever a match starts, ends or is re-saved, a team of people joins or is
# renamed, or the final reveal happens. A table that does not exist yet reads as None.
HISTORY_STAMP_QUERIES = (
    "SELECT COUNT(*), SUM(status = 'ended'), MAX(COALESCE(ended_at, started_at, created_at)), MAX(round), "
    "TOTAL(LENGTH(COALESCE(winner_team, ''))), TOTAL(COALESCE(duration_s, 0)) FROM matches",
    "SELECT COUNT(*), MAX(rowid) FROM history_results",
    "SELECT MAX(rowid) FROM history_series",
    "SELECT COUNT(*), MAX(rowid) FROM history_events",
    "SELECT COUNT(*), MAX(rowid) FROM team_match_results",
    "SELECT COUNT(*), MAX(rowid), GROUP_CONCAT(name || members_json || COALESCE(removed_at, ''), '|') FROM workshop_teams",
    "SELECT value FROM league_state WHERE key = 'revealed'",
)


@dataclass(frozen=True)
class HistoryCachePolicy:
    """The stamp catches every change it can see at once; max_age_s bounds anything it cannot."""

    max_age_s: float = 60.0


@dataclass(frozen=True)
class CachedBuild:
    stamp: tuple
    built_at_s: float
    value: Any


@dataclass(frozen=True)
class MatchListing:
    """Every match card, unfiltered: (status, card JSON with its people). Filter per viewer."""

    is_revealed: bool
    entries: tuple[tuple[str, dict], ...]


@dataclass(frozen=True)
class EndedRecords:
    is_revealed: bool
    records: tuple[MatchRecord, ...]


def is_reusable(entry: CachedBuild | None, stamp: tuple, now_s: float, policy: HistoryCachePolicy) -> bool:
    return entry is not None and entry.stamp == stamp and 0.0 <= now_s - entry.built_at_s < policy.max_age_s


def visible_cards(listing: MatchListing, viewer: Viewer) -> list[dict]:
    return [card for status, card in listing.entries if can_see_match(viewer, status)]


def history_stamp(connection: sqlite3.Connection) -> tuple:
    parts: list[Any] = []
    for query in HISTORY_STAMP_QUERIES:
        try:
            row = connection.execute(query).fetchone()
        except sqlite3.OperationalError:  # table not there yet (older migrations)
            row = None
        parts.append(None if row is None else tuple(row))
    return tuple(parts)


def build_match_listing(connection: sqlite3.Connection) -> MatchListing:
    cards = []
    for summary in hdb.list_summaries(connection):
        full_record = hdb.load_record(connection, summary.id)
        if full_record is not None:
            full_record = served_records(connection, [full_record])[0]
        cards.append(card_from_record(full_record) if full_record and full_record.results else card_from_summary(summary))
    people = people_by_match(connection, [card.id for card in cards if card.status == "ended"])
    entries = []
    for card, card_json in zip(cards, hdb.to_json(cards)):
        card_json["people"] = people.get(card.id, {})
        entries.append((card.status, card_json))
    return MatchListing(hdb.is_revealed(connection), tuple(entries))


def build_ended_records(connection: sqlite3.Connection) -> EndedRecords:
    return EndedRecords(hdb.is_revealed(connection), tuple(served_records(connection, hdb.load_ended_records(connection))))


@dataclass
class HistoryCache:
    """Edge: one build at a time (30 pollers wait for one build instead of running 30), reused until the stamp changes."""

    settings: Settings
    policy: HistoryCachePolicy = field(default_factory=HistoryCachePolicy)
    clock: Callable[[], float] = time.monotonic
    entries: dict[str, CachedBuild] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def get(self, name: str, build: Callable[[sqlite3.Connection], Any], empty: Any) -> Any:
        with self.lock, open_history(self.settings) as connection:
            if connection is None:
                return empty
            stamp, now_s = history_stamp(connection), self.clock()
            entry = self.entries.get(name)
            if is_reusable(entry, stamp, now_s, self.policy):
                return entry.value
            value = build(connection)
            self.entries[name] = CachedBuild(stamp, now_s, value)
            return value

    async def match_listing(self) -> MatchListing:
        return await asyncio.to_thread(self.get, "matches", build_match_listing, MatchListing(False, ()))

    async def ended_records(self) -> EndedRecords:
        return await asyncio.to_thread(self.get, "ended", build_ended_records, EndedRecords(False, ()))


def history_router(settings: Settings, cache: HistoryCache | None = None) -> APIRouter:
    router = APIRouter()
    cache = cache or HistoryCache(settings)

    def page(key: str) -> FileResponse:
        """Public (no team secrets): the path part is an old key or a team slug, read by the page's script."""
        return FileResponse(TEMPLATES / "history.html", media_type="text/html")

    @router.get("/history/{key}")
    async def history_home(key: str):
        return page(key)

    @router.get("/history/{key}/tournament")
    async def history_tournament(key: str):
        return page(key)

    @router.get("/history/{key}/season")
    async def history_season(key: str):
        """Old link: the same Tournament page."""
        return page(key)

    @router.get("/history/{key}/match/{match_id}")
    async def history_match(key: str, match_id: str):
        return page(key)

    @router.get("/history/{key}/team/{slug}")
    async def history_team(key: str, slug: str):
        return page(key)

    @router.get("/api/whoami")
    async def api_whoami(key: str = Depends(request_key)):
        key_record = viewer_of(settings, key)
        return {"role": key_record.role, "slug": key_record.slug if key_record.role == "team" else "", "name": key_record.name}

    async def tournament_totals(key: str) -> tuple[dict[str, Any], dict[str, Any]]:
        """(envelope, totals): every ended match the viewer may see, totalled per team."""
        key_record = viewer_of(settings, key)
        viewer = viewer_for(key_record)
        ended = await cache.ended_records()
        records = tuple(r for r in ended.records if can_see_match(viewer, r.status))
        return {"revealed": ended.is_revealed, "me": viewer.slug, "viewer": key_record.role}, build_season(records)

    @router.get("/api/history/tournament")
    async def api_tournament_totals(key: str = Depends(request_key)):
        """All ended matches, totalled per team. Team keys see every team's stats (comparison view)."""
        envelope, totals = await tournament_totals(key)
        return hdb.to_json({**envelope, "tournament": totals})

    @router.get("/api/history/season", include_in_schema=False)
    async def api_season(key: str = Depends(request_key)):
        """Old name (before 'season' became 'tournament'): the same totals under `season`, for old scripts."""
        envelope, totals = await tournament_totals(key)
        return hdb.to_json({**envelope, "season": totals})

    @router.get("/api/history/matches")
    async def api_matches(key: str = Depends(request_key)):
        key_record = viewer_of(settings, key)
        viewer = viewer_for(key_record)
        listing = await cache.match_listing()
        return {"revealed": listing.is_revealed, "viewer": key_record.role, "me": viewer.slug, "matches": visible_cards(listing, viewer)}

    @router.get("/api/history/match/{match_id}")
    async def api_match(match_id: str, key: str = Depends(request_key)):
        key_record = viewer_of(settings, key)
        viewer = viewer_for(key_record)
        with open_history(settings) as connection:
            record = hdb.load_record(connection, match_id) if connection else None
            record = served_records(connection, [record])[0] if record else None
            is_revealed = hdb.is_revealed(connection) if connection else False
            people = people_by_match(connection, [match_id]).get(match_id, {}) if record and record.status == "ended" else {}
        shown = visible_record(viewer, record, is_revealed) if record else None
        if shown is None:
            return JSONResponse({"error": "no such match"}, status_code=404)
        return hdb.to_json({"revealed": is_revealed, "me": viewer.slug, "viewer": key_record.role, "match": shown, "highlights": match_highlights(shown), "people": people})

    @router.get("/api/history/team/{slug}")
    async def api_team(slug: str, key: str = Depends(request_key)):
        key_record = viewer_of(settings, key)
        viewer = viewer_for(key_record)
        ended = await cache.ended_records()
        history = team_history(slug, ended.records, viewer, ended.is_revealed)
        if history is None:
            return JSONResponse({"error": "no such team"}, status_code=404)
        return hdb.to_json({"revealed": ended.is_revealed, "me": viewer.slug, "viewer": key_record.role, "team": history})

    @router.get("/api/history/briefing")
    async def api_briefing(
        key: str = Depends(request_key), round: int | None = Query(None), team: str = Query("")
    ):
        """Round briefing JSON for a team's agent. Stats only; own team only for team keys."""
        key_record = viewer_of(settings, key)
        slug = choose_briefing_slug(key_record, team)
        if slug is None:
            return JSONResponse({"error": "team required"}, status_code=400)
        scope = await asyncio.to_thread(current_tournament_match_ids, settings.history_db)
        records = in_tournament((await cache.ended_records()).records, scope)
        round_number = round if round is not None else br.latest_round(records)
        brief = br.build_briefing(slug, records, round_number) if round_number is not None else None
        if brief is None:
            return JSONResponse({"error": "no briefing yet", "round": round_number, "team": slug}, status_code=404)
        return hdb.to_json(brief)

    return router
