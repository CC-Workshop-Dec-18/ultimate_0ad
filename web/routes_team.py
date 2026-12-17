"""Live match routes for teams and their agents: state, errors, logs, health, orders, /ws."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from typing import Any

from fastapi import APIRouter, Depends, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

from web.app_context import AppContext, error_json
from web.config import KeyRecord
from web.deaths import sim_t
from web.keys import key_from, lookup
from web.maps import map_name_of
from web.orders import OrderSink, players_in_match, resolve_order_player, validate_orders_body
from web.rejects import all_rejects, team_rejects, team_rejects_to_json
from web.security import request_key

log = logging.getLogger("arena.web")
MAX_PROBLEMS_SHOWN = 20
MAX_PROBLEMS_ON_FEED = 3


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


def rejects_payload(key_record: KeyRecord, snapshot: dict[str, Any]) -> dict[str, Any] | None:
    """A team sees its own rejects; spectator and admin see everyone's."""
    if key_record.role == "team" and key_record.player is not None:
        return team_rejects_to_json(team_rejects(snapshot, key_record.player, key_record.slug))
    if key_record.role in ("spectator", "admin"):
        return team_rejects_to_json(all_rejects(snapshot))
    return None


def team_router(context: AppContext) -> APIRouter:
    router = APIRouter()
    settings, store = context.settings, context.store

    def no_snapshot() -> JSONResponse:
        return error_json("no snapshot yet", 503, match=None)

    @router.get("/api/state")
    async def api_state(key: str = Depends(request_key)):
        key_record = lookup(settings, key)
        if key_record is None:
            return error_json("unknown key", 403)
        view = store.view_for(key_record)
        if view is None:
            return no_snapshot()
        return view

    def errors_response(key: str):
        key_record = lookup(settings, key)
        if key_record is None:
            return error_json("unknown key", 403)
        snapshot = store.full
        if snapshot is None:
            return no_snapshot()
        payload = rejects_payload(key_record, snapshot)
        return payload if payload is not None else error_json("unknown key", 403)

    @router.get("/api/rejects")
    async def api_rejects(key: str = Depends(request_key)):
        """Per-team reject errors for humans (feed) and agents."""
        return errors_response(key)

    @router.get("/api/errors")
    async def api_errors(key: str = Depends(request_key)):
        """Live name for reject/bot errors. Same payload as /api/rejects plus `errors`."""
        return errors_response(key)

    @router.get("/api/logs")
    async def api_logs(key: str = Depends(request_key)):
        key_record = lookup(settings, key)
        if key_record is None:
            return error_json("unknown key", 403)
        view = store.view_for(key_record)
        if view is None:
            return no_snapshot()
        return logs_payload(view)

    @router.get("/api/health")
    async def health():
        return health_payload(store.full, len(store.clients))

    async def post_order_reject(key_record: KeyRecord, player: int, error: str) -> None:
        if store.full is None:
            return
        game_seconds = float((store.full or {}).get("t") or 0)
        store.apply_event({"kind": "reject", "source": "order", "error": error, "t": game_seconds, "player": player, "team": key_record.slug})
        await store.broadcast()

    @router.post("/api/orders")
    async def api_orders(request: Request, key: str = Depends(request_key)):
        """HTTP sidecar orders: key → player in this match → schema → runner (loopback)."""
        key_record = lookup(settings, key)
        snapshot = store.full
        resolution = resolve_order_player(key_record, snapshot)
        if resolution.player is None or key_record is None:
            if resolution.error.startswith("arena roster mismatch"):
                log.error("orders refused for %s: roster and runner disagree on its player id", key_record.slug if key_record else "?")
            return error_json(resolution.error, resolution.http_status, accepted=0)
        try:
            body = await request.json()
        except ValueError:
            return error_json('body must be JSON: {"orders": [...]}', 400, accepted=0)
        check = validate_orders_body(body, resolution.player, players_in_match(snapshot))
        if not check.is_ok:
            await post_order_reject(key_record, resolution.player, "; ".join(check.problems[:MAX_PROBLEMS_ON_FEED]))
            return error_json(check.problems[0], 400, problems=list(check.problems[:MAX_PROBLEMS_SHOWN]), accepted=0)
        sink: OrderSink = request.app.state.order_sink
        reply = await asyncio.to_thread(sink.submit, resolution.player, check.orders, check.note)
        payload = {**reply.payload, "player": resolution.player, "team": key_record.slug}
        payload.pop("key", None)
        return JSONResponse(payload, status_code=reply.http_status)

    @router.websocket("/ws")
    async def ws(websocket: WebSocket):
        # Browsers cannot set WebSocket headers, so ?key= stays as the fallback here.
        key_record = lookup(settings, key_from(websocket.headers, websocket.query_params))
        await websocket.accept()
        if key_record is None:
            await websocket.send_json({"type": "error", "error": "unknown key"})
            await websocket.close(code=1008)
            return
        await store.register(websocket, key_record)
        try:
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            store.drop(websocket)
        except Exception:
            store.drop(websocket)

    return router
