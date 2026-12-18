"""/join, a team's own team/scrimmages, and the admin team actions, through the real app."""

from __future__ import annotations

import json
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
    assert 'href="/join"' in app_client.get("/about").text


def test_join_answers_the_public_team_page_slack_linear_and_prompt_without_a_key(app_client):
    body = join(app_client).json()
    assert body["ok"] and "key" not in body and body["nation"] == "Rome"
    assert body["person"]["name"] == "Ana" and body["team"]["people"] == ["Ana"]
    assert body["slack_channel"] == "#team-rome" and body["linear_project"] == "Rome"
    assert body["slack_url"] == "https://ccworkshopdec18.slack.com/app_redirect?channel=team-rome"
    assert body["linear_url"] == "https://linear.app/cc-workshop-dec-18/project/rome-15230f98d108"
    assert body["team_page"] == "/team/rome" and body["team_url"].endswith("/team/rome")
    assert "ccworkshop_" not in str(body) and "PASTE-YOUR-TEAM-KEY" not in body["prompt"] and "{{" not in body["prompt"]
    assert app_client.get(body["team_page"]).status_code == 200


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


def test_anywhere_fills_the_emptiest_teams_at_random(app_client, monkeypatch):
    """Random among the emptiest: whatever it picks, the teams stay even. The tie-break is pinned (last in team
    order) so this can't flake; test_team_registry checks that it really is random."""
    import web.team_registry as registry_module

    offered = []
    monkeypatch.setattr(registry_module.random, "choice", lambda teams: offered.append(list(teams)) or teams[-1])
    join(app_client)  # Ana picks Rome
    placed = [join(app_client, name=name, team="anywhere").json()["team"]["slug"] for name in ("Bo", "Cy", "Di", "Ed", "Fy", "Gu", "Hal")]
    assert placed == ["britain", "maurya", "persia", "carthage", "gaul", "sparta", "athens"]  # one each, never Rome
    assert offered[0] == ["athens", "sparta", "gaul", "carthage", "persia", "maurya", "britain"]  # only the emptiest
    ninth = join(app_client, name="Ivo", team="anywhere").json()["team"]["slug"]
    assert ninth == "britain" and offered[-1] == ["rome", "athens", "sparta", "gaul", "carthage", "persia", "maurya", "britain"]
    sizes = sorted(team["size"] for team in app_client.get("/api/join").json()["teams"])
    assert sizes == [1, 1, 1, 1, 1, 1, 1, 2]  # all 8 tied, so any of them was fair


def test_everyone_on_a_team_reads_the_same_team(app_client):
    join(app_client)
    join(app_client, name="Bo")
    mine = app_client.get("/api/team", params={"team": "rome"}).json()
    assert mine["people"] == ["Ana", "Bo"] and mine["team"]["name"] == "Rome" and mine["slack_channel"] == "#team-rome"
    assert app_client.get("/api/team", headers={"X-Team-Key": "ccworkshop_rome_1234"}).json() == mine  # an old key still works
    assert app_client.patch("/api/team", params={"team": "rome"}, json={"members": ["x"]}).status_code in (404, 405)


def test_team_endpoints_ask_which_team(app_client, settings):
    assert app_client.get("/api/team").status_code == 400
    assert app_client.get("/api/team", headers=admin_headers(settings)).status_code == 400
    assert app_client.get("/api/scrimmages").status_code == 400
    assert app_client.get("/api/team", params={"team": "atlantis"}).status_code == 400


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
    join(app_client)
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
    body = app_client.get("/api/scrimmages", params={"team": "rome"}).json()
    assert [game["match_id"] for game in body["scrimmages"]] == ["s1"]
    game = body["scrimmages"][0]
    assert game["result"] == "win" and game["version_no"] == 1 and game["teams_in_match"] == 2
    assert game["reject_count"] == 1 and "secret of gaul" not in str(body)
    records = app_client.get("/api/team", params={"team": "rome"}).json()["records"]
    assert {(record["kind"], record["wins"], record["losses"]) for record in records} == {("scrimmage", 1, 0), ("live", 0, 1)}


