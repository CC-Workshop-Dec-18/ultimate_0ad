"""Grade-A gaps: ticker, map name, territory, live badge, team events, DeathBook kills."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from web.filter import spectator_state, team_state
from web.ingest import ingest_loop
from web.maps import display_map_name, map_name_of
from web.store import Store

ROOT = Path(__file__).resolve().parents[1]


def _unit(i: int, x: float, z: float, hp: float = 1.0) -> dict:
    return {"id": i, "kind": "swordsman", "cls": ["infantry"], "x": x, "z": z, "hp": hp}


def _team(player: int, slug: str, name: str, units: list, **extra) -> dict:
    row = {
        "player": player,
        "team": slug,
        "name": name,
        "civ": slug,
        "color": "#D9561F" if slug == "sparta" else "#3D8A3E",
        "res": {"food": 10, "wood": 10, "stone": 0, "metal": 0},
        "pop": extra.get("pop", len(units)),
        "popLimit": 50,
        "phase": "village",
        "units": units,
        "buildings": [{"id": 900 + player, "kind": "civic_centre", "x": 10, "z": 10, "hp": 1}],
        "stats": extra.get("stats")
        or {"enemyUnitsKilled": 0, "unitsLost": 0, "percentMapControlled": 0},
        "state": extra.get("state", "active"),
    }
    return row


def _snap(teams: list, **extra) -> dict:
    return {
        "match": extra.get("match", "A"),
        "t": extra.get("t", 1),
        "step": extra.get("step", 1),
        "status": extra.get("status", "running"),
        "teams": teams,
        "feed": extra.get("feed", []),
        "kills": extra.get("kills", []),
        "rejects": extra.get("rejects", []),
        "map": extra.get("map", {"size": 320, "name": extra.get("map_name", ""), "scenery": []}),
    }


def _arena_js() -> str:
    return "\n".join(
        (ROOT / "static/js" / name).read_text()
        for name in ("common.js", "spectator.js", "team.js")
    )


def test_killfeed_is_stacked_rare_events_not_a_marquee():
    js = _arena_js()
    html = (ROOT / "templates/spectator.html").read_text()
    team_html = (ROOT / "templates/team.html").read_text()
    css = (ROOT / "static/css/arena.css").read_text()
    assert 'id="killfeed"' in html
    assert 'id="killfeed"' in team_html
    assert 'id="ticker"' not in html
    assert "function killfeedItems" in js
    assert "function killfeed(s)" in js
    kf_key = js.split("function kfKey", 1)[1].split("function", 1)[0]
    assert "e.id" in kf_key
    add_fn = js.split("function killfeedItems", 1)[1].split("function paintNames", 1)[0]
    assert "id: raw.id" in add_fn
    assert "stamp" in add_fn
    assert "tickerLines" not in js
    assert "translateX(-50%)" not in css
    assert "#ticker-track" not in css
    assert "@keyframes kf-in" in css
    assert "slice(0, 8)" in js
    fn = js.split("function killfeedItems", 1)[1].split("function paintNames", 1)[0]
    assert "kind !== \"kill\"" in fn
    assert "reject" in fn
    assert "victory" in fn
    assert "gather" not in fn
    assert "train" not in fn
    assert "kf-ico sword" in js
    assert "kf-ico crown" in js
    assert "kf-ico warn" in js
    assert "paintNames" in js
    assert "fmt(e.t)" in js
    assert "paintKillfeed" in js
    assert "mine" in fn
    assert ".killfeed" in css
    assert "position: relative" in css.split(".killfeed {", 1)[1].split(".killfeed .kf", 1)[0]
    assert "@media (max-width: 900px)" in css
    assert "clip-path: none" in css.split(".killfeed {", 1)[1]
    assert "mask-image: linear-gradient(to bottom" not in css.split(".killfeed {", 1)[1].split("@media (max-width: 900px)", 1)[0]
    kf_mobile = css.split("@media (max-width: 900px)", 1)[1].split(".killfeed {", 1)[1].split(".killfeed .kf", 1)[0]
    assert "overflow-y: hidden" in kf_mobile
    assert "mask-image: none" in kf_mobile or "mask-image:" not in kf_mobile
    assert "Feed, all teams" not in html
    assert "<h2>History</h2>" in html
    assert "<h2>History</h2>" in team_html
    assert "feedwrap chat" in html
    assert "feedwrap chat" in team_html
    assert 'id="feedtitle"' not in team_html
    assert "wins.concat(rest)" in js or "(win ? [win] : []).concat(rest)" in js
    assert "matchEnded(s)" in fn
    assert 'e.kind === "victory"' in fn or 'e.kind === "victory"' in js
    assert "kfWord" in js
    assert "matchEnded(s)" in js.split("function kfMine", 1)[1].split("function killfeedItems", 1)[0]
    assert "histStick" in js
    assert "paintHistory" in js
    assert "revealHistoryTop" in js
    assert "scrollHeight" in js
    assert "function historyActor" in js
    assert "historyRoster" in js
    actor = js.split("function historyActor", 1)[1].split("g.historyActor", 1)[0]
    assert "scoreboard" in js.split("function historyRoster", 1)[1].split("function historyActor", 1)[0]
    assert "e.team" in actor
    assert "e.killer" in actor
    assert "s.me" in js.split("function historyRoster", 1)[1].split("function historyActor", 1)[0]
    stick = js.split("function stickHistory", 1)[1].split("function bindHistory", 1)[0]
    assert "gap >= 64" in stick
    chat_small = css.split(".feedwrap.chat .ev small", 1)[1].split("}", 1)[0]
    assert "display: inline" in chat_small
    assert "display: block" not in chat_small


def _killfeed_texts(state: dict) -> list[str]:
    """Run killfeedItems() from common.js and return the rendered kill texts."""
    harness = f"""
