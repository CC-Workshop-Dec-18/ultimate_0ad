"""The map's full view: key bindings, tooltip model, sparklines, hit-testing (fullview.js, run in node),
the live series behind the sparklines (web/live_series.py), and the pages that load it."""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest

from web import live_series as ls

WEB = Path(__file__).resolve().parents[1]
FULLVIEW_JS = WEB / "static" / "js" / "fullview.js"
MINIMAP_JS = WEB / "static" / "js" / "minimap.js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="needs node to load fullview.js")


def run(expression: str, script: Path = FULLVIEW_JS):
    program = (f"globalThis.window = undefined; const fv = require({json.dumps(str(script))}); "
               f"console.log(JSON.stringify({expression}));")
    return json.loads(subprocess.run([NODE, "-e", program], capture_output=True, text=True, check=True, timeout=30).stdout)


# ---- key bindings ------------------------------------------------------------------------------

@needs_node
@pytest.mark.parametrize(("key", "is_full", "action"), [
    ("f", False, "toggle"), ("F", True, "toggle"),
    ("Escape", True, "exit"), ("Escape", False, ""),
    ("+", True, "zoom-in"), ("=", True, "zoom-in"), ("-", True, "zoom-out"),
    ("ArrowLeft", True, "pan-left"), ("ArrowRight", True, "pan-right"), ("ArrowUp", True, "pan-up"), ("ArrowDown", True, "pan-down"),
    ("0", True, "fit"), ("x", True, ""),
])
def test_keys(key, is_full, action):
    assert run(f'fv.keyAction({{key: {json.dumps(key)}, target: {{tagName: "CANVAS"}}}}, {json.dumps(is_full)})') == action


@needs_node
def test_keys_never_fire_while_typing_or_with_a_modifier():
    assert run('fv.keyAction({key: "f", target: {tagName: "INPUT"}}, false)') == ""
    assert run('fv.keyAction({key: "f", target: {tagName: "TEXTAREA"}}, false)') == ""
    assert run('fv.keyAction({key: "f", ctrlKey: true, target: {tagName: "BODY"}}, false)') == ""
    assert run('fv.keyAction({key: "+", metaKey: true, target: {tagName: "BODY"}}, true)') == ""


# ---- tooltip model ---------------------------------------------------------------------------------

TEAM = {"player": 3, "slug": "gaul", "name": "Gaul", "color": "#3B82F6", "state": "active", "pop": 41, "army": 17}
STANDING = {"slot": "gaul", "infantry_killed": 52, "civilians_killed": 9, "civic_centres_destroyed": 1, "rounds_won": 2}
SERIES = {"points": [[60, 10, 2, 500], [120, 20, 6, 1400], [180, 41, 17, 2900]], "out_at": None}


@needs_node
def test_the_card_has_state_now_metrics_gathered_and_three_sparklines():
    model = run(f"fv.tooltipModel({json.dumps(TEAM)}, {json.dumps(STANDING)}, {json.dumps(SERIES)}, {{mode: 'live'}})")
    assert (model["name"], model["color"], model["state"], model["hidden"]) == ("Gaul", "#3B82F6", "alive", False)
    assert model["now"] == [["Population", 41], ["Army", 17]]
    assert model["metrics"] == [["Infantry kills", 52], ["Civilian kills", 9], ["Civic centres destroyed", 1], ["Rounds won", 2]]
    assert model["gathered"] == 2900
    assert model["sparks"] == [["Population", [10, 20, 41]], ["Army", [2, 6, 17]], ["Gathered", [500, 1400, 2900]]]


@needs_node
def test_a_hovered_unit_shows_its_type():
    model = run(f"fv.tooltipModel({json.dumps(TEAM)}, null, null, {{mode: 'admin'}}, {{kind: 'cavalry_javelineer'}})")
    assert model["unit"] == "Cavalry Javelineer"
    assert model["metrics"][0] == ["Infantry kills", "–"]  # not measured yet reads as a dash
    assert model["sparks"] == [] and model["gathered"] is None


@needs_node
def test_out_shows_when():
    out = {**TEAM, "state": "defeated"}
    model = run(f"fv.tooltipModel({json.dumps(out)}, null, {json.dumps({**SERIES, 'out_at': 754.2})}, {{mode: 'live'}})")
    assert model["state"] == "out at 12:34"
    assert run('fv.stateText("defeated", null)') == "out" and run('fv.stateText("won", 5)') == "won"


