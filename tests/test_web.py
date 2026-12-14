from __future__ import annotations

import asyncio
import json
import socket
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from websockets.asyncio.client import connect

from arena.models import parsed_match_config, parsed_team_state
from runner.fakegame import load_recording, replay
from web.app import create_app, serve_web
from web.hub import Hub

MATCH = parsed_match_config(json.loads(Path("match/A.json").read_text()))


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def test_health_and_pages() -> None:
    app = create_app(match=MATCH, enable_pubsub=False)
    client = TestClient(app)
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/").status_code == 200
    assert client.get("/t/dev-rome").status_code == 200
    assert client.get("/spectator/dev-spectator").status_code == 200
    assert "evaluate" not in client.get("/").text.lower()


def test_api_state_unknown_key() -> None:
    app = create_app(match=MATCH, enable_pubsub=False)
    client = TestClient(app)
    assert client.get("/api/state", params={"key": "nope"}).status_code == 403


def test_api_state_after_runner_snap() -> None:
    hub = Hub(MATCH)
    recording = load_recording()
    hub.handle_runner({"type": "hello", "teams": recording["teams"]})
    hub.handle_runner({"type": "snap", "states": recording["frames"][0]["states"]})
    app = create_app(hub=hub, match=MATCH, enable_pubsub=False)
    client = TestClient(app)
    body = client.get("/api/state", params={"key": "dev-rome"}).json()
    state = parsed_team_state(body)
    assert state.me.team == "rome"
    assert all(e.owner != 1 for e in state.visible_enemies)
    spec = client.get("/api/state", params={"key": "dev-spectator"}).json()
    assert spec["spectator"] is True
    assert "rome" in spec["factions"] and "gaul" in spec["factions"]


def test_hub_hides_other_team_events() -> None:
    hub = Hub(MATCH)
    event = {
        "match": "A",
        "t_game": 1,
        "t_wall": 1,
        "team": "gaul",
        "kind": "bot",
        "text": "secret",
        "data_json": None,
    }
    hub.handle_runner({"type": "event", "event": event})
    assert hub.filter_event(event, "rome") is None
    assert hub.filter_event(event, "gaul") is not None
    assert hub.filter_event(event, "spectator") is not None


@pytest.mark.asyncio
async def test_fake_match_streams_snapshots() -> None:
    http_port = _free_port()
    pubsub_port = _free_port()
    recording = load_recording()
    ready = asyncio.Event()
    web_task = asyncio.create_task(
        serve_web(
            host="127.0.0.1",
            port=http_port,
            pubsub_host="127.0.0.1",
            pubsub_port=pubsub_port,
            match=MATCH,
            ready=ready,
        )
    )
    try:
        await asyncio.wait_for(ready.wait(), timeout=5)
        for _ in range(50):
            try:
                async with connect(f"ws://127.0.0.1:{pubsub_port}", open_timeout=0.2):
                    break
            except Exception:
                await asyncio.sleep(0.05)
        else:
            pytest.fail("pub/sub never came up")

        game = asyncio.create_task(
            replay(
                url=f"ws://127.0.0.1:{pubsub_port}",
                recording=recording,
                match=MATCH,
                interval=0.05,
                loop=False,
                call_bots=False,
            )
        )
        async with connect(
            f"ws://127.0.0.1:{http_port}/ws?key=dev-rome", open_timeout=2
        ) as browser:
            got_snap = None
            for _ in range(20):
                raw = await asyncio.wait_for(browser.recv(), timeout=2)
                msg = json.loads(raw)
                if msg.get("type") == "snap" and "me" in msg:
                    got_snap = msg
                    break
            assert got_snap is not None
            state = parsed_team_state({k: v for k, v in got_snap.items() if k != "type"})
            assert state.me.team == "rome"
            assert state.match == "A"
        await asyncio.wait_for(game, timeout=5)
    finally:
        web_task.cancel()
        try:
            await web_task
        except asyncio.CancelledError:
            pass
