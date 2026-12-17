"""Tournament pages and API. Reads only `arena_public.db` (ended games, stats only).

The admin key can create, start, advance and end a tournament; every other key is
read-only. After each admin action the public database is rebuilt so the pages
follow within one poll.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from arena import ingest as arena_ingest
from arena import public_db
from arena import tournament as tn
from arena.db import connect, migrate
from arena.tournament_view import payload
from web.config import KeyRecord, Settings
from web.keys import lookup
from web.security import request_key

log = logging.getLogger("arena.web")
TEMPLATES = Path(__file__).resolve().parent / "templates"


class AdminBody(BaseModel):
    action: str
    id: str
    name: str = ""
    rounds: int = 3
    max_sim_seconds: int = 800
    seeds: int = 2


# Tournaments a team may enter at once (shown on the page before any data exists).
DEFAULT_TOURNAMENT_QUOTA = 4


def viewer_fields(key_record: KeyRecord) -> dict[str, str]:
    """Who is looking: `viewer` (role) and `me` (own slug, teams only)."""
    return {"viewer": key_record.role, "me": key_record.slug if key_record.role == "team" else ""}


def empty_tournament_payload(key_record: KeyRecord) -> dict[str, Any]:
    """The page's shape before any game has finished (no public database yet)."""
    return {
        "empty": True, **viewer_fields(key_record),
        "revision": 0, "tournament": None, "leaderboard": [], "head_to_head": [], "versions": [],
        "recent": [], "history": {}, "rounds": [], "live_matches": [], "tournaments": [],
        "quota": DEFAULT_TOURNAMENT_QUOTA,
        "teams": {"live": [], "scrimmage": []}, "team_versions": [],
    }


def transition_summary(tournament: Any) -> dict[str, Any]:
    return {
        "id": tournament.id,
        "status": tournament.status,
        "rounds": [{"n": tournament_round.n, "status": tournament_round.status} for tournament_round in tournament.rounds],
    }


def tournament_router(settings: Settings) -> APIRouter:
    router = APIRouter()
    admin_lock = asyncio.Lock()

    def denied() -> JSONResponse:
        return JSONResponse({"error": "unknown key"}, status_code=403)

    def page(key: str) -> FileResponse:
        if lookup(settings, key) is None:
            return FileResponse(TEMPLATES / "denied.html", status_code=403, media_type="text/html")
        return FileResponse(TEMPLATES / "tournament.html", media_type="text/html")

    def standings_page(key: str) -> FileResponse:
        """The keyed Tournament tab: the same standings as the public /standings, with the tab bar."""
        if lookup(settings, key) is None:
            return FileResponse(TEMPLATES / "denied.html", status_code=403, media_type="text/html")
        return FileResponse(TEMPLATES / "standings.html", media_type="text/html")

    @router.get("/standings")
    async def public_standings():
        """Public, no key: standings, the round's stage and countdown, revealed rounds."""
        return FileResponse(TEMPLATES / "standings.html", media_type="text/html")

    @router.get("/spectate")
    async def public_projector():
        """Public, no key: the projector. Stage, countdown, public scoreboard; the revealed round after each match."""
        return FileResponse(TEMPLATES / "spectate.html", media_type="text/html")

    @router.get("/t/{key}/tournament")
    async def team_tournament(key: str):
        return standings_page(key)

    @router.get("/t/{key}/versions")
    async def team_versions(key: str):
        return page(key)

    @router.get("/spectator/{key}/tournament")
    async def spectator_tournament(key: str):
        return standings_page(key)

    @router.get("/admin/{key}/tournament")
    async def admin_tournament(key: str):
        return standings_page(key)

    @router.get("/api/tournament")
    async def api_tournament(
        key: str = Depends(request_key),
        tournament: str = Query(""),
    ):
        key_record = lookup(settings, key)
        if key_record is None:
            return denied()
        public_database = Path(settings.public_db)
        if not public_database.is_file():
            return empty_tournament_payload(key_record)
        tournament_data = await asyncio.to_thread(payload, public_database, tournament or None)
        return {**tournament_data, "empty": False, **viewer_fields(key_record)}

    def run_admin(body: AdminBody) -> dict[str, Any]:
        connection = connect(settings.history_db)
        try:
            migrate(connection)
            tournament = tn.apply(
                connection, body.action, body.id, name=body.name,
                settings=tn.TournamentSettings(body.rounds, body.max_sim_seconds, body.seeds)
                if body.action == "create" else None,
            )
            arena_ingest.bump_public_revision(connection)
            connection.commit()
            public_db.build_public_db(connection, settings.public_db)
        finally:
            connection.close()
        log.info("tournament %s %s -> %s", body.id, body.action, tournament.status)
        return transition_summary(tournament)

    @router.post("/api/tournament/admin")
    async def api_admin(body: AdminBody, key: str = Depends(request_key)):
        key_record = lookup(settings, key)
        if key_record is None:
            return denied()
        if key_record.role != "admin":
            return JSONResponse({"error": "admin key required"}, status_code=403)
        async with admin_lock:
            try:
                return await asyncio.to_thread(run_admin, body)
            except tn.TransitionError as transition_error:
                return JSONResponse({"error": str(transition_error)}, status_code=409)
            except sqlite3.Error as database_error:
                log.exception("tournament admin action failed")
                return JSONResponse({"error": f"database error: {database_error}"}, status_code=500)

    return router
