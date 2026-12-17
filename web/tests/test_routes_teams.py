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
    settings.team_size_max = 2
    app = create_app(settings, ingest=False)
    with TestClient(app) as client:
        yield client


def admin_headers(settings) -> dict[str, str]:
    return {"Authorization": "Bearer " + by_role(settings, "admin").key}


def join(client, name="Ana", team="rome"):
    return client.post("/api/join", json={"name": name, "team": team})


def test_join_page_is_public_and_linked_from_home(app_client):
    assert app_client.get("/join").status_code == 200
    assert 'href="/join"' in app_client.get("/").text


def test_join_answers_team_key_page_slack_linear_and_prompt(app_client):
    body = join(app_client).json()
    assert body["ok"] and body["key"] == "ccworkshop_rome_1234" and body["nation"] == "Rome"
    assert body["person"]["name"] == "Ana" and body["team"]["people"] == ["Ana"]
    assert body["slack_channel"] == "#team-rome" and body["linear_project"] == "Rome"
    assert body["slack_url"] == "https://ccworkshopdec18.slack.com/app_redirect?channel=team-rome"
    assert body["linear_url"] == "https://linear.app/cc-workshop-dec-18/project/rome-15230f98d108"
    assert "-F bot=@general.py" in body["prompt"] and "/api/submit" in body["prompt"]  # the one upload command
    assert body["team_page"] == "/t/ccworkshop_rome_1234" and body["team_url"].endswith(body["team_page"])
    assert body["key"] in body["prompt"] and "PASTE-YOUR-TEAM-KEY" not in body["prompt"]


def test_join_status_lists_every_team_its_people_and_room_without_keys(app_client):
    join(app_client)
    join(app_client, name="Bo")
    status = app_client.get("/api/join").json()
    assert [team["slug"] for team in status["teams"]] == ["rome", "athens", "sparta", "gaul", "carthage", "persia", "maurya", "britain"]
    rome = status["teams"][0]
    assert rome["people"] == ["Ana", "Bo"] and rome["is_full"] and not status["is_all_full"]
    assert "ccworkshop_" not in str(status)  # no key (the Slack workspace is ccworkshopdec18)


def test_join_refusals_carry_a_code(app_client):
    join(app_client)
    assert join(app_client, name="ana", team="athens").json()["code"] == "name_taken"
    join(app_client, name="Bo")
    full = join(app_client, name="Cy")
    assert full.status_code == 409 and full.json()["code"] == "team_full" and len(full.json()["teams"]) == 8
    assert join(app_client, name="Cy", team="atlantis").status_code == 400
    invalid = join(app_client, name="")
    assert invalid.status_code == 400 and invalid.json()["code"] == "invalid"
    assert app_client.post("/api/join", content=b"nope").status_code == 400


def test_anywhere_fills_the_emptiest_team(app_client):
    join(app_client)
    assert join(app_client, name="Bo", team="anywhere").json()["key"] == "ccworkshop_athens_1234"


def test_everyone_on_a_team_reads_the_same_team(app_client):
    key = join(app_client).json()["key"]
    join(app_client, name="Bo")
    mine = app_client.get("/api/team", headers={"X-Team-Key": key}).json()
    assert mine["people"] == ["Ana", "Bo"] and mine["team"]["name"] == "Rome" and mine["slack_channel"] == "#team-rome"
    assert app_client.patch("/api/team", headers={"X-Team-Key": key}, json={"members": ["x"]}).status_code in (404, 405)


def test_team_endpoints_need_a_team_key(app_client, settings):
    assert app_client.get("/api/team").status_code == 403
    assert app_client.get("/api/team", headers=admin_headers(settings)).status_code == 403
    assert app_client.get("/api/scrimmages").status_code == 403


