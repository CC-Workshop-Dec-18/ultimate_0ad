"""Upload routes under the security layer: header-only submit, team isolation, rate classes."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from web.app import create_app
from web.config import Settings
from web.security import route_class

GOOD = b"def act(view):\n    return []\n"


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def web(settings: Settings, tmp_path, full_snap):
    settings.league_dir = tmp_path / "league"
    app = create_app(settings, ingest=False)
    app.state.store.apply_snap(full_snap)
    with TestClient(app) as c:
        c.app.state.limiter.clock = FakeClock()
        c.app.state.limiter.reset()
        yield c


def test_route_classes_for_upload_routes():
    assert route_class("/api/bot") == "bot"
    assert route_class("/api/bot/source") == "bot"
    assert route_class("/api/botx") is None
    assert route_class("/bot/AGENTS.md") == "public"
    assert route_class("/bot/starter/general.py") == "public"
    assert route_class("/api/submit") is None  # its own per-team limiter (6/min)


def test_rome_cannot_read_athens_bot(web):
    athens = {"X-Team-Key": "ccworkshop_athens_1234"}
    rome = {"X-Team-Key": "ccworkshop_rome_1234"}
    assert web.post("/api/submit", content=GOOD + b"# athens secret\n", headers=athens).status_code == 200
    mine = web.get("/api/bot", headers=rome).json()
    assert mine["team"] == "rome" and mine["current"] is None and mine["history"] == []
    assert web.get("/api/bot/source", headers=rome).status_code == 404
    theirs = web.get("/api/bot/source", headers={"Authorization": "Bearer ccworkshop_athens_1234"})
    assert theirs.status_code == 200 and "athens secret" in theirs.text
    # No query parameter selects another team.
    assert web.get("/api/bot", params={"team": "athens"}, headers=rome).json()["team"] == "rome"


def test_submit_is_header_only(web):
    assert web.post("/api/submit", content=GOOD, params={"key": "ccworkshop_rome_1234"}).status_code == 403
    assert web.post("/api/submit", content=GOOD, headers={"Authorization": "Bearer ccworkshop_rome_1234"}).status_code == 200


@pytest.mark.parametrize(
    "method,path",
    [("GET", "/api/admin/round"), ("POST", "/api/admin/round/start"), ("POST", "/api/admin/round/open"), ("POST", "/api/admin/action/pause")],
)
def test_team_key_cannot_call_admin(web, method, path):
    assert web.request(method, path, headers={"X-Team-Key": "ccworkshop_rome_1234"}).status_code == 403
    assert web.request(method, path, params={"key": "ccworkshop_rome_1234"}).status_code == 403


def test_api_bot_is_rate_limited_per_key(web):
    rome = {"X-Team-Key": "ccworkshop_rome_1234"}
    codes = [web.get("/api/bot", headers=rome).status_code for _ in range(25)]
    assert codes[:20] == [200] * 20 and codes[-1] == 429
    assert web.get("/api/bot", headers={"X-Team-Key": "ccworkshop_athens_1234"}).status_code == 200
    web.app.state.limiter.clock.now += 5
    assert web.get("/api/bot", headers=rome).status_code == 200


def test_public_files_limited_per_ip_with_room_sized_burst(web):
    codes = [web.get("/bot/starter/general.py").status_code for _ in range(125)]
    assert codes[:120] == [200] * 120 and codes[-1] == 429
    # A valid key does not dodge the IP bucket on public files.
    assert web.get("/bot/AGENTS.md", headers={"X-Team-Key": "ccworkshop_rome_1234"}).status_code == 429


def test_public_files_carry_security_headers(web):
    r = web.get("/bot/AGENTS.md")
    assert r.status_code == 200 and r.headers["x-content-type-options"] == "nosniff"
