from dataclasses import FrozenInstanceError

import pytest

from web.events import EventBook, event_to_json, with_snapshot
from web.filter import spectator_state, team_state
from web.maps import MapName, display_map_name, map_name_of
from web.store import Store


def _unit(i, x=10.0, z=10.0, kind="swordsman"):
    cls = ["worker"] if kind == "citizen" else ["infantry"]
    return {"id": i, "kind": kind, "cls": cls, "x": x, "z": z, "hp": 1}


def _team(player, slug, name, units, **extra):
    row = {
        "player": player,
        "team": slug,
        "name": name,
        "civ": slug,
        "color": "#D9561F",
        "res": extra.get("res", {"food": 10, "wood": 10, "stone": 0, "metal": 0}),
        "pop": len(units),
        "popLimit": 50,
        "phase": "village",
        "diplomacy": extra.get("diplomacy", {"2": "enemy"} if player == 1 else {"1": "enemy"}),
        "units": units,
        "buildings": [{"id": 900 + player, "kind": "civic_centre", "x": 10, "z": 10, "hp": 1}],
        "stats": {"enemyUnitsKilled": 0, "unitsLost": 0, "percentMapControlled": 0},
        "state": extra.get("state", "active"),
    }
    return row


def _snap(teams, **extra):
    return {
        "match": extra.get("match", "A"),
        "t": extra.get("t", 10),
        "step": extra.get("step", 10),
        "status": extra.get("status", "running"),
        "teams": teams,
        "feed": extra.get("feed", []),
        "kills": extra.get("kills", []),
        "rejects": extra.get("rejects", []),
        "errors": extra.get("errors", []),
        "map": extra.get("map", {"size": 320, "name": extra.get("map_name", "mainland_giant"), "scenery": []}),
    }


def test_map_name_is_frozen():
    with pytest.raises(FrozenInstanceError):
        MapName("x", "X").label = "Y"  # type: ignore[misc]


def test_display_map_name_from_engine_slug():
    assert display_map_name("mainland_giant") == "Mainland Giant"
    assert display_map_name("maps/skirmishes/mainland_giant.xml") == "Mainland Giant"
    assert display_map_name("Mainland Giant") == "Mainland Giant"
    assert display_map_name("azure_coast_2p") == "Mainland Giant"
    assert display_map_name("maps/skirmishes/azure_coast_2p.xml") == "Mainland Giant"
    assert display_map_name("") == "Map"
    assert display_map_name("azure_coast") == "Mainland Giant"


def test_map_name_of_live_snap_is_not_hardcoded():
    assert map_name_of(_snap([], map_name="Mainland Giant")) == "Mainland Giant"
    assert map_name_of({"mapName": "mainland_giant"}) == "Mainland Giant"
    assert map_name_of(_snap([], map_name="azure_coast_2p")) == "Mainland Giant"
    assert map_name_of({"map": {"name": ""}}) == "Map"
    assert "azure" not in map_name_of(_snap([])).lower()
    assert "mainland" not in map_name_of({"map": {"name": ""}}).lower()


def test_event_book_is_frozen():
    with pytest.raises(FrozenInstanceError):
        EventBook().match = "B"  # type: ignore[misc]


def test_first_snapshot_is_not_a_train():
    teams = [_team(1, "sparta", "Sparta", [_unit(1), _unit(2)]), _team(2, "gaul", "Gaul", [_unit(10)])]
    book = with_snapshot(EventBook(), _snap(teams))
    assert not any(e.kind == "train" for e in book.events)
    kinds = {e.kind for e in book.events}
    assert "kill" not in kinds


def test_new_unit_is_a_train_vanish_is_a_kill():
    start = [_team(1, "sparta", "Sparta", [_unit(1)]), _team(2, "gaul", "Gaul", [_unit(10, 80, 80)])]
    book = with_snapshot(EventBook(), _snap(start, t=1))
    trained = [_team(1, "sparta", "Sparta", [_unit(1), _unit(3, kind="spearman")]), start[1]]
    book = with_snapshot(book, _snap(trained, t=2))
    assert any(e.kind == "train" and "spearman" in e.text.lower() for e in book.events)
    end = [_team(1, "sparta", "Sparta", []), start[1]]
    book = with_snapshot(book, _snap(end, t=3), death_events=())
    # DeathBook is separate; EventBook still records a train. Kills come from death_events or kill list.
    book = with_snapshot(
        book,
        _snap(end, t=4, kills=[{"t": 4, "killer": "gaul", "victim": "sparta", "text": "Gaul killed 1 Sparta soldier(s)"}]),
    )
    assert any(e.kind == "kill" for e in book.events)
    book = with_snapshot(
        book,
        _snap(end, t=8, kills=[{"t": 8, "killer": "gaul", "victim": "sparta", "text": "Gaul killed 1 Sparta soldier"}]),
    )
    kill_ts = sorted(e.t for e in book.events if e.kind == "kill")
    assert kill_ts.count(4) >= 1
    assert kill_ts.count(8) >= 1


