"""``make dev``: web on :8000, pub/sub on :8100, fake match replaying snapshots."""

from __future__ import annotations

import argparse
import asyncio
import logging

from arena.constants import PUBSUB_HOST, PUBSUB_PORT, WEB_HOST, WEB_PORT
from runner.fakegame import load_match, load_recording, replay
from web.app import serve_web

log = logging.getLogger("arena.dev")


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Run the fake match and placeholder page")
    p.add_argument("--host", default=WEB_HOST, help="HTTP bind host (loopback only)")
    p.add_argument("--port", type=int, default=WEB_PORT)
    p.add_argument("--pubsub-host", default=PUBSUB_HOST)
    p.add_argument("--pubsub-port", type=int, default=PUBSUB_PORT)
    p.add_argument("--interval", type=float, default=0.25)
    return p


async def run_dev(
    *,
    host: str = WEB_HOST,
    port: int = WEB_PORT,
    pubsub_host: str = PUBSUB_HOST,
    pubsub_port: int = PUBSUB_PORT,
    interval: float = 0.25,
) -> None:
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise SystemExit("refusing to bind HTTP off loopback (no public tunnels in WS0)")
    match = load_match()
    recording = load_recording()
    web_task = asyncio.create_task(
        serve_web(host=host, port=port, pubsub_host=pubsub_host, pubsub_port=pubsub_port)
    )
    await asyncio.sleep(0.2)
    print(f"placeholder  http://{host}:{port}/")
    print(f"pubsub       ws://{pubsub_host}:{pubsub_port}  (runner → web, loopback only)")
    if match.spectator_key:
        print(f"spectator    http://{host}:{port}/spectator/{match.spectator_key}")
    for team in match.teams:
        if team.key:
            print(f"{team.name:<12} http://{host}:{port}/t/{team.key}")
    print("Ctrl+C to stop")
    game_task = asyncio.create_task(
        replay(
            url=f"ws://{pubsub_host}:{pubsub_port}",
            recording=recording,
            match=match,
            interval=interval,
            loop=True,
        )
    )
    try:
        await asyncio.gather(web_task, game_task)
    finally:
        web_task.cancel()
        game_task.cancel()


def main(argv: list[str] | None = None) -> None:
    args = build_arg_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    asyncio.run(
        run_dev(
            host=args.host,
            port=args.port,
            pubsub_host=args.pubsub_host,
            pubsub_port=args.pubsub_port,
            interval=args.interval,
        )
    )


if __name__ == "__main__":
    main()
