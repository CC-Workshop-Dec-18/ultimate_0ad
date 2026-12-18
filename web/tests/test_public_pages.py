"""The workshop walkthrough fixes: public standings and spectate pages, the team page's waiting state and
upload box, one scoring rule, one upload command, real Slack and Linear names, no fake data, no key re-ask."""

from __future__ import annotations

import re
from pathlib import Path

from web.app import should_start_fake
from web.keys import by_slug

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "web" / "static" / "js"
TEMPLATES = ROOT / "web" / "templates"


def text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


# ---- 11. public pages ---------------------------------------------------------------------


def test_standings_opens_a_tournament_and_the_front_page_is_the_landing_page(client):
    standings = client.get("/standings", follow_redirects=False)
    assert standings.status_code == 307 and standings.headers["location"].startswith("/tournaments")
    projector = client.get("/spectate")
    assert projector.status_code == 200 and "<title>Projector · Arena</title>" in projector.text and "spectate.js" in projector.text
    front = client.get("/").text
    assert "landing.js" in front and "Get connected" in front and "tchart.js" not in front  # FLOW-2: not a leaderboard
    about = client.get("/about").text
    assert 'href="/standings"' in about and 'href="/spectate"' in about
    assert "own secret" not in about and "open to everyone" in about  # one story: these pages are open


def test_the_projector_live_feed_is_fog_safe(client):
    from web.routes_rounds import public_live

    full = {"t": 812.4, "map": {"name": "Mainland"}, "teams": [
        {"team": "rome", "name": "Rome", "color": "#c00", "units": [{"id": 1, "x": 5, "z": 5}], "res": {"food": 900}, "pop": 40}]}
    live = public_live(full, {"stage": "match", "round": 2})
    assert live == {"is_live": True, "round": 2, "game_time_s": 812.4, "map": "Mainland",
                    "teams": [{"slug": "rome", "name": "Rome", "color": "#c00"}]}
    assert public_live(full, {"stage": "review", "round": 2})["teams"] == []
    assert client.get("/api/public/live").json()["is_live"] is False
    script = text(STATIC / "spectate.js")
    assert "/api/public/live" in script and "embedUrl(through)" in script and "units" not in script


def test_the_public_tournament_answers_without_a_key_and_says_how_many_rounds_are_planned(client, settings):
    body = client.get("/api/public/tournament").json()
    assert body["tournament"]["stage"] == "idle" and body["standings"] == []
    assert body["tournament"]["rounds_planned"] == int(settings.tournament_rounds)


def test_the_tournament_tab_is_the_same_standings_page(client, settings):
    key = by_slug(settings, "rome").key
    assert 'id="tourney"' in client.get(f"/t/{key}/tournament").text
    assert 'id="tourney"' in client.get("/t/rome/tournament").text


def test_the_standings_script_reads_the_public_api_when_the_page_has_no_key():
    script = text(STATIC / "tourney.js")
    assert "/api/public/tournament" in script and "isPublic" in script


# ---- 5. one scoring rule ----------------------------------------------------------------------


def test_one_ranking_rule_word_for_word_on_every_standings_view():
    """1v1 walkthrough #17/#23: the team page said 'points by placement', /live said 'infantry first'."""
    from arena.team_records import RANKING_RULE

    assert RANKING_RULE.startswith("How ranking works: rounds won, then points")
    tourney = text(STATIC / "tourney.js")
    assert RANKING_RULE.split(", then infantry")[0].replace("How ranking works: ", "") in tourney
    assert "d.ranking_rule" in tourney and "SCORING_RULE" not in tourney
    assert "board.ranking_rule" in text(STATIC / "spectate.js")
    projector = text(STATIC / "spectate.js")
    assert projector.index("Infantry kills") < projector.index("Civilian kills") < projector.index("CCs destroyed") < projector.index("Rounds won")
    versions = {name: text(TEMPLATES / name).split("tourney.js?v=")[1].split('"')[0] for name in ("team.html", "admin.html", "spectator.html", "standings.html")}
    assert len(set(versions.values())) == 1, versions  # one copy of the rule in every browser cache


# ---- 6. the Rounds tab never asks for the key again -------------------------------------------


