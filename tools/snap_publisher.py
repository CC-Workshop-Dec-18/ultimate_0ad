"""Stand-in runner publisher for load tests: replays recorded full snapshots over a WebSocket.

    python tools/snap_publisher.py --port 8175 --hz 4 ~/.cache/arena-upload/states/snap_*.json

The web ingests it exactly as it ingests `python -m runner.service` (`ARENA_RUNNER_WS`), so
/api/state, /api/public/live and /ws carry real-sized 8-team frames (~0.6-0.9 MB each) without
an engine. Frames play in order, looping, with game time and step moving forward so the web
never sees a rewind. Stdlib + `websockets` only; binds loopback.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from websockets.asyncio.server import ServerConnection, broadcast, serve

STEP_GAME_S = 0.2


@dataclass(frozen=True)
class Clock:
    t: float
    step: int


def next_clock(previous: Clock, hz: float, speed: float) -> Clock:
    """Game time one publish later at `speed` game seconds per wall second."""
    game_s = speed / hz
    return Clock(previous.t + game_s, previous.step + max(1, round(game_s / STEP_GAME_S)))


def frame_text(frame: dict[str, Any], clock: Clock) -> str:
    return json.dumps({"type": "snap", **frame, "t": round(clock.t, 2), "step": clock.step}, separators=(",", ":"))


def load_frames(paths: list[str]) -> list[dict[str, Any]]:
    frames = [json.loads(Path(path).expanduser().read_text()) for path in paths]
    return sorted(frames, key=lambda frame: float(frame.get("t") or 0))


async def publish(port: int, frames: list[dict[str, Any]], hz: float, speed: float) -> None:
    clients: set[ServerConnection] = set()
    latest = {"text": ""}

    async def handler(connection: ServerConnection) -> None:
        clients.add(connection)
        try:
            if latest["text"]:
                await connection.send(latest["text"])
            await connection.wait_closed()
        finally:
            clients.discard(connection)

    clock = Clock(float(frames[0].get("t") or 1.0), int(frames[0].get("step") or 5))
    async with serve(handler, "127.0.0.1", port, max_size=None):
        print(f"snap publisher on ws://127.0.0.1:{port}: {len(frames)} frames at {hz} Hz", flush=True)
        index = 0
        while True:
            latest["text"] = frame_text(frames[index % len(frames)], clock)
            broadcast(clients, latest["text"])
            index += 1
            clock = next_clock(clock, hz, speed)
            await asyncio.sleep(1.0 / hz)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("frames", nargs="+", help="recorded full snapshots (runner publish JSON)")
    parser.add_argument("--port", type=int, default=8175)
    parser.add_argument("--hz", type=float, default=4.0, help="frames per wall second")
    parser.add_argument("--speed", type=float, default=16.0, help="game seconds per wall second")
    args = parser.parse_args()
    asyncio.run(publish(args.port, load_frames(args.frames), args.hz, args.speed))


if __name__ == "__main__":
    main()
