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
    assert route_class("/bot/starter/strategy.py") == "public"
    assert route_class("/api/submit") is None  # its own per-team limiter (6/min)


def admin_headers(web) -> dict[str, str]:
    from web.keys import by_role

    return {"Authorization": "Bearer " + by_role(web.app.state.settings, "admin").key}


def test_every_team_reads_any_team_bot_by_slug(web):
    """No team secrets: a team's bot status and source are public with ?team=<slug>."""
    assert web.post("/api/submit", content=GOOD + b"# athens plan\n", params={"team": "athens", "name": "Ada"}, headers=admin_headers(web)).status_code == 200
    rome = web.get("/api/bot", params={"team": "rome"}).json()
    assert rome["team"] == "rome" and rome["current"] is None and rome["history"] == []
    assert web.get("/api/bot/source", params={"team": "rome"}).status_code == 404
    hidden = web.get("/api/bot/source", params={"team": "athens"})
    assert hidden.status_code == 409 and "athens plan" not in hidden.text  # not played in a revealed round yet
    athens = web.get("/api/bot", params={"team": "athens"}).json()
    assert athens["current"]["uploaded_by"] == "Ada" and athens["current_note"].startswith("Submitted by Ada at ")
    assert web.get("/api/bot").status_code == 400  # which team?


def test_a_file_upload_needs_the_admin_key(web):
    """Participants send prompts; only the organiser's admin key uploads a Python or zip file."""
    for headers in ({}, {"X-Team-Key": "ccworkshop_rome_1234"}, {"X-Team-Key": "rome"}):
        refused = web.post("/api/submit", content=GOOD, params={"team": "rome"}, headers=headers)
        assert refused.status_code == 403 and "send a prompt instead" in refused.json()["errors"][0], headers
    assert web.post("/api/submit", content=GOOD, params={"team": "rome", "key": admin_headers(web)["Authorization"][7:]}).status_code == 403
    assert web.post("/api/submit", content=GOOD, headers=admin_headers(web)).status_code == 400  # which team?
    assert web.post("/api/submit", content=GOOD, params={"team": "rome", "name": "<b>x"}, headers=admin_headers(web)).status_code == 400
    accepted = web.post("/api/submit", files={"bot": ("strategy.py", GOOD)}, data={"team": "rome", "name": "Ada"}, headers=admin_headers(web))
    assert accepted.status_code == 200 and accepted.json()["team"] == "rome" and accepted.json()["uploaded_by"] == "Ada"
    assert "unless someone on your team submits again before it starts" in accepted.json()["note"]


def test_uploads_are_limited_per_team_and_per_address(web):
    headers = admin_headers(web)
    rome = [web.post("/api/submit", content=GOOD, params={"team": "rome"}, headers=headers).status_code for _ in range(7)]
    assert rome[:6] == [200] * 6 and rome[6] == 429
    assert web.post("/api/submit", content=GOOD, params={"team": "athens"}, headers=headers).status_code == 200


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
    codes = [web.get("/bot/starter/strategy.py").status_code for _ in range(125)]
    assert codes[:120] == [200] * 120 and codes[-1] == 429
    # A valid key does not dodge the IP bucket on public files.
    assert web.get("/bot/AGENTS.md", headers={"X-Team-Key": "ccworkshop_rome_1234"}).status_code == 429


def test_public_files_carry_security_headers(web):
    r = web.get("/bot/AGENTS.md")
    assert r.status_code == 200 and r.headers["x-content-type-options"] == "nosniff"


def test_a_bot_source_opens_only_once_a_revealed_round_played_it(web, monkeypatch):
    """Regression: with no keys, /api/bot/source?team= showed any team's next bot during the match."""
    import json

    upload = web.post("/api/submit", content=GOOD + b"# rome plan\n", params={"team": "rome"}, headers=admin_headers(web)).json()
    director = web.app.state.director
    pins_dir = web.app.state.vault.dirs.root / "rounds" / "1"
    pins_dir.mkdir(parents=True)
    (pins_dir / "pins.json").write_text(json.dumps({"round": 1, "pins": [{"team": "rome", "sha": upload["hash"], "path": "", "source": "bot", "upload_id": upload["id"]}]}))
    monkeypatch.setattr(director, "revealed_through", lambda: 0, raising=False)
    assert web.get("/api/bot/source", params={"team": "rome"}).status_code == 409  # round 1 still playing
    monkeypatch.setattr(director, "revealed_through", lambda: 1, raising=False)
    shown = web.get("/api/bot/source", params={"team": "rome"})
    assert shown.status_code == 200 and "rome plan" in shown.text
    web.post("/api/submit", content=GOOD + b"# rome next plan\n", params={"team": "rome"}, headers=admin_headers(web))
    assert web.get("/api/bot/source", params={"team": "rome"}).status_code == 409  # the newer bot has not played