def test_the_rounds_page_is_public_and_never_asks_for_a_key():
    script, page = text(STATIC / "round.js"), text(TEMPLATES / "round.html")
    assert "rp-key" not in script and "rp-key" not in page and "team key" not in page.lower()
    assert "/api/public/rounds/" in script and "revealed_through" in script  # an unrevealed round is not fetched (no 409)


# ---- 4 and 9. the team page ----------------------------------------------------------------


def test_the_team_page_has_the_prompt_box_at_the_top_and_hides_the_match_while_waiting():
    page = text(TEMPLATES / "team.html")
    assert 'id="upload-jump"' in page and ">Send prompt</a>" in page
    aside = page[page.index("<aside>"):]
    first_cards = re.findall(r'<div class="card[^"]*" id="(\w+)"', aside)[:2]
    assert first_cards == ["waiting", "upload"]
    assert 'id="live" class="live live-only"' in page
    css = text(ROOT / "web" / "static" / "css" / "teams.css")
    assert "body.waiting .live-only, body.waiting .killfeed, body.waiting .mapwrap { display: none" in css
    assert "Waiting for round 1" in page and "teamwait.js" in page
    script = text(STATIC / "teamwait.js")
    assert "/api/bot" in script and "hash" in script and 'stage === "match"' in script


def test_no_fake_publisher_in_workshop_key_mode():
    assert not should_start_fake("always", False, "workshop")
    assert not should_start_fake("auto", False, "workshop")
    assert should_start_fake("auto", False, "random")


# ---- 8. one upload command ----------------------------------------------------------------------


def test_no_participant_doc_asks_for_a_team_key():
    """No team secrets (Mason, Dec 17): participants never need a key, a PIN or the X-Team-Key header."""
    for path in ("AGENTS.md", "factions/README.md", "ONBOARDING.md", "web/participant/AGENTS.md"):
        body = text(ROOT / path)
        for secret in ("$TEAM_KEY", "PASTE-YOUR-TEAM-KEY", "X-Team-Key: $"):
            assert secret not in body, (path, secret)


def test_the_api_docs_show_the_admin_file_upload():
    body = text(ROOT / "web" / "api_docs.py").replace('\\"', '"')
    assert 'curl -H "Authorization: Bearer $ADMIN_KEY" -F team=rome -F name=Ada -F bot=@strategy.py' in body


# ---- 2. real Slack and Linear names, as links --------------------------------------------------


def test_the_join_page_shows_slack_and_linear_as_links():  # the reply itself: test_routes_teams.py
    page = text(TEMPLATES / "join.html")
    assert '<a id="reveal-slack"' in page and '<a id="reveal-linear"' in page


# ---- home page wording ---------------------------------------------------------------------------


def test_home_links_every_team_page_and_asks_for_no_key():
    home = text(TEMPLATES / "home.html")
    assert all(f'href="/team/{slug}"' in home for slug in ("rome", "athens", "sparta", "gaul", "carthage", "persia", "maurya", "britain"))
    assert 'href="/live"' in home and "password" not in home and "team key" not in home


def test_join_checks_the_name_beside_the_field_with_the_servers_rule():
    page, script = text(TEMPLATES / "join.html"), text(STATIC / "join.js")
    assert page.index('id="join-name"') < page.index('id="name-error"') < page.index('id="tournament-step"') < page.index('id="join-anywhere"')
    assert "nameProblem" in script and "NAME_FORBIDDEN" in script and 'addEventListener("input"' in script
    assert "/api/join/name?name=" in script  # then the server's own check (rules + taken in that tournament) before step 2


def test_the_team_card_reads_the_slug_from_the_path_even_with_an_old_common_js():
    """1v1 log: 'Your team: Loading…' never finished (a cached common.js that predates /team/<slug>)."""
    assert "pathSlug" in text(STATIC / "teamcard.js")
    assert "common.js?v=ui39" not in text(TEMPLATES / "team.html")


def test_an_unknown_page_is_an_html_not_found_page_for_browsers_and_json_for_the_api(client):
    """Audit: /no/such/page answered bare JSON; /team/nowhere and /rounds/99 said 'No access … the key in it is wrong'."""
    html = {"Accept": "text/html,application/xhtml+xml"}
    page = client.get("/no/such/page", headers=html)
    assert page.status_code == 404 and "<title>Page not found · Arena</title>" in page.text and 'data-page="notfound"' in page.text
    team = client.get("/team/nowhere", headers=html)
    assert team.status_code == 404 and "No team called \u2018nowhere\u2019" in team.text and 'href="/team/rome">Rome</a>' in team.text
    assert "key" not in team.text.split("<body", 1)[1].lower()
    rounds = client.get("/rounds/99", headers=html)
    assert rounds.status_code == 404 and "Round 99 doesn\u2019t exist" in rounds.text
    assert client.get("/api/no/such", headers=html).json() == {"detail": "Not Found"}
    assert client.get("/no/such/page").json() == {"detail": "Not Found"}  # curl gets JSON


