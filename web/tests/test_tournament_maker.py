"""The tournament maker (docs/TOURNAMENT.md, web/tournament_plan.py, web/routes_tmaker.py): set up a
tournament from the admin page, join, start with the plan's rounds and times (the match cap reaches the
runner every match), finish, archive, clear the teams, and set up the next one."""

from __future__ import annotations

import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from web import tournament_flow as tf
from web import tournament_plan as tp
from web.app import create_app
from web.keys import by_role
from web.round_director import Reply

NATIONS = ("rome", "athens", "sparta", "gaul", "carthage", "persia", "maurya", "britain")
FORM = {"name": "Our First Tournament", "teams": ["gaul", "rome"], "rounds": 2, "match_min": 2, "review_min": 1, "empty_slots": "starter", "team_size": 3}


class RecordingRunner:
    """A runner admin that answers like runner/service.py and records every call."""

    def __init__(self, takes_cap: bool = True) -> None:
        self.calls: list[tuple[str, str, dict]] = []
        self.takes_cap = takes_cap
        self.limit = 6.0

    @property
    def is_stub(self) -> bool:
        return False

    def call(self, method, path, body=None):
        self.calls.append((method, path, dict(body or {})))
        if path == "/tournament" and self.takes_cap and body and body.get("match_limit_min") is not None:
            self.limit = float(body["match_limit_min"])
        if path == "/tournament":
            payload = {"ok": True, "tournament": (body or {}).get("id")}
            if self.takes_cap:
                payload["match_limit_min"] = self.limit
            return Reply(True, 200, payload)
        if path == "/status":
            return Reply(True, 200, {"phase": "running", "round": 0, "match_limit_min": self.limit})
        return Reply(True, 200, {"ok": True})

    def caps_sent(self):
        return [body.get("match_limit_min") for _, path, body in self.calls if path == "/tournament"]


@pytest.fixture
def make_client(settings, tmp_path):
    clients = []

    def build(runner=None):
        settings.history_db = str(tmp_path / "arena.db")
        settings.public_db = str(tmp_path / "arena_public.db")
        app = create_app(settings, ingest=False)
        if runner is not None:
            app.state.director.client = runner
        client = TestClient(app)
        client.__enter__()
        clients.append(client)
        return client, app

    yield build
    for client in clients:
        client.__exit__(None, None, None)


def admin(settings):
    return {"Authorization": "Bearer " + by_role(settings, "admin").key}


# ---- pure: the plan and the workflow ------------------------------------------------------------


def test_a_plan_keeps_the_nation_order_and_refuses_bad_forms():
    plan = tp.parse_plan(FORM, NATIONS, "T1", "2026-12-18T10:00:00Z")
    assert plan.teams == ("rome", "gaul") and plan.rounds == 2 and plan.match_min == 2.0 and plan.review_s == 60.0
    for change, words in (({"teams": ["rome"]}, "pick 2 to 8"), ({"teams": ["rome", "atlantis"]}, "unknown nation"),
                          ({"rounds": 0}, "rounds"), ({"rounds": 2.5}, "whole"), ({"match_min": 0.2}, "match minutes"),
                          ({"review_min": "x"}, "review minutes"),
                          ({"team_size": 0}, "team size"), ({"teams": "rome"}, "list")):
        refusal = tp.parse_plan({**FORM, **change}, NATIONS, "T1", "2026-12-18T10:00:00Z")
        assert isinstance(refusal, tp.PlanRefusal) and words in refusal.error, change


def test_the_workflow_walks_set_up_doors_join_prompts_start_rounds_finished_archive_clear():
    plan = tp.parse_plan(FORM, NATIONS, "T1", "2026-12-18T10:00:00Z")
    step = lambda **facts: tp.current_step(tp.WorkflowFacts(**facts))  # noqa: E731
    assert step(stage="idle", plan=None) == "setup"
    assert step(stage="idle", plan=plan) == "doors"
    assert step(stage="idle", plan=plan, people=3, teams_with_people=2) == "join"
    assert step(stage="idle", plan=plan, people=3, teams_with_people=2, teams_prompted=2, teams_ready=1) == "prompts"
    assert step(stage="idle", plan=plan, people=3, teams_with_people=2, teams_prompted=2, teams_ready=2) == "start"
    assert step(stage="match", plan=plan) == step(stage="review", plan=plan) == "rounds"
    assert step(stage="finished", plan=plan) == "finished"
    archived = tp.TournamentPlan(**{**plan.__dict__, "archived_at": "x"})
    assert step(stage="finished", plan=archived) == "clear"
    assert step(stage="finished", plan=tp.TournamentPlan(**{**archived.__dict__, "cleared_at": "y"})) == "setup"
    steps = tp.workflow_json(tp.WorkflowFacts(stage="review", plan=plan))["steps"]
    assert [s["state"] for s in steps] == ["done"] * 5 + ["current"] + ["todo"] * 3
    assert [s["label"] for s in steps] == ["Set up", "Open doors", "Join", "Prompts", "Start", "Rounds", "Finished", "Archive", "Clear"]