const fs = require("fs");
const vm = require("vm");
const src = fs.readFileSync({str(ROOT / "static/js/common.js")!r}, "utf8");
const location = {{ pathname: "/spectator/x", search: "" }};
const window = {{ location }};
const ctx = {{ location, window, console }};
vm.createContext(ctx);
vm.runInContext(src, ctx);
const items = ctx.window.killfeedItems({json.dumps(state)});
process.stdout.write(JSON.stringify(items.filter((e) => e.kind === "kill").map((e) => e.text)));
"""
    r = subprocess.run(["node", "-e", harness], capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


def test_killfeed_items_renders_each_kill_once():
    """E5: feed + kills of the same line, with or without matching ids, paint once."""
    text = "Carthage killed 3 Maurya soldiers"
    kills = [
        {
            "id": "kill:carthage:maurya:214.000:3",
            "t": 214,
            "kind": "kill",
            "text": text,
            "killer": "carthage",
            "victim": "maurya",
            "player": 4,
        }
    ]
    feed_no_id = [{"t": 214, "kind": "kill", "text": text, "id": None, "player": 4, "team": "carthage"}]
    feed_with_id = [{**feed_no_id[0], "id": kills[0]["id"]}]
    for feed in (feed_no_id, feed_with_id):
        texts = _killfeed_texts({"feed": feed, "kills": kills, "t": 214})
        assert texts.count(text) == 1, texts
        assert len(texts) == 1
    two = _killfeed_texts(
        {
            "feed": [
                {"id": "kill:a:b:10.000:1", "t": 10, "kind": "kill", "text": "Sparta killed 1 Gaul soldier"},
                {"id": "kill:c:d:11.000:1", "t": 11, "kind": "kill", "text": "Rome killed 1 Britain soldier"},
            ],
            "kills": [
                {"id": "kill:a:b:10.000:1", "t": 10, "kind": "kill", "text": "Sparta killed 1 Gaul soldier"},
                {"id": "kill:c:d:11.000:1", "t": 11, "kind": "kill", "text": "Rome killed 1 Britain soldier"},
            ],
            "t": 12,
        }
    )
    assert two == ["Rome killed 1 Britain soldier", "Sparta killed 1 Gaul soldier"] or set(two) == {
        "Rome killed 1 Britain soldier",
        "Sparta killed 1 Gaul soldier",
    }


def test_ended_replaces_live_badge():
    js = _arena_js()
    css = (ROOT / "static/css/arena.css").read_text()
    assert "function matchEnded" in js or "g.matchEnded" in js
    assert 'setLive("ended")' in js
    assert 'bits.push("ended")' not in js
    assert ".live.ended" in css
    apply = js.split("function applySnap(d)", 1)[1].split("async function pullState", 1)[0]
    assert "paintConn" in apply
    assert "ended" in js.split("function paintConn", 1)[1].split("function applySnap", 1)[0]


def test_kill_lines_pluralize_soldiers():
    from web.deaths import fix_soldier_plural, soldiers_phrase

    assert soldiers_phrase(1, "Maurya") == "1 Maurya soldier"
    assert soldiers_phrase(3, "Maurya") == "3 Maurya soldiers"
    assert soldiers_phrase(1) == "1 soldier"
    assert soldiers_phrase(2) == "2 soldiers"
    assert fix_soldier_plural("Gaul killed 1 Maurya soldier(s)") == "Gaul killed 1 Maurya soldier"
    assert fix_soldier_plural("Gaul killed 3 Maurya soldier(s)") == "Gaul killed 3 Maurya soldiers"
    js = _arena_js()
    assert "pluralSoldiers" in js
    assert 'Number(n) === 1 ? "soldier" : "soldiers"' in js


def test_spectator_ticker_state_has_kills_from_deaths_not_empty_kills(settings):
    store = Store(settings)
    gaul_u = [_unit(200 + i, 90, 40 + i) for i in range(6)]
    sparta_u = [_unit(10 + i, 20, 20 + i) for i in range(4)]
    store.apply_snap(
        _snap(
            [
                _team(1, "sparta", "Sparta", sparta_u, pop=4),
                _team(2, "gaul", "Gaul", gaul_u, pop=6),
            ],
            t=10,
            kills=[],
        )
    )
    store.apply_snap(
        _snap(
            [
                _team(1, "sparta", "Sparta", [], pop=0, state="defeated", stats={"enemyUnitsKilled": 0, "unitsLost": 4, "percentMapControlled": 0}),
                _team(2, "gaul", "Gaul", gaul_u, pop=6, state="won", stats={"enemyUnitsKilled": 4, "unitsLost": 0, "percentMapControlled": 20}),
            ],
            t=40,
            kills=[],
            feed=[{"t": 40, "kind": "victory", "text": "Gaul wins", "player": 2, "team": "gaul"}],
        )
    )
    spec = spectator_state(store.full)
    assert spec.kills
    gaul = next(s for s in spec.standings if s.team == "gaul")
    assert gaul.enemyUnitsKilled == 4
    sparta = next(s for s in spec.standings if s.team == "sparta")
    assert sparta.unitsLost == 4
    texts = [k.text for k in spec.kills]
    assert any("Gaul killed" in t and "Sparta" in t for t in texts)
    assert not any(t.lower().endswith("lost") for t in texts)
    assert not any("unknown" in t.lower() for t in texts)
    feed_texts = [e.text for e in spec.feed]
    assert any(t in feed_texts for t in texts)


def test_map_name_is_mainland_giant_never_slug_or_blank():
    assert display_map_name("azure_coast_2p") == "Mainland Giant"
    assert display_map_name("") == "Map"
    assert display_map_name("azure_coast") == "Mainland Giant"
    snap = _snap([], map_name="azure_coast_2p")
    assert map_name_of(snap) == "Mainland Giant"
    assert map_name_of({"map": {"size": 320, "name": ""}}) == "Map"
    assert map_name_of({"mapName": "azure_coast_2p"}) == "Mainland Giant"
    assert "azure" not in map_name_of(snap).lower()
    assert "mainland" not in display_map_name("").lower()


def test_ws2_blank_map_and_zero_stats_are_inferred(settings):
    store = Store(settings)
    store.apply_snap(
        {
            "type": "snap",
            "match": "A",
            "t": 8,
            "step": 8,
            "mapSize": 320,
            "factions": [
                {
                    "slug": "sparta",
                    "player": 1,
                    "name": "Sparta",
                    "units": [
                        {"id": 1, "kind": "spearman", "cls": ["infantry"], "x": 40, "z": 40, "hp": 1}
                    ],
                    "buildings": [{"id": 2, "kind": "civic_centre", "x": 40, "z": 40, "hp": 1}],
                    "me": {"player": 1, "team": "sparta", "civ": "spart", "res": {}, "pop": 1, "popLimit": 20, "phase": "village"},
                },
                {
                    "slug": "gaul",
                    "player": 2,
                    "name": "Gaul",
                    "units": [
                        {"id": 3, "kind": "swordsman", "cls": ["infantry"], "x": 200, "z": 200, "hp": 1}
                    ],
                    "buildings": [],
                    "me": {"player": 2, "team": "gaul", "civ": "gaul", "res": {}, "pop": 1, "popLimit": 20, "phase": "village"},
                },
            ],
        }
    )
    spec = spectator_state(store.full)
    assert spec.map and spec.map.name == "Map"
    assert spec.map.name != "Mainland Giant"
    assert all(row.percentMapControlled > 0 for row in spec.standings)


def test_live_badge_stays_live_after_state_paint():
    js = (ROOT / "static/js/common.js").read_text()
    assert "wsOpened" in js
    assert "haveSnap = true" in js
    assert "setLive(\"live\")" in js
    assert "if (haveSnap && wsOpened) setLive(\"reconnecting\")" in js
    assert "wsIsOpen" in js
    assert "armStaleTimer" in js
    apply = js.split("function applySnap(d)", 1)[1].split("async function pullState", 1)[0]
    assert "paintConn" in apply
    assert '"live"' in apply
    close = js.split("ws.onclose = ()", 1)[1].split("ws.onerror", 1)[0]
    assert "wsOpened" in close
    assert "haveSnap && wsOpened" in close
    assert 'setLive("connecting")' not in js
    assert 'setLive("reconnecting")' in close
    for name in ("spectator.html", "team.html", "admin.html", "logs.html"):
        html = (ROOT / "templates" / name).read_text()
        assert "CONNECTING" not in html
        assert "connecting" not in html.lower()


def test_live_badge_waits_for_snapshot_and_goes_stale():
    js = (ROOT / "static/js/common.js").read_text()
    css = (ROOT / "static/css/arena.css").read_text()
    onopen = js.split("ws.onopen = ()", 1)[1].split("ws.onmessage", 1)[0]
    assert "if (haveSnap)" in onopen
    assert "paintConn(\"live\")" in onopen
    assert "armStaleTimer" in onopen
    assert "paintConn(\"live\")" not in onopen.split("if (haveSnap)", 1)[0]
    paint = js.split("function paintConn", 1)[1].split("function applySnap", 1)[0]
    assert "!haveSnap" in paint
    assert '"stale"' in paint or "stale" in paint
    apply = js.split("function applySnap(d)", 1)[1].split("async function pullState", 1)[0]
    assert "armStale" in apply
    assert "function armStale" in js
    # 'Stale' only after 20 s with no snapshot (a guess from 3x the usual gap flagged running 16x matches);
    # the pure rule is tested with node in web/tests/test_admin_pages.py.
    assert "armStaleTimer" in js.split("function armStale()", 1)[1].split("function paintConn", 1)[0]
    assert "STALE_AFTER_MS = 20000" in js and "median * 3" not in js
    assert ".live.stale" in css
    assert 'state === "stale" ? g.staleText(' in js  # says "no update for 25 s", not "stale"
    arm = js.split("function armStaleTimer", 1)[1].split("function armStale(", 1)[0]
    assert "wsIsOpen" in arm
    assert 'setLive("reconnecting")' in arm
    assert 'setLive("stale")' in arm
    assert "readyState === 1" in js.split("function wsIsOpen", 1)[1].split("function armStaleTimer", 1)[0]


def test_map_inertia_killfeed_and_label_declutter():
    spec = (ROOT / "templates/spectator.html").read_text()
    team = (ROOT / "templates/team.html").read_text()
    css = (ROOT / "static/css/arena.css").read_text()
    js = (ROOT / "static/js/minimap.js").read_text()
    for html in (spec, team):
        wrap = html.split('class="mapwrap"', 1)[1].split("</div>", 1)[0]
        assert "killfeed" not in wrap
        assert html.index('id="killfeed"') < html.index('class="mapwrap"')
    kf = css.split(".killfeed {", 1)[1].split(".killfeed .kf", 1)[0]
    assert "position: relative" in kf
    assert "overflow-y: hidden" in kf
    mobile = css.split("@media (max-width: 900px)", 1)[1]
    mobile_kf = mobile.split(".killfeed {", 1)[1].split(".killfeed .kf", 1)[0]
    assert "overflow-y: hidden" in mobile_kf
    assert "mask-image: none" in mobile_kf or "mask-image:" not in mobile_kf
    js_all = (ROOT / "static/js/common.js").read_text()
    paint = js_all.split("g.paintKillfeed", 1)[1].split("function historyRoster", 1)[0]
    assert "scrollHeight" in paint
    assert "lastElementChild" in paint
    assert "removeChild" in paint
    assert "mode === \"fling\"" in js
    fling = js.split('a.mode === "fling"', 1)[1].split("const u = easeOut", 1)[0]
    assert "/ 1000" in fling
    assert "Math.exp(" in fling
    assert "held < 80" not in js
    assert "panVel.dt" in js
    assert "held < pause" in js
    iso = (ROOT / "static/js/iso.js").read_text()
    assert "zoom <= zmin" in iso
    assert "g.ZOOM_MIN = 1" in iso
    assert "function hqBadgeKind" in js
    assert 'return "pip"' in js.split("function hqBadgeKind", 1)[1].split("g.hqBadgeKind", 1)[0]
    assert "drawHqPip" in js
    assert "cam.zoom" in js.split("for (const badge of badges)", 1)[1].split("function tryLabel", 1)[0]
    assert "function clusterUnitGroups" in js
    show = js.split("function showPersonLabel", 1)[1].split("function groupNoun", 1)[0]
    assert "4.2" in show
    assert "1.8" in show
    assert "clusterUnitGroups(actors" in js
    gn = js.split("function groupNoun", 1)[1].split("function clusterUnitGroups", 1)[0]
    assert "prettyLabel" not in gn
    cluster = js.split("function clusterUnitGroups", 1)[1].split("g.loopMinimap", 1)[0]
    assert "72" in cluster
    assert "slice(0, 8)" in cluster
    assert "candidates.sort" in js
    assert "fs + 14" in js
    assert "return false" in js.split("function tryLabel", 1)[1].split("const candidates", 1)[0]
    assert "function collectHqBadges" in js
    assert "function drawHqBadge" in js
    collect = js.split("function collectHqBadges", 1)[1].split("g.collectHqBadges", 1)[0]
    assert "visible_enemies" not in collect
    assert "hq_badges" in collect
    assert "drawHqBadge(cx" in js


def test_team_state_includes_kills_and_events(settings):
    store = Store(settings)
    teams = [
        _team(1, "sparta", "Sparta", [_unit(1, 10, 10)]),
        _team(2, "gaul", "Gaul", [_unit(10, 80, 80)]),
    ]
    store.apply_snap(_snap(teams, t=1, map_name="Mainland Giant"))
    store.apply_event(
        {
            "type": "event",
            "event": {
                "kind": "kill",
                "t": 12,
                "killer": "gaul",
                "victim": "sparta",
                "text": "Gaul killed 1 Sparta soldier(s)",
                "player": 2,
                "team": "gaul",
            },
        }
    )
    store.apply_event(
        {
            "type": "event",
            "kind": "reject",
            "t": 13,
            "player": 1,
            "team": "sparta",
            "source": "order",
            "error": "command 'evaluate' is not allow-listed",
        }
    )
    team = team_state(store.full, 1)
    assert team.kills
    assert any("Gaul killed" in k.text for k in team.kills)
    assert team.events
    assert any(e.get("kind") == "kill" for e in team.events)
    assert any("evaluate" in (r.get("error") or "") for r in team.rejects)
    assert any("evaluate" in (e.text or "") for e in team.feed)
    spec = spectator_state(store.full)
    assert any("Gaul killed" in k.text for k in spec.kills)
    assert any("evaluate" in (r.get("error") or "") for r in spec.rejects)


def test_ingest_loop_routes_event_frames():
    src = (ROOT / "ingest.py").read_text()
    assert "apply_event" in src
    assert "type" in src
    assert '"event"' in src
    assert ingest_loop.__name__ == "ingest_loop"


def test_deathbook_appends_kill_lines_matching_standings(settings):
    store = Store(settings)
    gaul_u = [_unit(200 + i, 90, 40 + i) for i in range(5)]
    sparta_u = [_unit(10 + i, 20, 20 + i) for i in range(3)]
    store.apply_snap(
        _snap(
            [_team(1, "sparta", "Sparta", sparta_u, pop=3), _team(2, "gaul", "Gaul", gaul_u, pop=5)],
            t=5,
            kills=[],
        )
    )
    store.apply_snap(
        _snap(
            [
                _team(1, "sparta", "Sparta", [], pop=0, state="defeated", stats={"enemyUnitsKilled": 0, "unitsLost": 3, "percentMapControlled": 0}),
                _team(2, "gaul", "Gaul", gaul_u, pop=5, state="won", stats={"enemyUnitsKilled": 3, "unitsLost": 0, "percentMapControlled": 20}),
            ],
            t=20,
            kills=[],
        )
    )
    spec = spectator_state(store.full)
    gaul = next(s for s in spec.standings if s.team == "gaul")
    sparta = next(s for s in spec.standings if s.team == "sparta")
    assert gaul.enemyUnitsKilled == 3
    assert sparta.unitsLost == 3
    assert spec.kills
    kill_texts = [k.text.lower() for k in spec.kills]
    assert any("gaul killed" in t and "sparta" in t for t in kill_texts)
    assert not any(t.endswith("lost") for t in kill_texts)
    assert not any("unknown" in t for t in kill_texts)
    feed_texts = [e.text.lower() for e in spec.feed]
    assert any(t in feed_texts for t in kill_texts)
    assert len(spec.feed) == len({e.text for e in spec.feed})
    team = team_state(store.full, 1)
    assert any("gaul killed" in k.text.lower() and "sparta" in k.text.lower() for k in team.kills)
