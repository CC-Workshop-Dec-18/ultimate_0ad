"""Subscribe to the runner (or fake) WebSocket on 127.0.0.1:8100."""

from __future__ import annotations

import asyncio
import json
import logging

import websockets
from websockets.exceptions import ConnectionClosed

from web.config import Settings
from web.store import Store

log = logging.getLogger("arena.web")


async def ingest_loop(store: Store, settings: Settings, *, stop: asyncio.Event) -> None:
    url = settings.runner_ws
    delay = 0.4
    while not stop.is_set():
        try:
            async with websockets.connect(url, open_timeout=2) as ws:
                log.info("connected to runner at %s", url)
                delay = 0.4
                async for raw in ws:
                    if stop.is_set():
                        return
                    try:
                        msg = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    typ = msg.get("type") or "snap"
                    if typ in ("snap", "team_snap") or "teams" in msg or "me" in msg:
                        store.apply_snap(msg)
                        await store.broadcast()
                    elif typ == "event":
                        ev = msg.get("event") or msg
                        store.control.note(ev.get("kind") or "runner", ev.get("text") or "", ev.get("t") or 0, ev.get("player"), ev.get("team"))
                        if store.full is not None:
                            store.apply_snap(store.full)
                            await store.broadcast()
        except asyncio.CancelledError:
            raise
        except (ConnectionClosed, OSError, TimeoutError, Exception) as exc:
            log.info("runner ingest retry in %.1fs (%s)", delay, type(exc).__name__)
            try:
                await asyncio.wait_for(stop.wait(), timeout=delay)
            except TimeoutError:
                pass
            delay = min(delay * 1.6, 5.0)