def test_only_the_buttons_a_stage_allows():
    plan = tp.parse_plan(FORM, NATIONS, "T1", "2026-12-18T10:00:00Z")
    actions = lambda stage, plan: tp.allowed_actions(tp.WorkflowFacts(stage=stage, plan=plan))  # noqa: E731
    assert actions("idle", None) == ("new", "clear")
    assert actions("idle", plan) == ("new", "clear", "start")
    assert actions("match", plan) == ("archive",) and actions("review", plan) == ("archive",)
    assert actions("finished", plan) == ("new", "clear", "archive")


def test_only_uploads_made_after_the_set_up_play_in_it():
    plan = tp.parse_plan(FORM, NATIONS, "T1", "2026-12-18T10:00:00Z")
    assert not tp.is_upload_for_plan("2026-12-18T09:59:59.000+00:00", plan)
    assert tp.is_upload_for_plan("2026-12-18T10:00:01.000+00:00", plan) and tp.is_upload_for_plan("anything", None)


# ---- through the app ----------------------------------------------------------------------------


def test_set_up_join_start_finish_archive_clear_and_set_up_again(make_client, settings):
    runner = RecordingRunner()
    client, app = make_client(runner)
    head = admin(settings)
    assert client.get("/api/admin/tournament/maker", headers=head).json()["workflow"]["current"] == "setup"
    made = client.post("/api/admin/tournament/new", headers=head, json=FORM).json()
    assert made["ok"] and made["plan"]["teams"] == ["rome", "gaul"] and made["maker"]["workflow"]["current"] == "doors"
    assert [team["slug"] for team in client.get("/api/join").json()["teams"]] == ["rome", "gaul"]
    assert client.post("/api/join", json={"name": "Ana", "team": "rome"}).status_code == 200
    assert client.post("/api/join", json={"name": "Bo", "team": "athens"}).json()["code"] == "unknown_team"
    assert client.get("/api/admin/tournament/maker", headers=head).json()["workflow"]["current"] == "join"
    prompt = client.post("/api/prompt", json={"team": "rome", "name": "Ana", "prompt": "Boom to 30 workers, then spearmen."}).json()
    assert prompt["tournament_id"] == made["plan"]["id"]  # a Setup prompt belongs to the new tournament

    started = client.post("/api/admin/tournament/start", headers=head)
    assert started.status_code == 200
    status = client.get("/api/rounds").json()["tournament"]
    assert status["id"] == made["plan"]["id"] and status["rounds_total"] == 2 and status["review_s"] == 60.0 and status["match_min"] == 2.0
    assert runner.caps_sent() and set(runner.caps_sent()) == {2.0}  # the start and match 1 both carry the 2-min cap
    assert client.post("/api/admin/teams/clear", headers=head).status_code == 409
    assert client.post("/api/admin/tournament/new", headers=head, json=FORM).status_code == 409

    director = app.state.director
    director.set_tournament(tf.match_ended(director.tournament, director.clock()))  # match 1 over: review
    director.start_tournament_match(2)
    assert runner.caps_sent()[-1] == 2.0  # every match
    director.set_tournament(tf.match_ended(director.tournament, director.clock()))  # the last round: finished
    maker = client.get("/api/admin/tournament/maker", headers=head).json()
    assert maker["tournament"]["stage"] == "finished" and maker["plan"]["finished_at"] and maker["workflow"]["current"] == "finished"
    assert maker["workflow"]["actions"] == ["new", "clear", "archive"]

    archive = client.get("/api/admin/tournament/archive.zip", headers=head)
    assert archive.status_code == 200 and archive.headers["content-type"] == "application/zip"
    names = zipfile.ZipFile(io.BytesIO(archive.content)).namelist()
    base = f"arena-{made['plan']['id']}/"
    assert {base + "README.txt", base + "standings.json", base + "plan.json", base + "tournament.json"} <= set(names)
    assert client.get("/api/admin/tournament/maker", headers=head).json()["workflow"]["current"] == "clear"

    rome_before = app.state.store and next(t for t in app.state.director.registry.all_teams() if t.slot == "rome")
    cleared = client.post("/api/admin/teams/clear", headers=head).json()
    assert cleared["removed"] == 1 and cleared["maker"]["workflow"]["current"] == "setup"
    assert client.get("/api/join").json()["teams"][0]["people"] == []
    assert client.post("/api/join", json={"name": "Ana", "team": "rome"}).status_code == 200  # the name is free again
    rome_after = next(t for t in app.state.director.registry.all_teams() if t.slot == "rome")
    assert rome_after.id != rome_before.id  # the next group's Rome is a new team: its stats never mix with the last

    again = client.post("/api/admin/tournament/new", headers=head, json={**FORM, "teams": ["rome", "athens", "sparta"]}).json()
    # Membership belongs to a tournament (FLOW.md): Ana joined the finished one, so the new tournament starts empty.
    assert again["ok"] and again["plan"]["id"] != made["plan"]["id"] and again["maker"]["workflow"]["current"] == "doors"
    assert client.post("/api/join", json={"name": "Ana", "team": "athens"}).status_code == 200  # the same name joins the next one


