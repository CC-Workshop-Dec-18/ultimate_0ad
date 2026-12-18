"""The landing page at / (FLOW-2): a 'Get started' overview, not a leaderboard."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from web.app import create_app
from web.landing import LANDING_SLACK_MARK, fill_landing, slack_step_html

LANDING_JS = Path(__file__).resolve().parents[1] / "static" / "js" / "landing.js"
TEMPLATE = Path(__file__).resolve().parents[1] / "templates" / "landing.html"
NODE = shutil.which("node")
INVITE = "https://join.slack.com/t/ccworkshop/shared_invite/zt-abc"


def test_the_slack_step_is_the_invite_link_with_a_copy_button_or_a_plain_fallback():
    filled = slack_step_html(INVITE)
    assert f'href="{INVITE}"' in filled and f'data-copy="{INVITE}"' in filled and "Join our Slack" in filled
    assert "href" not in slack_step_html("") and "Ask the organiser" in slack_step_html("")
    assert '"><script>' not in slack_step_html('https://x.example/"><script>')  # escaped


def test_the_template_has_one_slack_mark_and_fill_replaces_it():
    template = TEMPLATE.read_text(encoding="utf-8")
    assert template.count(LANDING_SLACK_MARK) == 1
    assert LANDING_SLACK_MARK not in fill_landing(template, INVITE) and INVITE in fill_landing(template, INVITE)


def test_the_front_page_is_get_started_with_every_section_and_command(client):
    response = client.get("/")
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/html")
    body = response.text
    for text in ("0 A.D. Arena", "Go to the tournament", "How it works", "Join a team", "Write your team's strategy",
                 "Your team's agent builds the bot", "The match plays", "Review", "Get connected", "Your roles",
                 "Scout", "Analyst", "Writer", 'href="/docs"', "Docs for agents"):
        assert text in body, text
    for command in ("git clone https://github.com/CC-Workshop-Dec-18/ultimate_0ad",
                    "Download github.com/CC-Workshop-Dec-18/ultimate_0ad as a zip and unzip it here",
                    "https://github.com/CC-Workshop-Dec-18/ultimate_0ad/archive/refs/heads/main.zip",
                    "curl -fsSL https://claude.ai/install.sh | bash", "curl -fsSL https://herdr.dev/install.sh | sh"):
        assert command in body, command
    assert LANDING_SLACK_MARK not in body and "Ask the organiser for the Slack invite" in body  # no invite set in tests
    assert "My team" not in body and "Leaderboard" not in body and "leaderboard" not in body


def test_the_front_page_carries_the_slack_invite_when_it_is_set(settings):
    settings.slack_invite_url = INVITE
    with TestClient(create_app(settings, ingest=False)) as client:
        body = client.get("/").text
    assert f'href="{INVITE}"' in body and "Join our Slack" in body


@pytest.mark.skipif(NODE is None, reason="needs node to load landing.js")
def test_the_button_goes_to_the_current_tournament_else_says_there_is_none():
    cases = [
        {"current": "T1", "tournaments": [{"id": "T1", "name": "Our First Tournament", "state": "setup", "href": "/tournaments/T1"}]},
        {"current": "T2", "tournaments": [{"id": "T2", "name": "", "state": "live", "href": "/tournaments/T2", "current_round": 2, "rounds_planned": 5}]},
        {"current": None, "tournaments": [{"id": "T0", "name": "Old", "state": "finished", "href": "/tournaments/T0"}]},
        {"current": None, "tournaments": []},
    ]
    script = (f"const landing = require({json.dumps(str(LANDING_JS))});"
              f"console.log(JSON.stringify({json.dumps(cases)}.map(landing.tournamentTarget)));")
    setup, live, finished_only, empty = json.loads(subprocess.run([NODE, "-e", script], capture_output=True, text=True, check=True, timeout=30).stdout)
    assert setup == {"href": "/tournaments/T1", "label": "Go to the tournament", "note": "Our First Tournament · Not started yet: join a team now", "isCurrent": True}
    assert live["href"] == "/tournaments/T2" and live["note"] == "The tournament · Playing now · round 2 of 5"
    assert finished_only == {"href": "/tournaments", "label": "No tournament yet", "note": "See past tournaments", "isCurrent": False}
    assert empty["label"] == "No tournament yet" and empty["note"] == ""
