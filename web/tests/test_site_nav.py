"""One nav bar on every page, admin tabs on admin pages, and a dead admin key stops polling."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest


TEMPLATES = Path(__file__).resolve().parents[1] / "templates"
NAV_JS = Path(__file__).resolve().parents[1] / "static" / "js" / "nav.js"
NAV_TAG = re.compile(r'<script src="/static/js/nav\.js\?v=([\w-]+)"></script>')
NAV_CSS_TAG = re.compile(r'<link rel="stylesheet" href="/static/css/nav\.css\?v=([\w-]+)">')
NODE = shutil.which("node")
NAV_VERSION = "tn1"
NAV_CSS_VERSION = "au2"
BROWSER = {"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}


def key_of(settings, role: str) -> str:
    return next(record.key for record in settings.keys.values() if record.role == role)


def head_of(page: str) -> str:
    return page.split("</head>", 1)[0]


@pytest.mark.parametrize("template", sorted(path.name for path in TEMPLATES.glob("*.html")))
def test_every_template_loads_the_same_nav_in_its_head(template):
    head = head_of((TEMPLATES / template).read_text())
    assert NAV_TAG.findall(head) == [NAV_VERSION]
    assert NAV_CSS_TAG.findall(head) == [NAV_CSS_VERSION]


def page_paths(settings) -> list[str]:
    admin = key_of(settings, "admin")
    return [
        "/", "/about", "/join", "/tournaments", "/tournaments/T20261218-140000", "/tournaments/T20261218-140000/team/rome",
        "/rounds", "/rounds/1", "/logs",
        f"/admin/{admin}", f"/admin/{admin}/rounds", f"/admin/{admin}/tournament",
        "/admin/not-a-key",  # the denied page has the bar too: no dead end
    ]


def test_every_page_serves_the_nav_bar(client, settings):
    for path in page_paths(settings):
        response = client.get(path, headers=BROWSER)
        assert response.headers["content-type"].startswith("text/html"), path
        assert NAV_TAG.search(head_of(response.text)), path


# ---- nav.js, pure parts (node) -------------------------------------------------------

def run_nav(expression: str):
    script = f"const nav = require({json.dumps(str(NAV_JS))}); console.log(JSON.stringify({expression}));"
    return json.loads(subprocess.run([NODE, "-e", script], capture_output=True, text=True, check=True, timeout=30).stdout)


needs_node = pytest.mark.skipif(NODE is None, reason="needs node to load nav.js")


@needs_node
def test_the_nav_is_the_participant_flow_and_marks_the_current_page():
    """FLOW.md: Leaderboard (front page) · Tournaments · Live · My team · API · Report a bug. Nothing else."""
    model = run_nav('nav.navModel("/")')
    assert [(item["label"], item["href"]) for item in model["main"]] == [
        ("Leaderboard", "/"), ("Tournaments", "/tournaments"), ("Live", "/live"), ("My team", "/join"),
        ("API (for agents)", "/docs"), ("Report a bug", "/report"),
    ]
    assert [item["id"] for item in model["main"] if item["on"]] == ["leaderboard"] and model["tabs"] == []
    for path, expected in (("/standings", "leaderboard"), ("/tournaments", "tournaments"), ("/tournaments/T1", "tournaments"),
                           ("/rounds/3", "tournaments"), ("/live", "live"), ("/team/gaul", "myteam"), ("/join", "myteam"),
                           ("/tournaments/T1/team/rome", "myteam"), ("/docs", "docs")):
        assert [item["id"] for item in run_nav(f'nav.navModel("{path}")')["main"] if item["on"]] == [expected], path


@needs_node
def test_my_team_opens_the_remembered_tournament_team_view_else_join():
    me = '{tournament_id: "T20261218-140000", team: "rome", name: "Ana"}'
    assert run_nav(f'nav.navModel("/", false, {me}).main.find(i => i.id === "myteam").href') == "/tournaments/T20261218-140000/team/rome"
    assert run_nav('nav.myTeamHref(null)') == "/join"
    assert run_nav('nav.myTeamHref({tournament_id: "T1", team: "<script>"})') == "/join"
    assert run_nav('nav.myTeamHref({tournament_id: "a/b", team: "rome"})') == "/join"


@needs_node
def test_teams_lists_the_eight_team_pages():
    teams = run_nav('nav.navModel("/team/persia")')["teams"]
    assert [team["href"] for team in teams] == [f"/team/{slug}" for slug in
                                                ("rome", "athens", "sparta", "gaul", "carthage", "persia", "maurya", "britain")]


@needs_node
def test_admin_pages_get_tabs_back_to_the_same_key():
    model = run_nav('nav.navModel("/admin/K1/tournament")')
    assert [(item["label"], item["href"]) for item in model["tabs"]] == [
        ("Admin", "/admin/K1"), ("Rounds", "/admin/K1/rounds"), ("Tournament", "/admin/K1/tournament"),
    ]
    assert [item["id"] for item in model["tabs"] if item["on"]] == ["tournament"]
    assert [item["id"] for item in run_nav('nav.navModel("/admin/K1/rounds/4")')["tabs"] if item["on"]] == ["rounds"]
    assert not any(item["on"] for item in model["main"])


@needs_node
def test_the_phone_bottom_bar_is_small_and_has_admin_only_on_admin_pages():
    labels = lambda path: [item["label"] for item in run_nav(f'nav.navModel("{path}")')["bottom"]]
    assert labels("/") == ["Leaderboard", "Live", "My team"]
    assert labels("/admin/K1/rounds") == ["Leaderboard", "Live", "My team", "Admin"]
    html = run_nav('nav.renderNav(nav.navModel("/admin/K1"))')
    assert html.count('class="nav-bottom"') == 1 and '<a class="nav-bar on" href="/admin/K1" aria-current="page">Admin</a>' in html


@needs_node
def test_no_season_wording_anywhere():
    for path in ("/", "/admin/K1", "/history/K1/season"):
        assert "season" not in run_nav(f'nav.renderNav(nav.navModel("{path}"))').lower(), path


def test_pages_never_say_season_or_hidden_strategies():
    static = Path(__file__).resolve().parents[1] / "static"
    for path in [*TEMPLATES.glob("*.html"), *static.glob("js/*.js")]:
        text = path.read_text()
        assert "Season stats" not in text and "until final retro" not in text.lower(), path.name


@needs_node
def test_only_admin_pages_get_tabs_or_the_key_guard():
    for path in ("/t/K2", "/history/K2", "/team/rome", "/spectator/K2"):
        assert run_nav(f'nav.navModel("{path}")')["tabs"] == [], path
        assert run_nav(f'nav.adminKey("{path}")') == "", path
    assert run_nav('nav.adminKey("/admin/K1/rounds")') == "K1"


@needs_node
def test_only_an_unknown_key_or_a_wrong_key_lockout_stops_a_page():
    assert run_nav('nav.keyVerdict(403, {error: "unknown key"})') == "dead"
    assert run_nav('nav.keyVerdict(429, {error: "too many wrong keys from your address"})') == "locked"
    assert run_nav('nav.keyVerdict(403, {error: "admin key required"})') == "dead"
    assert run_nav('nav.keyVerdict(403, {detail: "admin key required"})') == "dead"
    assert run_nav('nav.keyVerdict(429, {error: "rate limit: try again in 2s"})') == ""
    assert run_nav('nav.keyVerdict(500, null)') == ""


# ---- in a real headless browser ---------------------------------------------------------

def test_admin_pages_render_the_bar_with_tabs_in_a_browser(tmp_path, settings):
    browser = pytest.importorskip("web.tests.test_browser_pages", reason="browser harness")
    if browser.CHROMIUM is None:
        pytest.skip("needs chromium")
    with serve(settings, tmp_path) as base:
        admin = key_of(settings, "admin")
        dom = browser.dump_dom(f"{base}/admin/{admin}/tournament", tmp_path / "chrome")
        assert 'id="site-nav"' in dom and '<a class="nav-item in-bottom" href="/live">Live</a>' in dom and '<a class="nav-bar" href="/live">Live</a>' in dom
        assert f'<a class="nav-tab on" href="/admin/{admin}/tournament" aria-current="page">Tournament</a>' in dom
        assert f'href="/admin/{admin}">Admin</a>' in dom


def test_a_dead_key_stops_polling_after_the_first_403_in_a_browser(tmp_path, settings):
    """An admin page whose key the server no longer knows: one 403, then no request leaves the page."""
    browser = pytest.importorskip("web.tests.test_browser_pages", reason="browser harness")
    if browser.CHROMIUM is None:
        pytest.skip("needs chromium")
    hits: list[str] = []
    with serve(settings, tmp_path, hits) as base:
        dom = browser.dump_dom(f"{base}/admin/stale-admin-key/probe", tmp_path / "chrome")
    assert 'id="key-stop"' in dom and "This link no longer works." in dom and 'href="/join"' in dom
    assert 'data-second="blocked"' in dom
    assert len(hits) == 1  # the second poll never reached the server


# ---- helpers for the browser tests --------------------------------------------------------

PROBE_PAGE = """<!doctype html><html><head><script src="/static/js/nav.js?v=test"></script></head><body>
<script>
  const poll = () => fetch("/api/admin/round", { headers: { "Authorization": "Bearer stale-admin-key" } });
  poll().then(() => new Promise((done) => setTimeout(done, 300)))
    .then(() => poll().then(() => { document.body.dataset.second = "sent"; }, () => { document.body.dataset.second = "blocked"; }));
