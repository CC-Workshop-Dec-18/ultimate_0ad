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
    groups = "((b) => [b.primary && b.primary.action, b.quiet.map((q) => q.action), b.danger && b.danger.action])"
    cases = {
        "setup": ({"tournament": {"id": "T1", "stage": "idle"}, "plan": plan}, ["start", ["edit", "qr"], "archive"]),
        "match": ({"tournament": {"id": "T1", "stage": "match"}, "plan": plan}, [None, ["pause", "edit", "qr"], "end"]),
        "paused review": ({"tournament": {"id": "T1", "stage": "review", "is_paused": True}, "plan": plan}, ["resume", ["next", "edit", "qr"], "end"]),
        "auto review": ({"tournament": {"id": "T1", "stage": "review", "round": 1}, "plan": plan}, [None, ["pause", "next", "edit", "qr"], "end"]),
        "manual review": ({"tournament": {"id": "T1", "stage": "review", "round": 1, "next_round_mode": "manual"}, "plan": plan}, ["next", ["pause", "edit", "qr"], "end"]),
        "finished": ({"tournament": {"id": "T1", "stage": "finished"}, "plan": plan}, ["zip", ["edit", "qr"], "archive"]),
    }
    for name, (maker, expected) in cases.items():
        assert run_node(f"{groups}(m.tournamentButtons({json.dumps(maker)}, 'T1'))") == expected, name
    manual = cases["manual review"][0]
    assert run_node(f"m.tournamentButtons({json.dumps(manual)}, 'T1').primary.label") == "Start round 2"
    assert run_node(f"m.barText({json.dumps(manual)}, 'T1').detail") == "Waiting for the organiser to start round 2"
    auto = cases["auto review"][0]
    assert run_node(f"m.tournamentButtons({json.dumps(auto)}, 'T1').quiet[1].label") == "End review now"
    other = {"tournament": {"id": "T2", "stage": "idle"}, "plan": None}
    assert run_node(f"m.tournamentButtons({json.dumps(other)}, 'T1').quiet[0].label") == "Rename"


@needs_node
def test_the_form_needs_a_name_and_checks_its_values():
    limits = tp.DEFAULT_LIMITS.__dict__
    good = {"name": " Our  First Tournament ", "teams": ["rome", "gaul"], "rounds": "5", "match_min": "5", "review_min": "5",
            "team_size": "5", "next_round": "manual"}
    assert run_node(f"m.formBody({json.dumps(good)}, {json.dumps(limits)})") == {"body": {
        "name": "Our First Tournament", "teams": ["rome", "gaul"], "next_round": "manual", "game_speed": 16, "rounds": 5, "match_min": 5, "review_min": 5, "team_size": 5}}
    assert run_node(f"m.formBody({json.dumps({**good, 'mode': 'name'})}, {json.dumps(limits)})") == {"body": {"name": "Our First Tournament"}}
    assert run_node(f"m.formBody({json.dumps({**good, 'mode': 'running'})}, {json.dumps(limits)})") == {"body": {"name": "Our First Tournament", "next_round": "manual", "game_speed": 16}}
    assert run_node(f"m.formBody({json.dumps({**good, 'mode': 'running', 'game_speed': '4'})}, {json.dumps(limits)}).body.game_speed") == 4
    assert "name" in run_node(f"m.formBody({json.dumps({**good, 'name': ''})}, {json.dumps(limits)}).error")
    assert "Pick 2" in run_node(f"m.formBody({json.dumps({**good, 'teams': ['rome']})}, {json.dumps(limits)}).error")


@needs_node
def test_the_lobby_cells_and_start_warnings():
    assert run_node("m.promptCell({prompt_id: 'p', by: 'Ana', sent: 'x'}, () => '7:30 PM').label") == "✓ sent by Ana at 7:30 PM"
    assert run_node("m.promptCell(null).label") == "— not yet"
    # the bot that will actually play (orchestrator e2e: round-1 bots showed as 'Starter bot' during round 1)
    assert run_node("[m.botCell({status: 'ready', round: 2}).label, m.botCell({status: 'failed', reason: 'timeout', kept_round: 1}).label, "
                    "m.botCell({status: 'writing'}).label, m.botCell(null).label, m.botCell({status: 'waiting', kept_round: 1}).label, "
                    "m.botCell({status: 'waiting', round: 3, kept_round: 2}).label]") == \
        ["New prompt: ready", "New prompt failed: timeout · Round 1 bot plays again", "New prompt: writing… · if not ready in time: Starter bot plays",
         "Starter bot plays", "Round 1 bot plays again", "Round 2 bot plays again"]
    assert run_node("m.fallbackNote([{status: 'ready'}, {status: 'waiting', kept_round: 1}, {status: 'writing', kept_round: 1}, {status: 'waiting'}])") == \
        "2 teams will play their earlier bot again, 1 team will play the starter bot"
    assert run_node("m.startWarnings(['rome'], {rome: [{}]}, [{team: 'rome', status: 'waiting', kept_round: 1}], [], 2)") == \
        ["Rome: no prompt yet; if you start now, its previous bot plays (its round 1 bot)."]
    warnings = run_node("m.startWarnings(['rome', 'gaul', 'sparta'], {rome: [{}], gaul: [{}]}, "
                        "[{team: 'rome', status: 'ready'}, {team: 'gaul', status: 'writing'}], [], 1)")
    assert warnings == ["Gaul: new prompt still being written; if you start now, its previous bot plays (the starter bot).",
                        "Sparta: nobody joined, the starter bot plays."]


