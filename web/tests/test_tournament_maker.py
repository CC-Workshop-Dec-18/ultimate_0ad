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
FORM = {"teams": ["gaul", "rome"], "rounds": 2, "match_min": 2, "review_min": 1, "empty_slots": "starter", "team_size": 3}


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
                          ({"review_min": "x"}, "review minutes"), ({"empty_slots": "robots"}, "empty slots"),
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
    assert maker["plan"]["id"] == made["plan"]["id"] and maker["defaults"]["rounds"] == 2 and maker["tournament"]["rounds_total"] == 2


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
