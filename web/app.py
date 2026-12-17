"""FastAPI app: team / spectator / admin pages, state API, browser WebSocket."""

from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from web.config import Settings
from web.data import data_router
from web.history import history_router
from web.replays import replays_router
from web.tournament import tournament_router
from web.fake import FakePublisher, port_open
from web.ingest import ingest_loop
from web.keys import bearer, install_redaction, key_from, lookup
from web.deaths import sim_t
from web.maps import map_name_of
from web.qr import svg_response
from web.round_director import CONTROL_ACTIONS, Reply, RoundDirector, RunnerClient
from web.orders import OrderSink, match_player, match_players, sink_from_env, validate_orders_body
from web.security import EdgeGuard, RateLimiter, request_key
from web.rejects import all_rejects, team_rejects, team_rejects_to_json
from web.store import Store
from web.submissions import (
    RUNNER_ENTRY,
    Submission,
    accept_text,
    looks_like_zip,
    rate_decision,
    reject_text,
    submission_to_json,
    validate_bot_py,
    validate_bot_zip,
    wrap_bot_py,
    visible_submissions,
)
from web.submit_store import SubmitVault

log = logging.getLogger("arena.web")
WEB_DIR = Path(__file__).resolve().parent
STATIC = WEB_DIR / "static"
TEMPLATES = WEB_DIR / "templates"


PARTICIPANT_RULES = WEB_DIR / "participant" / "AGENTS.md"
STARTER_BOT = WEB_DIR.parent / "factions" / "_template" / "general.py"
SUBMIT_TOOL = WEB_DIR.parent / "tools" / "submit.py"


def public_origin(request: Request) -> str:
    """Scheme and host the participant used, for copy-paste commands. Trusts the proxy's
    X-Forwarded-Proto (the Cloudflare tunnel terminates TLS) and the Host header."""
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme).split(",")[0].strip()
    host = request.headers.get("host") or request.url.netloc
    return f"{proto}://{host}"


def bot_version_json(row: Submission) -> dict[str, Any]:
    return {"id": row.id, "hash": row.hash, "time": row.time, "files": list(row.files), "entry": row.entry}


def bot_history_json(row: Submission) -> dict[str, Any]:
    return {"id": row.id, "hash": row.hash or None, "status": row.status, "errors": list(row.errors), "time": row.time}


def _submit_json(row: Submission) -> dict[str, Any]:
    return {"id": row.id, "hash": row.hash or None, "status": row.status, "errors": list(row.errors), "files": list(row.files)}