def test_admin_lists_teams_and_people_with_no_keys_or_pins(app_client, settings):
    join(app_client)
    teams = app_client.get("/api/admin/teams", headers=admin_headers(settings)).json()
    assert teams["teams"][0]["people"][0]["name"] == "Ana" and teams["team_count"] == 8 and "rome" not in teams["empty_teams"]
    assert "pin" not in teams["teams"][0] and "key" not in teams["teams"][0] and "ccworkshop_" not in str(teams)
    for gone in ("/api/admin/teams/athens/show-key", "/api/admin/teams/athens/regenerate-pin"):
        assert app_client.post(gone, headers=admin_headers(settings)).status_code in (404, 405)


def test_admin_actions_need_the_admin_key(app_client):
    join(app_client)
    key = "ccworkshop_rome_1234"
    assert app_client.get("/api/admin/teams", headers={"X-Team-Key": key}).status_code == 403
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


def test_join_step_one_checks_the_name_without_saving_anyone(app_client):
    join(app_client, name="Ana")
    ok = app_client.get("/api/join/name", params={"name": " Cy  Lee "})
    assert ok.status_code == 200 and ok.json() == {"ok": True, "code": "ok", "name": "Cy Lee", "error": None, "problems": [],
                                                    "team": None, "suggestion": None}
    assert ok.headers["cache-control"] == "private, no-store"
    taken = app_client.get("/api/join/name", params={"name": "ana"}).json()
    assert taken["code"] == "name_taken" and taken["team"] == "rome" and taken["suggestion"] == "ana A."
    assert app_client.get("/api/join/name", params={"name": "a@b.co"}).json()["code"] == "invalid"
    assert app_client.get("/api/join/name").json()["code"] == "invalid"
    assert app_client.get("/api/join").json()["teams"][0]["people"] == ["Ana"]  # nothing saved by the checks


def test_join_page_asks_the_name_first_and_shows_teams_only_in_step_two(app_client):
    page = app_client.get("/join").text
    assert page.index('id="name-step"') < page.index('id="join-name"') < page.index('id="tournament-step"') < page.index('id="team-step"') \
        < page.index('id="team-picker"')
    assert '<section class="card join-form" id="tournament-step" aria-labelledby="tournament-title" hidden>' in page
    assert '<section class="card join-form" id="team-step" aria-labelledby="team-title" hidden>' in page


# ---- membership per tournament (FLOW.md) --------------------------------------------------------


def make_plan(settings, plan_id: str, teams=("rome", "gaul"), team_size=3, created_at="2026-12-18T15:00:00Z", finished_at=None):
    connection = connect(settings.history_db)
    migrate(connection)
    connection.execute(
        "INSERT INTO tournament_plans (id, created_at, teams_json, rounds, match_min, review_min, empty_slots, team_size, finished_at) "
        "VALUES (?, ?, ?, 6, 5, 5, 'starter', ?, ?)", (plan_id, created_at, json.dumps(list(teams)), team_size, finished_at))
    connection.commit()
    connection.close()


def test_join_lists_the_open_tournaments_and_their_teams(app_client, settings):
    make_plan(settings, "T-old", created_at="2026-12-18T09:00:00Z", finished_at="2026-12-18T10:00:00Z")
    make_plan(settings, "T-new")
    status = app_client.get("/api/join").json()
    assert status["tournament_id"] == "T-new" and [t["id"] for t in status["tournaments"]] == ["T-new"]
    assert status["tournaments"][0]["state"] == "setup" and status["tournaments"][0]["team_count"] == 2
    teams = app_client.get("/api/tournaments/T-new/teams").json()
    assert teams["tournament_id"] == "T-new" and [t["slug"] for t in teams["teams"]] == ["rome", "gaul"]
    assert teams["teams"][0]["room"] == 3 and teams["teams"][0]["members"] == [] and teams["teams"][0]["linear_url"]
    assert app_client.get("/api/tournaments/T-nope/teams").status_code == 404


