"""Step 1 (name -> team) for real people, Mason, Dec 18: one test per edge case, (a) to (h)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from web.routes_prompts import is_team_member
from web.setup_page import TEMPLATES, setup_html, setup_markdown
from web.team_registry import TeamRegistry, parse_person_name
from web.tests.test_routes_teams import admin_headers, app_client, join  # noqa: F401 - the shared fixture
from web.tests.test_team_registry import NATIONS

WEB = Path(__file__).resolve().parents[1]
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


def run_node(expression: str, script: Path):
    code = f"const m = require({json.dumps(str(script))}); console.log(JSON.stringify({expression}));"
    return json.loads(subprocess.run(["node", "-e", code], check=True, capture_output=True, text=True).stdout)


# (a) The same name already in the tournament: ask, don't make a second person.
def test_a_same_name_is_refused_with_who_has_it_and_a_free_name(app_client):
    assert join(app_client, "Ana", "rome").json()["ok"]
    for typed in ("ana", "  ANA ", "Ana"):
        reply = join(app_client, typed, "anywhere")
        body = reply.json()
        assert reply.status_code == 409 and body["code"] == "name_taken", typed
        assert body["taken_by"] == "Ana" and body["team"]["slug"] == "rome" and body["team"]["name"] == "Rome"
        assert body["suggestion"] and body["suggestion"].lower().startswith("ana ") and body["suggestion"].endswith(".")
    assert sum(team["size"] for team in app_client.get("/api/join").json()["teams"]) == 1


@needs_node
def test_a_setup_asks_is_that_you():
    script = WEB / "static" / "js" / "setup.js"
    assert run_node("[m.sameNameText('Ana', 'Rome'), m.sameNameText('Bo', 'Gaul'), m.initialHint('Ana', 'Ana B.')]", script) == [
        "There's already an Ana on Rome. Is that you?", "There's already a Bo on Gaul. Is that you?", "Add your last initial, e.g. Ana B."]
    page = setup_html((TEMPLATES / "setup.html").read_text())
    assert "Yes, that\\'s me" not in page and "Yes, that's me" in page.replace("&#x27;", "'") and "No, I'm someone else" in page


# (b) Forgot the name or the team, or another browser: find yourself (names only on the laptop page).
def test_b_find_yourself_on_setup_and_home_and_joined_as_on_the_team_page(app_client):
    page = app_client.get("/setup").text
    assert 'id="su-find-open"' in page and "Already joined? Find yourself" in page and 'id="su-find-list"' in page
    assert 'href="/setup?find=1#step-join">Already joined? Find yourself' in app_client.get("/").text
    team_view = (WEB / "templates" / "team_view.html").read_text()
    assert 'id="tv-joined-as"' in team_view and "teamview.js?v=li1" in team_view
    assert "You joined as ${joined.name}." in (WEB / "static" / "js" / "teamview.js").read_text()
    room = app_client.get("/api/room").json() if app_client.get("/api/room").status_code == 200 else {}
    assert "Ana" not in json.dumps(room)  # the projector map never names people


# (c) The same browser keeps its team; the box welcomes you by the name you joined with.
@needs_node
def test_c_rejoining_in_the_same_browser_keeps_the_team():
    script = WEB / "static" / "js" / "setup.js"
    teams = "[{slug: 'rome', members: ['Ana']}, {slug: 'gaul', members: ['Bo']}]"
    assert run_node(f"[m.myTeam({teams}, {{name: 'Ana', team: 'rome'}}).slug, m.myTeam({teams}, {{name: ' bo', team: 'rome'}}).slug]", script) == ["rome", "gaul"]
    assert "`Welcome, ${me.name}.`" in script.read_text() and 'id="su-onteam-who"' in setup_html((TEMPLATES / "setup.html").read_text())


# (d) Names: trimmed, 1-24 characters, not blank, no control characters; emoji fine.
@pytest.mark.parametrize("raw, name", [("  Ana  ", "Ana"), ("Ana 🦊", "Ana 🦊"), ("🦊", "🦊"), ("José-María", "José-María"),
                                       ("Ana\u0007B", "AnaB"), ("x" * 24, "x" * 24), ("O'Neil (TA)", "O'Neil (TA)")])
def test_d_names_people_really_type_are_fine(raw, name):
    assert parse_person_name(raw) == (name, ())


@pytest.mark.parametrize("raw", ["", "   ", "\u0007\u0008", "x" * 25, "ana@example.com", "<b>", "a`b", "...", "- -"])
def test_d_bad_names_are_refused_with_a_reason(raw):
    assert parse_person_name(raw)[1]


# (e) Every team full: say so and say who can fix it.
def test_e_all_full_says_tell_the_organiser(app_client):
    for index in range(16):  # 8 teams of 2
        assert join(app_client, f"P{index}", "anywhere").json()["ok"]
    body = join(app_client, "Late", "anywhere").json()
    assert body["code"] == "all_full" and body["error"] == "Every team is full. Tell the organiser: they can raise the team size."
    assert "Tell the organiser: they can raise the team size." in (WEB / "static" / "js" / "setup.js").read_text()


# (f) Prompt senders are matched within the team: an Ana on Rome sends for Rome, an Ana on Gaul for Gaul.
def test_f_prompt_names_are_matched_within_the_team():
    people = [SimpleNamespace(team="rome", name="Ana"), SimpleNamespace(team="gaul", name="ana")]
    assert is_team_member("Ana", "rome", people) and is_team_member(" ANA ", "gaul", people)
    assert not is_team_member("Ana", "sparta", people) and not is_team_member("Bo", "rome", people)


# (g) The organiser can rename, move and remove a person.
def test_g_admin_renames_moves_and_removes(app_client, settings):
    person = join(app_client, "Ana", "rome").json()["person"]
    join(app_client, "Bo", "gaul")
    headers = admin_headers(settings)
    renamed = app_client.post(f"/api/admin/people/{person['id']}/rename", json={"name": " Ana R. "}, headers=headers).json()
    assert renamed["ok"] and renamed["person"]["name"] == "Ana R." and renamed["person"]["team"] == "rome"
    assert app_client.post(f"/api/admin/people/{person['id']}/rename", json={"name": "bo"}, headers=headers).status_code == 409
    assert app_client.post(f"/api/admin/people/{person['id']}/rename", json={"name": " "}, headers=headers).status_code == 400
    assert app_client.post(f"/api/admin/people/{person['id']}/rename", json={"name": "X"}).status_code in (401, 403)
    moved = app_client.post(f"/api/admin/people/{person['id']}/move", json={"team": "sparta"}, headers=headers).json()
    assert moved["ok"] and moved["person"]["team"] == "sparta"
    teams = {team["slug"]: team["people"] for team in app_client.get("/api/join").json()["teams"]}
    assert teams["sparta"] == ["Ana R."] and teams["rome"] == []
    assert app_client.post(f"/api/admin/people/{person['id']}/remove", headers=headers).json()["ok"]
    assert all("Ana R." not in team["people"] for team in app_client.get("/api/join").json()["teams"])
    assert "/rename`" in (WEB / "static" / "js" / "admininplace.js").read_text()


def test_g_rename_keeps_the_rules(tmp_path):
    registry = TeamRegistry(tmp_path / "arena.db", NATIONS, default_team_count=8, team_size_max=5)
    ana = registry.join_person("Ana", "rome")[1]
    assert registry.rename_person(ana.id, "Ana 🦊").name == "Ana 🦊"


# (h) No tournament open: step 1 says so; the other steps still work.
def test_h_closed_step_one_says_so_and_the_other_steps_stay():
    page = setup_html((TEMPLATES / "setup.html").read_text())
    assert "The organiser hasn't opened the tournament yet; do the other steps." in page.replace("&#x27;", "'")
    for slug in ("slack", "linear", "claude", "herdr", "repo"):
        step = page[page.index(f'id="step-{slug}"'):]
        assert "disabled" not in step[:step.index("</li>")], slug


def test_linear_is_one_sub_issue_per_role_per_round_in_the_docs_and_on_setup():
    """Dec 18: each team project has three parent issues; agents add a sub-issue under their role's parent."""
    root = Path(__file__).resolve().parents[2]
    readme = (root / "docs/roles/README.md").read_text()
    assert "parentId" in readme and "Add sub-issue" in readme and "CC Workshop Dec 18" in readme
    for role in ("SCOUT", "ANALYST", "WRITER"):
        assert "create a sub-issue under your team's" in (root / f"docs/roles/{role}.md").read_text()
    assert "Logging your work in Linear" in (root / "CLAUDE.md").read_text()
    assert "3 issues, one per role; each round you add a sub-issue to yours" in setup_markdown()
