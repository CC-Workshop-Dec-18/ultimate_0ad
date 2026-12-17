from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from arena import tournament as tn
from arena.db import connect, migrate
from arena.ingest import ingest_game
from arena.public_db import build_public_db
from tests.headless_support import make_scratch
from web.app import create_app
from web.config import Settings


@pytest.fixture()
def ts(tmp_path: Path) -> Settings:
    main = tmp_path / "main.db"
    conn = connect(main)
    migrate(conn)
    tn.apply(conn, "create", "ws", name="Workshop")
    tn.apply(conn, "start", "ws")
    for i in range(4):
        a, b = ("alpha", "bravo") if i % 2 == 0 else ("bravo", "alpha")
        ingest_game(conn, make_scratch(tmp_path / f"g{i}.db", f"g{i}", a, b, winner="alpha",
                                       ended_at=f"2026-12-18T18:0{i}:00Z"), tournament_id="ws", round_n=1)
    build_public_db(conn, tmp_path / "pub.db")
    conn.close()
    s = Settings()
    s.fake_mode = "never"
    s.history_db = str(main)
    s.public_db = str(tmp_path / "pub.db")
    return s


@pytest.fixture()
def tc(ts: Settings):
    with TestClient(create_app(ts, ingest=False)) as c:
        yield c


def key_of(s: Settings, role: str, slug: str = "") -> str:
    return next(k for k, r in s.keys.items() if r.role == role and (role != "team" or r.slug == slug))


def test_pages_need_a_key_and_serve_html(tc, ts) -> None:
    team, spec, admin = key_of(ts, "team", "rome"), key_of(ts, "spectator"), key_of(ts, "admin")
    assert "tournament.js" in tc.get(f"/t/{team}/versions").text  # My versions
    for path in (f"/t/{team}/tournament", f"/spectator/{spec}/tournament", f"/admin/{admin}/tournament"):
        r = tc.get(path)
        assert r.status_code == 200 and "tourney.js" in r.text  # the tournament standings, one scoring rule
    for path in ("/t/nope/tournament", "/t/nope/versions", "/spectator/nope/tournament"):
        assert tc.get(path).status_code == 200
    assert tc.get("/admin/nope/tournament").status_code == 403
    assert tc.get(f"/admin/{team}/tournament").status_code == 403


def test_api_returns_standings_for_any_valid_key(tc, ts) -> None:
    assert tc.get("/api/tournament").json()["viewer"] == "spectator"
    team = key_of(ts, "team", "rome")
    d = tc.get("/api/tournament", headers={"Authorization": f"Bearer {team}"}).json()
    assert d["viewer"] == "team" and d["me"] == "rome" and d["tournament"]["id"] == "ws"
    assert [r["slug"] for r in d["leaderboard"]] == ["alpha", "bravo"]
    assert len(d["recent"]) == 4 and d["quota"] == 4


def test_api_carries_no_secret_fields(tc, ts) -> None:
    text = tc.get(f"/api/tournament?key={key_of(ts, 'spectator')}").text.lower()
    for banned in ("sha256", "upload_hash", "git_sha", "key_hash", "rush with hoplites", "prompt", "bot_sha"):
        assert banned not in text


def test_empty_state_before_any_game(tmp_path: Path) -> None:
    s = Settings()
    s.fake_mode = "never"
    s.public_db = str(tmp_path / "none.db")
    with TestClient(create_app(s, ingest=False)) as c:
        d = c.get(f"/api/tournament?key={key_of(s, 'team', 'rome')}").json()
        assert d["empty"] is True and d["leaderboard"] == []


def test_only_admin_can_run_the_tournament(tc, ts) -> None:
    body = {"action": "create", "id": "round2", "name": "Round Two", "rounds": 2}
    assert tc.post("/api/tournament/admin", json=body).status_code == 403
    for k in (key_of(ts, "team", "rome"), key_of(ts, "spectator")):
        assert tc.post("/api/tournament/admin", json=body, headers={"Authorization": f"Bearer {k}"}).status_code == 403
    admin = {"Authorization": f"Bearer {key_of(ts, 'admin')}"}
    r = tc.post("/api/tournament/admin", json=body, headers=admin)
    assert r.status_code == 200 and r.json()["status"] == "draft"
    assert tc.post("/api/tournament/admin", json=body, headers=admin).status_code == 409
    r = tc.post("/api/tournament/admin", json={"action": "start", "id": "round2"}, headers=admin)
    assert r.status_code == 409 and "already running" in r.json()["error"]
    assert tc.post("/api/tournament/admin", json={"action": "end", "id": "ws"}, headers=admin).json()["status"] == "ended"
    assert tc.post("/api/tournament/admin", json={"action": "start", "id": "round2"}, headers=admin).json()["status"] == "running"
    team = key_of(ts, "team", "rome")
    d = tc.get("/api/tournament", headers={"Authorization": f"Bearer {team}"}).json()
    assert d["tournament"]["id"] == "round2" and d["tournament"]["status"] == "running"
    assert tc.get("/api/data/revision", headers={"Authorization": f"Bearer {team}"}).json()["revision"] > 4


def test_bad_action_is_409(tc, ts) -> None:
    admin = {"Authorization": f"Bearer {key_of(ts, 'admin')}"}
    r = tc.post("/api/tournament/admin", json={"action": "explode", "id": "ws"}, headers=admin)
    assert r.status_code == 409