def test_a_team_nobody_joined_has_no_people(app_client):
    mine = app_client.get("/api/team", headers={"X-Team-Key": "ccworkshop_britain_1234"}).json()
    assert mine["team"] is None and mine["people"] == []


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
    join(app_client, name="Bo", team="gaul")
    team_id = app_client.app.state.director.registry.slot_teams()["rome"].id
    connection = connect(settings.history_db)
    migrate(connection)
    add_match(connection, "s1", "scrimmage", "2026-12-18T15:10:00Z", [("rome", team_id, "aaa", 1, "win", 1.0), ("gaul", None, "bbb", 2, "eliminated", 0.0)])
    add_match(connection, "live1", "live", "2026-12-18T15:20:00Z", [("rome", team_id, "aaa", 2, "loss", 0.0), ("gaul", None, "bbb", 1, "win", 1.0)])
    connection.execute("INSERT INTO events (match, t_game, t_wall, team, kind, text) VALUES ('s1', 12.5, 'x', 'rome', 'bot', 'order rejected: entity 9 is not yours')")
    connection.execute("INSERT INTO events (match, t_game, t_wall, team, kind, text) VALUES ('s1', 13.0, 'x', 'gaul', 'bot', 'order rejected: secret of gaul')")
    connection.commit()
    connection.close()
    body = app_client.get("/api/scrimmages", headers={"X-Team-Key": first["key"]}).json()
    assert [game["match_id"] for game in body["scrimmages"]] == ["s1"]
    game = body["scrimmages"][0]
    assert game["result"] == "win" and game["version_no"] == 1 and game["teams_in_match"] == 2
    assert game["reject_count"] == 1 and "secret of gaul" not in str(body)
    records = app_client.get("/api/team", headers={"X-Team-Key": first["key"]}).json()["records"]
    assert {(record["kind"], record["wins"], record["losses"]) for record in records} == {("scrimmage", 1, 0), ("live", 0, 1)}


def test_admin_lists_teams_and_people_without_keys_and_shows_a_key_on_request(app_client, settings):
    join(app_client)
    teams = app_client.get("/api/admin/teams", headers=admin_headers(settings)).json()
    assert teams["teams"][0]["people"][0]["name"] == "Ana" and teams["team_count"] == 8 and "rome" not in teams["empty_teams"]
    assert (teams["teams"][0]["pin"], teams["teams"][0]["key"]) == ("1234", "ccworkshop_rome_1234")  # the admin sees each PIN
    shown = app_client.post("/api/admin/teams/athens/show-key", headers=admin_headers(settings)).json()
    assert shown["key"] == "ccworkshop_athens_1234" and shown["team_page"] == "/t/ccworkshop_athens_1234"
    assert app_client.post("/api/admin/teams/atlantis/show-key", headers=admin_headers(settings)).status_code == 404


def test_admin_actions_need_the_admin_key(app_client):
    key = join(app_client).json()["key"]
    assert app_client.get("/api/admin/teams", headers={"X-Team-Key": key}).status_code == 403
    assert app_client.post("/api/admin/teams/rome/show-key", headers={"X-Team-Key": key}).status_code == 403
    assert app_client.post("/api/admin/people/1/remove", headers={"X-Team-Key": key}).status_code == 403
    assert app_client.post("/api/admin/team-count", headers={"X-Team-Key": key}, json={"count": 2}).status_code == 403


def test_admin_moves_and_removes_a_person(app_client, settings):
    person_id = join(app_client).json()["person"]["id"]
    headers = admin_headers(settings)
    moved = app_client.post(f"/api/admin/people/{person_id}/move", headers=headers, json={"team": "gaul"}).json()
    assert moved["ok"] and moved["person"]["team"] == "gaul"
    assert app_client.get("/api/team", headers={"X-Team-Key": "ccworkshop_gaul_1234"}).json()["people"] == ["Ana"]
    removed = app_client.post(f"/api/admin/people/{person_id}/remove", headers=headers).json()
    assert removed["person"]["removed"]
    assert app_client.post(f"/api/admin/people/{person_id}/explode", headers=headers).status_code == 404
    assert app_client.post("/api/admin/people/999/remove", headers=headers).status_code == 404


def test_admin_sets_the_team_count_before_the_tournament_only(app_client, settings):
    headers = admin_headers(settings)
    reply = app_client.post("/api/admin/team-count", headers=headers, json={"count": 4}).json()
    assert reply["teams"] == ["rome", "athens", "sparta", "gaul"]
    assert len(app_client.get("/api/join").json()["teams"]) == 4
    assert [slug for slug, _ in app_client.app.state.director.teams()] == ["rome", "athens", "sparta", "gaul"]
    assert app_client.post("/api/admin/team-count", headers=headers, json={"count": 0}).status_code == 400
    director = app_client.app.state.director
    director.set_tournament(director.tournament.__class__(id="T1", stage="match", round=1))
    assert app_client.post("/api/admin/team-count", headers=headers, json={"count": 6}).status_code == 409


