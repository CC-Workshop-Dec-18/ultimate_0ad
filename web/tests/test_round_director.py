from __future__ import annotations

import io
import json
import logging
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from web.app import create_app
from web.tests.conftest import admin_upload
from web.config import Settings
from web.fake import FakeMatch
from web.keys import by_role, by_slug
from web.store import ControlBus

GOOD = b"def act(view):\n    return []\n"


class FakeRunner:
    """Stands in for live/live_admin on :8200. Records every call; can be told to fail."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict]] = []
        self.fail_with: tuple[int, str] | None = None
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):  # noqa: D102
                return

            def _go(self, method):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}") if n else {}
                outer.calls.append((method, self.path, body))
                if outer.fail_with and self.path != "/status":
                    code, msg = outer.fail_with
                    out = {"ok": False, "error": msg}
                else:
                    code = 200
                    out = {"ok": True, "phase": "running", "paused": self.path == "/pause", "speed": body.get("speed", 1.0)}
                raw = json.dumps(out).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):  # noqa: N802
                self._go("GET")

            def do_POST(self):  # noqa: N802
                self._go("POST")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def paths(self) -> list[str]:
        return [p for _, p, _ in self.calls]

    def last(self, path: str) -> dict:
        return next(b for _, p, b in reversed(self.calls) if p == path)


def make_zip(body: bytes = GOOD, name: str = "strategy.py") -> bytes:
    """Deterministic: a fixed member timestamp, so the same body always has the same hash.
    (writestr(name, ...) stamps the current time, so a re-upload crossing a 2 s boundary got a
    new hash, a new passing fingerprint, and re-armed the countdown: a flaky test.)"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0)), body)
    return buf.getvalue()


@pytest.fixture
def runner():
    r = FakeRunner()
    yield r
    r.server.shutdown()


@pytest.fixture
def env(tmp_path, runner, monkeypatch):
    monkeypatch.setenv("ARENA_DEATHS_FILE", str(tmp_path / "deaths.json"))
    s = Settings()
    s.fake_mode = "never"
    s.league_dir = tmp_path / "league"
    s.runner_admin = runner.url
    s.round_countdown_s = 10
    s.tournament_rounds = 0  # these tests cover the legacy round flow (auto-start countdown); see test_tournament_flow.py
    app = create_app(s, ingest=False)
    app.state.store.apply_snap(FakeMatch(s, ControlBus(), seed=28).snapshot())
    app.state.director.teams = lambda: [("sparta", "Sparta"), ("gaul", "Gaul")]
    with TestClient(app) as c:
        yield c, app, runner


def keys(app):
    s = app.state.settings
    return by_role(s, "admin").key, by_slug(s, "sparta").key, by_slug(s, "gaul").key, by_role(s, "spectator").key


def upload(c, key, body=GOOD):
    return c.post("/api/submit", **admin_upload(c.app.state.settings, key), files={"bot": ("bot.zip", make_zip(body), "application/zip")})


def round_json(c, admin):
    return c.get("/api/admin/round", params={"key": admin}).json()


def test_panel_follows_uploads(env):
    c, app, _ = env
    admin, sp, ga, _ = keys(app)
    assert {t["slug"]: t["status"] for t in round_json(c, admin)["teams"]} == {"sparta": "none", "gaul": "none"}
    assert upload(c, sp).status_code == 200
    assert upload(c, ga, b"def (:\n").status_code == 422
    teams = {t["slug"]: t for t in round_json(c, admin)["teams"]}
    assert teams["sparta"]["status"] == "passed" and teams["sparta"]["updated"]
    assert teams["gaul"]["status"] == "failed" and teams["gaul"]["errors"]


def test_countdown_cancel_and_auto_start(env):
    c, app, runner = env
    admin, sp, ga, _ = keys(app)
    d = app.state.director
    upload(c, sp)
    d.tick()
    assert round_json(c, admin)["countdown_left"] is None
    upload(c, ga)
    clock = {"t": 100.0}
    d.clock = lambda: clock["t"]
    d.tick()
    assert round_json(c, admin)["countdown_left"] == 10.0
    assert c.post("/api/admin/round/cancel", params={"key": admin}).json()["cancelled"] is True
    clock["t"] = 200.0
    d.tick()
    assert "/start" not in runner.paths()
    upload(c, ga, GOOD + b"# v2\n")
    d.tick()
    assert round_json(c, admin)["countdown_left"] == 10.0
    clock["t"] = 211.0
    d.tick()
    start = runner.last("/start")
    assert start["round"] == 1
    assert set(start["pins"]) == {"sparta", "gaul"}
    assert all(p["source"] == "bot" and p["sha"] for p in start["pins"].values())
    assert runner.last("/config") == {"auto_next_s": 10.0}
    assert round_json(c, admin)["phase"] == "live"


def test_start_now_pins_newest_and_starter_and_locks_uploads(env, tmp_path):
    c, app, runner = env
    admin, sp, ga, _ = keys(app)
    upload(c, sp)
    first = c.get("/api/submissions", params={"key": sp}).json()["submissions"][0]
    upload(c, sp, GOOD + b"# newer\n")
    newest = c.get("/api/submissions", params={"key": sp}).json()["submissions"][0]
    assert newest["id"] != first["id"]
    r = c.post("/api/admin/round/start", params={"key": admin})
    assert r.status_code == 200 and r.json()["ok"]
    pins = runner.last("/start")["pins"]
    assert pins["sparta"]["sha"] == newest["hash"] and pins["sparta"]["upload_id"] == newest["id"]
    assert pins["sparta"]["path"].endswith(f"{newest['id']}/bot")
    assert pins["gaul"]["source"] == "starter" and pins["gaul"]["sha"] == ""
    pinned = json.loads((tmp_path / "league" / "rounds" / "1" / "pins.json").read_text())
    assert {p["team"] for p in pinned["pins"]} == {"sparta", "gaul"}
    during = upload(c, sp)  # Mason: uploads during the main game are kept and go in the next round
    assert during.status_code == 200 and during.json()["queued_for_round"] == 2
    assert c.post("/api/admin/round/start", params={"key": admin}).status_code == 502
    c.post("/api/admin/round/open", params={"key": admin})
    state = round_json(c, admin)
    assert state["round"] == 2 and state["phase"] == "open"
    assert {t["slug"]: t["status"] for t in state["teams"]} == {"sparta": "passed", "gaul": "none"}
    assert upload(c, sp).json()["queued_for_round"] == 2