def test_a_new_tournament_refuses_to_strand_people_or_shrink_a_full_team(make_client, settings):
    client, _ = make_client()
    head = admin(settings)
    client.post("/api/admin/tournament/new", headers=head, json={**FORM, "team_size": 5})
    for name in ("Ana", "Bo", "Cy"):
        client.post("/api/join", json={"name": name, "team": "gaul"})
    small = client.post("/api/admin/tournament/new", headers=head, json={**FORM, "team_size": 2})
    assert small.status_code == 409 and "3 people" in small.json()["error"]
    stranded = client.post("/api/admin/tournament/new", headers=head, json={**FORM, "teams": ["rome", "athens"]})
    assert stranded.status_code == 409 and "gaul" in stranded.json()["error"]


def test_the_plan_survives_a_restart(make_client, settings):
    client, _ = make_client()
    made = client.post("/api/admin/tournament/new", headers=admin(settings), json=FORM).json()
    restarted, _ = make_client()
    maker = restarted.get("/api/admin/tournament/maker", headers=admin(settings)).json()
    assert maker["plan"]["id"] == made["plan"]["id"] and maker["tournament"]["rounds_total"] == 2
    # the Create form remembers nothing from the last plan: the workshop's times (settings)
    assert maker["defaults"]["rounds"] == settings.tournament_rounds


def test_an_old_runner_that_ignores_the_cap_is_flagged(make_client, settings):
    runner = RecordingRunner(takes_cap=False)
    client, app = make_client(runner)
    head = admin(settings)
    client.post("/api/admin/tournament/new", headers=head, json=FORM)
    client.post("/api/admin/tournament/start", headers=head)
    texts = [action["text"] for action in app.state.director.actions if not action["ok"]]
    assert any("did not take the 2-min match cap" in text for text in texts)


def test_maker_routes_need_the_admin_key(make_client, settings):
    client, _ = make_client()
    team = {"X-Team-Key": by_role(settings, "team").key}
    for method, path in (("GET", "/api/admin/tournament/maker"), ("POST", "/api/admin/tournament/new"),
                         ("POST", "/api/admin/teams/clear"), ("GET", "/api/admin/tournament/archive.zip")):
        assert client.request(method, path, headers=team, json=FORM).status_code == 403, path
    assert client.get("/api/admin/tournament/archive.zip", headers=admin(settings)).status_code == 409  # nothing ended yet


def test_the_runner_takes_each_tournaments_match_cap():
    from runner.service import Service

    service = Service.__new__(Service)
    service.round_limit_s = 360.0
    service.tournament_id = None
    service.scrimmage = None
    assert service.extra("POST", ["tournament"], {"id": "T1", "match_limit_min": 2}) == (200, {"ok": True, "tournament": "T1", "match_limit_min": 2.0})
    assert service.round_limit_s == 120.0
    assert service.extra("POST", ["tournament"], {"id": "T1"})[1]["match_limit_min"] == 2.0  # no cap sent: unchanged
    assert service.extra("POST", ["tournament"], {"id": "T1", "match_limit_min": "x"})[0] == 400