def test_admin_empty_slot_mode_is_saved_and_read_by_the_director(app_client, settings):
    headers = admin_headers(settings)
    assert app_client.post("/api/admin/empty-slot-mode", headers=headers, json={"mode": "sit_out"}).json()["empty_slot_mode"] == "sit_out"
    assert app_client.app.state.director.registry.empty_slot_mode() == "sit_out"
    assert app_client.post("/api/admin/empty-slot-mode", headers=headers, json={"mode": "nope"}).status_code == 400


def test_director_registry_exposes_slot_teams(app_client):
    join(app_client)
    assert app_client.app.state.director.registry.slot_teams()["rome"].name == "Rome"


def test_admin_scrimmage_pause_forwards_in_stub_mode(app_client, settings):
    reply = app_client.post("/api/admin/scrimmage/pause", headers=admin_headers(settings)).json()
    assert reply["ok"] and reply["stub"] and "pause" in reply["text"]
    assert app_client.post("/api/admin/scrimmage/explode", headers=admin_headers(settings)).status_code == 404


def test_scrimmage_status_is_read_from_the_runner_status():
    from web.routes_admin import scrimmage_status

    assert scrimmage_status({"scrimmage": {"enabled": True, "paused": False, "played": 3}})["played"] == 3
    assert scrimmage_status({"phase": "running"}) is None


def test_cross_site_join_is_refused(app_client):
    """Security pass, Dec 17: a page on another site could fill every team through visitors' browsers."""
    body = {"name": "Mallory", "team": "rome"}
    refused = app_client.post("/api/join", json=body, headers={"Origin": "https://evil.example"})
    assert refused.status_code == 403 and "cross-site" in refused.json()["error"]
    assert app_client.post("/api/join", content=b'{"name": "Plain", "team": "rome"}',
                           headers={"Content-Type": "text/plain", "Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert app_client.get("/api/join").json()["teams"][0]["people"] == []
    same_site = app_client.post("/api/join", json=body, headers={"Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"})
    assert same_site.status_code == 200


def test_admin_team_size_route_raises_the_cap_on_join(app_client, settings):
    join(app_client)
    join(app_client, name="Bo")
    assert join(app_client, name="Cy").json()["code"] == "team_full"
    assert app_client.post("/api/admin/team-size", json={"size": 3}).status_code == 403
    raised = app_client.post("/api/admin/team-size", json={"size": 3}, headers=admin_headers(settings))
    assert raised.status_code == 200 and raised.json()["size_max"] == 3
    assert app_client.get("/api/join").json()["size_max"] == 3
    assert join(app_client, name="Cy").json()["ok"]
    assert app_client.post("/api/admin/team-size", json={"size": 1}, headers=admin_headers(settings)).status_code == 409


def test_admin_regenerates_a_pin_and_the_old_key_stops_working(app_client, settings, tmp_path):
    import json

    settings.keys_path = tmp_path / "keys.json"
    headers = admin_headers(settings)
    reply = app_client.post("/api/admin/teams/rome/regenerate-pin", headers=headers).json()
    new_key = reply["key"]
    assert reply["ok"] and new_key.startswith("ccworkshop_rome_") and new_key.endswith(reply["pin"]) and new_key != "ccworkshop_rome_1234"
    assert app_client.get("/api/team", headers={"X-Team-Key": "ccworkshop_rome_1234"}).status_code == 403
    assert app_client.get("/api/team", headers={"X-Team-Key": new_key}).json()["nation"] == "Rome"
    assert app_client.get("/api/team", headers={"X-Team-Key": "ccworkshop_gaul_1234"}).status_code == 200  # others keep theirs
    assert json.loads(settings.keys_path.read_text())["teams"]["rome"] == new_key  # survives a restart
    assert join(app_client).json()["key"] == new_key  # the next joiner is shown the new key
    assert app_client.post("/api/admin/teams/rome/regenerate-pin", headers={"X-Team-Key": new_key}).status_code == 403
    assert app_client.post("/api/admin/teams/atlantis/regenerate-pin", headers=headers).status_code == 404
