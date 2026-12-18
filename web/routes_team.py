"""Live match routes: state, errors, logs, health, orders (off), /ws.

No team secrets: reads need no key. `?team=<slug>` (or an old team key) gives that team's fogged
view and its rejects; no team gives the public view, which is the full live map. Bots play only
by upload, so `POST /api/orders` is off (410).
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from fastapi import APIRouter, Depends, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response

from web.app_context import AppContext, error_json
from web.config import KeyRecord
from web.deaths import sim_t
from web.keys import key_from, viewer_of
from web.maps import map_name_of
from web.rejects import all_rejects, team_rejects, team_rejects_to_json
from web.security import request_viewer
from web.store import ViewBody, seat_of

log = logging.getLogger("arena.web")
ORDERS_OFF_MESSAGE = "live orders are off: bots play only by upload (POST /api/submit); the newest accepted upload plays the next match"


def health_payload(snapshot: Mapping[str, Any] | None, viewer_count: int) -> dict[str, Any]:
    """Public, keyless: match id, status, game time and map only."""
    has_snapshot = snapshot is not None
    snapshot = snapshot or {}
    map_section = snapshot.get("map") if isinstance(snapshot.get("map"), dict) else {}
    return {
        "ok": True,
        "has_snap": has_snapshot,
        "viewers": viewer_count,
        "match": snapshot.get("match"),
        "status": snapshot.get("status"),
        "t": sim_t(snapshot),
        "map": map_name_of(snapshot) or (map_section or {}).get("name") or "",
        "mapSize": (map_section or {}).get("size") or snapshot.get("mapSize"),
    }


def logs_payload(view: Mapping[str, Any]) -> dict[str, Any]:
    """The log-shaped slice of a (fogged) view."""
    map_section = view.get("map")
    return {
        "match": view.get("match"),
        "t": view.get("t"),
        "status": view.get("status"),
        "map": map_section.get("name") if isinstance(map_section, dict) else map_section,
        "events": view.get("events") or [],
        "feed": view.get("feed") or [],
        "errors": view.get("errors") or view.get("rejects") or [],
        "kills": view.get("kills") or [],
        "standings": view.get("standings") or [],
    }


def live_view_response(body: ViewBody, accept_encoding: str, if_none_match: str) -> Response:
    """The live view, already serialised for this snapshot: gzip when accepted, 304 for the same ETag.
    Never stored by Cloudflare or a browser cache (a team's view is fogged and changes every tick)."""
    headers = {"etag": body.etag, "cache-control": "no-store", "vary": "Accept-Encoding"}
    if body.etag in [tag.strip().removeprefix("W/") for tag in if_none_match.split(",") if tag.strip()]:
        return Response(status_code=304, headers=headers)
    if "gzip" in accept_encoding.lower():
        return Response(body.gzip_body, media_type="application/json", headers={**headers, "content-encoding": "gzip"})
    return Response(body.body, media_type="application/json", headers=headers)


def rejects_payload(key_record: KeyRecord, snapshot: dict[str, Any]) -> dict[str, Any] | None:
    """A team sees its own rejects; spectator and admin see everyone's."""
    if key_record.role == "team":
        player = seat_of(snapshot, key_record.slug, key_record.player)
        if player is None:  # not playing in this match: nothing of its own to show
            return {"match": snapshot.get("match"), "team": key_record.slug, "player": None, "rejects": [], "errors": []}
        return team_rejects_to_json(team_rejects(snapshot, player, key_record.slug))
    if key_record.role in ("spectator", "admin"):
        return team_rejects_to_json(all_rejects(snapshot))
    return None


def team_router(context: AppContext) -> APIRouter:
    router = APIRouter()
    settings, store = context.settings, context.store

    def no_snapshot() -> JSONResponse:
        return error_json("no snapshot yet", 503, match=None)

    def not_playing(key_record: KeyRecord) -> JSONResponse:
        full = store.full or {}
        return error_json(f"{key_record.slug} is not playing in the current match ({len(full.get('teams') or [])} teams)",
                          503, match=full.get("match"), team=key_record.slug)

    @router.get("/api/state")
    async def api_state(request: Request, key_record: KeyRecord = Depends(request_viewer)):
        body = store.view_body(key_record)
        if body is None:
            return not_playing(key_record) if store.full and key_record.role == "team" else no_snapshot()
        return live_view_response(body, request.headers.get("accept-encoding", ""), request.headers.get("if-none-match", ""))

    def errors_response(key_record: KeyRecord):
        snapshot = store.full
        if snapshot is None:
            return no_snapshot()
        payload = rejects_payload(key_record, snapshot)
        return payload if payload is not None else error_json("unknown key", 403)

    @router.get("/api/rejects")
    async def api_rejects(key_record: KeyRecord = Depends(request_viewer)):
        """Per-team reject errors (`?team=<slug>`), or every team's."""
        return errors_response(key_record)

    @router.get("/api/errors")
    async def api_errors(key_record: KeyRecord = Depends(request_viewer)):
        """Live name for reject/bot errors. Same payload as /api/rejects plus `errors`."""
        return errors_response(key_record)

    @router.get("/api/logs")
    async def api_logs(key_record: KeyRecord = Depends(request_viewer)):
        view = store.view_for(key_record)
        if view is None:
            return no_snapshot()
        return logs_payload(view)

    @router.get("/api/health")
    async def health():
        return health_payload(store.full, len(store.clients))

    @router.post("/api/orders")
    async def api_orders():
        """Off: bots play only by upload, and nothing a person sends can change a running match."""
        return error_json(ORDERS_OFF_MESSAGE, 410, accepted=0)

    @router.websocket("/ws")
    async def ws(websocket: WebSocket):
        # Read-only: ?team=<slug> (or an old ?key=) for a team's view, nothing for the full live map.
        key_record = viewer_of(settings, key_from(websocket.headers, websocket.query_params), websocket.query_params.get("team") or "")
        await websocket.accept()
        await store.register(websocket, key_record)
        try:
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            store.drop(websocket)
        except Exception:
            store.drop(websocket)

    return router
