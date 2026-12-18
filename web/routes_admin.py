"""Admin-only routes: match control, round panel, the tournament of rounds, scrimmage lane
pause/resume, member stubs, QR cards.

Tournament controls (`POST /api/admin/tournament/{start|pause|resume|extend|next|end}`) call the
round director's tournament methods; `GET /api/admin/tournament` reads its status.

Team-of-people admin actions (show key, rename, free, remove, empty-slot setting) are in
`web.routes_teams`.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response

from web.app_context import AppContext, error_json
from web.config import KeyRecord
from web.keys import lookup
from web.models import Member
from web.qr import is_public_qr_data, png_bytes, svg_response
from web.round_director import CONTROL_ACTIONS, Reply
from web.routes_rounds import tournament_status
from web.security import request_key
from web.store import ControlBus

MAX_MEMBER_TEXT_CHARS = 64
MAX_PLAYER_ID = 8
SEAT_ACTIONS = ("bench", "restore", "starter")
SCRIMMAGE_ACTIONS = ("pause", "resume")
# Tournament button -> RoundDirector method (web/round_director.py).
TOURNAMENT_ACTIONS: dict[str, str] = {
    "start": "start_tournament",
    "pause": "pause_tournament",
    "resume": "resume_tournament",
    "extend": "extend_review",
    "next": "next_match_now",
    "end": "end_tournament",
}
DEFAULT_EXTEND_S = 120.0
MIN_EXTEND_S = 10.0
MAX_EXTEND_S = 1800.0

ActionKind = Literal["control", "speed", "bench", "restore", "starter", "invalid"]


@dataclass(frozen=True)
class AdminAction:
    """A parsed `/api/admin/action/{action}`. `invalid` carries the HTTP status and reason."""

    kind: ActionKind
    name: str
    player: int | None = None
    speed_x: float | None = None
    speed_step: str | None = None
    http_status: int = 200
    error: str = ""

    @property
    def runner_body(self) -> dict[str, Any]:
        return {"step": self.speed_step} if self.speed_step else {"speed": self.speed_x}

    @property
    def label(self) -> str:
        return f"speed {self.speed_step}" if self.speed_step else f"speed {self.speed_x:g}x"


def parse_admin_action(action: str, control_actions: frozenset[str] | set[str] | tuple[str, ...] = CONTROL_ACTIONS) -> AdminAction:
    """`pause`, `speed-2x`, `speed-up`, `bench-3`, ... → AdminAction. Pure."""
    if action in control_actions:
        return AdminAction("control", action)
    if action.startswith("speed-"):
        argument = action.split("-", 1)[1].replace("x", "")
        if argument in ("up", "down"):
            return AdminAction("speed", action, speed_step=argument)
        try:
            return AdminAction("speed", action, speed_x=float(argument))
        except ValueError:
            return AdminAction("invalid", action, http_status=400, error="bad speed")
    prefix, _, player_text = action.partition("-")
    if prefix in SEAT_ACTIONS and _:
        if not (player_text.isdigit() and 1 <= int(player_text) <= MAX_PLAYER_ID):
            return AdminAction("invalid", action, http_status=400, error=f"player id must be 1..{MAX_PLAYER_ID}")
        return AdminAction(prefix, action, player=int(player_text))  # type: ignore[arg-type]
    return AdminAction("invalid", action, http_status=404, error="unknown action")


@dataclass(frozen=True)
class TournamentAction:
    """A parsed `/api/admin/tournament/{action}`: the director method to call, or why not."""

    action: str
    method_name: str | None
    extend_s: float | None = None
    http_status: int = 200
    error: str = ""


def parse_tournament_action(action: str, seconds: float | None = None) -> TournamentAction:
    """`start` ... `end` → the director method; `extend` takes seconds (default 120, 10..1800). Pure."""
    method_name = TOURNAMENT_ACTIONS.get(action)
    if method_name is None:
        return TournamentAction(action, None, http_status=404, error=f"action must be one of {', '.join(TOURNAMENT_ACTIONS)}")
    if action != "extend":
        return TournamentAction(action, method_name)
    extend_s = DEFAULT_EXTEND_S if seconds is None else float(seconds)
    if not MIN_EXTEND_S <= extend_s <= MAX_EXTEND_S:
        return TournamentAction(action, None, http_status=400, error=f"seconds must be {MIN_EXTEND_S:g}..{MAX_EXTEND_S:g}")
    return TournamentAction(action, method_name, extend_s=extend_s)


def tournament_failure_status(reply_status: int) -> int:
    """A refusal the director answered itself (4xx) keeps its status; anything else is a 502."""
    return reply_status if 400 <= reply_status < 500 else 502


def apply_runner_control(control: ControlBus, runner_payload: Mapping[str, Any]) -> None:
    """Mirror the runner's reported pause/speed/phase onto the shared control bus."""
    if "paused" in runner_payload:
        control.paused = bool(runner_payload["paused"])
    if "speed" in runner_payload:
        try:
            control.speed = float(runner_payload["speed"])
        except (TypeError, ValueError):
            pass
    if runner_payload.get("phase") == "ended":
        control.status = "ended"
    elif "phase" in runner_payload:
        control.status = "paused" if control.paused else "running"


