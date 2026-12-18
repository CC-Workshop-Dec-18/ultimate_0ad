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
THREAD_PARSE_BYTES = 64 * 1024
MAX_FRAME_BYTES = 32 * 1024 * 1024


async def ingest_loop(store: Store, settings: Settings, *, stop: asyncio.Event) -> None:
    url = settings.runner_ws
    delay = 0.4
    while not stop.is_set():
        try:
            # websockets refuses frames over 1 MiB by default; a late 8-team frame is ~0.9 MB and growing.
            async with websockets.connect(url, open_timeout=2, max_size=MAX_FRAME_BYTES) as ws:
                log.info("connected to runner at %s", url)
                delay = 0.4
                async for raw in ws:
                    if stop.is_set():
                        return
                    try:
                        # A full frame is ~0.6-0.9 MB: parse it in a thread, not on the event loop (pages wait on it).
                        msg = await asyncio.to_thread(json.loads, raw) if len(raw) > THREAD_PARSE_BYTES else json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(msg, dict):
                        continue
                    typ = str(msg.get("type") or "snap")
                    if typ in ("snap", "team_snap") or "teams" in msg or "me" in msg or "factions" in msg:
                        store.apply_snap(msg)
                        await store.broadcast()
                    elif typ in ("event", "kill", "reject", "victory", "train", "gather", "diplomacy") or msg.get(
                        "event"
                    ):
                        store.apply_event(msg)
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
