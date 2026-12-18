"""Seat = team (Mason, Dec 18): /join?team=<slug> asks only for a name; /admin/table-cards prints a table tent per
team with that link as a QR code; the admin dashboard's "Teams by table" shows each team's live count, big."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from web.qr import is_public_qr_data
from web.table_cards import cards_page, join_link, join_origin, short_link
from web.tests.test_routes_teams import admin_headers, app_client, join  # noqa: F401 - the shared fixture

WEB = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
TEAMS = [{"slug": slug, "name": slug.capitalize(), "color": "#C04040"} for slug in ("rome", "athens", "sparta", "gaul", "carthage")]


def run_node(script: str, path: Path) -> object:
    out = subprocess.run([NODE, "-e", f"const m = require({json.dumps(str(path))}); console.log(JSON.stringify({script}));"],
                         capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


# ---- pure ----------------------------------------------------------------------------------------


def test_the_cards_point_at_the_public_join_link_for_each_team():
    assert join_origin("admin.gameplan-science.com") == "https://arena.gameplan-science.com"
    assert join_origin("admin.gameplan-science.com:443") == "https://arena.gameplan-science.com"
    assert join_origin("127.0.0.1:8074", "http") == "http://127.0.0.1:8074"
    link = join_link("https://arena.gameplan-science.com", "rome")
    assert link == "https://arena.gameplan-science.com/join?team=rome" and short_link(link) == "arena.gameplan-science.com/join?team=rome"
    assert is_public_qr_data(link, "admin.gameplan-science.com")  # /api/qr makes it for anyone, even without a key


def test_two_tents_per_sheet_each_folded_with_the_top_face_upside_down():
    page = cards_page(TEAMS, "https://arena.gameplan-science.com", "tournament T1")
    assert page.count('class="tc-sheet"') == 3 and page.count('class="tc-card"') == 5  # 5 teams: 2 + 2 + 1
    assert page.count('class="tc-fold"') == 5 and page.count("tc-face is-flipped") == 5
    rome = page[page.index('data-team="rome"'):page.index('data-team="athens"')]
    assert "Number 1 sits here: you're on <b>Rome</b>. Type the address, type your name, done." in rome and "Slack: #team-rome" in rome
    # Laptops: the address to type is the main element, huge; the QR (phones) is small.
    assert '<span class="tc-host">arena.gameplan-science.com</span><span class="tc-path">/rome</span>' in rome
    assert "/api/qr?format=png&amp;data=https%3A%2F%2Farena.gameplan-science.com%2Fjoin%3Fteam%3Drome" in rome
    assert "nav.js" not in page and "arena.css" not in page  # no site chrome
    css = (WEB / "static" / "css" / "table-cards.css").read_text()
    assert re.search(r"\.tc-path \{[^}]*font-size: 0\.56in", css) and re.search(r"\.tc-qr \{[^}]*width: 0\.9in", css)
    assert "size: letter landscape" in css and "dashed" in css and "rotate(180deg)" in css and "@media print" in css


# ---- the page --------------------------------------------------------------------------------------


def test_table_cards_are_for_the_admin_only(app_client, settings):
    assert app_client.get("/admin/table-cards").status_code == 404  # the public host: a plain 404
    page = app_client.get("/admin/table-cards", headers=admin_headers(settings))
    assert page.status_code == 200 and "Table cards" in page.text and '<span class="tc-path">/rome</span>' in page.text
    assert "no-store" in page.headers.get("cache-control", "")
    on_admin_host = app_client.get("/admin/table-cards", headers={"Host": "admin.gameplan-science.com"})
    assert on_admin_host.status_code == 200 and "https%3A%2F%2Farena.gameplan-science.com%2Fjoin%3Fteam%3Drome" in on_admin_host.text
    qr = re.search(r'src="(/api/qr\?[^"]+)"', page.text).group(1).replace("&amp;", "&")
    picture = app_client.get(qr)  # an <img>: no key, the public QR rule
    assert picture.status_code == 200 and picture.headers["content-type"] == "image/png"


def test_the_join_page_puts_you_on_a_team_first_and_the_admin_links_the_room_map():
    page = (WEB / "templates" / "join.html").read_text()
    assert 'id="seat-step"' in page and 'id="seat-name"' in page and 'id="seat-nearest"' in page and "join.js?v=join9" in page
    assert page.index("Put me on a team") < page.index("Or pick a team yourself")
    inplace = (WEB / "static" / "js" / "admininplace.js").read_text()
    assert "/admin/roster" in inplace and "Teams by table" in inplace and "Room map" in inplace
    assert "/admin/table-cards" not in inplace  # the cards stay, unlinked


def test_a_seat_link_joins_the_current_tournament_and_lands_on_the_team_page(app_client):
    """What /join?team=gaul does: POST the name and the team; the reply names the team page to go to."""
    reply = app_client.post("/api/join", json={"name": "Wren", "team": "gaul"})
    assert reply.status_code == 200 and reply.json()["team"]["slug"] == "gaul" and "/team/gaul" in reply.json()["team_page"]
    join(app_client, "Bo", "gaul")
    full = app_client.post("/api/join", json={"name": "Cy", "team": "gaul"})  # size 2 in this fixture
    assert full.status_code == 409 and full.json()["code"] == "team_full" and full.json()["teams"]


# ---- the browser's pure parts --------------------------------------------------------------------


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_the_seat_slug_and_the_nearest_team_with_room():
    js = WEB / "static" / "js" / "join.js"
    assert run_node("[m.seatSlug('?team=Rome'), m.seatSlug('?team=<x>'), m.seatSlug('')]", js) == ["rome", "", ""]
    teams = [{"slug": "rome", "is_full": False, "size": 1}, {"slug": "athens", "is_full": True, "size": 5},
             {"slug": "sparta", "is_full": False, "size": 3}, {"slug": "gaul", "is_full": False, "size": 0}]
    near = f"m.nearestWithRoom({json.dumps(teams)}, 'athens').slug"
    assert run_node(near, js) == "rome"  # rome and sparta sit next to athens: the smaller one
    assert run_node(f"m.nearestWithRoom({json.dumps(teams)}, 'gaul').slug", js) == "sparta"
    assert run_node("m.nearestWithRoom([{slug: 'rome', is_full: true}], 'rome')", js) is None


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_teams_by_table_tiles_count_live_members_and_mark_empty_tables():
    js = WEB / "static" / "js" / "admininplace.js"
    tiles = run_node("m.tableTiles(['rome', 'gaul', 'sparta'], {rome: [{}, {}], sparta: [{}, {}, {}]}, "
                     "[{slug: 'rome', name: 'Rome', color: '#f00'}], 3)", js)
    assert [(t["slug"], t["count"], t["tone"]) for t in tiles] == [("rome", 2, "some"), ("gaul", 0, "empty"), ("sparta", 3, "full")]
    assert tiles[0]["color"] == "#f00" and tiles[1]["name"] == "Gaul"


def test_typed_short_links_open_setup_at_the_join_step_in_any_case(app_client):
    from web.app import short_team_link

    assert short_team_link("/Rome") == short_team_link("/rome/") == "/setup?team=rome#step-join"
    assert short_team_link("/docs") is None and short_team_link("/team/rome") is None and short_team_link("/") is None
    for path in ("/rome", "/ROME", "/Athens/"):
        reply = app_client.get(path, follow_redirects=False, headers={"Accept": "text/html"})
        assert reply.status_code == 307 and reply.headers["location"] == f"/setup?team={path.strip('/').lower()}#step-join"
    assert app_client.get("/rome", headers={"Accept": "text/html"}).status_code == 200  # lands on /setup
    assert app_client.get("/narnia", headers={"Accept": "text/html"}).status_code == 404
    assert app_client.get("/docs").status_code == 200  # real pages are untouched


def test_the_home_page_sends_newcomers_to_setup_and_keeps_a_small_team_picker(app_client):
    page = app_client.get("/").text
    assert 'href="/setup"' in page and "Start with your name: the site puts you on a team." in page and "landing.js?v=land4" in page
    assert page.index("New here? Get your laptop ready") < page.index("Or pick a team yourself") < page.index('id="land-table-row"')
    assert page.index("New here? Get your laptop ready") < page.index('id="land-title"')  # at the top


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_one_big_button_per_team_of_the_open_tournament():
    js = WEB / "static" / "js" / "landing.js"
    payload = {"tournaments": [{"id": "T1"}], "teams": [{"slug": "rome", "name": "Rome", "color": "#c00"},
                                                       {"slug": "gaul", "nation": "Gaul", "is_full": True}]}
    buttons = run_node(f"m.tableButtons({json.dumps(payload)})", js)
    assert [(b["name"], b["href"], b["isFull"]) for b in buttons] == [("Rome", "/join?team=rome", False), ("Gaul", "/join?team=gaul", True)]
    assert run_node("m.tableButtons({tournaments: [], teams: [{slug: 'rome'}]})", js) == []


def test_the_cards_carry_the_linear_invite_in_small_print_when_set():
    page = cards_page(TEAMS[:1], "https://arena.gameplan-science.com", linear_invite="https://linear.app/example/join/abc")
    assert page.count('<p class="tc-linear">Linear invite: linear.app/example/join/abc</p>') == 2  # both faces
    assert "tc-linear" not in cards_page(TEAMS[:1], "https://arena.gameplan-science.com")


def test_light_team_colours_get_dark_text():
    from web.table_cards import ink_on

    assert ink_on("#66CCEE") == "#1c1c1e" and ink_on("#AA3377") == "#ffffff" and ink_on("nope") == "#ffffff"
    if NODE:
        assert run_node("[m.inkOn('#66CCEE'), m.inkOn('#AA3377')]", WEB / "static" / "js" / "landing.js") == ["#1c1c1e", "#ffffff"]
