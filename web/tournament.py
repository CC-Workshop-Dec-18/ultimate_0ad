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

from fastapi import APIRouter, Header, Query
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from arena import ingest as arena_ingest
from arena import public_db
from arena import tournament as tn
from arena.db import connect, migrate
from arena.tournament_view import payload
from web.config import Settings
from web.data import bearer_or_key
from web.keys import lookup

log = logging.getLogger("arena.web")
TEMPLATES = Path(__file__).resolve().parent / "templates"


class AdminBody(BaseModel):
    action: str
    id: str
    name: str = ""
    rounds: int = 3
    max_sim_seconds: int = 800
    seeds: int = 2


def tournament_router(settings: Settings) -> APIRouter:
    router = APIRouter()
    lock = asyncio.Lock()

    def denied() -> JSONResponse:
        return JSONResponse({"error": "unknown key"}, status_code=403)

    def page(key: str) -> FileResponse:
        if lookup(settings, key) is None:
            return FileResponse(TEMPLATES / "denied.html", status_code=403, media_type="text/html")
        return FileResponse(TEMPLATES / "tournament.html", media_type="text/html")

    @router.get("/t/{key}/tournament")
    async def team_tournament(key: str):
        return page(key)

    @router.get("/t/{key}/versions")
    async def team_versions(key: str):
        return page(key)

    @router.get("/spectator/{key}/tournament")
    async def spectator_tournament(key: str):
        return page(key)

    @router.get("/admin/{key}/tournament")
    async def admin_tournament(key: str):
        return page(key)

    @router.get("/api/tournament")
    async def api_tournament(
        authorization: str | None = Header(None),
        key: str = Query(""),
        tournament: str = Query(""),
    ):
        rec = lookup(settings, bearer_or_key(authorization, key))
        if rec is None:
            return denied()
        public = Path(settings.public_db)
        if not public.is_file():
            return {
                "empty": True, "viewer": rec.role, "me": rec.slug if rec.role == "team" else "",
                "revision": 0, "tournament": None, "leaderboard": [], "head_to_head": [], "versions": [],
                "recent": [], "history": {}, "rounds": [], "live_matches": [], "tournaments": [], "quota": 4,
            }
        data = await asyncio.to_thread(payload, public, tournament or None)
        return {**data, "empty": False, "viewer": rec.role, "me": rec.slug if rec.role == "team" else ""}

    def run_admin(body: AdminBody) -> dict[str, Any]:
        conn = connect(settings.history_db)
        try:
            migrate(conn)
            t = tn.apply(
                conn, body.action, body.id, name=body.name,
                settings=tn.TournamentSettings(body.rounds, body.max_sim_seconds, body.seeds)
                if body.action == "create" else None,
            )
            arena_ingest.bump_public_revision(conn)
            conn.commit()
            public_db.build_public_db(conn, settings.public_db)
        finally:
            conn.close()
        log.info("tournament %s %s -> %s", body.id, body.action, t.status)
        return {"id": t.id, "status": t.status, "rounds": [{"n": r.n, "status": r.status} for r in t.rounds]}

    @router.post("/api/tournament/admin")
    async def api_admin(body: AdminBody, authorization: str | None = Header(None), key: str = Query("")):
        rec = lookup(settings, bearer_or_key(authorization, key))
        if rec is None:
            return denied()
        if rec.role != "admin":
            return JSONResponse({"error": "admin key required"}, status_code=403)
        async with lock:
            try:
                return await asyncio.to_thread(run_admin, body)
            except tn.TransitionError as exc:
                return JSONResponse({"error": str(exc)}, status_code=409)
            except sqlite3.Error as exc:
                log.exception("tournament admin action failed")
                return JSONResponse({"error": f"database error: {exc}"}, status_code=500)

    return router
