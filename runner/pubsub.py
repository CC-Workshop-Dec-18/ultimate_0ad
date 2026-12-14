"""Runner-side client for the local WebSocket pub/sub (SPEC section 3).

Default: ``ws://127.0.0.1:8100``. The web process owns the server; this module
only publishes. Never expose this socket outside loopback.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Mapping
from typing import Any

import websockets
from websockets.asyncio.client import ClientConnection

from arena.constants import PUBSUB_HOST, PUBSUB_PORT

DEFAULT_URL = f"ws://{PUBSUB_HOST}:{PUBSUB_PORT}"


async def connect(url: str = DEFAULT_URL, *, retries: int = 50, delay: float = 0.1) -> ClientConnection:
    last: Exception | None = None
    for _ in range(retries):
        try:
            return await websockets.connect(url)
        except (OSError, Exception) as exc:  # noqa: BLE001 — retry until web is up
            last = exc
            await asyncio.sleep(delay)
    raise ConnectionError(f"could not connect to pub/sub at {url}") from last


async def publish(ws: ClientConnection, message: Mapping[str, Any]) -> None:
    await ws.send(json.dumps(message))


async def publish_iter(url: str, messages: AsyncIterator[Mapping[str, Any]]) -> None:
    async with await connect(url) as ws:
        async for message in messages:
            await publish(ws, message)