def test_the_same_name_can_join_the_next_tournament_but_not_a_finished_one(app_client, settings):
    make_plan(settings, "T-old", created_at="2026-12-18T09:00:00Z")
    assert app_client.post("/api/tournaments/T-old/join", json={"name": "Ana", "team": "rome"}).json()["tournament_id"] == "T-old"
    taken = app_client.get("/api/join/name", params={"name": "ana", "tournament": "T-old"}).json()
    assert taken["code"] == "name_taken"
    make_plan(settings, "T-new", created_at="2026-12-18T12:00:00Z")
    assert app_client.get("/api/join/name", params={"name": "ana", "tournament": "T-new"}).json()["ok"]
    joined = app_client.post("/api/tournaments/T-new/join", json={"name": "Ana", "team": "anywhere"}).json()
    assert joined["ok"] and joined["tournament_id"] == "T-new" and joined["person"]["tournament_id"] == "T-new"
    assert app_client.get("/api/tournaments/T-old/teams").json()["teams"][0]["members"] == ["Ana"]
    connection = connect(settings.history_db)
    connection.execute("UPDATE tournament_plans SET finished_at = '2026-12-18T13:00:00Z' WHERE id = 'T-old'")
    connection.commit()
    connection.close()
    closed = app_client.post("/api/tournaments/T-old/join", json={"name": "Bo", "team": "rome"})
    assert closed.status_code == 409 and closed.json()["code"] == "closed"
    assert app_client.post("/api/tournaments/T-x/join", json={"name": "Bo", "team": "rome"}).status_code == 404
    assert app_client.post("/api/join", json={"name": "Cy", "team": "gaul", "tournament": "T-new"}).json()["tournament_id"] == "T-new"


def test_clear_people_empties_one_tournament(app_client, settings):
    make_plan(settings, "T-old", created_at="2026-12-18T09:00:00Z")
    app_client.post("/api/tournaments/T-old/join", json={"name": "Ana", "team": "rome"})
    make_plan(settings, "T-new", created_at="2026-12-18T12:00:00Z")
    app_client.post("/api/tournaments/T-new/join", json={"name": "Bo", "team": "rome"})
    registry = app_client.app.state.director.registry
    assert registry.members_by_slot("T-old") == {"rome": ["Ana"], "gaul": []} and registry.members_by_slot()["rome"] == ["Bo"]
    assert registry.clear_people("T-old") == 1
    assert registry.members_by_slot("T-old")["rome"] == [] and registry.members_by_slot("T-new")["rome"] == ["Bo"]


def test_an_old_team_link_goes_to_the_team_view_of_the_current_tournament_once_that_page_exists(app_client, settings):
    assert app_client.get("/team/rome", follow_redirects=False).status_code == 200  # no tournament yet: the page stays
    make_plan(settings, "T-new")
    # The tournament team view is served by an included router (FastAPI keeps it nested): the scan must find it.
    moved = app_client.get("/team/rome?x=1", follow_redirects=False)
    assert moved.status_code == 307 and moved.headers["location"] == "/tournaments/T-new/team/rome?x=1"
    assert app_client.post("/api/join", json={"name": "Ana", "team": "rome"}).json()["team_page"] == "/tournaments/T-new/team/rome"


def test_a_room_of_forty_behind_one_ip_joins_in_the_same_minute():
    """Night walk, Dec 18: a workshop room shares one public IP. 40 joins at once, then 40 moves and retries
    within the minute, all pass the join budget; a refused join is retried once by the pages."""
    from pathlib import Path

    from web.routes_teams import JOIN_LIMIT
    from web.security import next_bucket

    bucket, refused = None, 0
    moments = [0.0] * 40 + [i * 1.5 for i in range(40)]  # everyone at once, then moves/retries over a minute
    for now_s in moments:
        decision = next_bucket(bucket, now_s, JOIN_LIMIT)
        bucket, refused = decision.bucket, refused + (not decision.is_allowed)
    assert refused == 0
    root = Path(__file__).resolve().parents[2] / "web" / "static" / "js"
    for page in ("tsidebar.js", "join.js"):
        script = (root / page).read_text(encoding="utf-8")
        assert "async function postJoin(" in script and "first.status !== 429" in script and "retry_after" in script


def test_a_joined_person_sends_their_teams_prompt_and_nobody_else_does(app_client, settings):
    """Mason, Dec 18: join Rome, then send Rome's prompt under the joined name (any case); others get a 403."""
    assert join(app_client, "Ana", "rome").status_code == 200
    assert app_client.post("/api/prompt", json={"team": "rome", "name": "ANA ", "prompt": "Turtle, then towers."}).status_code == 200
    refused = app_client.post("/api/prompt", json={"team": "gaul", "name": "Ana", "prompt": "Rush."})
    assert refused.status_code == 403 and "Join Gaul first: https://arena.gameplan-science.com/join?team=gaul" in refused.text
    assert app_client.post("/api/prompt", json={"team": "gaul", "name": "Ana", "prompt": "Rush."},
                           headers=admin_headers(settings)).status_code == 200  # the organiser: any team
