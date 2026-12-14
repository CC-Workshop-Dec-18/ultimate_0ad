"""FastAPI app: team / spectator / admin pages, state API, browser WebSocket."""

from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from web.config import Settings
from web.history import history_router
from web.fake import FakePublisher, port_open
from web.ingest import ingest_loop
from web.keys import RedactKeysFilter, lookup
from web.deaths import sim_t
from web.maps import map_name_of
from web.qr import svg_response
from web.rejects import all_rejects, team_rejects, team_rejects_to_json
from web.store import Store
from web.submissions import (
    Submission,
    accept_text,
    rate_decision,
    reject_text,
    submission_to_json,
    validate_bot_zip,
    visible_submissions,
)
from web.submit_store import SubmitVault

log = logging.getLogger("arena.web")
WEB_DIR = Path(__file__).resolve().parent
STATIC = WEB_DIR / "static"
TEMPLATES = WEB_DIR / "templates"


def _submit_json(row: Submission) -> dict[str, Any]:
    return {"id": row.id, "hash": row.hash or None, "status": row.status, "errors": list(row.errors), "files": list(row.files)}


def create_app(settings: Settings | None = None, *, ingest: bool = True) -> FastAPI:
    settings = settings or Settings()
    store = Store(settings)
    stop = asyncio.Event()
    tasks: list[asyncio.Task[Any]] = []
    fake: FakePublisher | None = None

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
    attempts: dict[str, tuple[float, ...]] = {}
    policy = settings.submit_policy

    app = FastAPI(title="Arena web", lifespan=lifespan)
    app.state.store = store
    app.state.settings = settings
    app.state.vault = vault
    logging.getLogger("uvicorn.access").addFilter(RedactKeysFilter())
    logging.getLogger("arena.web").addFilter(RedactKeysFilter())

    @app.get("/favicon.ico")
    async def favicon():
        return FileResponse(STATIC / "favicon.svg", media_type="image/svg+xml")

    app.include_router(history_router(settings))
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
    async def api_state(key: str = Query("")):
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
    async def api_rejects(key: str = Query("")):
        """Per-team reject errors for humans (feed) and agents. Linear later."""
        return _errors_payload(key)

    @app.get("/api/errors")
    async def api_errors(key: str = Query("")):
        """Live name for reject/bot errors. Same payload as /api/rejects plus `errors`."""
        return _errors_payload(key)

    @app.get("/api/logs")
    async def api_logs(key: str = Query("")):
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
    async def api_qr(data: str = Query("")):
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
    async def admin_member(key: str = Query(""), player: int = Query(...), name: str = Query(""), github_login: str = Query("")):
        await admin_rec(key)
        from web.models import Member

        if not name.strip():
            raise HTTPException(400, "name required")
        c = store.control
        c.members.setdefault(player, []).append(Member(name=name.strip(), github_login=github_login.strip()))
        if store.full is not None:
            await store.broadcast()
        return {"ok": True, "stub": True}

    @app.post("/api/admin/action/{action}")
    async def admin_action(action: str, key: str = Query("")):
        await admin_rec(key)
        t = float((store.full or {}).get("t") or 0)
        c = store.control
        text = None
        if action == "pause":
            c.paused = True
            c.status = "paused"
            text = "match paused (stub)"
        elif action == "resume":
            c.paused = False
            c.status = "running"
            text = "match resumed (stub)"
        elif action == "end":
            c.status = "ended"
            c.paused = True
            text = "match ended (stub)"
        elif action == "restart":
            c.status = "running"
            c.paused = False
            text = "match restart queued (stub)"
        elif action.startswith("speed-"):
            try:
                c.speed = float(action.split("-", 1)[1].replace("x", ""))
            except ValueError as exc:
                raise HTTPException(400, "bad speed") from exc
            text = f"speed {c.speed}x (stub)"
        elif action.startswith("bench-"):
            pid = int(action.split("-", 1)[1])
            c.benched.add(pid)
            text = f"benched player {pid} (stub)"
        elif action.startswith("restore-"):
            pid = int(action.split("-", 1)[1])
            c.benched.discard(pid)
            text = f"restored player {pid} (stub)"
        elif action.startswith("starter-"):
            pid = int(action.split("-", 1)[1])
            text = f"swap player {pid} to starter bot (stub)"
        else:
            raise HTTPException(404, "unknown action")
        c.note("admin", text, t)
        if store.full is not None:
            store.apply_snap(store.full)
            await store.broadcast()
        return {"ok": True, "action": action, "stub": True, "text": text}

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

    def submit_key(header_key: str | None, query_key: str):
        return lookup(settings, (header_key or query_key or "").strip())

    @app.post("/api/submit")
    async def api_submit(request: Request, x_team_key: str | None = Header(None)):
        rec = lookup(settings, (x_team_key or "").strip())
        if rec is None or rec.role != "team":
            return JSONResponse({"error": "team key required in X-Team-Key"}, status_code=403)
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
        try:
            form = await request.form(max_files=1, max_fields=4)
        except Exception:
            return JSONResponse(
                {"id": None, "hash": None, "status": "rejected", "errors": ['send multipart form field "bot" with a .zip']},
                status_code=400,
            )
        upload = form.get("bot")
        if upload is None or not hasattr(upload, "read"):
            return JSONResponse(
                {"id": None, "hash": None, "status": "rejected", "errors": ['missing multipart file field "bot"']},
                status_code=400,
            )
        raw = await upload.read(policy.max_zip_bytes + 1)
        if len(raw) > policy.max_zip_bytes:
            row = vault.record_oversize(rec.slug, len(raw), (f"zip too large (cap {policy.max_zip_bytes} bytes)",))
            await post_submission_event(rec, row)
            return JSONResponse(_submit_json(row), status_code=413)
        verdict = validate_bot_zip(raw, policy)
        row = await asyncio.to_thread(vault.record, rec.slug, raw, verdict)
        await post_submission_event(rec, row)
        return JSONResponse(_submit_json(row), status_code=200 if row.status == "accepted" else 422)

    @app.get("/api/submissions")
    async def api_submissions(
        key: str = Query(""),
        team: str | None = Query(None),
        x_team_key: str | None = Header(None),
    ):
        rec = submit_key(x_team_key, key)
        if rec is None:
            return JSONResponse({"error": "unknown key"}, status_code=403)
        rows = visible_submissions(vault.rows(), role=rec.role, slug=rec.slug, team=team)
        return {
            "scope": "own" if rec.role == "team" else "all",
            "submissions": [submission_to_json(r) for r in rows],
        }

    @app.websocket("/ws")
    async def ws(w: WebSocket, key: str = ""):
        rec = lookup(settings, key)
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