def test_git_rounds_name_each_rounds_branch_and_tag():
    from web.routes_tmaker import git_rounds

    rows = git_rounds("T1", 2, True, {"T1-round-1"})
    assert rows == [{"round": 1, "branch": "tournament/T1/round-1", "tag": "T1-round-1", "is_published": True},
                    {"round": 2, "branch": "tournament/T1/round-2", "tag": "T1-round-2", "is_published": False}]
    assert git_rounds("T1", 2, False, set()) == [] and json.dumps(rows)


def test_replacing_a_plan_nobody_played_keeps_its_id_so_joined_people_stay_in_it(make_client, settings):
    client, _ = make_client()
    head = admin(settings)
    made = client.post("/api/admin/tournament/new", headers=head, json=FORM).json()["plan"]
    client.post("/api/join", json={"name": "Ana", "team": "rome"})
    replaced = client.post("/api/admin/tournament/new", headers=head, json={**FORM, "rounds": 4, "teams": ["rome", "gaul", "persia"]}).json()
    assert replaced["ok"] and replaced["plan"]["id"] == made["id"] and replaced["plan"]["created_at"] == made["created_at"]
    assert replaced["plan"]["rounds"] == 4 and replaced["plan"]["teams"] == ["rome", "gaul", "persia"]
    assert replaced["maker"]["people"] == 1


def test_clear_teams_takes_a_tournament_and_refuses_an_unknown_one(make_client, settings):
    client, _ = make_client()
    head = admin(settings)
    made = client.post("/api/admin/tournament/new", headers=head, json=FORM).json()["plan"]
    client.post("/api/join", json={"name": "Ana", "team": "rome"})
    assert client.post("/api/admin/teams/clear?tournament=T19990101-000000", headers=head).status_code == 404
    cleared = client.post(f"/api/admin/teams/clear?tournament={made['id']}", headers=head).json()
    assert cleared["ok"] and cleared["removed"] == 1 and cleared["tournament"] == made["id"]


def test_clear_people_passes_the_tournament_to_a_registry_that_keeps_membership_per_tournament():
    from web.routes_tmaker import clear_people

    class PerTournament:
        def __init__(self):
            self.asked = []

        def clear_people(self, tournament_id=None):
            self.asked.append(tournament_id)
            return 3

    class Older:
        def clear_people(self):
            return 2

    registry = PerTournament()
    assert clear_people(registry, "T1") == 3 and registry.asked == ["T1"]
    assert clear_people(Older(), "T1") == 2


# ---- the tournament's name (FLOW-2: a real field, stored at creation) -----------------------------


def test_a_plan_needs_a_name_and_tidies_it():
    for raw, words in ((None, "give the tournament a name"), ("   ", "give the tournament a name"), (5, "must be text"),
                       ("x" * 81, "too long")):
        refusal = tp.parse_plan({**FORM, "name": raw}, NATIONS, "T1", "2026-12-18T10:00:00Z")
        assert isinstance(refusal, tp.PlanRefusal) and words in refusal.error, raw
    plan = tp.parse_plan({**FORM, "name": "  Our   First\nTournament "}, NATIONS, "T1", "2026-12-18T10:00:00Z")
    assert plan.name == "Our First Tournament" and plan.to_json()["name"] == "Our First Tournament"


