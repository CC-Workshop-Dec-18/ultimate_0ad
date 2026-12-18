"""/setup (Mason, Dec 18): the laptop checklist in slide 1's order, its Markdown twin for agents, and its links."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from web.setup_page import EXTERNAL_HOSTS, SETUP_PROMPT, TEMPLATES, external_links, setup_html, setup_markdown, steps
from web.slack_invite import fill_slack_invite, linear_invite_url
from web.tests.test_routes_teams import app_client  # noqa: F401 - the shared fixture

WEB = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
COMMANDS = ("curl -fsSL https://claude.ai/install.sh | bash", "irm https://claude.ai/install.ps1 | iex",
            "curl -fsSL https://herdr.dev/install.sh | sh", "irm https://herdr.dev/install.ps1 | iex",
            "git clone https://github.com/CC-Workshop-Dec-18/ultimate_0ad")


def test_joining_comes_first_and_saying_hi_last():
    assert [step.slug for step in steps()] == ["join", "slack", "linear", "claude", "herdr", "repo", "hello"]
    assert steps()[0].title == "Your name: the site puts you on a team"
    assert steps()[6].title == "Say hi in your team's Slack channel"
    assert steps()[2].title == "Join Linear (where your team logs its findings)"
    assert steps()[5].title == "GitHub and the repo"  # Mason: one step, sign in, get the repo, run herdr then claude
    repo = steps()[5].body
    assert repo.index("github.com") < repo.index("the zip") and "optional if you use the zip" in repo


def test_the_page_renders_every_step_command_and_the_ready_box(app_client):
    page = app_client.get("/setup")
    assert page.status_code == 200
    text = page.text
    assert "Today you'll play 0 A.D., a real-time strategy game, as a team." in text.replace("&#x27;", "'") and "nav.js?v=" in text
    assert "<b>Step 1: type your name.</b> The site puts you on a team at random (teams stay even). Then set up your tools." in text
    assert "Step 7 puts you on a team" not in text and "su-sit" not in text
    for number, step in enumerate(steps(), 1):
        assert f'id="step-{step.slug}"' in text and f"step {number} of 7" in text
    assert text.count('data-done="') == 7  # the progress count includes the Slack step
    for command in COMMANDS:
        assert command.replace("|", "|") in text.replace("&amp;", "&")
    assert text.count('class="su-copy"') >= 6 and 'id="su-ready"' in text and 'id="su-prompt"' in text
    assert "archive/refs/heads/main.zip" in text and "docs/agent-architecture" in text and "claude.ai/download" in text
    assert "Ask the organiser for the Linear invite" in text  # no ARENA_LINEAR_INVITE_URL in tests
    assert text.index('id="step-join"') < text.index('id="step-slack"') < text.index('id="step-repo"') < text.index('id="step-hello"') < text.index('id="su-ready"')
    join_step = text[text.index('id="step-join"'):text.index('id="step-slack"')]
    assert "step 1 of 7" in join_step and 'id="su-name"' in join_step and 'id="su-go"' in join_step and 'class="su-team"' not in join_step  # no picking
    assert "The organiser hasn't opened the tournament yet; do the other steps." in join_step and 'id="su-onteam"' in join_step
    slack = text[text.index('id="step-slack"'):text.index('id="step-linear"')]
    linear = text[text.index('id="step-linear"'):text.index('id="step-claude"')]
    assert 'class="su-channel su-channel-link"' in slack and 'class="su-linear-project"' in linear  # filled with the team's own links
    hello = text[text.index('id="step-hello"'):text.index('id="su-ready"')]
    assert 'id="su-slack-open"' in hello and 'id="su-hello-text"' in hello and "Your message shows in" in hello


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
    assert SETUP_PROMPT.format(team="<your team>", name="<your name>") in text and "<b>" not in text and "<a " not in text
    assert setup_markdown(linear_invite="https://linear.app/x/join/y").count("https://linear.app/x/join/y") >= 1


def test_the_linear_invite_setting_and_the_team_view_button():
    assert linear_invite_url({"ARENA_LINEAR_INVITE_URL": " https://linear.app/x/join/y "}) == "https://linear.app/x/join/y"
    assert linear_invite_url({"ARENA_LINEAR_INVITE_URL": "javascript:alert(1)"}) == "" and linear_invite_url({}) == ""
    page = fill_slack_invite("<main><!--slack-invite--></main>", "https://join.slack.com/t/x", "https://linear.app/x/join/y")
    assert "Join our Slack" in page and "Join our Linear" in page and page.index("Join our Slack") < page.index("Join our Linear")
    assert "Join our Linear" not in fill_slack_invite("<!--slack-invite-->", "https://join.slack.com/t/x")
    assert "ARENA_LINEAR_INVITE_URL=" in (WEB.parent / "ops" / "env.example").read_text()


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_the_browser_picks_the_os_fills_the_team_and_writes_the_hello():
    js = WEB / "static" / "js" / "setup.js"
    script = ("[m.osOf('Mozilla/5.0 (Windows NT 10.0; Win64; x64)'), m.osOf('Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0)'), "
              "m.osOf('Mozilla/5.0 (X11; Linux x86_64)'), m.promptFor('I am on team <your team>.', 'Rome'), "
              "m.helloText('Persia', 'Ana'), m.openTournament({tournaments: [{id: 'T1'}]}), m.openTournament({tournaments: []}), m.progressText(2, 7), "
              "m.myTeam([{slug: 'rome', members: ['Ana']}, {slug: 'gaul', members: ['Bo']}], {name: 'bo', team: 'rome'}).slug]")
    out = subprocess.run([NODE, "-e", f"const m = require({json.dumps(str(js))}); console.log(JSON.stringify({script}));"],
                         capture_output=True, text=True, check=True)
    assert json.loads(out.stdout) == ["windows", "mac", "linux", "I am on team Rome.", "Hi Persia! I'm Ana, ready to play.", "T1", "", "2 of 7 done", "gaul"]


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_the_os_comes_from_the_user_agent_then_the_platform_and_falls_back_to_mac():
    """Orchestrator, Dec 18: a Mac user agent in headless Chromium on Linux picked the Windows tab. With the user
    agent overridden, Chromium reports userAgentData.platform 'Windows', so the string has to win."""
    js = WEB / "static" / "js" / "setup.js"
    cases = [
        ("Mozilla/5.0 (Macintosh) AppleWebKit/537.36 (KHTML, like Gecko) HeadlessChrome/131 Safari/537.36", "", "mac"),
        ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Darwin", "", "mac"),
        ("Mozilla/5.0 (Macintosh) Chrome/131 Edg/131", "", "mac"),
        ("anything", "macOS", "mac"), ("anything", "Windows", "windows"), ("anything", "Linux", "linux"),
        ("anything", "Chrome OS", "linux"), ("Mozilla/5.0 (X11; CrOS x86_64 14541.0.0)", "", "linux"),
        ("Mozilla/5.0 (Macintosh) HeadlessChrome/131", "Windows", "mac"),  # the override quirk
        ("Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Linux", "windows"),
        ("Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "", "windows"), ("", "", "mac"), ("curl/8.0", "", "mac"),
    ]
    script = "[" + ", ".join(f"m.osOf({json.dumps(ua)}, {json.dumps(platform)})" for ua, platform, _ in cases) + "]"
    out = subprocess.run([NODE, "-e", f"const m = require({json.dumps(str(js))}); console.log(JSON.stringify({script}));"],
                         capture_output=True, text=True, check=True)
    assert json.loads(out.stdout) == [expected for _, _, expected in cases]


def test_long_invite_links_wrap_inside_the_steps_on_a_phone():
    """suborch, Dec 18: the real Slack invite is one unbroken URL; at 390 px /setup scrolled sideways (491 px)."""
    import re

    css = (WEB / "static" / "css" / "setup.css").read_text()
    assert re.search(r"\.su-step \{[^}]*min-width: 0", css)
    assert re.search(r"\.su-step a,[^{]*\{[^}]*overflow-wrap: anywhere", css)
    assert "setup.css?v=su10" in (WEB / "templates" / "setup.html").read_text()


def test_the_slack_step_has_a_small_qr_of_the_invite_for_phones():
    from urllib.parse import parse_qs, urlsplit as split

    from web.qr import is_public_qr_data

    invite = "https://join.slack.com/t/x/shared_invite/zt-test"
    page = setup_html((WEB / "templates" / "setup.html").read_text(), invite)
    slack = page[page.index('id="step-slack"'):page.index('id="step-linear"')]
    assert "On your phone? Scan to join Slack." in slack and 'class="su-qr"' in slack
    src = slack.split('<img src="', 1)[1].split('"', 1)[0].replace("&amp;", "&")
    assert src.startswith("/api/qr?format=png&") and parse_qs(split(src).query)["data"] == [invite]
    assert is_public_qr_data(invite, "arena.gameplan-science.com", invite)  # anyone gets the picture
    assert "Scan to join Slack" not in setup_markdown(invite) and 'class="su-qr"' not in setup_html((WEB / "templates" / "setup.html").read_text())


def test_the_box_after_join_says_only_the_team_welcome_and_two_links():
    """Mason, Dec 18 (final): 'You're on Sparta', 'Welcome, <name>.', its Slack channel and Linear project; nothing else."""
    text = setup_html((TEMPLATES / "setup.html").read_text())
    box = text[text.index('id="su-onteam"'):text.index("</section>", text.index('id="su-onteam"'))]
    assert 'id="su-team-name"' in box and 'id="su-onteam-who"' in box and 'id="su-team-channel"' in box and 'id="su-team-linear"' in box
    assert "su-where" not in box and "su-room" not in box and "su-team-page" not in box and box.count("<li>") == 2
    assert "`Welcome, ${me.name}.`" in (WEB / "static" / "js" / "setup.js").read_text()


def test_step_six_links_the_workshop_org_and_the_repo():
    """Mason, Dec 18: the org and the repo page, not just github.com; the repo is public."""
    repo = steps()[5]
    assert repo.slug == "repo"
    assert 'href="https://github.com/CC-Workshop-Dec-18"' in repo.body and 'href="https://github.com/CC-Workshop-Dec-18/ultimate_0ad"' in repo.body
    assert "The repo is public: no invite needed. Sign in only if you want to open pull requests." in repo.body
    assert "github.com/CC-Workshop-Dec-18/ultimate_0ad" in setup_markdown()
