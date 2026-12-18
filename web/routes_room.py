"""The room map's routes (web/room_map.py): GET /api/room for everyone, PUT /api/admin/room and the projector page
/admin/roster for the admin. Thin handlers; the layouts and the fitting are pure in web/room_map.py."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse

from web.app_context import AppContext, error_json, not_found_page
from web.keys import lookup
from web.room_map import RoomMapStore, fit_map, parse_map, room_json
from web.security import request_key

ROOM_CSS = "/static/css/roommap.css?v=rm4"
ROOM_JS = "/static/js/roommap.js?v=rm3"


def roster_page() -> str:
    """/admin/roster: the room map, huge and live, for the projector; the admin can change the grid and drag teams. Pure."""
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <meta name="robots" content="noindex">
  <title>Room map · Arena</title>
  <link rel="icon" href="/favicon.ico" type="image/svg+xml">
  <link rel="stylesheet" href="{ROOM_CSS}">
</head>
<body class="rm-roster">
  <div class="rm-tools" id="rm-tools">
    <label>Grid <select id="rm-layout"></select></label>
    <span class="rm-hint">Drag a team onto another table to swap them. Saved for this tournament.</span>
    <span class="rm-status" id="rm-status" role="status"></span>
  </div>
  <div class="rm-room" id="rm-room" aria-live="polite"><p class="rm-empty">Loading the room…</p></div>
  <script src="{ROOM_JS}"></script>
  <script>ArenaRoom.startRoster();</script>
</body>
</html>"""


def room_router(context: AppContext) -> APIRouter:
    """Included before the pages router, whose /admin/{key} would take /admin/roster."""
    router = APIRouter()
    settings, registry = context.settings, context.registry
    store = RoomMapStore(registry.db_path.parent / "room_maps.json") if registry is not None else None

    def is_admin(key: str) -> bool:
        record = lookup(settings, key) if key else None
        return record is not None and record.role == "admin"

    def teams_of(tournament_id: str) -> list[dict[str, Any]]:
        from web.routes_teams import teams_json  # routes_teams imports routes_pages; late import keeps it one-way
        return teams_json(registry, settings.linear_project_format, tournament_id)

    def current_room(tournament_id: str | None) -> dict[str, Any]:
        wanted = tournament_id or registry.current_tournament_id()
        teams = teams_of(wanted)
        room = fit_map(store.get(wanted) if wanted else None, [team["slug"] for team in teams])
        return room_json(room, teams, wanted or None)

    def save_room(raw: Any) -> tuple[int, dict[str, Any]]:
        wanted = registry.current_tournament_id()
        if not wanted:
            return 409, {"ok": False, "error": "no tournament yet: create one first"}
        teams = teams_of(wanted)
        room, problem = parse_map(raw, [team["slug"] for team in teams])
        if room is None:
            return 400, {"ok": False, "error": problem}
        store.put(wanted, room)
        return 200, {"ok": True, **room_json(room, teams, wanted)}

    @router.get("/api/room")
    async def api_room(tournament: str | None = None):
        """Where each team sits (the current tournament, or ?tournament=<id>): positions and team names only."""
        if registry is None:
            return error_json("no teams on this server", 404)
        payload = await asyncio.to_thread(current_room, (tournament or "").strip() or None)
        return JSONResponse(payload, headers={"Cache-Control": "no-store"})

    @router.put("/api/admin/room", include_in_schema=False)
    async def api_admin_room(request: Request, key: str = Depends(request_key)):
        if registry is None or not is_admin(key):
            return error_json("admin key required", 403)
        try:
            raw = await request.json()
        except ValueError:
            raw = None
        status, payload = await asyncio.to_thread(save_room, raw)
        return JSONResponse(payload, status_code=status)

    @router.get("/admin/roster")
    async def roster(key: str = Depends(request_key)):
        if registry is None or not is_admin(key):
            return not_found_page()
        return HTMLResponse(roster_page())

    return router
