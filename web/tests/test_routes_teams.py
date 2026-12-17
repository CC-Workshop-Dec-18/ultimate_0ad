"""/join, a team's own team/scrimmages, and the admin team actions, through the real app."""

from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from arena.db import connect, migrate
from web.app import create_app
from web.keys import by_role


@pytest.fixture
def app_client(settings, tmp_path):
    settings.history_db = str(tmp_path / "arena.db")
    settings.public_db = str(tmp_path / "arena_public.db")
    app = create_app(settings, ingest=False)
    app.state.director.registry.pick = lambda options: options[0]
    with TestClient(app) as client:
        yield client


def admin_headers(settings) -> dict[str, str]:
    return {"Authorization": "Bearer " + by_role(settings, "admin").key}


def join(client, name="Red Wolves", members=("Ana", "Bo")):
    return client.post("/api/join", json={"name": name, "members": list(members)})


def test_join_page_is_public_and_linked_from_home(app_client):
    assert app_client.get("/join").status_code == 200
    assert 'href="/join"' in app_client.get("/").text


def test_join_answers_nation_key_team_page_and_prompt(app_client):
    reply = join(app_client)
    assert reply.status_code == 200
    body = reply.json()
    assert body["ok"] and body["key"] == f"ccworkshop_{body['team']['slot']}"
    assert body["nation"] == body["team"]["nation"] and body["team"]["members"] == ["Ana", "Bo"]
    assert body["team_page"] == "/t/" + body["key"] and body["team_url"].endswith(body["team_page"])
    assert body["key"] in body["prompt"] and "PASTE-YOUR-TEAM-KEY" not in body["prompt"]


def test_join_status_lists_teams_without_keys(app_client):
    join(app_client)
    status = app_client.get("/api/join").json()
    assert status["slots_free"] == status["slots_total"] - 1 and not status["is_full"]
    assert status["teams"][0]["name"] == "Red Wolves"
    assert "ccworkshop" not in str(status)


def test_join_refusals_carry_a_code(app_client):
    join(app_client)
    taken = join(app_client, name="red wolves")
    assert taken.status_code == 409 and taken.json()["code"] == "name_taken"
    invalid = join(app_client, name="", members=())
    assert invalid.status_code == 400 and invalid.json()["code"] == "invalid" and len(invalid.json()["problems"]) == 2
    assert app_client.post("/api/join", content=b"nope").status_code == 400


def test_full_arena_lists_teams_to_join_instead(app_client):
    for number in range(8):
        assert join(app_client, name=f"Team {number}").status_code == 200
    full = join(app_client, name="Team Late")
    assert full.status_code == 409 and full.json()["code"] == "arena_full"
    assert len(full.json()["teams"]) == 8 and full.json()["teams"][0]["members"] == ["Ana", "Bo"]


def test_team_key_reads_and_edits_its_own_team(app_client):
    key = join(app_client).json()["key"]
    mine = app_client.get("/api/team", headers={"X-Team-Key": key}).json()
    assert mine["team"]["name"] == "Red Wolves" and mine["records"] == []
    edited = app_client.patch("/api/team", headers={"X-Team-Key": key}, json={"members": "Ana, Bo, Cy"})
    assert edited.status_code == 200 and edited.json()["team"]["members"] == ["Ana", "Bo", "Cy"]
    assert app_client.put("/api/team", headers={"X-Team-Key": key}, json={"members": ["x@y.zz"]}).status_code == 400


def test_team_endpoints_need_a_team_key(app_client, settings):
    assert app_client.get("/api/team").status_code == 403
    assert app_client.get("/api/team", headers=admin_headers(settings)).status_code == 403
    assert app_client.get("/api/scrimmages").status_code == 403


def test_a_nation_nobody_joined_cannot_edit_members(app_client):
    reply = app_client.patch("/api/team", headers={"X-Team-Key": "ccworkshop_britain"}, json={"members": ["Ana"]})
    assert reply.status_code == 404
    assert app_client.get("/api/team", headers={"X-Team-Key": "ccworkshop_britain"}).json()["team"] is None


def add_match(connection: sqlite3.Connection, match_id: str, kind: str, ended_at: str, rows) -> None:
    connection.execute(
        "INSERT INTO matches (id, status, kind, ended_at, duration_s, ended_by) VALUES (?, 'ended', ?, ?, 600, 'win')",
        (match_id, kind, ended_at),
    )
    for slot, team_id, sha, placement, result, score in rows:
        connection.execute(
            "INSERT INTO team_match_results (match_id, slot, civ, workshop_team_id, kind, bot_sha256, placement, result, score, ended_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (match_id, slot, slot[:4], team_id, kind, sha, placement, result, score, ended_at),
        )


