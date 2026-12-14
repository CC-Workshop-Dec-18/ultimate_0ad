"""Placeholder FastAPI app: team/spectator pages, state API, runner pub/sub.

HTTP binds 127.0.0.1:8000. The runner publishes to ws://127.0.0.1:8100.
There is no /evaluate route and there must never be one.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from websockets.asyncio.server import ServerConnection, serve

from arena.constants import PUBSUB_HOST, PUBSUB_PORT, WEB_HOST, WEB_PORT
from arena.models import MatchConfig, parsed_match_config
from runner.paths import repo_root
from web.hub import Hub

log = logging.getLogger("arena.web")
STATIC = Path(__file__).resolve().parent / "static" / "index.html"


def load_match_config(path: Path | None = None) -> MatchConfig:
    match_path = path or (repo_root() / "match" / "A.json")
    return parsed_match_config(json.loads(match_path.read_text(encoding="utf-8")))


def create_app(
    *,
    hub: Hub | None = None,
    match: MatchConfig | None = None,
    pubsub_host: str = PUBSUB_HOST,
    pubsub_port: int = PUBSUB_PORT,
    enable_pubsub: bool = True,
) -> FastAPI:
    match = match or load_match_config()
    hub = hub or Hub(match)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.hub = hub
        stop = asyncio.Event()
        task: asyncio.Task | None = None

        async def runner_handler(ws: ServerConnection) -> None:
            log.info("runner connected from %s", ws.remote_address)
            try:
                async for raw in ws:
                    message = json.loads(raw)
                    outbound = hub.handle_runner(message)
                    await hub.broadcast(outbound)
            except Exception:  # noqa: BLE001
                log.exception("runner socket closed")

        async def run_pubsub() -> None:
            async with serve(runner_handler, pubsub_host, pubsub_port, reuse_port=False):
                log.info("runner pub/sub on ws://%s:%s", pubsub_host, pubsub_port)
                await stop.wait()

        if enable_pubsub:
            task = asyncio.create_task(run_pubsub())
        yield
        stop.set()
        if task:
            await asyncio.sleep(0)
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    app = FastAPI(title="Arena", lifespan=lifespan)
    app.state.hub = hub

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/")
    async def root() -> FileResponse:
        return FileResponse(STATIC)

    @app.get("/t/{key}")
    async def team_page(key: str) -> FileResponse:
        return FileResponse(STATIC)

    @app.get("/spectator/{key}")
    async def spectator_page(key: str) -> FileResponse:
        return FileResponse(STATIC)

    @app.get("/api/state")
    async def api_state(key: str) -> JSONResponse:
        who = hub.lookup(key)
        if who is None:
            return JSONResponse({"error": "unknown key"}, status_code=403)
        if who == "spectator":
            snap = hub.spectator_snap()
            if snap is None:
                return JSONResponse({"error": "no snapshot yet"}, status_code=404)
            return JSONResponse(snap)
        snap = hub.team_snap(who)
        if snap is None:
            return JSONResponse({"error": "no snapshot yet"}, status_code=404)
        body = {k: v for k, v in snap.items() if k != "type"}
        return JSONResponse(body)

    @app.websocket("/ws")
    async def browser_ws(ws: WebSocket, key: str = "") -> None:
        who = hub.lookup(key)
        await ws.accept()
        if who is None:
            await ws.close(code=4403)
            return
        hub.browsers[ws] = who
        await hub.send_catch_up(ws, who)
        try:
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            hub.browsers.pop(ws, None)

    return app


async def serve_web(
    *,
    host: str = WEB_HOST,
    port: int = WEB_PORT,
    pubsub_host: str = PUBSUB_HOST,
    pubsub_port: int = PUBSUB_PORT,
    hub: Hub | None = None,
    match: MatchConfig | None = None,
    ready: asyncio.Event | None = None,
) -> None:
    app = create_app(
        hub=hub,
        match=match,
        pubsub_host=pubsub_host,
        pubsub_port=pubsub_port,
        enable_pubsub=True,
    )
    config = uvicorn.Config(app, host=host, port=port, log_level="warning", loop="asyncio")
    server = uvicorn.Server(config)
    server.install_signal_handlers = False

    async def _mark_ready() -> None:
        while not server.started:
            await asyncio.sleep(0.02)
        if ready is not None:
            ready.set()

    marker = asyncio.create_task(_mark_ready())
    try:
        await server.serve()
    finally:
        marker.cancel()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Arena web (placeholder)")
    parser.add_argument("--host", default=WEB_HOST)
    parser.add_argument("--port", type=int, default=WEB_PORT)
    parser.add_argument("--pubsub-host", default=PUBSUB_HOST)
    parser.add_argument("--pubsub-port", type=int, default=PUBSUB_PORT)
    args = parser.parse_args(argv)
    if args.host not in {"127.0.0.1", "localhost", "::1"}:
        raise SystemExit("refusing to bind HTTP off loopback (no public tunnels in WS0)")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    uvicorn.run(
        create_app(pubsub_host=args.pubsub_host, pubsub_port=args.pubsub_port),
        host=args.host,
        port=args.port,
        log_level="info",
    )


if __name__ == "__main__":
    main()