def test_the_name_is_stored_at_creation_and_the_history_sink_never_replaces_it(make_client, settings, tmp_path):
    import sqlite3
    import sys
    from pathlib import Path

    client, app = make_client(RecordingRunner())
    head = admin(settings)
    made = client.post("/api/admin/tournament/new", headers=head, json=FORM).json()["plan"]
    assert made["name"] == "Our First Tournament"
    maker = client.get("/api/admin/tournament/maker", headers=head).json()
    assert maker["plan"]["name"] == "Our First Tournament" and maker["tournament"]["name"] == "Our First Tournament"
    assert maker["defaults"]["name"] == ""  # the next tournament gets a name of its own
    renamed = client.post("/api/admin/tournament/new", headers=head, json={**FORM, "name": "Friday Cup"}).json()["plan"]
    assert renamed["id"] == made["id"] and renamed["name"] == "Friday Cup"

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "live"))
    from history_sink import HistorySink

    errors: list[str] = []
    sink = HistorySink(settings.history_db, errors.append)
    teams = [{"slug": "rome", "name": "Rome", "color": "#c00", "civ": "rome", "player": 1}]
    assert sink.start_match("R1-M1", 1, map_name="m", map_size=256, seed=1, speed=1.0, teams=teams, pins={}, tournament_id=made["id"])
    connection = sqlite3.connect(settings.history_db)
    try:
        row = connection.execute("SELECT name, status, started_at FROM tournaments WHERE id = ?", (made["id"],)).fetchone()
        plan_name = connection.execute("SELECT name FROM tournament_plans WHERE id = ?", (made["id"],)).fetchone()[0]
    finally:
        connection.close()
    assert row[0] == "Friday Cup" and row[1] == "running" and row[2] and plan_name == "Friday Cup" and not errors
    listed = {t["id"]: t["name"] for t in client.get("/api/tournaments").json().get("tournaments", [])}
    assert listed.get(made["id"]) == "Friday Cup"


def test_new_tournament_without_a_name_is_refused(make_client, settings):
    client, _ = make_client(RecordingRunner())
    answer = client.post("/api/admin/tournament/new", headers=admin(settings), json={**FORM, "name": ""})
    assert answer.status_code == 400 and "name" in answer.json()["error"]


def test_the_admin_status_has_the_match_time_left_while_a_match_plays(make_client, settings):
    client, app = make_client(RecordingRunner())
    head = admin(settings)
    client.post("/api/admin/tournament/new", headers=head, json=FORM)
    assert client.post("/api/admin/tournament/start", headers=head).json()["ok"]
    status = client.get("/api/admin/tournament", headers=head).json()["tournament"]
    assert status["stage"] == "match" and status["name"] == "Our First Tournament"
    assert 0 < status["match_left_s"] <= FORM["match_min"] * 60


# ---- admin in place (ADMIN-INPLACE.md): whoami, PATCH a tournament, archive, remove a person ----------------


def test_whoami_answers_the_admin_only(make_client, settings):
    client, _ = make_client(RecordingRunner())
    assert client.get("/api/admin/whoami", headers=admin(settings)).json() == {"ok": True, "role": "admin"}
    assert client.get("/api/admin/whoami").status_code == 403
    assert client.get("/api/admin/whoami", headers={"Authorization": "Bearer nope"}).status_code == 403


def test_patch_renames_any_time_and_changes_settings_only_in_setup(make_client, settings):
    client, _ = make_client(RecordingRunner())
    head = admin(settings)
    made = client.post("/api/admin/tournament/new", headers=head, json=FORM).json()["plan"]
    tid = made["id"]
    assert client.post("/api/join", json={"name": "Ana", "team": "rome"}).status_code == 200
    changed = client.patch(f"/api/admin/tournaments/{tid}", headers=head, json={"rounds": 3, "teams": ["rome", "gaul", "persia"]}).json()
    assert changed["ok"] and changed["plan"]["id"] == tid and changed["plan"]["rounds"] == 3 and changed["plan"]["name"] == "Our First Tournament"
    assert [p["name"] for p in client.get("/api/admin/teams", headers=head).json()["teams"][0]["people"]] == ["Ana"]  # people stay
    for bad, words in (({}, "JSON object"), ({"colour": "red"}, "unknown field"), ({"name": " "}, "name")):
        answer = client.patch(f"/api/admin/tournaments/{tid}", headers=head, json=bad)
        assert answer.status_code == 400 and words in answer.json()["error"], bad
    assert client.patch(f"/api/admin/tournaments/{tid}", headers=head, json={"rounds": 0}).status_code == 400
    assert client.patch("/api/admin/tournaments/T-nobody", headers=head, json={"name": "X"}).status_code == 404
    assert client.patch(f"/api/admin/tournaments/{tid}", json={"name": "X"}).status_code == 403
    assert client.post("/api/admin/tournament/start", headers=head).json()["ok"]
    assert client.patch(f"/api/admin/tournaments/{tid}", headers=head, json={"rounds": 4}).status_code == 409
    renamed = client.patch(f"/api/admin/tournaments/{tid}", headers=head, json={"name": "Friday Cup"}).json()
    assert renamed["ok"] and renamed["plan"]["name"] == "Friday Cup" and renamed["plan"]["rounds"] == 3
    assert client.get("/api/admin/tournament/maker", headers=head).json()["tournament"]["name"] == "Friday Cup"