@needs_node
def test_team_pages_keep_rivals_fogged_during_the_match():
    viewer = {"mode": "team", "slug": "rome", "ended": False}
    rival = run(f"fv.tooltipModel({json.dumps(TEAM)}, {json.dumps(STANDING)}, {json.dumps(SERIES)}, {json.dumps(viewer)})")
    assert rival["hidden"] and rival["now"] == [] and rival["metrics"] == [] and rival["sparks"] == [] and rival["state"] == ""
    own = run(f"fv.tooltipModel({json.dumps({**TEAM, 'slug': 'rome'})}, null, null, {json.dumps(viewer)})")
    assert not own["hidden"] and own["now"]
    after = run(f"fv.tooltipModel({json.dumps(TEAM)}, null, null, {json.dumps({**viewer, 'ended': True})})")
    assert not after["hidden"]


@needs_node
def test_the_card_escapes_names():
    html = run("fv.cardHtml(fv.tooltipModel({name: '<b>x</b>', slug: 's', color: '#fff'}, null, null, {mode: 'live'}))")
    assert "<b>x</b>" not in html and "&lt;b&gt;x&lt;/b&gt;" in html


# ---- sparklines ----------------------------------------------------------------------------------------

@needs_node
def test_sparkline_points_span_the_width_and_scale_to_the_peak():
    points = run('fv.sparkPoints([0, 5, 10], 90, 22)').split()
    assert points == ["0.0,21.0", "45.0,11.0", "90.0,1.0"]
    assert run('fv.sparkPoints([], 90, 22)') == ""
    assert run('fv.sparkPoints([0, 0], 90, 22)') == "0.0,21.0 90.0,21.0"  # flat, never divides by zero


@needs_node
def test_spark_data_reads_the_series_columns():
    assert run(f"fv.sparkData({json.dumps(SERIES)})") == {"pop": [10, 20, 41], "army": [2, 6, 17], "gathered": [500, 1400, 2900]}
    assert run("fv.sparkData(null)") == {"pop": [], "army": [], "gathered": []}


# ---- hit-testing ----------------------------------------------------------------------------------------

HITS = {
    "names": [{"player": 1, "x": 100, "y": 50, "w": 60, "h": 20, "wx": 10, "wz": 20}],
    "civics": [{"player": 2, "x": 300, "y": 300, "r": 30, "wx": 50, "wz": 60}],
    "units": [{"player": 3, "x": 310, "y": 320, "r": 8, "kind": "spearman", "role": "infantry"},
              {"player": 4, "x": 500, "y": 500, "r": 8, "kind": "cavalry", "role": "cavalry"}],
}


@needs_node
def test_hits_prefer_names_then_civic_centres_then_units():
    assert run(f"fv.hitAt({json.dumps(HITS)}, 120, 60)") == {"kind": "name", "player": 1, "wx": 10, "wz": 20}
    assert run(f"fv.hitAt({json.dumps(HITS)}, 310, 318)")["kind"] == "civic"  # a unit inside the civic centre's ring
    assert run(f"fv.hitAt({json.dumps(HITS)}, 503, 498)") == {"kind": "unit", "player": 4, "unit": {"kind": "cavalry", "role": "cavalry"}}
    assert run(f"fv.hitAt({json.dumps(HITS)}, 900, 900)") is None


# ---- status badge from the tournament stage (finding #10) -------------------------------------------------

@needs_node
@pytest.mark.parametrize(("stage", "connection", "badge"), [
    ("match", "ended", "live"),          # the snapshot said "ended" mid-match: the stage wins
    ("match", "stale", "live"),
    ("match", "offline", "offline"),     # a real connection problem still shows
    ("review", "stale", "review"),       # it said "stale" during the review
    ("countdown", "live", "review"),
    ("finished", "live", "finished"),
    (None, "ended", "ended"),            # no tournament: the connection's own state
])
def test_badge_follows_the_stage(stage, connection, badge):
    assert run(f"fv.badgeFor({json.dumps(stage)}, {json.dumps(connection)})") == badge


@needs_node
def test_match_over_trusts_the_stage_first():
    assert run("fv.matchOver('match', true)") is False
    assert run("fv.matchOver('review', false)") is True
    assert run("fv.matchOver(null, true)") is True and run("fv.matchOver('idle', false)") is False


