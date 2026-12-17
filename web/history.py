"""History pages and JSON for retros. Visibility comes from `arena.visibility`.

Team keys see every team's results and stats for ended matches (the comparison
view); they never get another team's bot hash, code, prompts or strategy before
the final reveal, and nothing at all about a live match. Spectator and admin
keys see everything.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse, JSONResponse

from arena import briefing as br
from arena import history_db as hdb
from arena.season import build_season, match_highlights
from arena.history import MatchRecord, MatchSummary, TeamResult
from arena.visibility import Viewer, can_see_bot_sha, can_see_match, visible_record
from web.config import KeyRecord, Settings
from web.keys import lookup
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


def history_router(settings: Settings) -> APIRouter:
    router = APIRouter()

    def denied() -> JSONResponse:
        return JSONResponse({"error": "unknown key"}, status_code=403)

    def page(key: str) -> FileResponse:
        key_record = lookup(settings, key)
        if key_record is None:
            return FileResponse(TEMPLATES / "denied.html", status_code=403, media_type="text/html")
        return FileResponse(TEMPLATES / "history.html", media_type="text/html")

    @router.get("/history/{key}")
    async def history_home(key: str):
        return page(key)

    @router.get("/history/{key}/season")
    async def history_season(key: str):
        return page(key)

    @router.get("/history/{key}/match/{match_id}")
    async def history_match(key: str, match_id: str):
        return page(key)

    @router.get("/history/{key}/team/{slug}")
    async def history_team(key: str, slug: str):
        return page(key)

    @router.get("/api/whoami")
    async def api_whoami(key: str = Depends(request_key)):
        key_record = lookup(settings, key)
        if key_record is None:
            return denied()
        return {"role": key_record.role, "slug": key_record.slug if key_record.role == "team" else "", "name": key_record.name}

    @router.get("/api/history/season")
    async def api_season(key: str = Depends(request_key)):
        """All ended matches, aggregated. Team keys see every team's stats (comparison view)."""
        key_record = lookup(settings, key)
        if key_record is None:
            return denied()
        viewer = viewer_for(key_record)
        with open_history(settings) as connection:
            records = hdb.load_ended_records(connection) if connection else ()
            is_revealed = hdb.is_revealed(connection) if connection else False
        records = tuple(r for r in records if can_see_match(viewer, r.status))
        return hdb.to_json({"revealed": is_revealed, "me": viewer.slug, "viewer": key_record.role, "season": build_season(records)})

    @router.get("/api/history/matches")
    async def api_matches(key: str = Depends(request_key)):
        key_record = lookup(settings, key)
        if key_record is None:
            return denied()
        viewer = viewer_for(key_record)
        with open_history(settings) as connection:
            if connection is None:
                return {"revealed": False, "viewer": key_record.role, "me": viewer.slug, "matches": []}
            is_revealed = hdb.is_revealed(connection)
            cards = []
            for summary in hdb.list_summaries(connection):
                if not can_see_match(viewer, summary.status):
                    continue
                full_record = hdb.load_record(connection, summary.id)
                cards.append(card_from_record(full_record) if full_record and full_record.results else card_from_summary(summary))
            people = people_by_match(connection, [card.id for card in cards if card.status == "ended"])
        matches = hdb.to_json(cards)
        for match in matches:
            match["people"] = people.get(match["id"], {})
        return hdb.to_json({"revealed": is_revealed, "viewer": key_record.role, "me": viewer.slug, "matches": matches})

    @router.get("/api/history/match/{match_id}")
    async def api_match(match_id: str, key: str = Depends(request_key)):
        key_record = lookup(settings, key)
        if key_record is None:
            return denied()
        viewer = viewer_for(key_record)
        with open_history(settings) as connection:
            record = hdb.load_record(connection, match_id) if connection else None
            is_revealed = hdb.is_revealed(connection) if connection else False
            people = people_by_match(connection, [match_id]).get(match_id, {}) if record and record.status == "ended" else {}
        shown = visible_record(viewer, record, is_revealed) if record else None
        if shown is None:
            return JSONResponse({"error": "no such match"}, status_code=404)
        return hdb.to_json({"revealed": is_revealed, "me": viewer.slug, "viewer": key_record.role, "match": shown, "highlights": match_highlights(shown), "people": people})

    @router.get("/api/history/team/{slug}")
    async def api_team(slug: str, key: str = Depends(request_key)):
        key_record = lookup(settings, key)
        if key_record is None:
            return denied()
        viewer = viewer_for(key_record)
        with open_history(settings) as connection:
            records = hdb.load_ended_records(connection) if connection else ()
            is_revealed = hdb.is_revealed(connection) if connection else False
        history = team_history(slug, records, viewer, is_revealed)
        if history is None:
            return JSONResponse({"error": "no such team"}, status_code=404)
        return hdb.to_json({"revealed": is_revealed, "me": viewer.slug, "viewer": key_record.role, "team": history})

    @router.get("/api/history/briefing")
    async def api_briefing(
        key: str = Depends(request_key), round: int | None = Query(None), team: str = Query("")
    ):
        """Round briefing JSON for a team's agent. Stats only; own team only for team keys."""
        key_record = lookup(settings, key)
        if key_record is None:
            return denied()
        slug = choose_briefing_slug(key_record, team)
        if slug is None:
            return JSONResponse({"error": "team required"}, status_code=400)
        with open_history(settings) as connection:
            records = hdb.load_ended_records(connection) if connection else ()
        round_number = round if round is not None else br.latest_round(records)
        brief = br.build_briefing(slug, records, round_number) if round_number is not None else None
        if brief is None:
            return JSONResponse({"error": "no briefing yet", "round": round_number, "team": slug}, status_code=404)
        return hdb.to_json(brief)

    return router