def test_archive_hides_a_finished_tournament_and_refuses_a_running_one(make_client, settings):
    import sqlite3

    client, app = make_client(RecordingRunner())
    head = admin(settings)
    tid = client.post("/api/admin/tournament/new", headers=head, json=FORM).json()["plan"]["id"]
    assert client.post("/api/admin/tournament/start", headers=head).json()["ok"]
    assert client.post(f"/api/admin/tournaments/{tid}/archive", headers=head).status_code == 409
    assert client.post("/api/admin/tournament/end", headers=head).json()["ok"]
    assert client.post(f"/api/admin/tournaments/{tid}/archive").status_code == 403
    assert client.post("/api/admin/tournaments/T-nobody/archive", headers=head).status_code == 404
    assert client.post(f"/api/admin/tournaments/{tid}/archive", headers=head).json()["ok"]
    connection = sqlite3.connect(settings.history_db)
    try:
        hidden = [connection.execute(f"SELECT hidden_at FROM {table} WHERE id = ?", (tid,)).fetchone()[0] for table in ("tournament_plans", "tournaments")]
        kept = connection.execute("SELECT COUNT(*) FROM tournament_plans WHERE id = ?", (tid,)).fetchone()[0]
    finally:
        connection.close()
    assert all(hidden) and kept == 1  # hidden, never deleted
    again = client.post("/api/admin/tournament/new", headers=head, json={**FORM, "name": "Next"}).json()["plan"]
    assert again["id"] != tid and again["name"] == "Next"


def test_a_setup_tournament_can_be_archived_and_the_next_one_gets_a_new_id(make_client, settings):
    client, _ = make_client(RecordingRunner())
    head = admin(settings)
    tid = client.post("/api/admin/tournament/new", headers=head, json=FORM).json()["plan"]["id"]
    assert client.post(f"/api/admin/tournaments/{tid}/archive", headers=head).json()["ok"]
    assert tid not in [t["id"] for t in client.get("/api/join").json().get("tournaments", [])]
    fresh = client.post("/api/admin/tournament/new", headers=head, json={**FORM, "name": "Second try"}).json()["plan"]
    assert fresh["id"] != tid


def test_delete_removes_a_person(make_client, settings):
    client, _ = make_client(RecordingRunner())
    head = admin(settings)
    client.post("/api/admin/tournament/new", headers=head, json=FORM)
    person = client.post("/api/join", json={"name": "Ana", "team": "rome"}).json()
    person_id = (person.get("person") or {}).get("id")
    assert person_id
    assert client.delete(f"/api/admin/people/{person_id}").status_code == 403
    assert client.delete(f"/api/admin/people/{person_id}", headers=head).json()["ok"]
    assert client.get("/api/admin/teams", headers=head).json()["teams"][0]["people"] == []


def test_replacing_a_setup_tournament_archives_it_and_the_new_one_starts_empty(make_client, settings):
    client, _ = make_client(RecordingRunner())
    head = admin(settings)
    old = client.post("/api/admin/tournament/new", headers=head, json=FORM).json()["plan"]["id"]
    assert client.post("/api/join", json={"name": "Ana", "team": "rome"}).status_code == 200
    assert client.post(f"/api/admin/tournaments/{old}/archive", headers=head).json()["ok"]  # "Remove and create new"
    new = client.post("/api/admin/tournament/new", headers=head, json={**FORM, "name": "Second"}).json()["plan"]
    assert new["id"] != old and new["name"] == "Second"
    teams = client.get("/api/admin/teams", headers=head).json()["teams"]
    assert all(team["people"] == [] for team in teams)  # Ana stays with the archived one
    assert old not in [t["id"] for t in client.get("/api/tournaments").json().get("tournaments", [])]
    assert client.post("/api/admin/tournament/start", headers=head).json()["ok"]
    assert client.post(f"/api/admin/tournaments/{new['id']}/archive", headers=head).status_code == 409  # a running one: never


# ---- manual rounds and the starter bot (Mason, Dec 17 night) --------------------------------------------------