@needs_node
def test_labels_of_things_off_the_canvas_are_skipped():
    program = (f"globalThis.window = globalThis; require({json.dumps(str(MINIMAP_JS))}); "
               "console.log(JSON.stringify([onCanvas(10, 10, 100, 100, 0), onCanvas(-5, 10, 100, 100, 0), onCanvas(50, 120, 100, 100, 0)]));")
    out = subprocess.run([NODE, "-e", program], capture_output=True, text=True, check=True, timeout=30).stdout
    assert json.loads(out) == [True, False, False]


# ---- the series behind the sparklines (Python) ---------------------------------------------------------

def sample(t, slug, pop, army=0, gathered=0):
    return ls.Sample(float(t), slug, pop, army, gathered)


def test_samples_read_like_build_series():
    point = ls.sample_from_stats(90.0, "rome", {"pop": 22, "army": 9, "resourcesGathered": {"food": 100, "wood": 50, "stone": 0, "metal": 5}})
    assert point == ls.Sample(90.0, "rome", 22, 9, 155)
    assert ls.sample_from_stats(0, "rome", {}) == ls.Sample(0.0, "rome", 0, 0, 0)


def test_thinned_keeps_first_and_last():
    points = [sample(t, "rome", t) for t in range(500)]
    kept = ls.thinned(points, 90)
    assert len(kept) == 90 and kept[0].t == 0 and kept[-1].t == 499
    assert ls.thinned(points[:5], 90) == points[:5]


def test_out_at_is_the_first_sample_with_no_one_left():
    alive = [sample(0, "rome", 5, 2), sample(10, "rome", 3, 1)]
    assert ls.out_at(alive) is None
    gone = alive + [sample(20, "rome", 0, 0), sample(30, "rome", 0, 0)]
    assert ls.out_at(gone) == 20.0
    assert ls.out_at([sample(0, "rome", 0)]) is None  # never had anyone: not "out"


def test_payload_per_team_and_only_one_team_for_a_team_page_during_the_match():
    samples = [sample(10, "rome", 4, 1, 100), sample(10, "gaul", 5, 2, 120), sample(20, "rome", 6, 2, 300)]
    payload = ls.series_payload("R1-M1", samples)
    assert payload["columns"] == ["t", "pop", "army", "gathered"]
    assert payload["teams"]["rome"]["points"] == [[10.0, 4, 1, 100], [20.0, 6, 2, 300]] and "gaul" in payload["teams"]
    assert list(ls.series_payload("R1-M1", samples, team="rome")["teams"]) == ["rome"]
    assert set(ls.series_payload("R1-M1", samples, team="rome", is_live=False)["teams"]) == {"rome", "gaul"}


def history_with_stats(path: Path) -> None:
    connection = sqlite3.connect(path)
    connection.executescript(
        "CREATE TABLE matches (id TEXT, status TEXT, kind TEXT, started_at TEXT);"
        "CREATE TABLE teams (id INTEGER, slug TEXT);"
        "CREATE TABLE stats (match_id TEXT, t_game REAL, team_id INTEGER, json TEXT);"
        "INSERT INTO matches VALUES ('R1-M1', 'ended', 'live', '2026-12-18T10:00:00Z'), ('R2-M1', 'running', 'live', '2026-12-18T10:20:00Z'),"
        " ('P-9', 'running', 'scrimmage', '2026-12-18T10:30:00Z');"
        "INSERT INTO teams VALUES (1, 'rome'), (2, 'gaul');"
    )
    rows = [("R2-M1", 30.0, 1, {"pop": 12, "army": 3, "resourcesGathered": {"food": 200}}),
            ("R2-M1", 30.0, 2, {"pop": 14, "army": 5, "resourcesGathered": {"wood": 300}}),
            ("P-9", 30.0, 1, {"pop": 99})]
    connection.executemany("INSERT INTO stats VALUES (?, ?, ?, ?)", [(m, t, team, json.dumps(data)) for m, t, team, data in rows])
    connection.commit()
    connection.close()


def test_the_endpoint_reads_the_running_main_match(client, settings, tmp_path):
    settings.history_db = str(tmp_path / "arena.db")
    history_with_stats(Path(settings.history_db))
    everyone = client.get("/api/live/series").json()
    assert everyone["match_id"] == "R2-M1" and everyone["is_live"] is True  # never the practice lane
    assert everyone["teams"]["rome"]["points"] == [[30.0, 12, 3, 200]] and everyone["teams"]["gaul"]["points"] == [[30.0, 14, 5, 300]]
    assert list(client.get("/api/live/series?team=gaul").json()["teams"]) == ["gaul"]


