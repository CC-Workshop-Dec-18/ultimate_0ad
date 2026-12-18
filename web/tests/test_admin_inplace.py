"""Admin in place (admininplace.js, ADMIN-INPLACE.md): the pure parts, run in node."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from web import tournament_plan as tp

JS = json.dumps(str(Path(__file__).resolve().parents[1] / "static" / "js" / "admininplace.js"))
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="needs node")


def run_node(expression: str):
    script = f"const m = require({JS}); process.stdout.write(JSON.stringify({expression}));"
    return json.loads(subprocess.run([NODE, "-e", script], capture_output=True, text=True, check=True).stdout)


@needs_node
def test_the_key_comes_from_the_admin_link_or_key_param_and_leaves_the_url():
    assert run_node("[m.keyFromUrl('/admin/abc/rounds', ''), m.keyFromUrl('/tournaments', '?key=xyz&x=1'), m.keyFromUrl('/tournaments', '')]") == ["abc", "xyz", ""]
    assert run_node("[m.searchWithoutKey('?key=xyz&x=1'), m.searchWithoutKey('?key=xyz')]") == ["?x=1", ""]


@needs_node
def test_each_tournament_state_shows_only_its_buttons():
    plan = {"id": "T1", "teams": ["rome", "gaul"], "started_at": None, "finished_at": None, "hidden_at": None}
    cases = {
        "setup": ({"tournament": {"id": "T1", "stage": "idle"}, "plan": plan}, ["start", "edit", "qr", "archive"]),
        "match": ({"tournament": {"id": "T1", "stage": "match"}, "plan": plan}, ["pause", "edit", "end"]),
        "review": ({"tournament": {"id": "T1", "stage": "review", "is_paused": True}, "plan": plan}, ["resume", "next", "edit", "end"]),
        "finished": ({"tournament": {"id": "T1", "stage": "finished"}, "plan": plan}, ["zip", "edit", "archive"]),
    }
    for name, (maker, actions) in cases.items():
        assert run_node(f"m.tournamentButtons({json.dumps(maker)}, 'T1').map((b) => b.action)") == actions, name
    other = {"tournament": {"id": "T2", "stage": "idle"}, "plan": None}
    assert run_node(f"m.tournamentButtons({json.dumps(other)}, 'T1').map((b) => b.label)") == ["Rename", "Archive"]


@needs_node
def test_the_form_needs_a_name_and_checks_its_values():
    limits = tp.DEFAULT_LIMITS.__dict__
    good = {"name": " Our  First Tournament ", "teams": ["rome", "gaul"], "rounds": "5", "match_min": "5", "review_min": "5",
            "team_size": "5", "empty_slots": "starter"}
    assert run_node(f"m.formBody({json.dumps(good)}, {json.dumps(limits)})") == {"body": {
        "name": "Our First Tournament", "teams": ["rome", "gaul"], "empty_slots": "starter", "rounds": 5, "match_min": 5, "review_min": 5, "team_size": 5}}
    assert run_node(f"m.formBody({json.dumps({**good, 'nameOnly': True})}, {json.dumps(limits)})") == {"body": {"name": "Our First Tournament"}}
    assert "name" in run_node(f"m.formBody({json.dumps({**good, 'name': ''})}, {json.dumps(limits)}).error")
    assert "Pick 2" in run_node(f"m.formBody({json.dumps({**good, 'teams': ['rome']})}, {json.dumps(limits)}).error")


@needs_node
def test_start_warns_about_teams_without_a_ready_bot():
    warnings = run_node("m.startWarnings(['rome', 'gaul', 'sparta'], {rome: [{}], gaul: [{}]}, "
                        "[{team: 'rome', status: 'ready'}, {team: 'gaul', status: 'writing'}], 'sit_out', [])")
    assert warnings == ["Gaul: its bot is still being written; the starter bot plays if it is not ready in time.", "Sparta: nobody joined, it sits out."]


@needs_node
def test_the_key_moves_between_hosts_in_the_url_fragment_never_a_cookie():
    assert run_node("[m.keyFromHash('#admin_key=k%20y'), m.keyFromHash('#x=1&admin_key=z'), m.keyFromHash('')]") == ["k y", "z", ""]
    assert run_node("[m.hashWithoutKey('#admin_key=z'), m.hashWithoutKey('#x=1&admin_key=z'), m.hashWithoutKey('#top')]") == ["", "#x=1", "#top"]
    assert run_node("m.arenaHandOver('admin.gameplan-science.com', 'https:', '/tournaments/T1', 'k y')") == \
        "https://arena.gameplan-science.com/tournaments/T1#admin_key=k%20y"
    assert run_node("[m.arenaHandOver('arena.gameplan-science.com', 'https:', '/', 'k'), m.arenaHandOver('admin.localhost', 'http:', '/', 'k'), "
                    "m.arenaHandOver('admin.gameplan-science.com', 'https:', '/', '')]") == ["", "", ""]
    source = Path(JS.strip('"')).read_text()
    assert "document.cookie" not in source  # the key is never in a cookie: it would reach every *.gameplan-science.com app


def test_tournaments_js_loads_the_admin_controls_from_a_handed_over_fragment():
    source = (Path(__file__).resolve().parents[1] / "static" / "js" / "tournaments.js").read_text()
    assert "admin_key=" in source and "location.hash" in source and "document.cookie" not in source
    assert "Remove and create new" in Path(JS.strip('"')).read_text()
