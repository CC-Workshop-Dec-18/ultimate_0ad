"""Replay recorded team snapshots so other workstreams can run without 0 A.D.

Publishes to the web over the local WebSocket pub/sub (default ws://127.0.0.1:8100).
Does not start pyrogenesis and does not expose /evaluate.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from arena.codec import to_jsonable
from arena.constants import PUBSUB_HOST, PUBSUB_PORT
from arena.models import MatchConfig, parsed_match_config, parsed_team_state
from arena.view import View
from runner.paths import repo_root
from runner.pubsub import connect, publish
from runner.recording import generate_fake_match
from runner.validate import parse_orders, validate_orders

log = logging.getLogger("arena.fakegame")

DEFAULT_RECORDING = repo_root() / "tests" / "snapshots" / "fake_match_A.json"
DEFAULT_MATCH = repo_root() / "match" / "A.json"


def load_recording(path: Path | None = None) -> dict:
    recording_path = path or DEFAULT_RECORDING
    if recording_path.is_file():
        return json.loads(recording_path.read_text(encoding="utf-8"))
    log.warning("no recording at %s; generating a canned match", recording_path)
    return generate_fake_match()


def load_match(path: Path | None = None) -> MatchConfig:
    return parsed_match_config(json.loads((path or DEFAULT_MATCH).read_text(encoding="utf-8")))


def load_bots(factions_dir: Path | None = None) -> dict[str, Callable[[View], list]]:
    root = factions_dir or (repo_root() / "factions")
    bots: dict[str, Callable[[View], list]] = {}
    for general in sorted(root.glob("*/general.py")):
        slug = general.parent.name
        spec = importlib.util.spec_from_file_location(f"factions.{slug}.general", general)
        if spec is None or spec.loader is None:
            continue
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        act = getattr(module, "act", None)
        if callable(act):
            bots[slug] = act
    return bots


def call_bot(act: Callable[[View], list], view: View) -> tuple[list, list[str]]:
    notes: list[str] = []
    try:
        raw = act(view)
    except Exception as exc:  # noqa: BLE001 — bot isolation
        return [], [f"bot raised {type(exc).__name__}: {exc}"]
    parsed = parse_orders(raw)
    notes.extend(parsed.rejected)
    owned = {u.id for u in view.units()} | {b.id for b in view.buildings()}
    visible = {e.id for e in view.enemies()}
    checked = validate_orders(
        parsed.accepted, owned_entity_ids=owned, visible_enemy_ids=visible
    )
    notes.extend(checked.rejected)
    notes.extend(view.logs)
    return checked.accepted, notes


async def replay(
    *,
    url: str,
    recording: dict,
    match: MatchConfig | None = None,
    interval: float = 0.25,
    loop: bool = True,
    call_bots: bool = True,
    once_ready: asyncio.Event | None = None,
) -> None:
    """Push scenery, then each recorded frame, to the web pub/sub."""
    teams = recording.get("teams") or [
        to_jsonable(t) for t in (match.teams if match else [])
    ]
    bots = load_bots() if call_bots else {}
    memory: dict[str, dict[str, Any]] = {team["slug"]: {} for team in teams}

    ws = await connect(url)
    try:
        await publish(
            ws,
            {
                "type": "hello",
                "match": recording.get("match", match.id if match else "A"),
                "teams": teams,
            },
        )
        await publish(
            ws,
            {
                "type": "scenery",
                "size": recording.get("map_size", 320),
                "scenery": recording.get("scenery", []),
            },
        )
        if once_ready is not None:
            once_ready.set()
        frames = recording["frames"]
        while True:
            for frame in frames:
                states = {
                    slug: parsed_team_state(raw)
                    for slug, raw in frame["states"].items()
                }
                if call_bots:
                    for slug, state in states.items():
                        act = bots.get(slug)
                        if act is None:
                            continue
                        view = View.from_state(state, memory=memory.setdefault(slug, {}))
                        accepted, notes = call_bot(act, view)
                        for text in notes:
                            await publish(
                                ws,
                                {
                                    "type": "event",
                                    "event": {
                                        "match": state.match,
                                        "t_game": state.t,
                                        "t_wall": time.time(),
                                        "team": slug,
                                        "kind": "bot",
                                        "text": text,
                                        "data_json": None,
                                    },
                                },
                            )
                        if accepted:
                            log.debug("%s issued %s order(s)", slug, len(accepted))
                await publish(
                    ws,
                    {
                        "type": "snap",
                        "states": {
                            slug: to_jsonable(state)
                            for slug, state in states.items()
                        },
                    },
                )
                for event in frame.get("events") or []:
                    await publish(ws, {"type": "event", "event": event})
                await asyncio.sleep(interval)
            if not loop:
                break
    finally:
        await ws.close()


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Replay a recorded match to the web pub/sub")
    p.add_argument("--pubsub", default=f"ws://{PUBSUB_HOST}:{PUBSUB_PORT}")
    p.add_argument("--recording", type=Path, default=DEFAULT_RECORDING)
    p.add_argument("--match", type=Path, default=DEFAULT_MATCH)
    p.add_argument("--interval", type=float, default=0.25)
    p.add_argument("--once", action="store_true", help="play the recording once and exit")
    p.add_argument("--no-bots", action="store_true")
    return p


async def amain(argv: list[str] | None = None) -> None:
    args = build_arg_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    recording = load_recording(args.recording)
    match = load_match(args.match)
    log.info("publishing %s frames to %s", len(recording["frames"]), args.pubsub)
    await replay(
        url=args.pubsub,
        recording=recording,
        match=match,
        interval=args.interval,
        loop=not args.once,
        call_bots=not args.no_bots,
    )


def main(argv: list[str] | None = None) -> None:
    asyncio.run(amain(argv))


if __name__ == "__main__":
    main()