def test_the_endpoint_without_a_database(client, settings, tmp_path):
    settings.history_db = str(tmp_path / "missing.db")
    assert client.get("/api/live/series").json()["teams"] == {}


# ---- pages --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("template", ["admin.html", "spectator.html", "team.html"])
def test_the_three_map_pages_load_the_full_view(template):
    page = (WEB / "templates" / template).read_text()
    assert re.search(r'/static/js/fullview\.js\?v=\w+', page) and re.search(r'/static/css/fullview\.css\?v=\w+', page)
    assert page.index("fullview.js") < page.index(f'/static/js/{ {"admin.html": "admin", "spectator.html": "spectator", "team.html": "team"}[template] }.js')
    assert '<div class="mapwrap' in page and 'data-zoom="fit"' in page


def test_live_is_called_live():
    page = (WEB / "templates" / "spectator.html").read_text()
    assert "<title>Live · Arena</title>" in page and ">Spectator<" not in page


def test_never_the_browsers_fullscreen_by_itself():
    source = FULLVIEW_JS.read_text()
    calls = [line for line in source.splitlines() if "requestFullscreen()" in line]
    assert len(calls) == 1 and "click" in source[source.rindex("button.addEventListener", 0, source.index(calls[0].strip())):source.index(calls[0].strip())]


# ---- /live header when the tournament is finished ---------------------------------------------------

@needs_node
def test_a_finished_tournament_shows_one_finished_pill_and_no_empty_clock():
    assert run('fv.liveHeader("finished", 0, "live")') == {"pill": "Finished", "tone": "finished", "badge": False, "clock": None}
    assert run('fv.liveHeader("finished", 312, "ended")')["clock"] == "5:12"


@needs_node
@pytest.mark.parametrize(("stage", "connection", "pill", "badge"), [
    ("match", "live", "Live", False), ("match", "reconnecting", "Live", True),
    ("review", "ended", "Review", False), ("review", "offline", "Review", True),
    ("finished", "stale", "Finished", False), (None, "stale", "Live", True), (None, "live", "Live", False),
])
def test_the_one_pill_says_the_stage_and_the_badge_only_says_trouble(stage, connection, pill, badge):
    head = run(f"fv.liveHeader({json.dumps(stage)}, 65, {json.dumps(connection)})")
    assert (head["pill"], head["badge"]) == (pill, badge)


def test_live_has_one_pill_and_empty_panels_say_when_they_fill():
    page = (WEB / "templates" / "spectator.html").read_text()
    header = page[page.index("<header>"):page.index("</header>")]
    assert header.count('class="pill') == 1 and 'id="livepill"' in header
    assert page.count("Appears when the next match starts.") == 2


# ---- audit (platform lane): framing, unit names, standings before round 1 --------------------------

CIVIC_CENTRES = [[384, 176], [660, 184], [848, 384], [840, 660], [640, 848], [364, 840], [176, 640], [184, 364]]


def frame(width: int, height: int, insets: dict | None = None):
    points = json.dumps([{"x": x, "z": z} for x, z in CIVIC_CENTRES])
    program = (f"globalThis.window = globalThis; require({json.dumps(str(WEB / 'static/js/iso.js'))}); require({json.dumps(str(MINIMAP_JS))}); "
               f"const cam = framedCam({points}, 1024, {width}, {height}, {json.dumps(insets or {})}); "
               f"const fit = camFit(fittedIso(1024, {width}, {height}), cam, {width}, {height}); "
               f"console.log(JSON.stringify({{zoom: cam.zoom, points: {points}.map((p) => screenXY(fit, p.x, p.z))}}));")
    return json.loads(subprocess.run([NODE, "-e", program], capture_output=True, text=True, check=True, timeout=30).stdout)


@needs_node
@pytest.mark.parametrize(("width", "height", "insets"), [
    (1920, 1040, {"left": 200, "right": 30}),  # full view: team list on the left, zoom buttons on the right
    (1280, 720, {}), (1376, 240, {}),            # projector; the short admin map
    (366, 300, {}), (820, 480, {}),               # phone; tablet
])
def test_the_framed_map_shows_every_civic_centre_with_room_for_its_label(width, height, insets):
    framed = frame(width, height, insets)
    left = insets.get("left", 0)
    for x, y in framed["points"]:
        assert left + 40 <= x <= width - insets.get("right", 0) - 40, (x, framed)
        assert 50 <= y <= height - 15, (y, framed)


