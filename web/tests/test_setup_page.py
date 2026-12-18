"""/setup (Mason, Dec 18): the laptop checklist in slide 1's order, its Markdown twin for agents, and its links."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from web.setup_page import EXTERNAL_HOSTS, SETUP_PROMPT, external_links, setup_html, setup_markdown, steps
from web.slack_invite import fill_slack_invite, linear_invite_url
from web.tests.test_routes_teams import app_client  # noqa: F401 - the shared fixture

WEB = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
COMMANDS = ("curl -fsSL https://claude.ai/install.sh | bash", "irm https://claude.ai/install.ps1 | iex",
            "curl -fsSL https://herdr.dev/install.sh | sh", "irm https://herdr.dev/install.ps1 | iex",
            "git clone https://github.com/CC-Workshop-Dec-18/ultimate_0ad")


def test_the_steps_follow_slide_one_and_joining_is_last():
    assert [step.slug for step in steps()] == ["slack", "linear", "github", "claude", "herdr", "repo", "join"]
    assert steps()[1].title == "Join Linear (where your team logs its findings)"


def test_the_page_renders_every_step_command_and_the_ready_box(app_client):
    page = app_client.get("/setup")
    assert page.status_code == 200
    text = page.text
    assert "Sit at a table first: your table is your team." in text and "nav.js?v=" in text
    for number, step in enumerate(steps(), 1):
        assert f'id="step-{step.slug}"' in text and f"step {number} of 7" in text
    for command in COMMANDS:
        assert command.replace("|", "|") in text.replace("&amp;", "&")
    assert text.count('class="su-copy"') >= 6 and 'id="su-ready"' in text and 'id="su-prompt"' in text
    assert "archive/refs/heads/main.zip" in text and "docs/agent-architecture" in text and "claude.ai/download" in text
    assert "Ask the organiser for the Linear invite" in text  # no ARENA_LINEAR_INVITE_URL in tests
    assert text.index('id="step-repo"') < text.index('id="step-join"')


def test_every_external_link_is_on_the_allow_list(app_client):
    page = app_client.get("/setup").text + setup_html((WEB / "templates" / "setup.html").read_text(),
                                                     "https://join.slack.com/t/x/shared_invite/zt-test", "https://linear.app/x/join/y")
    links = external_links(page)
    assert links and all(urlsplit(link).hostname in EXTERNAL_HOSTS for link in links), links


def test_the_markdown_has_the_same_steps_for_agents(app_client):
    reply = app_client.get("/api/setup.md")
    assert reply.status_code == 200 and reply.headers["content-type"].startswith("text/markdown")
    text = reply.text
    for number, step in enumerate(steps(), 1):
        assert f"## {number}. {step.title}" in text
    for command in COMMANDS:
        assert command in text
    assert SETUP_PROMPT.format(team="<your team>") in text and "<b>" not in text and "<a " not in text
    assert setup_markdown(linear_invite="https://linear.app/x/join/y").count("https://linear.app/x/join/y") >= 1


def test_the_linear_invite_setting_and_the_team_view_button():
    assert linear_invite_url({"ARENA_LINEAR_INVITE_URL": " https://linear.app/x/join/y "}) == "https://linear.app/x/join/y"
    assert linear_invite_url({"ARENA_LINEAR_INVITE_URL": "javascript:alert(1)"}) == "" and linear_invite_url({}) == ""
    page = fill_slack_invite("<main><!--slack-invite--></main>", "https://join.slack.com/t/x", "https://linear.app/x/join/y")
    assert "Join our Slack" in page and "Join our Linear" in page and page.index("Join our Slack") < page.index("Join our Linear")
    assert "Join our Linear" not in fill_slack_invite("<!--slack-invite-->", "https://join.slack.com/t/x")
    assert "ARENA_LINEAR_INVITE_URL=" in (WEB.parent / "ops" / "env.example").read_text()


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_the_browser_picks_the_os_and_fills_the_team():
    js = WEB / "static" / "js" / "setup.js"
    script = ("[m.osOf('Mozilla/5.0 (Windows NT 10.0; Win64; x64)'), m.osOf('Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0)'), "
              "m.osOf('Mozilla/5.0 (X11; Linux x86_64)'), m.promptFor('I am on team <your team>.', 'Rome'), "
              "m.teamFromSearch('?team=Rome', ['rome']), m.teamFromSearch('?team=narnia', ['rome']), m.progressText(2, 7)]")
    out = subprocess.run([NODE, "-e", f"const m = require({json.dumps(str(js))}); console.log(JSON.stringify({script}));"],
                         capture_output=True, text=True, check=True)
    assert json.loads(out.stdout) == ["windows", "mac", "linux", "I am on team Rome.", "rome", "", "2 of 7 done"]