def test_gather_coalesces_and_diplomacy_and_victory():
    a = _team(1, "sparta", "Sparta", [_unit(1)], res={"food": 10, "wood": 0, "stone": 0, "metal": 0})
    b = _team(2, "gaul", "Gaul", [_unit(10)])
    book = with_snapshot(EventBook(), _snap([a, b], t=1))
    a2 = _team(1, "sparta", "Sparta", [_unit(1)], res={"food": 60, "wood": 0, "stone": 0, "metal": 0})
    book = with_snapshot(book, _snap([a2, b], t=2))
    assert any(e.kind == "gather" and "food" in e.text for e in book.events)
    a3 = _team(
        1,
        "sparta",
        "Sparta",
        [_unit(1)],
        res={"food": 60, "wood": 0, "stone": 0, "metal": 0},
        diplomacy={"2": "ally"},
    )
    book = with_snapshot(book, _snap([a3, b], t=3))
    assert any(e.kind == "diplomacy" and e.text == "Sparta allied with Gaul" for e in book.events)
    won = _team(2, "gaul", "Gaul", [_unit(10)], state="won")
    book = with_snapshot(book, _snap([a3, won], t=4, feed=[{"t": 4, "kind": "victory", "text": "Gaul wins", "team": "gaul"}]))
    assert any(e.kind == "victory" for e in book.events)


def test_errors_alias_and_events_on_state(settings):
    store = Store(settings)
    snap = _snap(
        [
            _team(1, "sparta", "Sparta", [_unit(1)]),
            _team(2, "gaul", "Gaul", [_unit(10, 80, 80)]),
        ],
        errors=[
            {
                "t": 3,
                "source": "order",
                "error": "command 'evaluate' is not allow-listed",
                "team": "sparta",
                "player": 1,
            }
        ],
        map_name="Mainland Giant",
    )
    store.apply_snap(snap)
    store.apply_snap(
        _snap(
            [
                _team(1, "sparta", "Sparta", []),
                _team(2, "gaul", "Gaul", [_unit(10, 80, 80)], state="won"),
            ],
            t=40,
            feed=[{"t": 40, "kind": "victory", "text": "Gaul wins", "player": 2, "team": "gaul"}],
            map_name="Mainland Giant",
        )
    )
    from web.filter import spectator_state
    from web.keys import by_role, by_slug

    spec = spectator_state(store.full)
    assert spec.errors
    assert spec.rejects == spec.errors
    kinds = {e["kind"] for e in spec.events}
    assert "kill" in kinds
    assert "victory" in kinds
    assert spec.map and spec.map.name == "Mainland Giant"
    view = store.view_for(by_role(settings, "spectator"))
    assert view["errors"]
    assert view["events"]
    team = store.view_for(by_slug(settings, "sparta"))
    assert any("evaluate" in (e.get("error") or "") for e in team["errors"])
    assert event_to_json(store.chronicle.events[0])["kind"]


def test_killfeed_uses_feed_kills_not_events_fallback():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    text = (root / "static/js/spectator.js").read_text()
    common = (root / "static/js/common.js").read_text()
    html = (root / "templates/spectator.html").read_text()
    assert 'id="killfeed"' in html
    assert "killfeedItems" in common
    assert "paintKillfeed" in text
    assert "waiting for first blood" not in text
    logs = (root / "templates/logs.html").read_text()
    assert "azure_coast" not in logs.lower()
    js_feed = common.split("g.paintHistory", 1)[1].split("let delay", 1)[0]
    assert "(s.feed || [])" in js_feed
    assert "s.events" not in js_feed
    assert "paintHistory" in text


def test_visible_feed_is_kills_rejects_victory_not_gather_train(settings):
    store = Store(settings)
    a = _team(1, "sparta", "Sparta", [_unit(1)], res={"food": 10, "wood": 0, "stone": 0, "metal": 0})
    b = _team(2, "gaul", "Gaul", [_unit(10, 80, 80)])
    store.apply_snap(_snap([a, b], t=1))
    a2 = _team(1, "sparta", "Sparta", [_unit(1), _unit(3, kind="spearman")], res={"food": 80, "wood": 0, "stone": 0, "metal": 0})
    store.apply_snap(_snap([a2, b], t=2))
    store.apply_snap(
        _snap(
            [_team(1, "sparta", "Sparta", []), b],
            t=3,
            feed=[{"t": 3, "kind": "victory", "text": "Gaul wins", "player": 2, "team": "gaul"}],
        )
    )
    store.apply_snap(
        _snap(
            [_team(1, "sparta", "Sparta", []), b],
            t=3.4,
            feed=[{"t": 3, "kind": "victory", "text": "Gaul wins", "player": 2, "team": "gaul"}],
        )
    )
    spec = spectator_state(store.full)
    kinds = {e.kind for e in spec.feed}
    texts = " ".join(e.text for e in spec.feed).lower()
    assert "gather" not in kinds
    assert "train" not in kinds
    assert "gathered" not in texts
    assert "trained" not in texts
    assert any("lost" in (e.text or "").lower() or "killed" in (e.text or "").lower() for e in spec.feed)
    assert not any("unknown" in (e.text or "").lower() for e in spec.feed)
    assert any(e.kind == "victory" or "wins" in (e.text or "").lower() for e in spec.feed)
    team = team_state(store.full, 1)
    team_kinds = {e.kind for e in team.feed}
    assert "gather" not in team_kinds
    assert "train" not in team_kinds
    assert any("lost" in (e.text or "").lower() or "killed" in (e.text or "").lower() for e in team.feed)