def test_next_round_is_auto_unless_manual_and_empty_slots_are_always_the_starter_bot():
    plan = tp.parse_plan({**FORM, "empty_slots": "sit_out"}, NATIONS, "T1", "2026-12-18T10:00:00Z")
    assert plan.next_round == "auto" and plan.empty_slots == "starter"  # the field is accepted but ignored
    manual = tp.parse_plan({**FORM, "next_round": "manual"}, NATIONS, "T1", "2026-12-18T10:00:00Z")
    assert manual.next_round == "manual"
    assert isinstance(tp.parse_plan({**FORM, "next_round": "later"}, NATIONS, "T1", "x"), tp.PlanRefusal)
    review = tf.Tournament(id="T1", stage="review", round=1, rounds_total=3, review_deadline=0.0)
    assert tf.next_step(review, 10.0) == "start_match" and tf.next_step(review, 10.0, is_manual=True) == "none"


def test_a_manual_review_waits_for_the_admin(make_client, settings):
    runner = RecordingRunner()
    client, app = make_client(runner)
    head = admin(settings)
    tid = client.post("/api/admin/tournament/new", headers=head, json={**FORM, "rounds": 3, "next_round": "manual"}).json()["plan"]["id"]
    assert client.post("/api/admin/tournament/start", headers=head).json()["ok"]
    director = app.state.director
    director.set_tournament(tf.match_ended(director.tournament, director.clock()))  # match 1 over: review
    director.set_tournament(replace_review(director.tournament, director.clock() - 1))  # its countdown is long over
    director.tick_tournament()
    status = client.get("/api/admin/tournament", headers=head).json()["tournament"]
    assert status["stage"] == "review" and status["next_round_mode"] == "manual"  # no auto-advance
    assert client.get("/api/public/tournament").json()["tournament"]["next_round_mode"] == "manual"
    assert client.post("/api/admin/tournament/next", headers=head).json()["ok"]  # 'Start round 2'
    assert client.get("/api/admin/tournament", headers=head).json()["tournament"]["round"] == 2
    # switching to auto while it runs: the next review ends by itself
    assert client.patch(f"/api/admin/tournaments/{tid}", headers=head, json={"next_round": "auto"}).json()["plan"]["next_round"] == "auto"
    director.set_tournament(tf.match_ended(director.tournament, director.clock()))
    director.set_tournament(replace_review(director.tournament, director.clock() - 1))
    director.tick_tournament()
    assert client.get("/api/admin/tournament", headers=head).json()["tournament"]["stage"] == "match"


def replace_review(tournament, deadline):
    from dataclasses import replace

    return replace(tournament, review_deadline=deadline)


def test_the_last_tournaments_people_never_block_the_next_ones_teams(make_client, settings):
    client, _ = make_client(RecordingRunner())
    head = admin(settings)
    client.post("/api/admin/tournament/new", headers=head, json={**FORM, "teams": ["rome", "gaul", "sparta"]})
    for name, team in (("Ana", "sparta"), ("Ben", "sparta"), ("Cy", "sparta")):
        assert client.post("/api/join", json={"name": name, "team": team}).status_code == 200
    assert client.post("/api/admin/tournament/start", headers=head).json()["ok"]
    assert client.post("/api/admin/tournament/end", headers=head).json()["ok"]
    # the next group: Sparta does not play and the team size is 2, though 3 people were on Sparta last time
    made = client.post("/api/admin/tournament/new", headers=head, json={**FORM, "name": "Next", "team_size": 2}).json()
    assert made["ok"], made
    assert all(team["people"] == [] for team in client.get("/api/admin/teams", headers=head).json()["teams"])


def test_the_game_speed_is_sent_at_every_match_start(make_client, settings):
    """T20261218-133939: the web was redeployed between rounds and round 2 ran at about 1x (296 game-s in 5 min):
    nothing set the speed again. Now every match start sends the plan's speed, and it may change while it runs."""
    runner = RecordingRunner()
    client, app = make_client(runner)
    head = admin(settings)
    tid = client.post("/api/admin/tournament/new", headers=head, json={**FORM, "rounds": 3, "next_round": "manual", "game_speed": 8}).json()["plan"]["id"]
    assert client.post("/api/admin/tournament/start", headers=head).json()["ok"]
    speeds = lambda: [body.get("speed") for _, path, body in runner.calls if path == "/speed"]  # noqa: E731
    assert speeds() == [8.0] and client.get("/api/admin/tournament", headers=head).json()["tournament"]["match_speed"] == 8.0
    director = app.state.director
    director.set_tournament(tf.match_ended(director.tournament, director.clock()))
    # Max from the next match, set while it runs
    assert client.patch(f"/api/admin/tournaments/{tid}", headers=head, json={"game_speed": "max"}).json()["plan"]["game_speed"] == 16.0
    assert client.post("/api/admin/tournament/next", headers=head).json()["ok"]  # 'Start round 2'
    assert speeds() == [8.0, 16.0]
    assert client.patch(f"/api/admin/tournaments/{tid}", headers=head, json={"game_speed": 3}).status_code == 400