def test_scrimmages_show_own_games_and_own_rejects_only(app_client, settings):
    first = join(app_client).json()
    join(app_client, name="Blue Herons")
    slot = first["team"]["slot"]
    connection = connect(settings.history_db)
    migrate(connection)
    add_match(connection, "s1", "scrimmage", "2026-12-18T15:10:00Z", [(slot, first["team"]["id"], "aaa", 1, "win", 1.0), ("gaul", 2, "bbb", 2, "eliminated", 0.0)])
    add_match(connection, "live1", "live", "2026-12-18T15:20:00Z", [(slot, first["team"]["id"], "aaa", 2, "loss", 0.0), ("gaul", 2, "bbb", 1, "win", 1.0)])
    connection.execute("INSERT INTO events (match, t_game, t_wall, team, kind, text) VALUES ('s1', 12.5, 'x', ?, 'bot', 'order rejected: entity 9 is not yours')", (slot,))
    connection.execute("INSERT INTO events (match, t_game, t_wall, team, kind, text) VALUES ('s1', 13.0, 'x', 'gaul', 'bot', 'order rejected: secret of gaul')")
    connection.commit()
    connection.close()
    body = app_client.get("/api/scrimmages", headers={"X-Team-Key": first["key"]}).json()
    assert [game["match_id"] for game in body["scrimmages"]] == ["s1"]
    game = body["scrimmages"][0]
    assert game["result"] == "win" and game["version_no"] == 1 and game["teams_in_match"] == 2
    assert game["reject_count"] == 1 and "secret of gaul" not in str(body)
    assert body["record"]["games"] == 1 and body["record"]["kind"] == "scrimmage"
    records = app_client.get("/api/team", headers={"X-Team-Key": first["key"]}).json()["records"]
    assert {(record["kind"], record["wins"], record["losses"]) for record in records} == {("scrimmage", 1, 0), ("live", 0, 1)}


def test_admin_lists_teams_without_keys_and_shows_a_key_on_request(app_client, settings):
    joined = join(app_client).json()
    teams = app_client.get("/api/admin/teams", headers=admin_headers(settings)).json()
    assert teams["teams"][0]["name"] == "Red Wolves" and teams["empty_slot_mode"] == "starter"
    assert "ccworkshop" not in str(teams["teams"])
    shown = app_client.post(f"/api/admin/teams/{joined['team']['id']}/show-key", headers=admin_headers(settings)).json()
    assert shown["key"] == joined["key"] and shown["team_page"] == "/t/" + joined["key"]


def test_admin_team_actions_need_the_admin_key(app_client):
    joined = join(app_client).json()
    assert app_client.get("/api/admin/teams", headers={"X-Team-Key": joined["key"]}).status_code == 403
    assert app_client.post(f"/api/admin/teams/{joined['team']['id']}/show-key", headers={"X-Team-Key": joined["key"]}).status_code == 403


def test_admin_rename_free_assign_remove(app_client, settings):
    team_id = join(app_client).json()["team"]["id"]
    headers = admin_headers(settings)
    renamed = app_client.post(f"/api/admin/teams/{team_id}/rename", headers=headers, json={"name": "Crimson"}).json()
    assert renamed["ok"] and renamed["team"]["name"] == "Crimson"
    freed = app_client.post(f"/api/admin/teams/{team_id}/free", headers=headers).json()
    assert freed["team"]["slot"] is None and not freed["team"]["holds_key"]
    assert app_client.post(f"/api/admin/teams/{team_id}/show-key", headers=headers).json()["key"] is None
    assigned = app_client.post(f"/api/admin/teams/{team_id}/assign", headers=headers, json={"slot": "gaul"}).json()
    assert assigned["team"]["slot"] == "gaul"
    removed = app_client.post(f"/api/admin/teams/{team_id}/remove", headers=headers).json()
    assert removed["team"]["removed"] and removed["team"]["slot"] is None
    assert app_client.post(f"/api/admin/teams/{team_id}/explode", headers=headers).status_code == 404
    assert app_client.post("/api/admin/teams/999/rename", headers=headers, json={"name": "Nobody"}).status_code == 404


def test_admin_empty_slot_mode_is_saved_and_read_by_the_director(app_client, settings):
    headers = admin_headers(settings)
    assert app_client.post("/api/admin/empty-slot-mode", headers=headers, json={"mode": "sit_out"}).json()["empty_slot_mode"] == "sit_out"
    assert app_client.app.state.director.registry.empty_slot_mode() == "sit_out"
    assert app_client.post("/api/admin/empty-slot-mode", headers=headers, json={"mode": "nope"}).status_code == 400


def test_director_registry_exposes_slot_teams(app_client):
    joined = join(app_client).json()
    slot_teams = app_client.app.state.director.registry.slot_teams()
    assert slot_teams[joined["team"]["slot"]].id == joined["team"]["id"]


def test_admin_scrimmage_pause_forwards_in_stub_mode(app_client, settings):
    reply = app_client.post("/api/admin/scrimmage/pause", headers=admin_headers(settings)).json()
    assert reply["ok"] and reply["stub"] and "pause" in reply["text"]
    assert app_client.post("/api/admin/scrimmage/explode", headers=admin_headers(settings)).status_code == 404


def test_scrimmage_status_is_read_from_the_runner_status():
    from web.routes_admin import scrimmage_status

    assert scrimmage_status({"scrimmage": {"enabled": True, "paused": False, "played": 3}})["played"] == 3
    assert scrimmage_status({"phase": "running"}) is None


def test_cross_site_join_is_refused(app_client):
    """Security pass, Dec 17: a page on another site could fill every nation through visitors' browsers."""
    body = {"name": "Evil Origin", "members": ["Mallory"]}
    refused = app_client.post("/api/join", json=body, headers={"Origin": "https://evil.example"})
    assert refused.status_code == 403 and "cross-site" in refused.json()["error"]
    assert app_client.post("/api/join", content=b'{"name": "Plain Text", "members": ["x"]}',
                           headers={"Content-Type": "text/plain", "Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert app_client.get("/api/join").json()["teams"] == []
    same_site = app_client.post("/api/join", json=body, headers={"Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"})
    assert same_site.status_code == 200
    assert app_client.post("/api/join", json={"name": "Script Team", "members": ["Cy"]}).status_code == 200