@needs_node
def test_the_framed_map_fills_a_wide_box_more_than_the_whole_map_does():
    assert frame(1920, 1040, {"left": 200})["zoom"] > 1.4
    assert frame(366, 300)["zoom"] >= 1


@needs_node
@pytest.mark.parametrize(("kind", "label"), [
    ("support_civilian", "Civilian"), ("infantry_spearman_b", "Infantry Spearman"),
    ("units/athen/cavalry_javelineer_a", "Cavalry Javelineer"), ("war_dog", "War Dog"),
])
def test_unit_types_read_like_words(kind, label):
    unit = run(f'fv.tooltipModel({{player: 1, name: "Rome"}}, null, null, {{mode: "live"}}, {{kind: {json.dumps(kind)}}})')["unit"]
    assert unit == label


@needs_node
def test_no_rank_numbers_before_any_round_ends():
    spectate = WEB / "static" / "js" / "spectate.js"
    zeros = [{"rank": 1, "matches": 0, "points": 0, "rounds_won": 0}] * 8
    played = [{"rank": 1, "matches": 1, "points": 8, "rounds_won": 1}]
    assert run(f"[fv.anyMatchPlayed({json.dumps(zeros)}), fv.anyMatchPlayed({json.dumps(played)}), fv.BEFORE_FIRST]", spectate) == \
        [False, True, "Standings start after round 1."]
    assert "anyMatchPlayed(rows)" in (WEB / "static" / "js" / "tourney.js").read_text()


def test_the_team_page_asks_for_a_briefing_only_after_a_reveal():
    source = (WEB / "static" / "js" / "teambrief.js").read_text()
    assert source.index("/api/public/tournament") < source.index("/api/history/briefing") and "revealed_through" in source


@needs_node
def test_the_projector_embeds_the_round_without_the_site_chrome():
    spectate = WEB / "static" / "js" / "spectate.js"
    url, css = run("[fv.embedUrl(3), fv.EMBED_CSS]", spectate)
    assert url == "/rounds/3?embed=1"
    for chrome in (".site-nav", ".site-foot", "body > header", ".round-nav"):
        assert chrome in css
    page = (WEB / "templates" / "spectate.html").read_text()
    assert 'id="sp-phone"' in page and 'href="/live"' in page  # phones get pointed at /live


def test_spectate_swatches_take_colours_from_the_revealed_round_too():
    source = (WEB / "static" / "js" / "spectate.js").read_text()
    assert "remember(round.teams)" in source and "remember(d.teams)" in source


# ---- pass 3: admin bots card labels, chip text size ------------------------------------------------

@needs_node
@pytest.mark.parametrize(("status", "stage", "label"), [
    ("older", "match", "playing now"), ("older", "review", "plays next match"),
    ("none", "match", "house bot playing"), ("passed", "review", "test passed"),
    ("older", "idle", "earlier bot"),  # outside a tournament the old wording still holds
])
def test_the_bots_card_never_calls_a_playing_bot_earlier(status, stage, label):
    assert run(f"fv.statusLabel({json.dumps(status)}, {json.dumps(stage)})", WEB / "static" / "js" / "admin.js") == label


@needs_node
def test_chip_text_is_never_below_11px():
    program = (f"globalThis.window = globalThis; require({json.dumps(str(WEB / 'static/js/iso.js'))}); require({json.dumps(str(MINIMAP_JS))}); "
               "console.log(JSON.stringify(CHIP_MIN_FS));")
    assert json.loads(subprocess.run([NODE, "-e", program], capture_output=True, text=True, check=True, timeout=30).stdout) == 11
    assert "Math.max(CHIP_MIN_FS / baseFs" in MINIMAP_JS.read_text()


@needs_node
def test_phones_show_names_first_and_chips_once_zoomed_in():
    program = (f"globalThis.window = globalThis; require({json.dumps(str(WEB / 'static/js/iso.js'))}); require({json.dumps(str(MINIMAP_JS))}); "
               "console.log(JSON.stringify([showChips(false, 1), showChips(true, 1.7), showChips(true, 2.4), showChips(true, 4)]));")
    assert json.loads(subprocess.run([NODE, "-e", program], capture_output=True, text=True, check=True, timeout=30).stdout) == [True, False, True, True]
