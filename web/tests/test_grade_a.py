"""Grade-A gaps: ticker, map name, territory, live badge, team events, DeathBook kills."""

from __future__ import annotations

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


def test_ticker_prefers_standings_and_first_blood_only_when_no_deaths():
    js = (ROOT / "static/js/spectator.js").read_text()
    fn = js.split("function tickerLines(s)", 1)[1].split("function ticker(", 1)[0]
    assert "s.kills" in fn
    assert "standings" in fn
    assert "enemyUnitsKilled" in fn
    assert 'if (!anyDeath) return ["waiting for first blood"]' in fn
    assert fn.index("kills.length") < fn.index("waiting for first blood")
    assert fn.index("tallied") < fn.index("waiting for first blood")
    assert "uniqueTexts" in js
    assert "wins.slice(0, 1)" in fn
    ticker_fn = js.split("function ticker(s)", 1)[1].split("let feedKey", 1)[0]
    assert "classList.add(\"loop\")" in ticker_fn
    assert "lines.length >= 3" in ticker_fn


def test_ticker_does_not_loop_a_single_victory():
    js = (ROOT / "static/js/spectator.js").read_text()
    ticker_fn = js.split("function ticker(s)", 1)[1].split("let feedKey", 1)[0]
    assert "bits.concat(bits)" in ticker_fn
    assert "lines.length >= 3" in ticker_fn
    css = (ROOT / "static/css/arena.css").read_text()
    assert "#ticker-track.loop" in css


def test_ticker_starts_on_line_boundary_not_mid_word():
    """Kill lines must not appear as 'illed 1 Sparta…' at the left edge."""
    js = (ROOT / "static/js/spectator.js").read_text()
    ticker_fn = js.split("function ticker(s)", 1)[1].split("let feedKey", 1)[0]
    assert 'class="tick"' in ticker_fn
    assert "steps(" in ticker_fn
    assert "clientWidth" in js
    assert "paddingLeft" in js
    assert "layoutTicks" in js
    assert "join(\" · \")" not in ticker_fn
    css = (ROOT / "static/css/arena.css").read_text()
    assert "#ticker-track .tick" in css
    assert "steps(" in css
    assert "text-overflow: ellipsis" in css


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
                _team(1, "sparta", "Sparta", [], pop=0, state="defeated"),
                _team(2, "gaul", "Gaul", gaul_u, pop=6, state="won"),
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
    texts = [k.text for k in spec.kills]
    assert any("killed" in t.lower() for t in texts)
    feed_texts = [e.text for e in spec.feed]
    assert any(t in feed_texts for t in texts)
    assert any("killed" in t.lower() for t in feed_texts)


def test_map_name_is_mainland_giant_never_slug_or_blank():
    assert display_map_name("azure_coast_2p") == "Mainland Giant"
    assert display_map_name("") == "Mainland Giant"
    assert display_map_name("azure_coast") == "Mainland Giant"
    snap = _snap([], map_name="azure_coast_2p")
    assert map_name_of(snap) == "Mainland Giant"
    assert map_name_of({"map": {"size": 320, "name": ""}}) == "Mainland Giant"
    assert map_name_of({"mapName": "azure_coast_2p"}) == "Mainland Giant"
    assert "azure" not in map_name_of(snap).lower()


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
    assert spec.map and spec.map.name == "Mainland Giant"
    assert all(row.percentMapControlled > 0 for row in spec.standings)


def test_live_badge_stays_live_after_state_paint():
    js = (ROOT / "static/js/common.js").read_text()
    assert "wsOpened" in js
    assert "haveSnap = true" in js
    assert "setLive(\"live\")" in js
    assert "if (haveSnap && wsOpened) setLive(\"reconnecting\")" in js
    apply = js.split("function applySnap(d)", 1)[1].split("async function pullState", 1)[0]
    assert "setLive(\"live\")" in apply
    close = js.split("ws.onclose = ()", 1)[1].split("ws.onerror", 1)[0]
    assert "wsOpened" in close
    assert "haveSnap && wsOpened" in close
    assert 'setLive("connecting")' not in js
    assert 'setLive("reconnecting")' in close
    for name in ("spectator.html", "team.html", "admin.html", "logs.html"):
        html = (ROOT / "templates" / name).read_text()
        assert "CONNECTING" not in html
        assert "connecting" not in html.lower()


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
                _team(1, "sparta", "Sparta", [], pop=0, state="defeated"),
                _team(2, "gaul", "Gaul", gaul_u, pop=5, state="won"),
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
    assert any("killed" in t and "sparta" in t for t in kill_texts)
    feed_texts = [e.text.lower() for e in spec.feed]
    assert any(t in feed_texts for t in kill_texts)
    team = team_state(store.full, 2)
    assert any("killed" in k.text.lower() for k in team.kills)
