"""The room map (Mason, Dec 18): where each team sits, seen from the audience; /admin/roster for the projector,
editable (grid and drag-to-swap), saved per tournament; small with your team marked on /setup and the team page."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from web.room_map import LAYOUTS, RoomMap, RoomMapStore, default_map, fit_map, parse_map, room_json, zone_of
from web.team_registry import TEAM_ORDER
from web.tests.test_routes_teams import admin_headers, app_client, join, make_plan  # noqa: F401 - the shared fixture

WEB = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
EIGHT = list(TEAM_ORDER)


def run_node(script: str, path: Path) -> object:
    out = subprocess.run([NODE, "-e", f"const m = require({json.dumps(str(path))}); console.log(JSON.stringify({script}));"],
                         capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


# ---- pure ----------------------------------------------------------------------------------------


def test_every_grid_has_eight_zones_inside_its_grid_and_unique_labels():
    assert set(LAYOUTS) == {"2x4", "4x2", "3-3-2", "u"}
    for layout in LAYOUTS.values():
        assert len(layout.zones) == 8 and len({zone.label for zone in layout.zones}) == 8, layout.key
        cells = set()
        for zone in layout.zones:
            covered = {(row, column) for row in range(zone.row, zone.row + zone.row_span)
                       for column in range(zone.column, zone.column + zone.column_span)}
            assert all(1 <= row <= layout.rows and 1 <= column <= layout.columns for row, column in covered), (layout.key, zone)
            assert not cells & covered, (layout.key, zone)  # no two zones overlap
            cells |= covered


def test_the_default_is_two_rows_of_four_in_team_order_front_row_first():
    room = default_map(EIGHT)
    assert room.layout == "2x4" and room.seats == tuple(EIGHT)
    assert zone_of(room, "rome") == "front left" and zone_of(room, "gaul") == "front right"
    assert zone_of(room, "carthage") == "back left" and zone_of(room, "britain") == "back right"
    assert default_map(EIGHT[:3]).seats == ("rome", "athens", "sparta", "", "", "", "", "")


def test_a_saved_map_fits_the_tournament_teams():
    saved = RoomMap("u", ("persia", "narnia", "persia", "rome"))
    fitted = fit_map(saved, ["rome", "athens", "persia"])
    assert fitted.layout == "u" and fitted.seats == ("persia", "athens", "", "rome", "", "", "", "")
    assert fit_map(None, EIGHT) == default_map(EIGHT) and fit_map(RoomMap("zigzag", ()), EIGHT) == default_map(EIGHT)


def test_the_admin_body_is_checked():
    room, problem = parse_map({"layout": "4x2", "seats": ["Athens", "rome"]}, EIGHT)
    assert problem == "" and room.layout == "4x2" and room.seats[:3] == ("athens", "rome", "sparta")
    assert zone_of(room, "athens") == "front left" and zone_of(room, "britain") == "back right"
    assert parse_map({"layout": "zigzag", "seats": []}, EIGHT)[0] is None
    assert "narnia" in parse_map({"layout": "2x4", "seats": ["narnia"]}, EIGHT)[1]
    assert parse_map({"layout": "2x4", "seats": "rome"}, EIGHT)[0] is None and parse_map([], EIGHT)[0] is None


def test_the_json_carries_each_zone_with_its_team_and_no_people():
    teams = [{"slug": "rome", "name": "Rome", "color": "#8B1A1A", "members": ["Ana"], "people": ["Ana"], "size": 1}]
    payload = room_json(default_map(["rome"]), teams, "T1")
    assert payload["tournament_id"] == "T1" and payload["rows"] == 2 and payload["columns"] == 4
    assert payload["zones"][0] == {"index": 0, "label": "front left", "row": 1, "column": 1, "row_span": 1, "column_span": 1,
                                   "team": "rome", "name": "Rome", "color": "#8B1A1A"}  # Mason: no names, no counts
    assert "Ana" not in json.dumps(payload)
    assert payload["zones"][1]["team"] == "" and [layout["key"] for layout in payload["layouts"]] == list(LAYOUTS)


def test_the_store_keeps_one_map_per_tournament_and_fails_soft(tmp_path):
    store = RoomMapStore(tmp_path / "room_maps.json")
    assert store.get("T1") is None
    store.put("T1", RoomMap("u", tuple(EIGHT)))
    store.put("T2", default_map(EIGHT))
    assert store.get("T1") == RoomMap("u", tuple(EIGHT)) and store.get("T2").layout == "2x4"
    (tmp_path / "room_maps.json").write_text("{not json")
    assert store.get("T1") is None  # unreadable: the default shows


# ---- the routes ----------------------------------------------------------------------------------


def test_the_room_is_public_and_shows_no_people(app_client):
    join(app_client, "Ana", "rome")
    reply = app_client.get("/api/room")
    room = reply.json()
    assert room["layout"] == "2x4" and room["zones"][0]["team"] == "rome" and room["zones"][0]["label"] == "front left"
    assert "Ana" not in reply.text and all(set(zone) == {"index", "label", "row", "column", "row_span", "column_span", "team", "name", "color"}
                                           for zone in room["zones"])


def test_only_the_admin_saves_the_map_and_it_sticks_to_the_tournament(app_client, settings):
    body = {"layout": "u", "seats": ["persia", "rome"]}
    refused = app_client.put("/api/admin/room", json=body, headers=admin_headers(settings))
    assert refused.status_code == 409  # no tournament yet: nothing to save it for
    make_plan(settings, "T-room", teams=EIGHT)
    assert app_client.put("/api/admin/room", json=body).status_code == 403
    saved = app_client.put("/api/admin/room", json=body, headers=admin_headers(settings))
    assert saved.status_code == 200 and saved.json()["layout"] == "u"
    room = app_client.get("/api/room").json()
    assert room["layout"] == "u" and room["zones"][0]["team"] == "persia" and room["zones"][0]["label"] == "left side, front"
    bad = app_client.put("/api/admin/room", json={"layout": "u", "seats": ["narnia"]}, headers=admin_headers(settings))
    assert bad.status_code == 400 and "narnia" in bad.json()["error"]


def test_the_roster_page_is_for_the_admin_only(app_client, settings):
    assert app_client.get("/admin/roster").status_code == 404
    page = app_client.get("/admin/roster", headers=admin_headers(settings))
    assert page.status_code == 200 and "roommap.js?v=rm4" in page.text and 'id="rm-layout"' in page.text
    assert "nav.js" not in page.text  # projector: no site chrome
    assert app_client.get("/admin/roster", headers={"Host": "admin.gameplan-science.com"}).status_code == 200


def test_the_admin_can_move_a_person_to_another_team(app_client, settings):
    ana = join(app_client, "Ana", "rome").json()["person"]["id"]
    moved = app_client.post(f"/api/admin/people/{ana}/move", json={"team": "persia"}, headers=admin_headers(settings))
    assert moved.status_code == 200 and moved.json()["person"]["team"] == "persia"
    teams = {team["slug"]: team["members"] for team in app_client.get("/api/join").json()["teams"]}
    assert teams["persia"] == ["Ana"] and teams["rome"] == []


# ---- the browser's pure parts --------------------------------------------------------------------


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_the_map_draws_the_screen_the_zones_and_marks_your_team():
    js = WEB / "static" / "js" / "roommap.js"
    room = {"rows": 2, "columns": 4, "zones": [
        {"index": 0, "label": "front left", "row": 1, "column": 1, "team": "rome", "name": "Rome", "color": "#8B1A1A", "members": ["Ana"]},
        {"index": 1, "label": "back right", "row": 2, "column": 4, "team": "athens", "name": "Athens", "color": "#F2C230", "members": []},
        {"index": 2, "label": "back left", "row": 2, "column": 1, "team": "", "name": "", "color": "", "members": []}]}
    small = run_node(f"m.mapHtml({json.dumps(room)}, {{mine: 'athens'}})", js)
    assert "SCREEN (front of the room)" in small and small.index("SCREEN") < small.index("rm-grid")
    assert 'class="rm-zone is-mine"' in small and 'class="rm-zone is-other"' in small and "empty table" in small
    assert "Ana" not in small and "--ink:#1c1c1e" in small  # dark ink on yellow
    big = run_node(f"m.mapHtml({json.dumps(room)}, {{big: true, editable: true}})", js)
    assert "Ana" not in big and "rm-members" not in big and big.count('draggable="true"') == 2  # Mason: never people's names
    assert '<b class="rm-name">Rome</b>' in big and "front left" in big
    assert run_node(f"m.zoneOf({json.dumps(room)}, 'athens')", js) == "back right"
    assert run_node("m.swapSeats(['rome', 'athens', ''], 0, 2)", js) == ["", "athens", "rome"]


def test_the_small_map_fits_a_phone():
    """Mason, Dec 18 (iPhone): no corner labels in the small map, each team name on one line, sized to its zone."""
    css = (Path(__file__).resolve().parents[1] / "static" / "css" / "roommap.css").read_text()
    small = css[css.index("/* Small:"):css.index("/* Big:")]
    assert ".rm-map.is-small .rm-corner { display: none; }" in small
    assert "container-type: inline-size" in small and "white-space: nowrap" in small and "cqw" in small


def test_where_says_after_the_break():
    """Mason, Dec 18: joining only collects names; teams sit together after the break."""
    import shutil
    if shutil.which("node") is None:
        return
    script = Path(__file__).resolve().parents[1] / "static" / "js" / "roommap.js"
    code = f"const m = require({json.dumps(str(script))}); console.log(JSON.stringify([m.whereText('back right'), m.whereText('back right', true)]));"
    out = subprocess.run(["node", "-e", code], check=True, capture_output=True, text=True).stdout
    assert json.loads(out) == ["After the break, your team sits together: back right.", "After the break: back right"]
    from web.setup_page import TEMPLATES, setup_html
    assert "Stay where you are for now; carry on with the steps below." in setup_html((TEMPLATES / "setup.html").read_text())
    assert "Your table" not in script.read_text()