def test_a_not_found_heading_is_escaped():
    from web.app_context import fill_not_found, no_such_team_detail

    template = (TEMPLATES / "notfound.html").read_text()
    filled = fill_not_found(template, *no_such_team_detail("<script>x</script>", [("rome", "Rome")]))
    assert "<script>x</script>" not in filled and "&lt;script&gt;" in filled


def test_the_join_success_card_has_one_big_button_and_folds_the_claude_code_block():
    join = (TEMPLATES / "join.html").read_text()
    assert 'class="btn acc big-button reveal-go" id="reveal-page"' in join and "Go to your team" in join
    assert join.count("big-button reveal-go") == 1
    script = (STATIC / "join.js").read_text()
    assert 'el("reveal-page").href = reply.team_page' in script  # the server's /tournaments/<id>/team/<slug>
    assert "<summary>Advanced: use your own Claude Code</summary>" in join and "<details open" not in join


def test_report_detects_phones_and_prefills_from_the_join():
    import subprocess

    from web.app_context import STATIC

    source = (STATIC / "js" / "report.js").read_text()
    assert 'localStorage.getItem("arena_team")' in source and "prefillWho();" in source
    assert 'localStorage.setItem("arena_team"' in (STATIC / "js" / "join.js").read_text()
    body = source.split("function deviceKind", 1)[1].split("\n  }\n", 1)[0]
    script = "function deviceKind" + body + "\n  }\n" + """
console.log(JSON.stringify([
  deviceKind("Mozilla/5.0 (Linux; Android 14; Pixel 8) Mobile Safari"),
  deviceKind("Mozilla/5.0 (X11; Linux x86_64) Chrome/131", {mobile: true}),
  deviceKind("Mozilla/5.0 (Macintosh; Intel Mac OS X) Safari", {touch: 5}),
  deviceKind("Mozilla/5.0 (X11; Linux x86_64) Chrome/131", {coarse: true, width: 390}),
  deviceKind("Mozilla/5.0 (X11; Linux x86_64) Chrome/131", {coarse: false, width: 1440}),
]));"""
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True, timeout=30).stdout
    assert out.strip() == '["phone","phone","tablet","phone","desktop"]'


def test_every_page_title_names_the_page_first():
    import re

    for template in TEMPLATES.glob("*.html"):
        title = re.search(r"<title>([^<]*)</title>", template.read_text()).group(1)
        assert title.endswith(" · Arena") or template.name == "home.html", (template.name, title)


def test_the_api_docs_fit_a_phone_and_are_titled_like_the_site():
    from web.api_docs import DOCS_PHONE_CSS, with_top_bar

    page = with_top_bar("<html><head><title>API docs · Arena</title></head><body></body></html>")
    assert DOCS_PHONE_CSS in page and "overflow-wrap: anywhere" in page and 'name="viewport"' in page


def test_filled_orange_buttons_keep_white_text_readable():
    """Audit pass 3: white on the accent was 3.96:1; buttons use --acc-fill (>= 4.5:1), links keep --link."""
    import re

    from web.app_context import STATIC

    css = (STATIC / "css" / "arena.css").read_text()
    fill = re.search(r"--acc-fill: (#[0-9A-Fa-f]{6})", css).group(1)

    def luminance(hex_color: str) -> float:
        channels = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    assert (1.05) / (luminance(fill) + 0.05) >= 4.5
    assert "button.acc, .btn.acc { background: var(--acc-fill)" in css and "a { color: var(--link); }" in css


def test_home_page_describes_the_prompt_flow_not_writing_bots():
    home = (TEMPLATES / "home.html").read_text()
    assert "Writing a bot?" not in home and "<h1>Arena</h1>" not in home
    assert "Send your strategy" in home and 'href="/bot/AGENTS.md">the bot rules</a>' in home