</script></body></html>"""


class serve:
    """The app on a free port, optionally with a probe page that polls with a dead key, counting its polls."""

    def __init__(self, settings, tmp_path, hits: list[str] | None = None):
        self.settings, self.tmp_path, self.hits = settings, tmp_path, hits

    def __enter__(self) -> str:
        import threading
        import time

        import uvicorn
        from fastapi.responses import HTMLResponse

        from web.app import create_app
        from web.tests.test_browser_pages import free_port

        self.settings.history_db = str(self.tmp_path / "arena.db")
        self.settings.public_db = str(self.tmp_path / "arena_public.db")
        app = create_app(self.settings, ingest=False)
        if self.hits is not None:
            hits = self.hits

            async def probe(key: str):
                return HTMLResponse(PROBE_PAGE)

            app.add_api_route("/admin/{key}/probe", probe)
            app.router.routes.insert(0, app.router.routes.pop())

            @app.middleware("http")
            async def count_state_polls(request, call_next):
                if request.url.path == "/api/admin/round":
                    hits.append(request.url.path)
                return await call_next(request)

        port = free_port()
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        deadline = time.monotonic() + 10
        while not self.server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        return f"http://127.0.0.1:{port}"

    def __exit__(self, *exc) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=5)


def test_team_names_for_header_pills_and_one_row_on_phones():
    """Audit: pills showed raw slugs ('team', 'britain'); the phone top bar wrapped to two rows."""
    assert run_nav('[nav.nationName("britain"), nav.nationName("Rome"), nav.nationName("atlantis")]') == ["Britain", "Rome", "atlantis"]
    html = run_nav('nav.renderNav(nav.navModel("/"))')
    assert 'class="nav-item nav-desktop"' in html  # hidden on phones: the footer has 'Report a bug'
    css = NAV_JS.with_name("nav.js").parent.parent.joinpath("css", "nav.css").read_text()
    assert ".nav-main .nav-desktop { display: none; }" in css and "flex-wrap: nowrap" in css


def test_a_not_found_page_lights_no_nav_item():
    model = run_nav('nav.navModel("/team/nowhere", true)')
    assert not any(item["on"] for item in model["main"] + model["teams"] + model["bottom"])
    assert run_nav('nav.navModel("/team/rome").main.find(i => i.on).id') == "myteam"


def test_the_api_link_is_for_agents_and_desktop_only():
    html = run_nav('nav.renderNav(nav.navModel("/"))')
    assert 'class="nav-item nav-desktop" href="/docs">API (for agents)</a>' in html


def test_the_teams_menu_closes_on_escape_and_outside_click():
    """Audit pass 2 #11 (checked in a headless browser by the audit script; here the wiring)."""
    source = NAV_JS.read_text()
    assert 'event.key !== "Escape"' in source and 'closest("details.nav-teams")' in source and "watchMenus();" in source