def apply_stub_action(control: ControlBus, parsed: AdminAction) -> None:
    """Without a runner admin, show the effect of the button on the control bus."""
    if parsed.name == "pause":
        control.paused, control.status = True, "paused"
    elif parsed.name in ("resume", "restart", "next"):
        control.paused, control.status = False, "running"
    elif parsed.name == "end":
        control.paused, control.status = True, "ended"
    elif parsed.speed_x is not None:
        control.speed = parsed.speed_x


def scrimmage_status(runner_status: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The fast practice lane's status from the runner's GET /status, or None if it does not report one."""
    lane = (runner_status or {}).get("scrimmage")
    return dict(lane) if isinstance(lane, Mapping) else None


def seat_action_text(parsed: AdminAction) -> str:
    return {
        "bench": f"benched player {parsed.player} (stub)",
        "restore": f"restored player {parsed.player} (stub)",
        "starter": f"swap player {parsed.player} to starter bot (stub)",
    }[parsed.kind]


def admin_router(context: AppContext) -> APIRouter:
    router = APIRouter()
    settings, store, director = context.settings, context.store, context.director

    async def require_admin(key: str) -> KeyRecord:
        key_record = lookup(settings, key)
        if key_record is None or key_record.role != "admin":
            raise HTTPException(status_code=403, detail="admin key required")
        return key_record

    async def after_admin(reply: Reply | None = None) -> None:
        if reply is not None and reply.payload and not reply.stub:
            apply_runner_control(store.control, reply.payload)
        if store.full is not None:
            store.apply_snap(store.full)
            await store.broadcast()

    def runner_failure(action: str, reply: Reply) -> JSONResponse:
        text = director.actions[0]["text"]
        return JSONResponse({"ok": False, "action": action, "error": text, "runner_status": reply.status}, status_code=502)

    @router.get("/api/qr")
    async def api_qr(request: Request, data: str = Query(""), format: str = Query("", max_length=8), key: str = Depends(request_key)):
        """A QR code. The admin: any data (SVG unless format=png). Everyone else (an <img> sends no key): a PNG, only
        for a URL on the site's own hosts or the Slack invite; 400 otherwise. Same data, same picture: cached for good."""
        key_record = lookup(settings, key) if key else None
        if key_record is not None and key_record.role == "admin":
            if format == "png":
                return Response(content=await asyncio.to_thread(png_bytes, data), media_type="image/png", headers={"Cache-Control": "no-store"})
            return svg_response(data)
        if not is_public_qr_data(data, request.headers.get("host", ""), getattr(settings, "slack_invite_url", "") or ""):
            return error_json("a QR code is made only for a link to this site", 400)
        return Response(content=await asyncio.to_thread(png_bytes, data), media_type="image/png",
                        headers={"Cache-Control": "public, max-age=31536000, immutable"})

    @router.post("/api/admin/member")
    async def admin_member(key: str = Depends(request_key), player: int = Query(...), name: str = Query(""), github_login: str = Query("")):
        await require_admin(key)
        if not name.strip():
            raise HTTPException(400, "name required")
        if not 1 <= player <= MAX_PLAYER_ID or len(name) > MAX_MEMBER_TEXT_CHARS or len(github_login) > MAX_MEMBER_TEXT_CHARS:
            raise HTTPException(400, "player 1..8, name and github_login up to 64 chars")
        store.control.members.setdefault(player, []).append(Member(name=name.strip(), github_login=github_login.strip()))
        if store.full is not None:
            await store.broadcast()
        return {"ok": True, "stub": True}

    @router.post("/api/admin/action/{action}")
    async def admin_action(action: str, key: str = Depends(request_key)):
        await require_admin(key)
        parsed = parse_admin_action(action)
        if parsed.kind == "invalid":
            raise HTTPException(parsed.http_status, parsed.error)
        if parsed.kind in ("control", "speed"):
            if parsed.kind == "speed":
                reply = await asyncio.to_thread(director.speed, parsed.runner_body, parsed.label)
            else:
                reply = await asyncio.to_thread(director.control, action)
            if not reply.ok:
                await after_admin()
                return runner_failure(action, reply)
            if reply.stub:
                apply_stub_action(store.control, parsed)
            await after_admin(reply)
            text = director.actions[0]["text"]
            return {"ok": True, "action": action, "stub": reply.stub, "text": text, "runner": reply.payload}
        if parsed.kind == "bench":
            store.control.benched.add(parsed.player)
        elif parsed.kind == "restore":
            store.control.benched.discard(parsed.player)
        text = seat_action_text(parsed)
        director.log_action(action, True, text)
        await after_admin()
        return {"ok": True, "action": action, "stub": True, "text": text}

    @router.get("/api/admin/round")
    async def admin_round(key: str = Depends(request_key)):
        await require_admin(key)
        round_panel = await asyncio.to_thread(director.to_json)
        runner = round_panel.get("runner") or {}
        if runner.get("ok", True) and not runner.get("stub") and "phase" in runner:
            apply_runner_control(store.control, runner)
        round_panel.setdefault("tournament", tournament_status(director))
        return round_panel

    @router.get("/api/admin/tournament")
    async def admin_tournament_status(key: str = Depends(request_key)):
        await require_admin(key)
        return {"ok": True, "tournament": tournament_status(director)}

    @router.post("/api/admin/tournament/{action}")
    async def admin_tournament(action: str, key: str = Depends(request_key), seconds: float | None = Query(None)):
        """Start, pause, resume, extend the review, start the next match now, or end the tournament."""
        await require_admin(key)
        parsed = parse_tournament_action(action, seconds)
        if parsed.method_name is None:
            return JSONResponse({"ok": False, "action": action, "error": parsed.error}, status_code=parsed.http_status)
        method = getattr(director, parsed.method_name, None)
        if method is None:
            return JSONResponse({"ok": False, "action": action, "error": f"this server's round director has no {parsed.method_name} yet"}, status_code=501)
        reply = await asyncio.to_thread(method, parsed.extend_s) if parsed.extend_s is not None else await asyncio.to_thread(method)
        await after_admin(reply if reply.ok else None)
        text = str((reply.payload or {}).get("text") or (director.actions[0]["text"] if director.actions else f"tournament {action}"))
        if not reply.ok:
            return JSONResponse(
                {"ok": False, "action": action, "error": reply.error or text, "tournament": tournament_status(director)},
                status_code=tournament_failure_status(reply.status),
            )
        return {"ok": True, "action": action, "stub": reply.stub, "text": text, "tournament": tournament_status(director)}

    @router.post("/api/admin/round/start")
    async def admin_round_start(key: str = Depends(request_key)):
        await require_admin(key)
        reply = await asyncio.to_thread(director.start_round, "admin")
        await after_admin(reply if reply.ok else None)
        if not reply.ok:
            return runner_failure("start", reply)
        return {"ok": True, "action": "start", "stub": reply.stub, "text": director.actions[0]["text"]}

    @router.post("/api/admin/round/cancel")
    async def admin_round_cancel(key: str = Depends(request_key)):
        await require_admin(key)
        was_counting_down = await asyncio.to_thread(director.cancel_countdown)
        await after_admin()
        return {"ok": True, "action": "cancel", "cancelled": was_counting_down, "text": director.actions[0]["text"]}

    @router.post("/api/admin/round/open")
    async def admin_round_open(key: str = Depends(request_key)):
        await require_admin(key)
        await asyncio.to_thread(director.open_next)
        await after_admin()
        return {"ok": True, "action": "open", "text": director.actions[0]["text"]}

    @router.post("/api/admin/round/config")
    async def admin_round_config(
        key: str = Depends(request_key),
        auto_start: bool | None = Query(None),
        countdown_s: float | None = Query(None),
        auto_next_s: float | None = Query(None),
    ):
        await require_admin(key)
        reply = await asyncio.to_thread(director.configure, auto_start=auto_start, countdown_s=countdown_s, auto_next_s=auto_next_s)
        await after_admin()
        if not reply.ok:
            return runner_failure("config", reply)
        return {"ok": True, "action": "config", "text": director.actions[0]["text"]}

    @router.post("/api/admin/scrimmage/{action}")
    async def admin_scrimmage(action: str, key: str = Depends(request_key)):
        """Pause or resume the fast practice lane on the runner (it must never slow the main game)."""
        await require_admin(key)
        if action not in SCRIMMAGE_ACTIONS:
            raise HTTPException(404, "action must be pause or resume")
        reply = await asyncio.to_thread(director.client.call, "POST", f"/scrimmage/{action}", {})
        if reply.stub:
            text = f"scrimmage {action} (stub: no runner admin configured)"
        elif reply.ok:
            text = f"scrimmage lane {'paused' if action == 'pause' else 'resumed'}"
        else:
            text = f"scrimmage {action} failed: {reply.error or 'runner error'}"
        director.log_action(f"scrimmage-{action}", reply.ok, text)
        status_code = 200 if reply.ok else 502
        return JSONResponse(
            {"ok": reply.ok, "action": action, "stub": reply.stub, "text": text, "error": None if reply.ok else text,
             "scrimmage": scrimmage_status(reply.payload), "runner": reply.payload},
            status_code=status_code,
        )

    return router
