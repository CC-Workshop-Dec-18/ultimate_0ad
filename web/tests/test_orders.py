"""POST /api/orders on the web app: key → player → schema → loopback runner."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from web.keys import by_role, by_slug
from web.orders import ALLOWED_TYPES, LiveRunnerSink, is_loopback_url, validate_orders_body

PLAYERS = frozenset(range(1, 9))


def _key(client, slug: str | None = None, role: str = "team") -> str:
    s = client.app.state.settings
    key_record = by_slug(s, slug) if slug else by_role(s, role)
    return key_record.key


@pytest.fixture
def runner(tmp_path: Path):
    """A stand-in for live/server_three.py: records what it gets, keyed by its own keys."""
    got: list[dict] = []
    runner_keys = {"1": "rk-sparta-1", "2": "rk-gaul-2"}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):  # quiet
            pass

        def do_POST(self):  # noqa: N802
            q = parse_qs(urlparse(self.path).query)
            key = (q.get("key") or [""])[0]
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            player = next((int(p) for p, k in runner_keys.items() if k == key), None)
            if player is None:
                self.send_response(403)
                out = {"error": "unknown key"}
            else:
                got.append({"player": player, **body})
                self.send_response(200)
                out = {"accepted": len(body["orders"]), "player": player}
            raw = json.dumps(out).encode()
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    keys_file = tmp_path / "runner-keys.json"
    keys_file.write_text(json.dumps({"teams": runner_keys, "spectator": "rk-spec"}))
    yield LiveRunnerSink(f"http://127.0.0.1:{srv.server_address[1]}", keys_file), got
    srv.shutdown()


WALK = {"type": "walk", "entities": [11, 12], "x": 100.0, "z": 120, "queued": False}


def test_allowed_types_match_runner():
    from runner.orders import ALLOWED_TYPES as RUNNER_TYPES

    assert ALLOWED_TYPES == RUNNER_TYPES


def test_schema_checks():
    assert validate_orders_body({"orders": [WALK]}, 1, PLAYERS).is_ok
    assert not validate_orders_body([WALK], 1, PLAYERS).is_ok
    assert "too many orders" in validate_orders_body({"orders": [WALK] * 51}, 1, PLAYERS).problems[0]
    big = {**WALK, "entities": list(range(201))}
    assert "too many entities" in validate_orders_body({"orders": [big]}, 1, PLAYERS).problems[0]
    assert "not allowed" in validate_orders_body({"orders": [{"type": "evaluate", "code": "x"}]}, 1, PLAYERS).problems[0]
    assert "unknown field" in validate_orders_body({"orders": [{**WALK, "cheat": 1}]}, 1, PLAYERS).problems[0]
    assert not validate_orders_body({"orders": [{**WALK, "entities": ["11"]}]}, 1, PLAYERS).is_ok
    assert not validate_orders_body({"orders": [{**WALK, "x": float("nan")}]}, 1, PLAYERS).is_ok
    assert not validate_orders_body({"orders": [{"type": "train", "entities": [1], "template": "spearman", "count": 999}]}, 1, PLAYERS).is_ok
    assert validate_orders_body({"orders": [{"type": "diplomacy", "player": 2, "status": "ally"}]}, 1, PLAYERS).is_ok
    assert not validate_orders_body({"orders": [{"type": "diplomacy", "player": 9, "status": "ally"}]}, 1, PLAYERS).is_ok
    assert not validate_orders_body({"orders": [{"type": "tribute", "player": 1, "amounts": {}}]}, 1, PLAYERS).is_ok


def test_loopback_only():
    assert is_loopback_url("http://127.0.0.1:8000")
    assert not is_loopback_url("http://10.0.0.5:8000")
    assert not is_loopback_url("https://arena.example.com")


def test_live_orders_are_off_for_everyone(client, runner):
    """Bots play only by upload: no key, team key, spectator or admin can send orders, and none reach the runner."""
    sink, got = runner
    client.app.state.order_sink = sink
    for headers in ({}, {"X-Team-Key": _key(client, "gaul")}, {"X-Team-Key": _key(client, role="spectator")}, {"X-Team-Key": _key(client, role="admin")}):
        reply = client.post("/api/orders", json={"orders": [WALK]}, headers=headers)
        assert reply.status_code == 410 and "/api/submit" in reply.json()["error"]
    assert got == []


def test_orders_body_cap(client):
    k = _key(client, "gaul")
    r = client.post("/api/orders", content=b"x" * (300 * 1024), headers={"X-Team-Key": k, "Content-Type": "application/json"})
    assert r.status_code == 413


def test_resolve_order_player():
    from web.config import KeyRecord
    from web.orders import resolve_order_player

    snapshot = {"teams": [{"player": 2, "team": "gaul"}, {"player": 3, "team": "rome"}]}
    gaul = KeyRecord("k", "team", "gaul", "Gaul", "#fff", "gaul", 2)
    assert resolve_order_player(gaul, snapshot).player == 2
    assert resolve_order_player(None, snapshot).http_status == 403
    assert resolve_order_player(KeyRecord("k", "admin", "admin", "Admin", "#fff"), snapshot).http_status == 403
    assert resolve_order_player(gaul, None).http_status == 503
    assert resolve_order_player(gaul, {"teams": []}).http_status == 409
    wrong_seat = KeyRecord("k", "team", "gaul", "Gaul", "#fff", "gaul", 3)
    assert "mismatch" in resolve_order_player(wrong_seat, snapshot).error


def test_order_policy_is_an_argument():
    from web.orders import OrderPolicy

    tight = OrderPolicy(max_orders=1)
    assert not validate_orders_body({"orders": [WALK, WALK]}, 1, PLAYERS, tight).is_ok
    assert validate_orders_body({"orders": [WALK, WALK]}, 1, PLAYERS).is_ok


def test_service_sink_against_real_runner_service(tmp_path: Path):
    """web /api/orders → runner.service loopback intake (python -m runner.service --fake)."""
    import socket
    import subprocess
    import sys
    import time
    import urllib.request

    from web.orders import ServiceRunnerSink, sink_from_env

    def free_port() -> int:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            return sock.getsockname()[1]

    admin_port, publish_port = free_port(), free_port()
    root = Path(__file__).resolve().parents[2]
    process = subprocess.Popen(
        [sys.executable, "-m", "runner.service", "--fake", "--config", "match/two.json",
         "--admin-port", str(admin_port), "--publish-port", str(publish_port),
         "--replay-index", str(tmp_path / "index.json")],
        cwd=root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{admin_port}"
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(base + "/status", timeout=0.5)
                break
            except OSError:
                time.sleep(0.1)
        sink = sink_from_env({"ARENA_ORDERS_URL": base})
        assert isinstance(sink, ServiceRunnerSink)
        idle = sink.submit(1, (WALK,), None)
        assert idle.http_status == 409 and idle.payload["accepted"] == 0
        start = urllib.request.Request(base + "/start", data=b'{"round": 1, "pins": {}}', method="POST")
        urllib.request.urlopen(start, timeout=5)
        reply = sink.submit(1, (WALK,), "test")
        for _ in range(50):
            if reply.http_status == 200:
                break
            time.sleep(0.1)
            reply = sink.submit(1, (WALK,), "test")
        assert reply.http_status == 200 and reply.payload["accepted"] == 1
    finally:
        process.terminate()
        process.wait(timeout=10)
