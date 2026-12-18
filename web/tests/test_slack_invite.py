"""ARENA_SLACK_INVITE_URL: a 'Join our Slack' button (and the link) on /join, before the name step, and on
each team view, beside the team's Slack channel link; nothing at all when it is empty."""

from __future__ import annotations

from dataclasses import replace

from fastapi.testclient import TestClient

from web.app import create_app
from web.slack_invite import SLACK_INVITE_MARK, fill_slack_invite, slack_invite_html, slack_invite_url

INVITE = "https://join.slack.com/t/example-workspace/shared_invite/zt-test"
TEAM_VIEW = "/tournaments/T20261218-001328/team/rome"


def pages(settings) -> tuple[str, str]:
    with TestClient(create_app(settings, ingest=False)) as client:
        join, team = client.get("/join"), client.get(TEAM_VIEW)
    assert join.status_code == 200 and team.status_code == 200
    return join.text, team.text


def test_the_setting_takes_only_an_http_link():
    assert slack_invite_url({"ARENA_SLACK_INVITE_URL": f"  {INVITE} "}) == INVITE
    assert slack_invite_url({}) == "" and slack_invite_url({"ARENA_SLACK_INVITE_URL": ""}) == ""
    assert slack_invite_url({"ARENA_SLACK_INVITE_URL": "javascript:alert(1)"}) == ""
    assert slack_invite_url({"ARENA_SLACK_INVITE_URL": "join.slack.com/t/x"}) == ""


def test_the_block_is_a_button_and_the_link_escaped():
    block = slack_invite_html('https://x.example/a?b=1&c="2"')
    assert 'class="slack-invite-button"' in block and ">Join our Slack</a>" in block
    assert 'href="https://x.example/a?b=1&amp;c=&quot;2&quot;"' in block and '"2"' not in block
    assert slack_invite_html("") == "" and fill_slack_invite(f"a{SLACK_INVITE_MARK}b", "") == "ab"


def test_with_an_invite_join_and_the_team_view_show_it(settings):
    join, team = pages(replace(settings, slack_invite_url=INVITE))
    for page in (join, team):
        assert page.count(">Join our Slack</a>") == 1 and page.count(f'href="{INVITE}"') == 2
        assert SLACK_INVITE_MARK not in page and "slack-invite.css" in page
    assert join.index("Join our Slack") < join.index('id="name-step"')  # before the name step
    assert team.index('id="tv-hero"') < team.index("Join our Slack") < team.index('id="strategy"')  # under the team's links


def test_without_an_invite_nothing_shows(settings):
    join, team = pages(replace(settings, slack_invite_url=""))
    for page in (join, team):
        assert "Join our Slack" not in page and "slack-invite-button" not in page and "join.slack.com" not in page
