"""The team page /tournaments/<id>/team/<slug> (web/static/js/teamview.js): night walk fixes.
B1 the hero lists the members live (the join list), B2 the sidebar is full width under the page on a phone."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="needs node")


def run_node(expression: str):
    script = f"const tv = require({json.dumps(str(ROOT / 'web/static/js/teamview.js'))}); console.log(JSON.stringify({expression}));"
    return json.loads(subprocess.run([NODE, "-e", script], capture_output=True, text=True, check=True).stdout)


@needs_node
def test_the_hero_takes_the_live_members_over_the_summary():
    summary = {"slot": "rome", "members": []}  # the tournament summary, before Ada's join reached it
    live = [{"slug": "rome", "members": ["Ada"]}, {"slug": "athens", "members": ["Bo"]}]
    assert run_node(f"tv.heroMembers({json.dumps(summary)}, {json.dumps(live)}, 'rome')") == ["Ada"]
    assert run_node(f"tv.heroMembers({json.dumps(summary)}, null, 'rome')") == []  # live list failed: the summary's
    assert run_node("tv.heroMembers({members: ['Cy']}, [], 'rome')") == ["Cy"]


def test_the_page_reads_the_live_join_list_and_the_phone_sidebar_is_full_width():
    script = (ROOT / "web/static/js/teamview.js").read_text(encoding="utf-8")
    assert "/teams`).catch(() => null)" in script and "hero(data, live && live.teams)" in script
    css = (ROOT / "web/static/css/teamview.css").read_text(encoding="utf-8")
    assert "flex-direction: column; align-items: stretch;" in css


@needs_node
def test_the_strategy_box_says_which_bot_plays_next_round():
    rounds = [{"round": 2, "played_source": "bot", "played_bot_round": 1, "result": {"placement": 2}, "submissions": []},
              {"round": 1, "played_source": "bot", "played_bot_round": 1, "result": {"placement": 3},
               "submissions": [{"id": "a", "text": "Boom, then spearmen", "played": True}]}]
    bot = f"tv.lastBot({json.dumps(rounds)})"
    assert run_node(bot) == {"round": 1, "ownBot": True}
    assert run_node(f"tv.nextBotLine({{next_prompt_round: 3, rounds_total: 6}}, {bot}, () => '4:52').lead") == \
        "Round 3: no new strategy yet. Your round 1 bot plays again unless you send a new one."
    sent = "{round: 3, time: 't', name: 'Ana', steps: [{status: 'queued'}, {status: 'writing'}, {status: 'writing'}, {status: 'ready'}], generation: {status: 'ready'}}"
    line = run_node(f"tv.nextBotLine({{next_prompt_round: 3, current: {sent}}}, {bot}, () => '4:52')")
    assert line["lead"] == "Round 3 strategy sent at 4:52 by Ana" and line["steps"] == ["writing", "ready"]
    failed = run_node(f"tv.nextBotLine({{next_prompt_round: 3, current: {{round: 3, time: 't', steps: [{{status: 'failed'}}]}}}}, {bot}, null)")
    assert failed["steps"] == ["failed"] and "Your round 1 bot plays again" in failed["note"]
    # A team with no bot of its own yet: the starter, said once; never 'starter' after it has one.
    assert run_node("tv.nextBotLine({next_prompt_round: 1}, tv.lastBot([]), null).lead") == "Round 1: no strategy yet. The starter bot plays unless you send one."
    assert run_node(f"tv.reusablePrompt({json.dumps(rounds)}, {bot}, {{}})") == {"round": 1, "text": "Boom, then spearmen"}
    assert run_node("tv.reusablePrompt([], {round: 0, ownBot: false}, {})") is None


def test_the_reuse_button_sits_next_to_send():
    page = (ROOT / "web/templates/team_view.html").read_text(encoding="utf-8")
    assert 'id="strategy-reuse"' in page and 'id="strategy-next"' in page
    assert page.index('id="strategy-send"') < page.index('id="strategy-reuse"')


@needs_node
def test_a_round_whose_prompt_missed_the_start_says_so():
    late = {"round": 2, "result": {"placement": 5}, "playedSource": "starter", "botRound": 0,
            "submissions": [{"id": "c2", "played": False, "generation": {"status": "ready", "time": "2026-12-18T14:26:01Z"}}]}
    assert run_node(f"tv.unplayedPrompt({json.dumps(late)})") == {"status": "ready", "ready_at": "2026-12-18T14:26:01Z", "reason": None}
    played = {**late, "submissions": [{"id": "c2", "played": True, "generation": {"status": "ready"}}]}
    assert run_node(f"tv.unplayedPrompt({json.dumps(played)})") is None
    assert run_node(f"tv.unplayedPrompt({json.dumps({**late, 'result': None, 'playedSource': None})})") is None  # not played yet