def test_runner_failure_is_shown_logged_and_has_a_fallback(env, caplog):
    c, app, runner = env
    admin, sp, ga, _ = keys(app)
    upload(c, sp)
    upload(c, ga)
    runner.fail_with = (409, "engine said no")
    with caplog.at_level(logging.ERROR, logger="arena.admin"):
        r = c.post("/api/admin/round/start", params={"key": admin})
    assert r.status_code == 502
    err = r.json()["error"]
    assert "engine said no" in err and "live/ctl.py start" in err
    assert "engine said no" in caplog.text
    state = round_json(c, admin)
    assert state["phase"] == "open" and state["error"] and "engine said no" in state["error"]
    assert state["actions"][0]["ok"] is False
    assert any("ADMIN ERROR" in (e.get("text") or "") for e in app.state.store.control.events)
    assert upload(c, sp).status_code == 200
    d = app.state.director
    d.clock = lambda: 5000.0
    d.tick()
    d.tick()
    assert round_json(c, admin)["countdown_left"] is None


def test_unreachable_runner_says_so(tmp_path, monkeypatch):
    monkeypatch.setenv("ARENA_DEATHS_FILE", str(tmp_path / "deaths.json"))
    s = Settings()
    s.fake_mode = "never"
    s.league_dir = tmp_path / "league"
    s.runner_admin = "http://127.0.0.1:9"
    app = create_app(s, ingest=False)
    admin = by_role(s, "admin").key
    with TestClient(app) as c:
        r = c.post("/api/admin/action/pause", params={"key": admin})
        assert r.status_code == 502
        assert "unreachable" in r.json()["error"] and "live/ctl.py pause" in r.json()["error"]
        assert c.get("/api/admin/round", params={"key": admin}).json()["runner"]["ok"] is False


def test_controls_reach_the_runner(env):
    c, app, runner = env
    admin, *_ = keys(app)
    for action, path in [("pause", "/pause"), ("resume", "/resume"), ("restart", "/restart"), ("next", "/next"), ("end", "/end")]:
        assert c.post(f"/api/admin/action/{action}", params={"key": admin}).json()["ok"]
        assert runner.paths()[-1] == path
    assert c.post("/api/admin/action/speed-4", params={"key": admin}).json()["ok"]
    assert runner.last("/speed") == {"speed": 4.0}
    c.post("/api/admin/action/speed-up", params={"key": admin})
    assert runner.last("/speed") == {"step": "up"}
    assert c.post("/api/admin/action/speed-fast", params={"key": admin}).status_code == 400
    texts = [e["text"] for e in app.state.store.control.events]
    assert "match paused" in texts and "match reset now" in texts and "speed 4x" in texts


def test_admin_key_only(env):
    c, app, runner = env
    admin, sp, ga, spec = keys(app)
    n = len(runner.calls)
    for key in (sp, spec, "nope", ""):
        app.state.limiter.reset()  # 6 tries with a wrong key would hit the wrong-key limit (test_security.py)
        for path in ("/api/admin/action/pause", "/api/admin/round/start", "/api/admin/round/cancel", "/api/admin/round/open", "/api/admin/round/config"):
            assert c.post(path, params={"key": key}).status_code == 403
        app.state.limiter.reset()
        assert c.get("/api/admin/round", params={"key": key}).status_code == 403
    assert len(runner.calls) == n


def test_config_updates_countdown_and_auto_next(env):
    c, app, runner = env
    admin, *_ = keys(app)
    r = c.post("/api/admin/round/config", params={"key": admin, "countdown_s": 30, "auto_next_s": 5, "auto_start": "false"})
    assert r.json()["ok"]
    state = round_json(c, admin)
    assert (state["countdown_s"], state["auto_next_s"], state["auto_start"]) == (30.0, 5.0, False)
    assert runner.last("/config") == {"auto_next_s": 5.0}


def test_spectator_ws_switches_match_without_reconnect(env):
    c, app, _ = env
    admin, sp, ga, spec = keys(app)
    store = app.state.store
    with c.websocket_connect(f"/ws?key={spec}") as ws:
        first = ws.receive_json()
        assert first["match"] == "A"
        nxt = dict(store.full)
        nxt["match"] = "R1-M2"
        nxt["t"] = 1.0
        store.apply_snap(nxt)
        import asyncio

        asyncio.run(store.broadcast())
        got = ws.receive_json()
        assert got["match"] == "R1-M2"


def test_round_teams_env_limits_the_roster(tmp_path, monkeypatch):
    monkeypatch.setenv("ARENA_DEATHS_FILE", str(tmp_path / "deaths.json"))
    s = Settings()
    s.fake_mode = "never"
    s.league_dir = tmp_path / "league"
    s.round_teams = ("sparta", "gaul")
    app = create_app(s, ingest=False)
    assert app.state.director.teams() == [("sparta", "Sparta"), ("gaul", "Gaul")]
