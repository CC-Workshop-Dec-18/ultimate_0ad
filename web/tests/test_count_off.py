"""Count off (Mason, Dec 18): people count off 1 to 8 and number N sits at table N, in the tournament's team order
(1 Rome, 2 Athens, 3 Sparta, 4 Gaul, 5 Carthage, 6 Persia, 7 Maurya, 8 Britain; fewer teams: the first N). The
table cards show the number huge, /setup and /join label teams "1 · Rome", the admin's "Teams by table" puts the
number first, and /admin/count-off is the projector page."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from web.table_cards import card_face, count_off_page
from web.team_registry import TEAM_ORDER, team_number
from web.tests.test_routes_teams import admin_headers, app_client  # noqa: F401 - the shared fixture

WEB = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


def run_node(script: str, path: Path) -> object:
    out = subprocess.run([NODE, "-e", f"const m = require({json.dumps(str(path))}); console.log(JSON.stringify({script}));"],
                         capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def test_team_numbers_follow_the_team_order():
    assert [team_number(slug) for slug in TEAM_ORDER] == [1, 2, 3, 4, 5, 6, 7, 8]
    assert team_number("Rome") == 1 and team_number(" britain ") == 8
    assert team_number("narnia") is None and team_number("") is None


def test_the_team_list_carries_the_number_in_count_off_order(app_client):
    teams = app_client.get("/api/join").json()["teams"]
    assert [team["number"] for team in teams] == list(range(1, len(teams) + 1))
    assert [team["slug"] for team in teams] == list(TEAM_ORDER[:len(teams)])


def test_a_card_shows_the_number_huge_with_the_name_under_it_then_the_address():
    face = card_face({"slug": "sparta", "name": "Sparta", "color": "#C04040"}, "https://arena.gameplan-science.com")
    assert face.index('class="tc-number">3<') < face.index('class="tc-name">Sparta<') < face.index('class="tc-path">/sparta<')
    assert "Number 3 sits here: you're on <b>Sparta</b>." in face
    css = (WEB / "static" / "css" / "table-cards.css").read_text()
    assert re.search(r"\.tc-number \{[^}]*font-size: 1\.75in", css)  # about 1.25 in tall: readable from the door


def test_the_count_off_page_shows_every_number_and_team_in_order():
    teams = [{"slug": slug, "name": slug.capitalize(), "color": "#F2C230" if slug == "athens" else "#8B1A1A"} for slug in TEAM_ORDER]
    page = count_off_page(teams)
    numbers = re.findall(r'class="co-number">(\d)</span><span class="co-name">(\w+)<', page)
    assert numbers == [(str(index), slug.capitalize()) for index, slug in enumerate(TEAM_ORDER, start=1)]
    assert "--columns:4" in page and "Count off 1 to 8" in page and "nav.js" not in page
    assert "--ink:#1c1c1e" in page  # dark ink on Athens' yellow
    three = count_off_page(teams[:3])
    assert "--columns:3" in three and "Count off 1 to 3" in three and three.count('class="co-tile"') == 3
    assert "No teams yet" in count_off_page([])


def test_the_count_off_page_is_for_the_admin_only(app_client, settings):
    assert app_client.get("/admin/count-off").status_code == 404
    page = app_client.get("/admin/count-off", headers=admin_headers(settings))
    assert page.status_code == 200 and '<span class="co-number">1</span><span class="co-name">Rome</span>' in page.text
    assert "count-off.css?v=co1" in page.text
    assert app_client.get("/admin/count-off", headers={"Host": "admin.gameplan-science.com"}).status_code == 200


def test_setup_buttons_read_number_then_team_in_order(app_client):
    page = app_client.get("/setup").text
    labels = re.findall(r'class="su-team" data-team="(\w+)" data-number="(\d)"[^>]*>(\d) · (\w+)<', page)
    assert [(slug, int(number)) for slug, number, _, _ in labels] == [(slug, index) for index, slug in enumerate(TEAM_ORDER, start=1)]
    assert labels[0][2:] == ("1", "Rome") and "setup.js?v=su6" in page


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_the_browser_labels_teams_number_first():
    setup = WEB / "static" / "js" / "setup.js"
    assert run_node("m.teamLabel({slug: 'gaul', name: 'Gaul', number: 4}, [])", setup) == "4 · Gaul"
    assert run_node("m.teamLabel({slug: 'athens', name: 'Athens'}, ['rome', 'athens'])", setup) == "2 · Athens"
    join = WEB / "static" / "js" / "join.js"
    assert run_node("m.teamLabel({slug: 'rome', nation: 'Rome', number: 1})", join) == "1 · Rome"
    assert run_node("m.teamLabel({slug: 'rome', nation: 'Rome'})", join) == "Rome"
    landing = WEB / "static" / "js" / "landing.js"
    assert run_node("m.tableButtons({tournaments: [{id: 'T1'}], teams: [{slug: 'rome', name: 'Rome', number: 1}]})[0].number", landing) == 1


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_teams_by_table_puts_the_number_first_in_count_off_order():
    js = WEB / "static" / "js" / "admininplace.js"
    nations = [{"slug": "gaul", "number": 4}, {"slug": "rome", "number": 1}, {"slug": "athens", "number": 2}]
    tiles = run_node(f"m.tableTiles(['gaul', 'athens', 'rome'], {{}}, {json.dumps(nations)}, 3)", js)
    assert [(tile["number"], tile["slug"]) for tile in tiles] == [(1, "rome"), (2, "athens"), (4, "gaul")]
    source = js.read_text()
    assert '<b class="ai-table-number">' in source and "/admin/count-off" in source and "Count-off screen" in source