def test_the_game_speed_choices_and_the_workshop_defaults(monkeypatch):
    assert tp.parse_plan(FORM, NATIONS, "T1", "x").game_speed == 16.0  # Max unless chosen
    assert [tp.parse_game_speed(v) for v in (1, "2", "4x", 8.0, "Max", 16)] == [1.0, 2.0, 4.0, 8.0, 16.0, 16.0]
    assert isinstance(tp.parse_game_speed(3), tp.PlanRefusal) and isinstance(tp.parse_game_speed("fast"), tp.PlanRefusal)
    for name in ("ARENA_ROUNDS", "ARENA_MATCH_MIN", "ARENA_REVIEW_MIN", "ARENA_NEXT_ROUND", "ARENA_MATCH_SPEED"):
        monkeypatch.delenv(name, raising=False)
    from web.config import Settings
    workshop = Settings()
    defaults = tp.default_plan_fields(NATIONS, workshop.tournament_rounds, workshop.match_min, workshop.review_s, "starter", 5,
                                      workshop.next_round, workshop.match_speed)
    assert {k: defaults[k] for k in ("rounds", "match_min", "review_min", "next_round", "game_speed")} == \
        {"rounds": 3, "match_min": 10.0, "review_min": 5.0, "next_round": "manual", "game_speed": 16.0}
    monkeypatch.setenv("ARENA_MATCH_MIN", "2")  # dev and stage runs stay short
    assert Settings().match_min == 2.0


def test_the_create_form_starts_with_every_team_after_a_smaller_tournament(make_client, settings):
    """Dress rehearsal: a 3-team 'Walkthrough' made the next Create form default to those 3 teams, so Gaul and the rest
    could not join. The form starts with all 8 teams, every time, and keeps nothing else from the last tournament."""
    client, _ = make_client()
    head = admin(settings)
    walkthrough = {**FORM, "name": "Walkthrough", "teams": ["rome", "athens", "sparta"], "team_size": 2, "rounds": 1}
    assert client.post("/api/admin/tournament/new", headers=head, json=walkthrough).json()["ok"]
    for fresh in (client, make_client()[0]):  # the same server, and after a restart
        defaults = fresh.get("/api/admin/tournament/maker", headers=head).json()["defaults"]
        assert defaults["teams"] == list(NATIONS)
        assert defaults["name"] == "" and defaults["team_size"] == settings.team_size_max
        assert defaults["rounds"] == settings.tournament_rounds


def test_an_archived_tournament_leaves_the_list_even_the_current_one_and_a_cached_list(make_client, settings):
    """Before the workshop: 'Dress rehearsal' and the current finished 'Tournament' answered archived but stayed on
    /tournaments. The finished list was cached until a match ended, and the current one was put back when hidden."""
    client, _ = make_client(RecordingRunner())
    head = admin(settings)

    def play(name: str) -> str:
        tournament_id = client.post("/api/admin/tournament/new", headers=head, json={**FORM, "name": name}).json()["plan"]["id"]
        assert client.post("/api/admin/tournament/start", headers=head).json()["ok"]
        assert client.post("/api/admin/tournament/end", headers=head).json()["ok"]
        return tournament_id

    def listed() -> list[str]:
        return [t["id"] for t in client.get("/api/tournaments").json()["tournaments"]]

    rehearsal = play("Dress rehearsal")
    current = play("Tournament")
    assert {rehearsal, current} <= set(listed())  # the list is now cached
    assert client.post(f"/api/admin/tournaments/{rehearsal}/archive", headers=head).json()["ok"]
    assert rehearsal not in listed() and current in listed()
    assert client.post(f"/api/admin/tournaments/{current}/archive", headers=head).json()["ok"]
    assert current not in listed() and rehearsal not in listed()
    assert client.get("/api/tournaments").json()["current"] == current  # still the director's; just not listed
    assert client.get(f"/api/tournaments/{current}").status_code == 200  # a direct link still opens
