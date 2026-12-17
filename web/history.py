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


def viewer_of(rec: KeyRecord) -> Viewer:
    return Viewer(rec.role, rec.slug if rec.role == "team" else "")


def match_card(rec: MatchRecord) -> MatchCard:
    return MatchCard(
        id=rec.id,
        round=rec.round,
        map=rec.map,
        status=rec.status,
        ended_at=rec.ended_at,
        duration_s=rec.duration_s,
        winner=rec.winner,
        standings=tuple(
            StandingChip(r.slug, r.name, r.color, r.placement, r.result, r.kills, r.losses, r.gathered, r.pop_peak, r.army_peak) for r in rec.results
        ),
        teams=tuple(r.slug for r in rec.results),
    )


def summary_card(s: MatchSummary) -> MatchCard:
    return MatchCard(s.id, s.round, s.map, s.status, s.ended_at, s.duration_s, s.winner, (), s.teams)


def team_history(
    slug: str, records: Sequence[MatchRecord], viewer: Viewer, revealed: bool
) -> TeamHistory | None:
    rows: list[TeamMatchRow] = []
    ident: TeamResult | None = None
    for rec in records:
        if not can_see_match(viewer, rec.status):
            continue
        mine = next((r for r in rec.results if r.slug == slug), None)
        if mine is None:
            continue
        ident = ident or mine
        rows.append(
            TeamMatchRow(
                match_id=rec.id, round=rec.round, map=rec.map, ended_at=rec.ended_at,
                placement=mine.placement, of=len(rec.results), result=mine.result,
                kills=mine.kills, losses=mine.losses, gathered=mine.gathered,
                pop_peak=mine.pop_peak, army_peak=mine.army_peak,
                cc_destroyed=mine.cc_destroyed,
                bot_sha=mine.bot_sha if can_see_bot_sha(viewer, slug, revealed) else None,
            )
        )
    if ident is None:
        return None
    rounds: list[RoundRow] = []
    for n in sorted({r.round for r in records if r.round is not None and r.status == "ended"}):
        field = br.collect_round(records, n)
        mine_round = next((t for t in field if t.slug == slug), None)
        if mine_round is None:
            continue
        metrics = br.metric_rows(slug, field)
        place = next(m for m in metrics if m.metric == "placement")
        rounds.append(
            RoundRow(
                round=n,
                matches=len(mine_round.results),
                wins=sum(1 for r in mine_round.results if r.result == "win"),
                rank=place.rank,
                of=place.of,
                metrics={m.metric: m for m in metrics},
            )
        )
    return TeamHistory(
        slug=slug, name=ident.name, color=ident.color, civ=ident.civ,
        matches=tuple(rows), rounds=tuple(rounds),
    )


def briefing_target(rec: KeyRecord, requested: str) -> str | None:
    """A team key only ever gets its own briefing; spectator/admin name a team."""
    if rec.role == "team":
        return rec.slug
    return requested or None


@contextmanager
def open_history(settings: Settings) -> Iterator[sqlite3.Connection | None]:
    path = Path(settings.history_db) if settings.history_db else None
    if path is None or not path.exists():
        yield None
        return
    from arena.db import connect

    conn = connect(path)
    try:
        yield conn
    finally:
        conn.close()


def history_router(settings: Settings) -> APIRouter:
    router = APIRouter()

    def denied() -> JSONResponse:
        return JSONResponse({"error": "unknown key"}, status_code=403)

    def page(key: str) -> FileResponse:
        rec = lookup(settings, key)
        if rec is None:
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
        rec = lookup(settings, key)
        if rec is None:
            return denied()
        return {"role": rec.role, "slug": rec.slug if rec.role == "team" else "", "name": rec.name}

    @router.get("/api/history/season")
    async def api_season(key: str = Depends(request_key)):
        """All ended matches, aggregated. Team keys see every team's stats (comparison view)."""
        rec = lookup(settings, key)
        if rec is None:
            return denied()
        viewer = viewer_of(rec)
        with open_history(settings) as conn:
            records = hdb.load_ended_records(conn) if conn else ()
            revealed = hdb.is_revealed(conn) if conn else False
        records = tuple(r for r in records if can_see_match(viewer, r.status))
        return hdb.to_json({"revealed": revealed, "me": viewer.slug, "viewer": rec.role, "season": build_season(records)})

    @router.get("/api/history/matches")
    async def api_matches(key: str = Depends(request_key)):
        rec = lookup(settings, key)
        if rec is None:
            return denied()
        viewer = viewer_of(rec)
        with open_history(settings) as conn:
            if conn is None:
                return {"revealed": False, "viewer": rec.role, "me": viewer.slug, "matches": []}
            revealed = hdb.is_revealed(conn)
            cards = []
            for s in hdb.list_summaries(conn):
                if not can_see_match(viewer, s.status):
                    continue
                full = hdb.load_record(conn, s.id)
                cards.append(match_card(full) if full and full.results else summary_card(s))
        return hdb.to_json({"revealed": revealed, "viewer": rec.role, "me": viewer.slug, "matches": cards})

    @router.get("/api/history/match/{match_id}")
    async def api_match(match_id: str, key: str = Depends(request_key)):
        rec = lookup(settings, key)
        if rec is None:
            return denied()
        viewer = viewer_of(rec)
        with open_history(settings) as conn:
            record = hdb.load_record(conn, match_id) if conn else None
            revealed = hdb.is_revealed(conn) if conn else False
        shown = visible_record(viewer, record, revealed) if record else None
        if shown is None:
            return JSONResponse({"error": "no such match"}, status_code=404)
        return hdb.to_json({"revealed": revealed, "me": viewer.slug, "viewer": rec.role, "match": shown, "highlights": match_highlights(shown)})

    @router.get("/api/history/team/{slug}")
    async def api_team(slug: str, key: str = Depends(request_key)):
        rec = lookup(settings, key)
        if rec is None:
            return denied()
        viewer = viewer_of(rec)
        with open_history(settings) as conn:
            records = hdb.load_ended_records(conn) if conn else ()
            revealed = hdb.is_revealed(conn) if conn else False
        th = team_history(slug, records, viewer, revealed)
        if th is None:
            return JSONResponse({"error": "no such team"}, status_code=404)
        return hdb.to_json({"revealed": revealed, "me": viewer.slug, "viewer": rec.role, "team": th})

    @router.get("/api/history/briefing")
    async def api_briefing(
        key: str = Depends(request_key), round: int | None = Query(None), team: str = Query("")
    ):
        """Round briefing JSON for a team's agent. Stats only; own team only for team keys."""
        rec = lookup(settings, key)
        if rec is None:
            return denied()
        slug = briefing_target(rec, team)
        if slug is None:
            return JSONResponse({"error": "team required"}, status_code=400)
        with open_history(settings) as conn:
            records = hdb.load_ended_records(conn) if conn else ()
        n = round if round is not None else br.latest_round(records)
        brief = br.build_briefing(slug, records, n) if n is not None else None
        if brief is None:
            return JSONResponse({"error": "no briefing yet", "round": n, "team": slug}, status_code=404)
        return hdb.to_json(brief)

    return router
