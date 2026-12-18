"""The organiser's pages and /docs after the Dec 17 UI audit: the tournament card shows only the buttons
its stage allows, the header says 'no update for 25 s' only when the snapshot really is old, the old
round controls hide during a tournament, and /docs reads on a phone with deep links."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from web.api_docs import SWAGGER_PARAMETERS, with_top_bar

STATIC_JS = Path(__file__).resolve().parents[1] / "static" / "js"
TEMPLATES = Path(__file__).resolve().parents[1] / "templates"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="needs node")


def run_node(script: str):
    return json.loads(subprocess.run([NODE, "-e", script], capture_output=True, text=True, check=True, timeout=30).stdout)


@needs_node
def test_the_tournament_card_shows_only_the_buttons_the_stage_allows():
    tourney = json.dumps(str(STATIC_JS / "tourney.js"))
    cases = [["idle", False], ["match", False], ["match", True], ["review", False], ["review", True], ["finished", False]]
    answer = run_node(f"const t = require({tourney}); console.log(JSON.stringify({json.dumps(cases)}.map(([s, p]) => t.tournamentButtons(s, p))));")
    assert answer == [
        ["start"],
        ["pause", "end"],
        ["resume", "end"],
        ["pause", "extend", "next", "end"],
        ["resume", "extend", "next", "end"],
        ["start"],
    ]


@needs_node
def test_the_header_says_stale_only_after_20_seconds_without_a_snapshot():
    common = json.dumps(str(STATIC_JS / "common.js"))
    script = (
        "global.window = global; global.location = { pathname: '/admin/K', search: '', protocol: 'http:', host: 'x' };"
        "global.document = { getElementById: () => null }; global.sessionStorage = { setItem() {} };"
        f"require({common});"
        "console.log(JSON.stringify([2500, 9000, 19999, 20000, 25400].map(window.staleText)));"
    )
    assert run_node(script) == ["", "", "", "no update for 20 s", "no update for 25 s"]


def test_the_old_round_controls_are_marked_to_hide_during_a_tournament():
    admin = (TEMPLATES / "admin.html").read_text()
    assert admin.count('class="btnrow big rd-controls"') == 1 and 'id="rd-config" class="btnrow cfg rd-controls"' in admin
    assert "/static/css/admin.css" in admin and 'id="rd-title"' in admin
    assert 'data-act="end" class="danger"' in admin  # End match is not the orange primary
    css = (Path(__file__).resolve().parents[1] / "static" / "css" / "admin.css").read_text()
    assert "#round-card.in-tournament .rd-controls { display: none; }" in css
    assert "in-tournament" in (STATIC_JS / "admin.js").read_text()


def test_docs_read_on_a_phone_link_back_and_deep_link():
    page = with_top_bar("<html><head><title>Arena API</title></head><body><div id=swagger-ui></div></body></html>")
    assert '<meta name="viewport"' in page and 'href="/report?from=%2Fdocs"' in page
    assert "@media (max-width: 640px)" in page and "overflow-x: hidden" in page and "/static/css/nav.css" in page
    assert page.index("<style>") < page.index("</head>") < page.index("docs-bar")
    assert SWAGGER_PARAMETERS["deepLinking"] is True and SWAGGER_PARAMETERS["persistAuthorization"] is False


def test_the_docs_top_bar_is_the_site_bar_and_marks_docs_for_agents():
    """FLOW-2: /docs wears the same top bar as every page (nav.css), with Docs for agents marked."""
    page = with_top_bar("<html><head></head><body></body></html>")
    bar = page[page.index('<nav id="site-nav" class="site-nav docs-bar"'):page.index("</nav>")]
    assert '<a class="nav-brand" href="/tournaments">0 A.D. Arena</a>' in bar
    assert [label in bar for label in ("Tournaments", "Docs for agents", "Report a bug")] == [True] * 3
    assert '<a class="nav-item on" href="/docs" aria-current="page">Docs for agents</a>' in bar
    assert "Standings" not in bar and "Live" not in bar