def create_app(settings: Settings | None = None, *, ingest: bool = True) -> FastAPI:
    settings = settings or Settings()
    store = Store(settings)
    stop = asyncio.Event()
    tasks: list[asyncio.Task[Any]] = []
    fake: FakePublisher | None = None

    async def round_loop() -> None:
        while not stop.is_set():
            try:
                before = director.state
                await asyncio.to_thread(director.tick)
                if director.state != before and store.full is not None:
                    await store.broadcast()
            except Exception:
                log.exception("round tick failed")
            try:
                await asyncio.wait_for(stop.wait(), timeout=1.0)
            except TimeoutError:
                pass

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        nonlocal fake
        if ingest:
            mode = (settings.fake_mode or "auto").lower()
            occupied = await port_open(settings.runner_host, settings.runner_port)
            start_fake = mode == "always" or (mode == "auto" and not occupied)
            if start_fake:
                if occupied and mode == "always":
                    log.warning("port %s busy; not starting fake publisher", settings.runner_port)
                else:
                    fake = FakePublisher(settings, store.control)
                    tasks.append(asyncio.create_task(fake.run(), name="fake-publisher"))
                    try:
                        await asyncio.wait_for(fake.ready.wait(), timeout=2)
                        log.info("fake publisher on %s:%s", settings.runner_host, settings.runner_port)
                    except TimeoutError:
                        log.warning("fake publisher did not bind in time")
            tasks.append(asyncio.create_task(ingest_loop(store, settings, stop=stop), name="ingest"))
            tasks.append(asyncio.create_task(round_loop(), name="round-loop"))
        yield
        stop.set()
        if fake:
            fake.stop()
        for t in tasks:
            t.cancel()
        for t in tasks:
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass

    vault = SubmitVault(settings.league_dir)
    director = RoundDirector(settings, vault, store, RunnerClient(settings.runner_admin))
    attempts: dict[str, tuple[float, ...]] = {}
    policy = settings.submit_policy

    # No Swagger/ReDoc UI on the public origin (they pull CDN assets the CSP blocks);
    # /openapi.json stays so a team's agent can discover the API.
    app = FastAPI(title="Arena web", lifespan=lifespan, docs_url=None, redoc_url=None)
    limiter = RateLimiter()
    app.add_middleware(EdgeGuard, settings=settings, limiter=limiter)
    app.state.limiter = limiter
    app.state.order_sink = sink_from_env()
    app.state.store = store
    app.state.settings = settings
    app.state.vault = vault
    app.state.director = director
    install_redaction(settings)

    @app.get("/favicon.ico")
    async def favicon():
        return FileResponse(STATIC / "favicon.svg", media_type="image/svg+xml")

    app.include_router(history_router(settings))
    app.include_router(data_router(settings))
    app.include_router(tournament_router(settings))
    app.include_router(replays_router(settings))
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    def page(name: str, status_code: int = 200) -> FileResponse:
        return FileResponse(TEMPLATES / name, status_code=status_code, media_type="text/html")

    @app.get("/")
    async def root():
        return page("home.html")

    @app.get("/enter")
    async def enter(key: str = ""):
        rec = lookup(settings, key.strip())
        if rec is None:
            return page("denied.html", 403)
        if rec.role == "team":
            return RedirectResponse(url=f"/t/{rec.key}", status_code=303)
        if rec.role == "spectator":
            return RedirectResponse(url=f"/spectator/{rec.key}", status_code=303)
        return RedirectResponse(url=f"/admin/{rec.key}", status_code=303)

    @app.get("/t/{key}")
    async def team_page(key: str):
        rec = lookup(settings, key)
        if rec is None or rec.role != "team":
            return page("denied.html", 403)
        return page("team.html")

    @app.get("/spectator/{key}")
    async def spectator_page(key: str):
        rec = lookup(settings, key)
        if rec is None or rec.role != "spectator":
            return page("denied.html", 403)
        return page("spectator.html")

    @app.get("/admin/{key}")
    async def admin_page(key: str):
        rec = lookup(settings, key)
        if rec is None or rec.role != "admin":
            return page("denied.html", 403)
        return page("admin.html")

    @app.get("/logs")
    @app.get("/logs/")
    async def logs_page():
        return page("logs.html")

    @app.get("/api/state")
    async def api_state(key: str = Depends(request_key)):
        rec = lookup(settings, key)
        if rec is None:
            return JSONResponse({"error": "unknown key"}, status_code=403)
        view = store.view_for(rec)
        if view is None:
            return JSONResponse({"error": "no snapshot yet", "match": None}, status_code=503)
        return view

    def _errors_payload(key: str):
        rec = lookup(settings, key)
        if rec is None:
            return JSONResponse({"error": "unknown key"}, status_code=403)
        full = store.full
        if full is None:
            return JSONResponse({"error": "no snapshot yet", "match": None}, status_code=503)
        if rec.role == "team" and rec.player is not None:
            return team_rejects_to_json(team_rejects(full, rec.player, rec.slug))
        if rec.role in ("spectator", "admin"):
            return team_rejects_to_json(all_rejects(full))
        return JSONResponse({"error": "unknown key"}, status_code=403)

    @app.get("/api/rejects")
    async def api_rejects(key: str = Depends(request_key)):
        """Per-team reject errors for humans (feed) and agents. Linear later."""
        return _errors_payload(key)

    @app.get("/api/errors")
    async def api_errors(key: str = Depends(request_key)):
        """Live name for reject/bot errors. Same payload as /api/rejects plus `errors`."""
        return _errors_payload(key)

    @app.get("/api/logs")
    async def api_logs(key: str = Depends(request_key)):
        rec = lookup(settings, key)
        if rec is None:
            return JSONResponse({"error": "unknown key"}, status_code=403)
        view = store.view_for(rec)
        if view is None:
            return JSONResponse({"error": "no snapshot yet", "match": None}, status_code=503)
        return {
            "match": view.get("match"),
            "t": view.get("t"),
            "status": view.get("status"),
            "map": (view.get("map") or {}).get("name") if isinstance(view.get("map"), dict) else view.get("map"),
            "events": view.get("events") or [],
            "feed": view.get("feed") or [],
            "errors": view.get("errors") or view.get("rejects") or [],
            "kills": view.get("kills") or [],
            "standings": view.get("standings") or [],
        }

    @app.get("/api/qr")
    async def api_qr(data: str = Query(""), key: str = Depends(request_key)):
        """QR cards for the admin page only. The data is a key URL, so it is never public."""
        rec = lookup(settings, key)
        if rec is None or rec.role != "admin":
            return JSONResponse({"error": "admin key required"}, status_code=403)
        return svg_response(data)

    @app.get("/api/health")
    async def health():
        full = store.full or {}
        m = full.get("map") if isinstance(full.get("map"), dict) else {}
        return {
            "ok": True,
            "has_snap": store.full is not None,
            "viewers": len(store.clients),
            "match": full.get("match"),
            "status": full.get("status"),
            "t": sim_t(full),
            "map": map_name_of(full) or (m or {}).get("name") or "",
            "mapSize": (m or {}).get("size") or full.get("mapSize"),
        }

    async def admin_rec(key: str):
        rec = lookup(settings, key)
        if rec is None or rec.role != "admin":
            raise HTTPException(status_code=403, detail="admin key required")
        return rec

    @app.post("/api/admin/member")
    async def admin_member(key: str = Depends(request_key), player: int = Query(...), name: str = Query(""), github_login: str = Query("")):
        await admin_rec(key)
        from web.models import Member

        if not name.strip():
            raise HTTPException(400, "name required")
        if not 1 <= player <= 8 or len(name) > 64 or len(github_login) > 64:
            raise HTTPException(400, "player 1..8, name and github_login up to 64 chars")
        c = store.control
        c.members.setdefault(player, []).append(Member(name=name.strip(), github_login=github_login.strip()))
        if store.full is not None:
            await store.broadcast()
        return {"ok": True, "stub": True}

    def sync_control(payload: dict[str, Any]) -> None:
        c = store.control
        if "paused" in payload:
            c.paused = bool(payload["paused"])
        if "speed" in payload:
            try:
                c.speed = float(payload["speed"])
            except (TypeError, ValueError):
                pass
        if payload.get("phase") == "ended":
            c.status = "ended"
        elif "phase" in payload:
            c.status = "paused" if c.paused else "running"

    async def after_admin(reply: Reply | None = None) -> None:
        if reply is not None and reply.payload and not reply.stub:
            sync_control(reply.payload)
        if store.full is not None:
            store.apply_snap(store.full)
            await store.broadcast()

    def failure(action: str, reply: Reply, text: str) -> JSONResponse:
        return JSONResponse({"ok": False, "action": action, "error": text, "runner_status": reply.status}, status_code=502)

    def stub_apply(action: str, speed: float | None) -> None:
        c = store.control
        if action == "pause":
            c.paused, c.status = True, "paused"
        elif action in ("resume", "restart", "next"):
            c.paused, c.status = False, "running"
        elif action == "end":
            c.paused, c.status = True, "ended"
        elif speed is not None:
            c.speed = speed

    @app.post("/api/admin/action/{action}")
    async def admin_action(action: str, key: str = Depends(request_key)):
        await admin_rec(key)
        t = float((store.full or {}).get("t") or 0)
        c = store.control
        if action in CONTROL_ACTIONS or action.startswith("speed-"):
            speed_val: float | None = None
            if action.startswith("speed-"):
                arg = action.split("-", 1)[1].replace("x", "")
                if arg in ("up", "down"):
                    body, label = {"step": arg}, f"speed {arg}"
                else:
                    try:
                        speed_val = float(arg)
                    except ValueError as exc:
                        raise HTTPException(400, "bad speed") from exc
                    body, label = {"speed": speed_val}, f"speed {speed_val:g}x"
                reply = await asyncio.to_thread(director.speed, body, label)
            else:
                reply = await asyncio.to_thread(director.control, action)
            if not reply.ok:
                await after_admin()
                return failure(action, reply, director.actions[0]["text"])
            if reply.stub:
                stub_apply(action, speed_val)
            await after_admin(reply)
            text = director.actions[0]["text"]
            return {"ok": True, "action": action, "stub": reply.stub, "text": text, "runner": reply.payload}
        pid_text = action.split("-", 1)[1] if "-" in action else ""
        if action.startswith(("bench-", "restore-", "starter-")) and not (pid_text.isdigit() and 1 <= int(pid_text) <= 8):
            raise HTTPException(400, "player id must be 1..8")
        if action.startswith("bench-"):
            pid = int(pid_text)
            c.benched.add(pid)
            text = f"benched player {pid} (stub)"
        elif action.startswith("restore-"):
            pid = int(pid_text)
            c.benched.discard(pid)
            text = f"restored player {pid} (stub)"
        elif action.startswith("starter-"):
            pid = int(pid_text)
            text = f"swap player {pid} to starter bot (stub)"
        else:
            raise HTTPException(404, "unknown action")
        director.log_action(action, True, text)
        await after_admin()
        return {"ok": True, "action": action, "stub": True, "text": text}

    @app.get("/api/admin/round")
    async def admin_round(key: str = Depends(request_key)):
        await admin_rec(key)
        out = await asyncio.to_thread(director.to_json)
        runner = out.get("runner") or {}
        if runner.get("ok", True) and not runner.get("stub") and "phase" in runner:
            sync_control(runner)
        return out

    @app.post("/api/admin/round/start")
    async def admin_round_start(key: str = Depends(request_key)):
        await admin_rec(key)
        reply = await asyncio.to_thread(director.start_round, "admin")
        await after_admin(reply if reply.ok else None)
        if not reply.ok:
            return failure("start", reply, director.actions[0]["text"])
        return {"ok": True, "action": "start", "stub": reply.stub, "text": director.actions[0]["text"]}

    @app.post("/api/admin/round/cancel")
    async def admin_round_cancel(key: str = Depends(request_key)):
        await admin_rec(key)
        had = await asyncio.to_thread(director.cancel_countdown)
        await after_admin()
        return {"ok": True, "action": "cancel", "cancelled": had, "text": director.actions[0]["text"]}

    @app.post("/api/admin/round/open")
    async def admin_round_open(key: str = Depends(request_key)):
        await admin_rec(key)
        await asyncio.to_thread(director.open_next)
        await after_admin()
        return {"ok": True, "action": "open", "text": director.actions[0]["text"]}

    @app.post("/api/admin/round/config")
    async def admin_round_config(
        key: str = Depends(request_key),
        auto_start: bool | None = Query(None),
        countdown_s: float | None = Query(None),
        auto_next_s: float | None = Query(None),
    ):
        await admin_rec(key)
        reply = await asyncio.to_thread(director.configure, auto_start=auto_start, countdown_s=countdown_s, auto_next_s=auto_next_s)
        await after_admin()
        if not reply.ok:
            return failure("config", reply, director.actions[0]["text"])
        return {"ok": True, "action": "config", "text": director.actions[0]["text"]}

    async def post_submission_event(rec, row: Submission) -> None:
        if rec.player is None:
            return
        t = float((store.full or {}).get("t") or 0)
        if row.status == "accepted":
            event = {"kind": "github", "text": accept_text(row), "t": t}
        else:
            event = {"kind": "reject", "source": "bot", "error": reject_text(row), "sha": row.hash[:12] or None, "t": t}
        if store.full is None:
            return
        store.apply_event({**event, "player": rec.player, "team": rec.slug})
        await store.broadcast()

    def bad_request(text: str) -> JSONResponse:
        return JSONResponse({"id": None, "hash": None, "status": "rejected", "errors": [text]}, status_code=400)

    async def read_upload(request: Request) -> tuple[bytes, str | None] | JSONResponse:
        """Multipart field "bot" (a .zip or a .py), or the raw body (general.py text, or zip bytes).

        Any non-multipart body is taken raw, so `curl --data-binary @general.py` works whatever
        Content-Type curl picks. Reads at most cap + 1 bytes so the caller can say 413.
        """
        cap = policy.max_zip_bytes + 1
        ctype = request.headers.get("content-type", "").lower()
        if not ctype.startswith("multipart/form-data"):
            chunks: list[bytes] = []
            size = 0
            async for chunk in request.stream():
                chunks.append(chunk)
                size += len(chunk)
                if size >= cap:
                    break
            return b"".join(chunks)[:cap], None
        try:
            form = await request.form(max_files=1, max_fields=4)
        except Exception:
            return bad_request('send multipart field "bot" with general.py or a .zip, or post general.py as the raw body')
        upload = form.get("bot")
        if upload is None:
            return bad_request('missing multipart file field "bot"')
        if isinstance(upload, str):
            return upload.encode()[:cap], None
        return await upload.read(cap), upload.filename

    @app.post("/api/submit")
    async def api_submit(request: Request):
        # Header only (X-Team-Key or Authorization: Bearer): uploads never carry the key in the URL.
        header = (request.headers.get("x-team-key") or "").strip() or bearer(request.headers.get("authorization"))
        rec = lookup(settings, header)
        if rec is None or rec.role != "team":
            return JSONResponse({"error": "team key required in X-Team-Key"}, status_code=403)
        if director.locked:
            return JSONResponse(
                {
                    "id": None, "hash": None, "status": "rejected",
                    "errors": [f"round {director.state.round_no} is live and bots are pinned; uploads reopen when the admin opens the next round"],
                },
                status_code=423,
            )
        decision = rate_decision(attempts.get(rec.slug, ()), time.monotonic(), policy)
        if not decision.allowed:
            retry = max(1, int(decision.retry_after + 0.999))
            return JSONResponse(
                {"id": None, "hash": None, "status": "rejected", "errors": [f"rate limit: try again in {retry}s"]},
                status_code=429,
                headers={"Retry-After": str(retry)},
            )
        attempts[rec.slug] = decision.history
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > policy.max_zip_bytes + 64 * 1024:
            row = vault.record_oversize(rec.slug, int(declared), (f"upload too large (cap {policy.max_zip_bytes} bytes)",))
            await post_submission_event(rec, row)
            return JSONResponse(_submit_json(row), status_code=413)
        upload = await read_upload(request)
        if isinstance(upload, JSONResponse):
            return upload
        raw, filename = upload
        if len(raw) > policy.max_zip_bytes:
            row = vault.record_oversize(rec.slug, len(raw), (f"upload too large (cap {policy.max_zip_bytes} bytes)",))
            await post_submission_event(rec, row)
            return JSONResponse(_submit_json(row), status_code=413)
        if looks_like_zip(raw, filename):
            verdict = validate_bot_zip(raw, policy)
        else:
            verdict = validate_bot_py(raw, policy)
            raw = wrap_bot_py(raw)
        director.mark_building(rec.slug, True)
        try:
            row = await asyncio.to_thread(vault.record, rec.slug, raw, verdict)
        finally:
            director.mark_building(rec.slug, False)
        await post_submission_event(rec, row)
        return JSONResponse(_submit_json(row), status_code=200 if row.status == "accepted" else 422)

    @app.get("/api/submissions")
    async def api_submissions(
        key: str = Depends(request_key),
        team: str | None = Query(None),
    ):
        rec = lookup(settings, key)
        if rec is None:
            return JSONResponse({"error": "unknown key"}, status_code=403)
        rows = visible_submissions(vault.rows(), role=rec.role, slug=rec.slug, team=team)
        return {
            "scope": "own" if rec.role == "team" else "all",
            "submissions": [submission_to_json(r) for r in rows],
        }

    def team_rec(key: str):
        rec = lookup(settings, key)
        return rec if rec is not None and rec.role == "team" else None

    @app.get("/api/bot")
    async def api_bot(key: str = Depends(request_key), limit: int = Query(10, ge=1, le=50)):
        """Your team's live (newest accepted) bot plus recent uploads, newest first."""
        rec = team_rec(key)
        if rec is None:
            return JSONResponse({"error": "team key required in X-Team-Key"}, status_code=403)
        rows = visible_submissions(vault.rows(), role="team", slug=rec.slug)
        current = next((r for r in rows if r.status == "accepted"), None)
        return {
            "team": rec.slug,
            "uploads_open": not director.locked,
            "round": director.state.round_no,
            "current": bot_version_json(current) if current else None,
            "history": [bot_history_json(r) for r in rows[:limit]],
        }

    @app.get("/api/bot/source")
    async def api_bot_source(key: str = Depends(request_key)):
        """The general.py of your team's live bot, as text."""
        rec = team_rec(key)
        if rec is None:
            return JSONResponse({"error": "team key required in X-Team-Key"}, status_code=403)
        rows = visible_submissions(vault.rows(), role="team", slug=rec.slug)
        current = next((r for r in rows if r.status == "accepted"), None)
        path = vault.dirs.team_dir(rec.slug) / current.id / "bot" / RUNNER_ENTRY if current else None
        if path is None or not path.is_file():
            return JSONResponse({"error": "no accepted bot yet"}, status_code=404)
        return PlainTextResponse(path.read_text("utf-8", errors="replace"), media_type="text/x-python; charset=utf-8")

    @app.get("/bot/AGENTS.md")
    async def bot_rules(request: Request):
        origin = public_origin(request)
        text = PARTICIPANT_RULES.read_text("utf-8").replace("{{ARENA_URL}}", origin)
        return PlainTextResponse(text, media_type="text/markdown; charset=utf-8")

    @app.get("/bot/starter/general.py")
    async def bot_starter():
        return PlainTextResponse(STARTER_BOT.read_text("utf-8"), media_type="text/x-python; charset=utf-8")

    @app.get("/bot/submit.py")
    async def bot_submit_tool():
        return PlainTextResponse(SUBMIT_TOOL.read_text("utf-8"), media_type="text/x-python; charset=utf-8")

    async def post_order_reject(rec, player: int, error: str) -> None:
        if store.full is None:
            return
        t = float((store.full or {}).get("t") or 0)
        store.apply_event({"kind": "reject", "source": "order", "error": error, "t": t, "player": player, "team": rec.slug})
        await store.broadcast()

    @app.post("/api/orders")
    async def api_orders(request: Request, key: str = Depends(request_key)):
        """HTTP sidecar orders: key → player in this match → schema → runner (loopback)."""
        rec = lookup(settings, key)
        if rec is None or rec.role != "team" or rec.player is None:
            return JSONResponse({"error": "team key required (X-Team-Key header)", "accepted": 0}, status_code=403)
        full = store.full
        if full is None:
            return JSONResponse({"error": "no match running yet", "accepted": 0}, status_code=503)
        player = match_player(full, rec.slug)
        if player is None:
            return JSONResponse({"error": f"team {rec.slug} is not in the current match", "accepted": 0}, status_code=409)
        if player != rec.player:
            # Roster and runner disagree about who is who: refuse rather than move someone else's units.
            log.error("orders refused: %s is player %s in the match but %s in the web roster", rec.slug, player, rec.player)
            return JSONResponse({"error": "arena roster mismatch; tell the organiser", "accepted": 0}, status_code=409)
        try:
            body = await request.json()
        except ValueError:
            return JSONResponse({"error": 'body must be JSON: {"orders": [...]}', "accepted": 0}, status_code=400)
        check = validate_orders_body(body, player, match_players(full))
        if not check.ok:
            await post_order_reject(rec, player, "; ".join(check.problems[:3]))
            return JSONResponse({"error": check.problems[0], "problems": list(check.problems[:20]), "accepted": 0}, status_code=400)
        sink: OrderSink = app.state.order_sink
        reply = await asyncio.to_thread(sink.submit, player, check.orders, check.note)
        payload = {**reply.payload, "player": player, "team": rec.slug}
        payload.pop("key", None)
        return JSONResponse(payload, status_code=reply.status)

    @app.websocket("/ws")
    async def ws(w: WebSocket):
        # Browsers cannot set WebSocket headers, so ?key= stays as the fallback here.
        rec = lookup(settings, key_from(w.headers, w.query_params))
        await w.accept()
        if rec is None:
            await w.send_json({"type": "error", "error": "unknown key"})
            await w.close(code=1008)
            return
        await store.register(w, rec)
        try:
            while True:
                await w.receive_text()
        except WebSocketDisconnect:
            store.drop(w)
        except Exception:
            store.drop(w)

    return app


app = create_app()
