"""The landing page at / (FLOW-2): a 'Get started' overview, not a leaderboard."""

from __future__ import annotations

import html
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from web.app import create_app
from web.landing import LANDING_CONNECT_MARK, connect_html, fill_landing
from web.setup_page import steps

LANDING_JS = Path(__file__).resolve().parents[1] / "static" / "js" / "landing.js"
TEMPLATE = Path(__file__).resolve().parents[1] / "templates" / "landing.html"
NODE = shutil.which("node")
INVITE = "https://join.slack.com/t/ccworkshop/shared_invite/zt-abc"
LINEAR_INVITE = "https://linear.app/cc-workshop-dec-18/join/abc123"
SETUP_ORDER = ("join", "slack", "linear", "claude", "herdr", "repo", "hello")


def test_get_connected_is_the_setup_pages_seven_steps_in_its_order_and_words():
    assert tuple(step.slug for step in steps()) == SETUP_ORDER
    page = connect_html(INVITE, LINEAR_INVITE)
    assert page.index('href="/setup">Start here: arena.gameplan-science.com/setup</a>') < page.index('id="land-step-join"')
    positions = [page.index(f'id="land-step-{slug}"') for slug in SETUP_ORDER]
    assert positions == sorted(positions)
    for number, step in enumerate(steps(INVITE, LINEAR_INVITE), 1):
        assert f'<span class="land-step-n">{number}</span>{html.escape(step.title)}</h3>{step.body}' in page, step.slug
        for command in step.commands:
            assert f'data-copy="{html.escape(command.text, quote=True)}"' in page, command.text
    assert 'href="/setup#step-join"' in page  # joining happens on /setup


def test_the_template_has_one_connect_mark_and_fill_replaces_it():
    template = TEMPLATE.read_text(encoding="utf-8")
    assert template.count(LANDING_CONNECT_MARK) == 1
    filled = fill_landing(template, INVITE, LINEAR_INVITE)
    assert LANDING_CONNECT_MARK not in filled and INVITE in filled and LINEAR_INVITE in filled
    assert "then click a team" not in filled  # the old step 5


def test_the_front_page_is_get_started_with_every_section_and_command(client):
    response = client.get("/")
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/html")
    body = response.text
    for text in ("0 A.D. Arena", "Go to the tournament", "How it works", "Join a team", "Write your team's strategy",
                 "Your team's agent builds the bot", "The match plays", "Review", "Get connected", "Your roles",
                 "Scout", "Analyst", "Writer", 'href="/docs"', "Docs for agents", "Start here: arena.gameplan-science.com/setup"):
        assert text in body, text
    for command in ("git clone https://github.com/CC-Workshop-Dec-18/ultimate_0ad",
                    "https://github.com/CC-Workshop-Dec-18/ultimate_0ad/archive/refs/heads/main.zip",
                    "curl -fsSL https://claude.ai/install.sh | bash", "irm https://claude.ai/install.ps1 | iex",
                    "curl -fsSL https://herdr.dev/install.sh | sh"):
        assert command in body, command
    assert LANDING_CONNECT_MARK not in body  # no invites set in tests: both steps say to ask the organiser
    assert "ask the organiser for the invite link" in body and "Ask the organiser for the Linear invite" in body
    assert "My team" not in body and "Leaderboard" not in body and "leaderboard" not in body


def test_the_front_page_carries_the_slack_and_linear_invites_when_they_are_set(settings):
    settings.slack_invite_url = INVITE
    settings.linear_invite_url = LINEAR_INVITE
    with TestClient(create_app(settings, ingest=False)) as client:
        body = client.get("/").text
    assert f'href="{INVITE}"' in body and f'href="{LINEAR_INVITE}"' in body and "Join the workshop Linear" in body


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
