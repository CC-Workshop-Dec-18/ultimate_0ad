"""The tournament maker card on /admin/<key> (web/static/js/adminmaker.js): only the buttons the step
allows, a plain sentence for each step, which team's bot is ready, and the New tournament form's checks.
The rules themselves are web/tournament_plan.py's (tests in test_tournament_maker.py)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from web import tournament_plan as tp

STATIC = Path(__file__).resolve().parents[1] / "static"
TEMPLATES = Path(__file__).resolve().parents[1] / "templates"
MAKER_JS = json.dumps(str(STATIC / "js" / "adminmaker.js"))
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="needs node")
PLAN = tp.TournamentPlan(id="T1", created_at="2026-12-18T09:00:00Z", teams=("rome", "athens"), rounds=2, match_min=2.0,
                         review_min=1.0, empty_slots="starter", team_size=3)


def run_node(expression: str):
    script = f"const m = require({MAKER_JS}); console.log(JSON.stringify({expression}));"
    return json.loads(subprocess.run([NODE, "-e", script], capture_output=True, text=True, check=True, timeout=30).stdout)


def maker_payload(facts: tp.WorkflowFacts, revealed: int = 0) -> dict:
    """What GET /api/admin/tournament/maker sends, for the parts the card reads."""
    return {"workflow": tp.workflow_json(facts), "plan": facts.plan.to_json() if facts.plan else None,
            "tournament": {"stage": facts.stage, "revealed_through": revealed, "round": 1, "rounds_total": 2},
            "people": facts.people, "teams_with_people": facts.teams_with_people, "teams_prompted": facts.teams_prompted,
            "teams_ready": facts.teams_ready}


@needs_node
@pytest.mark.parametrize(("facts", "revealed", "shown", "enabled"), [
    (tp.WorkflowFacts("idle", None), 0, ["new", "clear"], ["new"]),
    (tp.WorkflowFacts("idle", PLAN, people=2, teams_with_people=2, teams_prompted=2, teams_ready=2), 0, ["new", "start", "clear"], ["new", "start", "clear"]),
    (tp.WorkflowFacts("match", PLAN, people=2), 0, ["archive"], []),
    (tp.WorkflowFacts("review", PLAN, people=2), 1, ["archive"], ["archive"]),
    (tp.WorkflowFacts("finished", PLAN, people=2), 2, ["new", "archive", "clear"], ["new", "archive", "clear"]),
])
def test_the_card_shows_only_the_buttons_the_step_allows(facts, revealed, shown, enabled):
    buttons = run_node(f"m.makerButtons({json.dumps(maker_payload(facts, revealed))})")
    assert [name for name in ("new", "start", "archive", "clear") if buttons[name]["shown"]] == shown
    assert [name for name in ("new", "start", "archive", "clear") if buttons[name]["enabled"]] == enabled


@needs_node
def test_every_step_has_a_plain_sentence():
    cases = {
        "setup": tp.WorkflowFacts("idle", None),
        "doors": tp.WorkflowFacts("idle", PLAN),
        "join": tp.WorkflowFacts("idle", PLAN, people=3, teams_with_people=2),
        "prompts": tp.WorkflowFacts("idle", PLAN, people=3, teams_with_people=2, teams_prompted=1, teams_ready=1),
        "start": tp.WorkflowFacts("idle", PLAN, people=3, teams_with_people=2, teams_prompted=2, teams_ready=2),
        "rounds": tp.WorkflowFacts("review", PLAN, people=3),
        "finished": tp.WorkflowFacts("finished", PLAN, people=3),
        "clear": tp.WorkflowFacts("finished", tp.TournamentPlan(**{**PLAN.__dict__, "archived_at": "2026-12-18T10:00:00Z"})),
    }
    payloads = {step: maker_payload(facts) for step, facts in cases.items()}
    assert {step: payload["workflow"]["current"] for step, payload in payloads.items()} == {step: step for step in cases}
    notes = run_node(f"Object.fromEntries(Object.entries({json.dumps(payloads)}).map(([k, v]) => [k, m.stepNote(v)]))")
    assert notes["join"] == "3 people joined, on 2 of 2 teams. Waiting for the first round 1 prompt."
    assert notes["prompts"].startswith("1 of 2 teams with people have a bot ready for round 1")
    assert "Press Start tournament" in notes["start"] and "Round 1 of 2: review" in notes["rounds"]
    assert "Download the archive" in notes["finished"] and "Clear the teams" in notes["clear"]
    assert all(notes.values())


@needs_node
def test_the_ready_chips_say_which_team_has_a_bot_for_the_next_round():
    rows = [{"team": "rome", "status": "ready", "by": "Ada"}, {"team": "athens", "status": "failed", "reason": "syntax error"},
            {"team": "britain", "status": "ready"}]
    chips = run_node(f"m.readiness(['rome', 'athens', 'sparta'], {json.dumps(rows)}, 'starter')")
    assert [(c["name"], c["label"], c["tone"], c["detail"]) for c in chips] == [
        ("Rome", "Ready", "good", "by Ada"), ("Athens", "Failed", "bad", "syntax error"), ("Sparta", "No prompt yet", "idle", "house bot plays")]
    assert run_node("m.readiness(['gaul'], [], 'sit_out', 1)[0].detail") == "sits out if empty"
    assert run_node("m.readiness(['gaul'], [], 'starter', 2)[0].detail") == "its last bot plays again"


@needs_node
def test_the_form_checks_its_values_before_sending():
    good = {"name": " Our  First Tournament ", "teams": ["rome", "gaul"], "rounds": "2", "match_min": "2", "review_min": "1", "team_size": "3", "empty_slots": "sit_out"}
    limits = tp.DEFAULT_LIMITS.__dict__
    assert run_node(f"m.formBody({json.dumps(good)}, {json.dumps(limits)})") == {"body": {
        "name": "Our First Tournament", "teams": ["rome", "gaul"], "rounds": 2, "match_min": 2, "review_min": 1, "empty_slots": "sit_out", "team_size": 3}}
    assert "Give the tournament a name" in run_node(f"m.formBody({json.dumps({**good, 'name': ' '})}, {json.dumps(limits)}).error")
    assert run_node(f"m.formBody({json.dumps({**good, 'teams': ['rome']})}, {json.dumps(limits)}).error") == "Pick 2 to 8 teams."
    assert "Rounds must be a whole number" in run_node(f"m.formBody({json.dumps({**good, 'rounds': '1.5'})}, {json.dumps(limits)}).error")
    assert "Review minutes" in run_node(f"m.formBody({json.dumps({**good, 'review_min': '0'})}, {json.dumps(limits)}).error")
    assert run_node("[m.totalMinutes(2, 2, 1), m.totalMinutes(6, 5, 5), m.totalMinutes('', 5, 5)]") == [5, 55, None]
    assert run_node("[m.plural(1, 'person'), m.plural(15, 'person'), m.plural(2, 'match'), m.plural(2, 'team')]") == [
        "1 person", "15 people", "2 matches", "2 teams"]


def test_the_admin_page_puts_the_maker_first_and_drops_the_old_team_settings():
    admin = (TEMPLATES / "admin.html").read_text()
    assert admin.index('id="maker"') < admin.index('id="tourney"') < admin.index('id="eng-card"') < admin.index('id="map"')
    assert '/static/js/adminmaker.js?v=' in admin and admin.index("adminmaker.js") < admin.index("adminengineers.js")
    for gone in ("tm-team-count", "tm-team-size", "tm-empty"):
        assert gone not in admin and gone not in (STATIC / "js" / "adminteams.js").read_text()
    assert "arena:generations" in (STATIC / "js" / "adminengineers.js").read_text()
    css = (STATIC / "css" / "admin.css").read_text()
    assert 'main.admin .tourney [data-tn="start"] { display: none !important; }' in css  # one Start: the maker's