@needs_node
def test_a_prompt_comes_before_nobody_joined_in_the_start_warnings():
    """Live edge test: 'Carthage: nobody joined' while Carthage's new prompt (sent 4 s earlier) was being written."""
    now = "Date.parse('2026-12-18T20:00:04Z')"
    rows = ("[{team: 'carthage', status: 'writing', prompt_id: 'p', sent: '2026-12-18T20:00:00Z'}, "
            "{team: 'persia', status: 'queued', prompt_id: 'q', sent: '2026-12-18T19:59:30Z'}, "
            "{team: 'gaul', status: 'failed', prompt_id: 'r', reason: 'timeout', kept_round: 1}, {team: 'rome', status: 'waiting'}]")
    assert run_node(f"m.startWarnings(['carthage', 'persia', 'gaul', 'rome'], {{}}, {rows}, [], 2, {now})") == [
        "Carthage: new prompt still being written (started 0:04 ago); if you start now, its previous bot plays (the starter bot).",
        "Persia: new prompt not picked up by its agent yet (sent 0:34 ago); if you start now, its previous bot plays (the starter bot).",
        "Gaul: new prompt failed the checks (timeout); if you start now, its previous bot plays (its round 1 bot).",
        "Rome: nobody joined, the starter bot plays."]


@needs_node
def test_the_qr_maker_presets():
    presets = run_node("m.qrPresets('https://arena.example', 'T1', 'https://slack.example/i')")
    assert [p["id"] for p in presets] == ["tournament", "join", "slack", "landing"] and presets[0]["url"] == "https://arena.example/tournaments/T1"
    assert [p["id"] for p in run_node("m.qrPresets('https://a', '', '')")] == ["join", "landing"]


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


@needs_node
def test_the_admin_host_needs_no_key_in_the_browser():
    assert run_node("['admin.gameplan-science.com', 'Admin.localhost', 'arena.gameplan-science.com', '127.0.0.1'].map(m.isAdminHostname)") == [True, True, False, False]
    assert "/^admin\\./i.test(location.hostname)" in (Path(__file__).resolve().parents[1] / "static" / "js" / "tournaments.js").read_text()


@needs_node
def test_the_readiness_line_the_fallback_note_and_each_teams_steps():
    rows = "[{team:'rome', prompt_id:'p', status:'ready', agent_online:true}, {team:'gaul', prompt_id:'q', status:'writing', agent_online:true}, {team:'sparta', status:'waiting', agent_online:false}]"
    assert run_node(f"m.readinessLine({rows}, true)") == "Prompts 2/3 · Bots ready 1/3 · Agents online 2/3"
    assert run_node(f"m.readinessLine({rows}, false)") == "Prompts 2/3 · Bots ready 1/3 · Agents: the team watcher is not running"
    assert run_node(f"m.fallbackNote({rows})") == "2 teams will play the starter bot"
    assert run_node(f"m.fallbackNote({rows}.slice(0, 1))") == ""
    assert run_node("m.planRows(['rome', 'athens'], [{team: 'rome', status: 'ready'}, {team: 'gaul'}]).map(r => r.team + ':' + r.status).join(',')") == "rome:ready,athens:waiting"
    steps = run_node("m.promptSteps({prompt_id: 'p', sent: 's', by: 'Ana', delivered_at: 'd', picked_at: 'k', status: 'writing', stuck: true, "
                     "stuck_reason: 'still writing after 4 min'}, (t) => t.toUpperCase()).map(s => s.tone + ':' + s.label)")
    assert steps == ["good:Sent S by Ana", "good:Agent picked it up K", "bad:Stuck: still writing after 4 min"]
    assert run_node("m.promptSteps({prompt_id: 'p', sent: 's', status: 'queued'}).map(s => s.label)") == ["Sent s", "Not delivered to the agent yet"]
    assert run_node("m.promptSteps(null)[0].label") == "No prompt yet"



@needs_node
def test_the_game_speed_estimate():
    """Measured at Max: about 6x with 8 teams, 9x with 3, 11x with 2; a slower choice is what it says."""
    assert run_node("m.gameEstimate(10, 16, 8)") == "≈ 60 game-min with 8 teams at Max"
    assert run_node("[m.effectiveSpeed(16, 2), m.effectiveSpeed(16, 3), m.effectiveSpeed(16, 8), m.effectiveSpeed(2, 8), m.effectiveSpeed(8, 8)]") == [11, 9, 6, 2, 6]
    assert run_node("m.gameEstimate(10, 4, 3)") == "≈ 40 game-min with 3 teams at 4x"
    assert run_node("m.planSummary({rounds: 3, match_min: 10, review_min: 5, game_speed: 16, next_round: 'manual', teams: ['a','b','c','d','e','f','g','h']})") == \
        "3 rounds · 10-min matches at Max (≈ 60 game-min with 8 teams at Max) · 5-min reviews · you start each round"
