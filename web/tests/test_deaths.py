from dataclasses import FrozenInstanceError
from itertools import permutations

import pytest

from web.deaths import (
    DeathBook,
    DeathCounts,
    DeathEvent,
    HOLD_SNAPS,
    book_from_json,
    book_to_json,
    build_kill_ledger,
    counts_of,
    fix_soldier_plural,
    is_kill_credit_line,
    kill_log_counts,
    kills_from_counts,
    kills_from_events,
    match_id_of,
    merge_kills,
    new_sim,
    overlay_stats,
    project_kill_ledger,
    rewrite_unknown_kill,
    sim_t,
    with_snapshot,
)
from web.filter import spectator_state, team_state
from web.store import Store


def _unit(i: int, x: float, z: float, hp: float = 1.0) -> dict:
    return {"id": i, "kind": "swordsman", "cls": ["infantry"], "x": x, "z": z, "hp": hp}


def _st(killed: int = 0, lost: int = 0, pct: int = 12) -> dict:
    return {"enemyUnitsKilled": killed, "unitsLost": lost, "percentMapControlled": pct}


def _team(player: int, slug: str, name: str, units: list, **extra) -> dict:
    row = {
        "player": player,
        "team": slug,
        "name": name,
        "civ": slug,
        "color": "#D9561F" if slug == "sparta" else "#3D8A3E",
        "res": {"food": 10, "wood": 10, "stone": 0, "metal": 0},
        "pop": len(units),
        "popLimit": 50,
        "phase": "village",
        "units": units,
        "buildings": [{"id": 900 + player, "kind": "civic_centre", "x": 10, "z": 10, "hp": 1}],
        "stats": {"enemyUnitsKilled": 0, "unitsLost": 0, "percentMapControlled": 12},
        "state": extra.get("state", "active"),
    }
    row.update(extra)
    row["pop"] = extra.get("pop", len(units))
    return row


def _snap(teams: list, *, t: float = 1, feed=None, kills=None, match: str = "A", step: float | None = None) -> dict:
    return {
        "match": match,
        "t": t,
        "step": int(step if step is not None else t),
        "status": "running",
        "teams": teams,
        "feed": feed or [],
        "kills": kills or [],
        "map": {"size": 320, "name": "valley", "scenery": []},
    }


def test_death_book_is_frozen():
    book = DeathBook()
    with pytest.raises(FrozenInstanceError):
        book.match = "B"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        DeathCounts(1, 2).killed = 3  # type: ignore[misc]


def test_first_snapshot_is_not_a_death():
    teams = [
        _team(1, "sparta", "Sparta", [_unit(1, 10, 10), _unit(2, 12, 10)]),
        _team(2, "gaul", "Gaul", [_unit(10, 80, 80)]),
    ]
    book = with_snapshot(DeathBook(), teams, "A")
    assert book.counts == ()
    assert len(book.living) == 3


def test_vanished_units_are_lost_without_engine_kill_delta():
    """H3: 2 teams, engine stats stay 0 — vanished units are lost, not kills."""
    sparta_u = [_unit(i, 10 + i, 10) for i in range(1, 6)]
    gaul_u = [_unit(100 + i, 80, 80) for i in range(15)]
    start = [
        _team(1, "sparta", "Sparta", sparta_u, stats=_st()),
        _team(2, "gaul", "Gaul", gaul_u, stats=_st()),
    ]
    book = with_snapshot(DeathBook(), start, "A", t=1)
    end = [
        _team(1, "sparta", "Sparta", [], pop=0, state="defeated", stats=_st()),
        _team(2, "gaul", "Gaul", gaul_u, state="won", stats=_st()),
    ]
    book = with_snapshot(book, end, "A", t=1.2)
    assert counts_of(book, 1).lost == 0
    assert book.pending
    book = with_snapshot(book, end, "A", t=1.4)
    sp = counts_of(book, 1)
    ga = counts_of(book, 2)
    assert sp.lost == 5
    assert sp.killed == 0
    assert ga.killed == 0
    assert ga.lost == 0
    assert all(ev.killer is None for ev in book.last_events)
    lines = kills_from_events(book.last_events, end, 1.4)
    assert lines
    assert all("lost" in k["text"].lower() for k in lines)
    assert not any("killed" in k["text"].lower() for k in lines)
    assert not any("unknown" in k["text"].lower() for k in lines)


def test_hp_zero_counts_once_then_vanish_does_not_double():
    a = [_team(1, "sparta", "Sparta", [_unit(1, 4, 4)]), _team(2, "gaul", "Gaul", [_unit(9, 9, 9)])]
    book = with_snapshot(DeathBook(), a, "A")
    b = [_team(1, "sparta", "Sparta", [_unit(1, 4, 4, hp=0)]), _team(2, "gaul", "Gaul", [_unit(9, 9, 9)])]
    book = with_snapshot(book, b, "A")
    c = [_team(1, "sparta", "Sparta", []), _team(2, "gaul", "Gaul", [_unit(9, 9, 9)])]
    book = with_snapshot(book, c, "A")
    sp = counts_of(book, 1)
    ga = counts_of(book, 2)
    assert sp.lost == 1
    assert ga.killed == 0
    assert all(ev.killer is None for ev in book.last_events)


def test_new_match_resets_the_book():
    start = [_team(1, "sparta", "Sparta", [_unit(1, 1, 1)]), _team(2, "gaul", "Gaul", [_unit(2, 8, 8)])]
    book = with_snapshot(DeathBook(), start, "A", t=10)
    book = with_snapshot(book, [_team(1, "sparta", "Sparta", []), _team(2, "gaul", "Gaul", [_unit(2, 8, 8)])], "A", t=40)
    counts_lost = next(c.lost for p, c in book.counts if p == 1)
    assert counts_lost == 1
    book = with_snapshot(book, start, "B", t=1)
    assert book.match == "B"
    assert book.counts == ()
    assert book.dead_ids == frozenset()


def test_time_rewind_resets_the_book():
    """Same match id, sim clock jumped backward → new game, drop the old tally."""
    start = [_team(1, "sparta", "Sparta", [_unit(1, 1, 1)]), _team(2, "gaul", "Gaul", [_unit(2, 8, 8)])]
    book = with_snapshot(DeathBook(), start, "A", t=10)
    book = with_snapshot(book, [_team(1, "sparta", "Sparta", []), _team(2, "gaul", "Gaul", [_unit(2, 8, 8)])], "A", t=612)
    assert next(c.lost for p, c in book.counts if p == 1) == 1
    assert new_sim(book.match, book.t, "A", 229)
    book = with_snapshot(book, start, "A", t=229)
    assert book.counts == ()
    assert book.dead_ids == frozenset()
    assert book.t == 229
    assert not new_sim(book.match, book.t, "A", 230)


def test_overlay_keeps_runner_stats_if_higher():
    teams = [
        _team(1, "sparta", "Sparta", [_unit(1, 1, 1)], stats={"enemyUnitsKilled": 11, "unitsLost": 3, "percentMapControlled": 1}),
        _team(2, "gaul", "Gaul", [_unit(2, 9, 9)]),
    ]
    out = overlay_stats(teams, DeathBook())
    assert out[0]["stats"]["enemyUnitsKilled"] == 11
    assert out[0]["stats"]["unitsLost"] == 3


def test_gaul_win_standings_count_real_deaths(settings):
    """Mason: Gaul 15 inf, Sparta pop 0, Gaul wins, standings must not stay 0/0."""
    gaul_u = [_unit(200 + i, 90, 40 + i) for i in range(15)]
    sparta_u = [_unit(10 + i, 20, 20 + i) for i in range(8)]
    store = Store(settings)
    zero = {"enemyUnitsKilled": 0, "unitsLost": 0, "percentMapControlled": 0}
    store.apply_snap(
        _snap(
            [
                _team(1, "sparta", "Sparta", sparta_u, pop=8, stats=zero),
                _team(2, "gaul", "Gaul", gaul_u, pop=15, stats=zero),
            ],
            t=10,
        )
    )
    store.apply_snap(
        _snap(
            [
                _team(1, "sparta", "Sparta", [], pop=0, state="defeated", stats=_st(lost=8)),
                _team(2, "gaul", "Gaul", gaul_u, pop=15, state="won", stats=_st(killed=8)),
            ],
            t=40,
            feed=[{"t": 40, "kind": "victory", "text": "Gaul wins", "player": 2, "team": "gaul"}],
        )
    )
    spec = spectator_state(store.full)
    gaul = next(s for s in spec.standings if s.team == "gaul")
    sparta = next(s for s in spec.standings if s.team == "sparta")
    assert gaul.enemyUnitsKilled == 8
    assert gaul.unitsLost == 0
    assert gaul.pop == 15
    assert gaul.state == "won"
    assert gaul.percentMapControlled > 0
    assert sparta.unitsLost == 8
    assert sparta.enemyUnitsKilled == 0
    assert all(s.team != "unattributed" for s in spec.standings)
    assert sparta.pop == 0
    assert "Gaul wins" in [e.text for e in spec.feed]
    assert spec.kills
    assert any("Gaul killed" in (k.text or "") and "Sparta" in (k.text or "") for k in spec.kills)
    assert not any((k.text or "").lower().endswith("lost") for k in spec.kills)
    assert not any("unknown" in (k.text or "").lower() for k in spec.kills)
    assert spec.status == "ended"
    assert store.full["status"] == "ended"
    assert any("Gaul killed" in (e.text or "") for e in spec.feed)


def test_kills_from_counts_fill_feed_when_log_empty():
    teams = [
        _team(1, "sparta", "Sparta", []),
        _team(2, "gaul", "Gaul", [_unit(10, 80, 80)]),
    ]
    book = DeathBook(match="A", counts=((2, DeathCounts(killed=29, lost=16)), (1, DeathCounts(killed=0, lost=29))))
    lines = kills_from_counts(book, teams, 90)
    assert any("29" in k["text"] and "Gaul" in k["text"] for k in lines)


def test_kill_log_is_lower_bound_when_we_missed_the_units(settings):
    store = Store(settings)
    gaul_u = [_unit(200 + i, 90, 40) for i in range(15)]
    store.apply_snap(
        _snap(
            [
                _team(1, "sparta", "Sparta", [], pop=0, state="defeated"),
                _team(2, "gaul", "Gaul", gaul_u, pop=15, state="won"),
            ],
            kills=[{"t": 1, "killer": "gaul", "victim": "sparta", "text": "Gaul killed 8 Sparta soldier(s)"}],
            feed=[{"t": 40, "kind": "victory", "text": "Gaul wins", "player": 2, "team": "gaul"}],
        )
    )
    spec = spectator_state(store.full)
    gaul = next(s for s in spec.standings if s.team == "gaul")
    sparta = next(s for s in spec.standings if s.team == "sparta")
    assert gaul.enemyUnitsKilled == 8
    assert sparta.unitsLost == 8


def test_death_book_roundtrip_json():
    book = DeathBook(match="A", counts=((1, DeathCounts(0, 3)),), dead_ids=frozenset({9, 10}))
    again = book_from_json(book_to_json(book))
    assert again.match == "A"
    assert counts_of(again, 1) == DeathCounts(0, 3)
    assert again.dead_ids == frozenset({9, 10})


def test_kills_and_counts_persist_across_store_reload(settings):
    """Page reload / process restart keeps killed, lost, and ticker lines."""
    gaul_u = [_unit(200 + i, 90, 40 + i) for i in range(15)]
    sparta_u = [_unit(10 + i, 20, 20 + i) for i in range(8)]
    zero = {"enemyUnitsKilled": 0, "unitsLost": 0, "percentMapControlled": 0}
    first = Store(settings)
    first.apply_snap(
        _snap(
            [
                _team(1, "sparta", "Sparta", sparta_u, pop=8, stats=zero),
                _team(2, "gaul", "Gaul", gaul_u, pop=15, stats=zero),
            ],
            t=10,
        )
    )
    end = _snap(
        [
            _team(1, "sparta", "Sparta", [], pop=0, state="defeated", stats=_st(lost=8)),
            _team(2, "gaul", "Gaul", gaul_u, pop=15, state="won", stats=_st(killed=8)),
        ],
        t=40,
        feed=[{"t": 40, "kind": "victory", "text": "Gaul wins", "player": 2, "team": "gaul"}],
    )
    first.apply_snap(end)
    assert first.deaths_path.exists()

    fresh = Store(settings)
    fresh.apply_snap(end)
    spec = spectator_state(fresh.full)
    gaul = next(s for s in spec.standings if s.team == "gaul")
    sparta = next(s for s in spec.standings if s.team == "sparta")
    assert gaul.enemyUnitsKilled == 8
    assert sparta.unitsLost == 8
    assert spec.kills
    assert any("Gaul killed" in (k.text or "") and "Sparta" in (k.text or "") for k in spec.kills)


def test_store_rewind_drops_previous_match_tally(settings):
    """Live restart: same match id, t went 10:12 → 3:49, standings must not keep 30/29."""
    zero = {"enemyUnitsKilled": 0, "unitsLost": 0, "percentMapControlled": 0}
    gaul_u = [_unit(200 + i, 90, 40 + i) for i in range(15)]
    sparta_u = [_unit(10 + i, 20, 20 + i) for i in range(8)]
    store = Store(settings)
    store.apply_snap(
        _snap(
            [
                _team(1, "sparta", "Sparta", sparta_u, pop=8, stats=zero),
                _team(2, "gaul", "Gaul", gaul_u, pop=15, stats=zero),
            ],
            t=100,
        )
    )
    store.apply_snap(
        _snap(
            [
                _team(1, "sparta", "Sparta", [], pop=0, state="defeated", stats=_st(lost=8)),
                _team(2, "gaul", "Gaul", gaul_u, pop=15, state="won", stats=_st(killed=8)),
            ],
            t=612,
            feed=[{"t": 612, "kind": "victory", "text": "Gaul wins", "player": 2, "team": "gaul"}],
        )
    )
    spec = spectator_state(store.full)
    assert next(s for s in spec.standings if s.team == "gaul").enemyUnitsKilled == 8
    assert next(s for s in spec.standings if s.team == "sparta").unitsLost == 8
    store.apply_snap(
        _snap(
            [
                _team(1, "sparta", "Sparta", [_unit(1, 20, 20)], pop=1, stats=zero),
                _team(2, "gaul", "Gaul", [_unit(2, 90, 40)], pop=1, stats=zero),
            ],
            t=229,
        )
    )
    spec = spectator_state(store.full)
    assert next(s for s in spec.standings if s.team == "gaul").enemyUnitsKilled == 0
    assert next(s for s in spec.standings if s.team == "sparta").unitsLost == 0
    assert not spec.kills
    fresh = Store(settings)
    fresh.apply_snap(
        _snap(
            [
                _team(1, "sparta", "Sparta", [_unit(1, 20, 20)], pop=1, stats=zero),
                _team(2, "gaul", "Gaul", [_unit(2, 90, 40)], pop=1, stats=zero),
            ],
            t=230,
        )
    )
    spec = spectator_state(fresh.full)
    assert next(s for s in spec.standings if s.team == "gaul").enemyUnitsKilled == 0


def test_missing_t_is_not_a_rewind():
    assert not new_sim("A", 687, "A", 0)
    assert not new_sim("A", 687, "A", None)
    assert new_sim("A", 687, "A", 0, step=0, book_step=3435)
    assert not new_sim("A", 687, "A", 0, step=3500, book_step=3435)
    assert new_sim("A", 612, "A", 229)
    assert new_sim("A", 10, "B", 1)
    assert match_id_of({"match": "A"}) == ""
    assert match_id_of({"match_id": "run-9", "match": "A"}) == "run-9"
    assert match_id_of({"match_id": "3f9a1c7d2b"}) == "3f9a1c7d2b"
    assert new_sim("deadbeef", 174, "A", 500, from_disk=True)
    assert not new_sim("deadbeef", 40, "A", 40, from_disk=True)
    assert not new_sim("A", 174, "A", 500)


def test_clock_uses_sim_t_not_zero():
    """Live bug: spectator clock 0:00 while feed said 11:26."""
    assert sim_t({"t": 687}) == 687
    assert sim_t({"t": 0, "step": 3435}) == pytest.approx(687.0)
    assert sim_t({"t": 0, "feed": [{"t": 686, "kind": "kill", "text": "Gaul killed 1 Sparta soldier(s)"}]}) == 686
    assert sim_t({"t": 0, "kills": [{"t": 686, "text": "Gaul killed 1 Sparta soldier(s)"}]}) == 686
    assert sim_t({"t": 687, "feed": [{"t": 686, "kind": "kill", "text": "x"}]}) == 687


def test_zero_t_snap_keeps_clock_and_tally(settings):
    """A snap that omits t must not wipe the clock or treat the match as a restart."""
    zero = {"enemyUnitsKilled": 0, "unitsLost": 0, "percentMapControlled": 0}
    store = Store(settings)
    store.apply_snap(
        _snap(
            [
                _team(1, "sparta", "Sparta", [_unit(1, 20, 20)], pop=1, stats=zero),
                _team(2, "gaul", "Gaul", [_unit(2, 90, 40), _unit(3, 91, 40)], pop=2, stats=zero),
            ],
            t=680,
        )
    )
    store.apply_snap(
        _snap(
            [
                _team(1, "sparta", "Sparta", [_unit(1, 20, 20)], pop=1, stats=zero),
                _team(2, "gaul", "Gaul", [_unit(2, 90, 40)], pop=1, stats=zero),
            ],
            t=687,
            kills=[{"t": 686, "killer": "sparta", "victim": "gaul", "text": "Sparta killed 1 Gaul soldier(s)"}],
        )
    )
    blank = _snap(
        [
            _team(1, "sparta", "Sparta", [_unit(1, 20, 20)], pop=1, stats=zero),
            _team(2, "gaul", "Gaul", [_unit(2, 90, 40)], pop=1, stats=zero),
        ],
        t=0,
        step=3435,
        kills=[{"t": 686, "killer": "sparta", "victim": "gaul", "text": "Sparta killed 1 Gaul soldier(s)"}],
        feed=[{"t": 686, "kind": "kill", "text": "Sparta killed 1 Gaul soldier(s)", "player": 1, "team": "sparta"}],
    )
    blank["t"] = 0
    store.apply_snap(blank)
    spec = spectator_state(store.full)
    assert spec.t == pytest.approx(687.0)
    assert next(s for s in spec.standings if s.team == "sparta").enemyUnitsKilled >= 1
    store.apply_event({"type": "event", "kind": "gather", "t": 0, "text": "Sparta gathered 40 food", "team": "sparta", "player": 1})
    spec = spectator_state(store.full)
    assert spec.t == pytest.approx(687.0)


def test_spectator_clock_matches_feed_when_snap_omits_t(settings):
    store = Store(settings)
    snap = _snap(
        [
            _team(1, "sparta", "Sparta", [_unit(1, 20, 20)], pop=1),
            _team(2, "gaul", "Gaul", [_unit(2, 90, 40)], pop=1),
        ],
        t=0,
        feed=[{"t": 686, "kind": "kill", "text": "Gaul killed 1 Sparta soldier(s)", "player": 2, "team": "gaul"}],
        kills=[{"t": 686, "killer": "gaul", "victim": "sparta", "text": "Gaul killed 1 Sparta soldier(s)"}],
    )
    snap["t"] = 0
    store.apply_snap(snap)
    spec = spectator_state(store.full)
    assert spec.t == 686
    assert spec.feed
    assert spec.feed[0].t == 686


def test_forward_clock_after_disk_load_drops_old_kills(settings):
    """Persisted match A at t=174 must not leak into a new match at t=500."""
    zero = {"enemyUnitsKilled": 0, "unitsLost": 0, "percentMapControlled": 0}
    gaul_u = [_unit(200 + i, 90, 40 + i) for i in range(15)]
    sparta_u = [_unit(10 + i, 20, 20 + i) for i in range(8)]
    first = Store(settings)
    first.apply_snap(
        _snap(
            [
                _team(1, "sparta", "Sparta", sparta_u, pop=8, stats=zero),
                _team(2, "gaul", "Gaul", gaul_u, pop=15, stats=zero),
            ],
            t=10,
        )
    )
    first.apply_snap(
        _snap(
            [
                _team(1, "sparta", "Sparta", [], pop=0, state="defeated", stats=zero),
                _team(2, "gaul", "Gaul", gaul_u, pop=15, state="won", stats=zero),
            ],
            t=174,
            kills=[{"t": 170, "killer": "gaul", "victim": "sparta", "text": "Gaul killed 8 Sparta soldiers"}],
        )
    )
    assert first.deaths_path.exists()
    assert any("Gaul killed" in (k.get("text") or "") for k in first._persisted_kills)

    fresh = Store(settings)
    fresh.apply_snap(
        _snap(
            [
                _team(1, "sparta", "Sparta", [_unit(1, 20, 20)], pop=1, stats=zero),
                _team(2, "gaul", "Gaul", [_unit(2, 90, 40)], pop=1, stats=zero),
            ],
            t=500,
            kills=[],
        )
    )
    spec = spectator_state(fresh.full)
    assert not spec.kills
    assert next(s for s in spec.standings if s.team == "sparta").unitsLost == 0
    assert next(s for s in spec.standings if s.team == "gaul").enemyUnitsKilled == 0
    assert not any("Gaul killed 8" in (k.text or "") for k in spec.kills)


def test_runner_kill_is_not_duplicated_as_unknown(settings):
    """Engine named the killer; vanished units must not add a second unknown line."""
    zero = {"enemyUnitsKilled": 0, "unitsLost": 0, "percentMapControlled": 0}
    store = Store(settings)
    store.apply_snap(
        _snap(
            [
                _team(1, "sparta", "Sparta", [_unit(1, 10, 10)], pop=1, stats=zero),
                _team(2, "gaul", "Gaul", [_unit(10, 80, 80)], pop=1, stats=zero),
            ],
            t=1,
        )
    )
    store.apply_snap(
        _snap(
            [
                _team(1, "sparta", "Sparta", [], pop=0, stats=zero),
                _team(2, "gaul", "Gaul", [_unit(10, 80, 80)], pop=1, stats=zero),
            ],
            t=2,
            kills=[{"t": 2, "killer": "gaul", "victim": "sparta", "text": "Gaul killed 1 Sparta soldier"}],
        )
    )
    spec = spectator_state(store.full)
    texts = [k.text for k in spec.kills]
    assert texts.count("Gaul killed 1 Sparta soldier") == 1
    assert not any("unknown" in (t or "").lower() for t in texts)
    ev_kills = [e.text for e in spec.feed if "killed" in (e.text or "").lower()]
    assert ev_kills.count("Gaul killed 1 Sparta soldier") == 1
    assert not any("lost" in (t or "").lower() for t in texts)


def test_step_zero_without_clock_drops_old_kills(settings):
    """Runner restart: same match id, step 0, no t — previous kills must not stick."""
    zero = {"enemyUnitsKilled": 0, "unitsLost": 0, "percentMapControlled": 0}
    store = Store(settings)
    store.apply_snap(
        _snap(
            [
                _team(1, "sparta", "Sparta", [_unit(1, 10, 10)], pop=1, stats=zero),
                _team(2, "gaul", "Gaul", [_unit(10, 80, 80)], pop=1, stats=zero),
            ],
            t=100,
            step=100,
            kills=[{"t": 90, "killer": "sparta", "victim": "gaul", "text": "T1 killed 1 T2 soldier"}],
        )
    )
    assert any("T1 killed" in (k.text or "") for k in spectator_state(store.full).kills)
    store.apply_snap(
        _snap(
            [
                _team(1, "sparta", "Sparta", [_unit(1, 10, 10)], pop=1, stats=zero),
                _team(2, "gaul", "Gaul", [_unit(10, 80, 80)], pop=1, stats=zero),
            ],
            t=0,
            step=0,
            kills=[],
        )
    )
    spec = spectator_state(store.full)
    assert not spec.kills
    assert next(s for s in spec.standings if s.team == "sparta").enemyUnitsKilled == 0


def test_held_vanished_units_merge_with_runner_kill(settings):
    """Hold disappearances until the runner kill line arrives; never say unknown killed."""
    zero = {"enemyUnitsKilled": 0, "unitsLost": 0, "percentMapControlled": 0}
    t2 = [_unit(20 + i, 40, 40 + i) for i in range(3)]
    t1 = [_unit(1, 10, 10)]
    store = Store(settings)
    store.apply_snap(
        _snap(
            [
                _team(1, "alpha", "Alpha", t1, pop=1, stats=zero),
                _team(2, "beta", "Beta", t2, pop=3, stats=zero),
            ],
            t=10,
        )
    )
    store.apply_snap(
        _snap(
            [
                _team(1, "alpha", "Alpha", t1, pop=1, stats=zero),
                _team(2, "beta", "Beta", t2[:1], pop=1, stats=zero),
            ],
            t=10.4,
            kills=[],
        )
    )
    mid = spectator_state(store.full)
    assert not any("unknown" in (k.text or "").lower() for k in mid.kills)
    assert store.deaths.pending
    store.apply_snap(
        _snap(
            [
                _team(1, "alpha", "Alpha", t1, pop=1, stats=zero),
                _team(2, "beta", "Beta", t2[:1], pop=1, stats=zero),
            ],
            t=10.8,
            kills=[{"t": 10.7, "killer": "alpha", "victim": "beta", "text": "Alpha killed 2 Beta soldiers"}],
        )
    )
    spec = spectator_state(store.full)
    texts = [k.text for k in spec.kills]
    assert "Alpha killed 2 Beta soldiers" in texts
    assert not any("unknown" in t.lower() for t in texts)
    assert not any(t.lower().endswith("lost") for t in texts)
    beta = next(s for s in spec.standings if s.team == "beta")
    alpha = next(s for s in spec.standings if s.team == "alpha")
    assert beta.unitsLost == 2
    assert alpha.enemyUnitsKilled == 2
    assert HOLD_SNAPS >= 1


def test_kills_from_events_never_says_unknown():
    from web.deaths import DeathEvent

    lines = kills_from_events(
        (DeathEvent(victim=1, killer=99),),
        [_team(1, "sparta", "Sparta", []), _team(2, "gaul", "Gaul", [])],
        1,
    )
    assert lines
    assert all("lost" in k["text"].lower() for k in lines)
    assert not any("unknown" in k["text"].lower() for k in lines)


def test_rewrite_unknown_killed_text():
    assert rewrite_unknown_kill("unknown killed 1 Gaul soldier") == "1 Gaul soldier lost"
    assert rewrite_unknown_kill("Unknown killed 2 Sparta soldiers") == "2 Sparta soldiers lost"
    assert rewrite_unknown_kill("unknown killed 1 beta soldier") == "1 Beta soldier lost"
    assert "unknown" not in fix_soldier_plural("unknown killed 1 Sparta soldier(s)").lower()
    assert rewrite_unknown_kill("Gaul killed 1 Sparta soldier") == "Gaul killed 1 Sparta soldier"


def test_omitted_clock_keeps_kills(settings):
    """A snapshot with neither t nor step is unknown time, not a restart."""
    zero = {"enemyUnitsKilled": 0, "unitsLost": 0, "percentMapControlled": 0}
    store = Store(settings)
    live = [
        _team(1, "sparta", "Sparta", [_unit(1, 10, 10)], pop=1, stats=zero),
        _team(2, "gaul", "Gaul", [_unit(10, 80, 80)], pop=1, stats=zero),
    ]
    store.apply_snap(
        _snap(
            live,
            t=100,
            step=100,
            kills=[{"t": 90, "killer": "sparta", "victim": "gaul", "text": "Sparta killed 1 Gaul soldier"}],
        )
    )
    assert next(s for s in spectator_state(store.full).standings if s.team == "sparta").enemyUnitsKilled >= 1
    blank = _snap(live, t=0, step=0, kills=[])
    del blank["t"]
    del blank["step"]
    store.apply_snap(blank)
    spec = spectator_state(store.full)
    assert next(s for s in spec.standings if s.team == "sparta").enemyUnitsKilled >= 1
    assert any("Sparta killed" in (k.text or "") for k in spec.kills)


def test_three_team_unattributed_killer(settings):
    """More than two teams: do not guess a killer; standings still reconcile."""
    zero = {"enemyUnitsKilled": 0, "unitsLost": 0, "percentMapControlled": 0}
    store = Store(settings)
    gaul = _team(2, "gaul", "Gaul", [_unit(10, 80, 80)], pop=1, stats=zero)
    rome = _team(3, "rome", "Rome", [_unit(20, 40, 40)], pop=1, stats=zero)
    store.apply_snap(
        _snap(
            [
                _team(1, "sparta", "Sparta", [_unit(1, 10, 10)], pop=1, stats=zero),
                gaul,
                rome,
            ],
            t=10,
        )
    )
    store.apply_snap(
        _snap(
            [
                _team(1, "sparta", "Sparta", [], pop=0, stats=zero),
                gaul,
                rome,
            ],
            t=12,
        )
    )
    spec = spectator_state(store.full)
    assert next(s for s in spec.standings if s.team == "sparta").unitsLost == 1
    assert next(s for s in spec.standings if s.team == "gaul").enemyUnitsKilled == 0
    assert next(s for s in spec.standings if s.team == "rome").enemyUnitsKilled == 0
    assert all(s.team != "unattributed" and s.name != "Unattributed" and s.player != -1 for s in spec.standings)
    assert any("lost" in (k.text or "").lower() for k in spec.kills)
    assert not any("unknown" in (k.text or "").lower() for k in spec.kills)


def test_apply_event_rewrites_unknown_killed(settings):
    zero = {"enemyUnitsKilled": 0, "unitsLost": 0, "percentMapControlled": 0}
    store = Store(settings)
    store.apply_snap(
        _snap(
            [
                _team(1, "sparta", "Sparta", [_unit(1, 10, 10)], pop=1, stats=zero),
                _team(2, "gaul", "Gaul", [_unit(10, 80, 80)], pop=1, stats=zero),
            ],
            t=10,
        )
    )
    store.apply_event(
        {
            "type": "event",
            "kind": "kill",
            "t": 11,
            "killer": "unknown",
            "victim": "Gaul",
            "text": "unknown killed 1 Gaul soldier",
            "player": 1,
            "team": "sparta",
        }
    )
    spec = spectator_state(store.full)
    texts = [k.text for k in spec.kills] + [e.text for e in spec.feed]
    assert any("lost" in (t or "").lower() for t in texts)
    assert not any("unknown" in (t or "").lower() for t in texts)


def test_late_runner_kill_replaces_loss_line(settings):
    """Named kill from the runner replaces the earlier 'N X soldiers lost' row."""
    zero = {"enemyUnitsKilled": 0, "unitsLost": 0, "percentMapControlled": 0}
    store = Store(settings)
    alpha = _team(1, "alpha", "Alpha", [_unit(1, 10, 10)], pop=1, stats=zero)
    gamma = _team(3, "gamma", "Gamma", [_unit(30, 90, 90)], pop=1, stats=zero)
    beta_live = [_unit(20 + i, 40, 40 + i) for i in range(3)]
    store.apply_snap(
        _snap(
            [alpha, _team(2, "beta", "Beta", beta_live, pop=3, stats=zero), gamma],
            t=10,
        )
    )
    store.apply_snap(
        _snap(
            [alpha, _team(2, "beta", "Beta", beta_live[:1], pop=1, stats=zero), gamma],
            t=12,
        )
    )
    mid = spectator_state(store.full)
    assert any("lost" in (k.text or "").lower() and "beta" in (k.text or "").lower() for k in mid.kills)
    store.apply_snap(
        _snap(
            [alpha, _team(2, "beta", "Beta", beta_live[:1], pop=1, stats=zero), gamma],
            t=31,
            kills=[{"t": 31, "killer": "gamma", "victim": "beta", "text": "Gamma killed 2 Beta soldiers"}],
        )
    )
    spec = spectator_state(store.full)
    texts = [k.text for k in spec.kills] + [e.text for e in spec.feed]
    assert "Gamma killed 2 Beta soldiers" in texts
    assert not any(t.lower().endswith("lost") and "beta" in t.lower() for t in texts)


def test_unknown_killer_uses_cased_team_name(settings):
    zero = {"enemyUnitsKilled": 0, "unitsLost": 0, "percentMapControlled": 0}
    store = Store(settings)
    store.apply_snap(
        _snap(
            [
                _team(1, "alpha", "Alpha", [_unit(1, 10, 10)], pop=1, stats=zero),
                _team(2, "beta", "Beta", [_unit(10, 80, 80)], pop=1, stats=zero),
            ],
            t=10,
        )
    )
    store.apply_event(
        {
            "type": "event",
            "kind": "kill",
            "t": 11,
            "killer": "unknown",
            "victim": "beta",
            "text": "unknown killed 1 beta soldier",
            "player": 1,
            "team": "alpha",
        }
    )
    spec = spectator_state(store.full)
    texts = [k.text for k in spec.kills] + [e.text for e in spec.feed]
    assert any("1 Beta soldier lost" in (t or "") for t in texts)
    assert not any("beta soldier" in (t or "") for t in texts)
    assert not any("unknown" in (t or "").lower() for t in texts)


def test_header_omits_minted_run_id(settings):
    from web.deaths import runner_run_id

    zero = {"enemyUnitsKilled": 0, "unitsLost": 0, "percentMapControlled": 0}
    store = Store(settings)
    store.apply_snap(
        _snap(
            [
                _team(1, "sparta", "Sparta", [_unit(1, 10, 10)], pop=1, stats=zero),
                _team(2, "gaul", "Gaul", [_unit(10, 80, 80)], pop=1, stats=zero),
            ],
            t=10,
            match="A",
        )
    )
    spec = spectator_state(store.full)
    assert spec.run_id == ""
    assert runner_run_id({"match": "A", "map": {"name": "Fake Valley"}}) == ""
    named = _snap(
        [
            _team(1, "sparta", "Sparta", [_unit(1, 10, 10)], pop=1, stats=zero),
            _team(2, "gaul", "Gaul", [_unit(10, 80, 80)], pop=1, stats=zero),
        ],
        t=11,
        match="A",
    )
    named["match_id"] = "run-9"
    store.apply_snap(named)
    spec = spectator_state(store.full)
    assert spec.run_id == "run-9"


def test_hold_window_unique_delta_names_killer(settings):
    """H2: 3 teams, gamma's kill stat rises by beta's loss count across the hold window."""
    zero = _st()
    store = Store(settings)
    alpha_u = [_unit(1, 10, 10), _unit(2, 11, 10), _unit(3, 12, 10)]
    beta_u = [_unit(20, 40, 40), _unit(21, 41, 40), _unit(22, 42, 40)]
    gamma_u = [_unit(30, 90, 90), _unit(31, 91, 90), _unit(32, 92, 90)]
    start = [
        _team(1, "alpha", "Alpha", alpha_u, pop=3, stats=zero),
        _team(2, "beta", "Beta", beta_u, pop=3, stats=zero),
        _team(3, "gamma", "Gamma", gamma_u, pop=3, stats=zero),
    ]
    store.apply_snap(_snap(start, t=10))
    later = [
        _team(1, "alpha", "Alpha", alpha_u, pop=3, stats=zero),
        _team(2, "beta", "Beta", beta_u[:1], pop=1, stats=_st(lost=2)),
        _team(3, "gamma", "Gamma", gamma_u, pop=3, stats=_st(killed=2)),
    ]
    store.apply_snap(_snap(later, t=11))
    store.apply_snap(_snap(later, t=13))
    store.apply_snap(_snap(later, t=20))
    store.apply_snap(_snap(later, t=40))
    spec = spectator_state(store.full)
    texts = [k.text for k in spec.kills] + [e.text for e in spec.feed]
    assert any("Gamma killed 2 Beta soldiers" in t for t in texts)
    assert not any(t.lower().endswith("lost") for t in texts)
    assert next(s for s in spec.standings if s.team == "gamma").enemyUnitsKilled == 2
    assert next(s for s in spec.standings if s.team == "beta").unitsLost == 2


def test_hex_match_id_change_resets_death_book(settings):
    """B6: a hex-looking match_id is still a new run; old kills must not carry over."""
    from web.deaths import runner_run_id

    zero = {"enemyUnitsKilled": 0, "unitsLost": 0, "percentMapControlled": 0}
    teams = [
        _team(1, "sparta", "Sparta", [_unit(1, 10, 10)], pop=1, stats=zero),
        _team(2, "gaul", "Gaul", [_unit(10, 80, 80)], pop=1, stats=zero),
    ]
    store = Store(settings)
    first = _snap(teams, t=100)
    first["match_id"] = "3f9a1c7d2b"
    first["kills"] = [{"t": 90, "killer": "gaul", "victim": "sparta", "text": "Gaul killed 1 Sparta soldier"}]
    store.apply_snap(first)
    assert any("Gaul killed 1 Sparta" in (k.get("text") or "") for k in store.full["kills"])
    second = _snap(teams, t=120, kills=[])
    second["match_id"] = "9b8e7d6c5a"
    store.apply_snap(second)
    texts = [k.get("text") or "" for k in store.full.get("kills") or []]
    assert not any("Gaul killed 1 Sparta" in t for t in texts)
    assert runner_run_id(second) == ""
    spec = spectator_state(store.full)
    assert spec.run_id == ""


def test_stat_delta_names_killer_among_three_teams(settings):
    """When only one rival's enemyUnitsKilled rises with the loss, name that killer."""
    zero = {"enemyUnitsKilled": 0, "unitsLost": 0, "percentMapControlled": 0}
    store = Store(settings)
    sparta = [_unit(1, 10, 10)]
    gaul = [_unit(10, 80, 80)]
    rome = [_unit(20, 40, 40)]
    store.apply_snap(
        _snap(
            [
                _team(1, "sparta", "Sparta", sparta, pop=1, stats=zero),
                _team(2, "gaul", "Gaul", gaul, pop=1, stats=zero),
                _team(3, "rome", "Rome", rome, pop=1, stats=zero),
            ],
            t=10,
        )
    )
    store.apply_snap(
        _snap(
            [
                _team(1, "sparta", "Sparta", [], pop=0, stats={"enemyUnitsKilled": 0, "unitsLost": 1, "percentMapControlled": 0}),
                _team(2, "gaul", "Gaul", gaul, pop=1, stats={"enemyUnitsKilled": 1, "unitsLost": 0, "percentMapControlled": 0}),
                _team(3, "rome", "Rome", rome, pop=1, stats=zero),
            ],
            t=12,
        )
    )
    spec = spectator_state(store.full)
    texts = [k.text for k in spec.kills] + [e.text for e in spec.feed]
    assert any("Gaul killed 1 Sparta soldier" in t for t in texts)
    assert not any(t.lower().endswith("lost") for t in texts)
    events = [e.get("text") or "" for e in store.full.get("events") or [] if (e.get("kind") == "kill")]
    assert any("Gaul killed 1 Sparta soldier" in t for t in events)
    team = team_state(store.full, 1)
    assert any("Gaul killed 1 Sparta soldier" in (k.text or "") for k in team.kills)
    assert any("Gaul killed 1 Sparta soldier" in (e.get("text") or "") for e in team.events if e.get("kind") == "kill")
    rome_view = team_state(store.full, 3)
    assert not any("Sparta" in (k.text or "") for k in rome_view.kills)


def test_two_team_feed_and_logs_name_the_killer(settings):
    """2 living teams: killfeed, events, and team logs use the CoD named-kill row."""
    zero = {"enemyUnitsKilled": 0, "unitsLost": 0, "percentMapControlled": 0}
    store = Store(settings)
    gaul_u = [_unit(10, 80, 80)]
    store.apply_snap(
        _snap(
            [
                _team(1, "sparta", "Sparta", [_unit(1, 10, 10)], pop=1, stats=zero),
                _team(2, "gaul", "Gaul", gaul_u, pop=1, stats=zero),
            ],
            t=740,
        )
    )
    store.apply_snap(
        _snap(
            [
                _team(1, "sparta", "Sparta", [], pop=0, stats={"enemyUnitsKilled": 0, "unitsLost": 1, "percentMapControlled": 0}),
                _team(2, "gaul", "Gaul", gaul_u, pop=1, stats={"enemyUnitsKilled": 1, "unitsLost": 0, "percentMapControlled": 0}),
            ],
            t=745,
        )
    )
    spec = spectator_state(store.full)
    texts = [k.text for k in spec.kills]
    assert any("Gaul killed 1 Sparta soldier" in t for t in texts)
    assert not any(t.lower().endswith("lost") for t in texts)
    gaul = team_state(store.full, 2)
    sparta = team_state(store.full, 1)
    for view in (gaul, sparta):
        assert any("Gaul killed 1 Sparta soldier" in (k.text or "") for k in view.kills)
        assert any("Gaul killed 1 Sparta soldier" in (e.get("text") or "") for e in view.events if e.get("kind") == "kill")
        assert any("Gaul killed 1 Sparta soldier" in (e.text or "") for e in view.feed)


def test_merge_kills_keeps_later_named_kills_of_the_same_victim():
    """First blood for a victim must not swallow later named kills of that team."""
    teams = [
        _team(1, "sparta", "Sparta", [_unit(1, 10, 10)]),
        _team(2, "gaul", "Gaul", [_unit(10, 80, 80)]),
    ]
    first = [{"t": 1.0, "killer": "gaul", "victim": "sparta", "text": "Gaul killed 1 Sparta soldier"}]
    later = (DeathEvent(victim=1, killer=2), DeathEvent(victim=1, killer=2), DeathEvent(victim=1, killer=2))
    out = merge_kills(first, later, teams, 5.0)
    logged = kill_log_counts(teams, out, None)
    assert logged[2].killed == 4
    assert logged[1].lost == 4
    texts = [k["text"] for k in out]
    assert any("Gaul killed 1 Sparta soldier" in t for t in texts)
    assert any("Gaul killed 3 Sparta soldiers" in t for t in texts)


def test_multi_snapshot_fight_feed_units_equal_engine(settings):
    """Each engine kill delta becomes a feed/event row; summed N matches standings."""
    store = Store(settings)
    gaul_u = [_unit(200 + i, 90, 40 + i) for i in range(20)]
    sparta_u = [_unit(10 + i, 20, 20 + i) for i in range(16)]
    store.apply_snap(
        _snap(
            [
                _team(1, "sparta", "Sparta", sparta_u, pop=16, stats=_st()),
                _team(2, "gaul", "Gaul", gaul_u, pop=20, stats=_st()),
            ],
            t=10,
        )
    )
    rounds = 8
    for i in range(rounds):
        sparta_u = sparta_u[2:]
        gaul_u = gaul_u[1:]
        gk, sk = 2 * (i + 1), 1 * (i + 1)
        store.apply_snap(
            _snap(
                [
                    _team(1, "sparta", "Sparta", sparta_u, pop=len(sparta_u), stats=_st(killed=sk, lost=gk)),
                    _team(2, "gaul", "Gaul", gaul_u, pop=len(gaul_u), stats=_st(killed=gk, lost=sk)),
                ],
                t=12.0 + 2 * i,
            )
        )
    spec = spectator_state(store.full)
    teams = store.full["teams"]
    logged = kill_log_counts(teams, [k.model_dump() if hasattr(k, "model_dump") else dict(k) for k in spec.kills], None)
    assert logged[2].killed == 16
    assert logged[1].killed == 8
    assert next(s for s in spec.standings if s.team == "gaul").enemyUnitsKilled == 16
    assert next(s for s in spec.standings if s.team == "sparta").enemyUnitsKilled == 8
    kill_events = [e for e in spec.events if (e.kind if hasattr(e, "kind") else e.get("kind")) == "kill"]
    ev_logged = kill_log_counts(
        teams,
        [
            {
                "text": e.text if hasattr(e, "text") else e.get("text"),
                "killer": (e.team if hasattr(e, "team") else e.get("team") or e.get("killer")),
                "victim": (getattr(e, "victim", None) or (e.get("data") or {}).get("victim") if isinstance(e, dict) else (dict(getattr(e, "data", ())) or {}).get("victim")),
            }
            for e in kill_events
        ],
        None,
    )
    assert ev_logged[2].killed == 16
    assert ev_logged[1].killed == 8
    feed_logged = kill_log_counts(
        teams,
        None,
        [e.model_dump() if hasattr(e, "model_dump") else dict(e) for e in spec.feed],
    )
    assert feed_logged[2].killed == 16
    assert feed_logged[1].killed == 8
    assert len([k for k in spec.kills if "killed" in (k.text or "").lower()]) >= rounds
    sparta = team_state(store.full, 1)
    gaul = team_state(store.full, 2)
    sparta_log = kill_log_counts(teams, [k.model_dump() for k in sparta.kills], None)
    assert sparta_log[1].killed == 8
    assert sparta_log[2].killed == 16
    assert not any(e.kind == "victory" for e in sparta.feed)
    gaul_log = kill_log_counts(teams, [k.model_dump() for k in gaul.kills], None)
    assert gaul_log[2].killed == 16
    assert gaul_log[1].killed == 8


def _dump_rows(rows):
    out = []
    for row in rows:
        out.append(row.model_dump() if hasattr(row, "model_dump") else dict(row))
    return out


def test_fill_delta_not_cumulative_when_runner_omits_fills(settings):
    """D1: incoming kills without fill rows must not re-emit the whole engine total."""
    store = Store(settings)
    alpha_u = [_unit(1 + i, 10, 10) for i in range(4)]
    beta_u = [_unit(20 + i, 40, 40) for i in range(4)]
    gamma_u = [_unit(30 + i, 90, 90) for i in range(4)]
    teams0 = [
        _team(1, "alpha", "Alpha", alpha_u, stats=_st()),
        _team(2, "beta", "Beta", beta_u, stats=_st()),
        _team(3, "gamma", "Gamma", gamma_u, stats=_st()),
    ]
    store.apply_snap(_snap(teams0, t=10, kills=[]))
    later = [
        _team(1, "alpha", "Alpha", alpha_u, stats=_st()),
        _team(2, "beta", "Beta", beta_u, stats=_st(killed=4)),
        _team(3, "gamma", "Gamma", gamma_u, stats=_st()),
    ]
    for i in range(6):
        store.apply_snap(_snap(later, t=12.0 + i, kills=[]))
    spec = spectator_state(store.full)
    logged = kill_log_counts(later, _dump_rows(spec.kills), None)
    feed_logged = kill_log_counts(later, None, _dump_rows(spec.feed))
    assert logged[2].killed == 4
    assert feed_logged[2].killed == 4
    texts = [k.text for k in spec.kills if "killed" in (k.text or "").lower()]
    assert len(texts) == 1
    alpha = team_state(store.full, 1)
    assert not any("Alpha" in (k.text or "") and "killed" in (k.text or "").lower() for k in alpha.kills)
    assert not any((k.victim or "").lower() == "alpha" for k in alpha.kills)


def test_runner_line_and_derived_death_on_adjacent_ticks_count_once(settings):
    """D2: runner t=19.5 and vanish at t=20 must not sum to 6."""
    store = Store(settings)
    alpha_u = [_unit(1 + i, 10, 10) for i in range(3)]
    beta_u = [_unit(20 + i, 40, 40) for i in range(3)]
    gamma_u = [_unit(30 + i, 90, 90) for i in range(3)]
    start = [
        _team(1, "alpha", "Alpha", alpha_u, stats=_st()),
        _team(2, "beta", "Beta", beta_u, stats=_st()),
        _team(3, "gamma", "Gamma", gamma_u, stats=_st()),
    ]
    store.apply_snap(_snap(start, t=18))
    store.apply_snap(
        _snap(
            start,
            t=19.5,
            kills=[{"t": 19.5, "killer": "beta", "victim": "gamma", "text": "Beta killed 3 Gamma soldiers"}],
        )
    )
    store.apply_snap(
        _snap(
            [
                _team(1, "alpha", "Alpha", alpha_u, stats=_st()),
                _team(2, "beta", "Beta", beta_u, stats=_st(killed=3)),
                _team(3, "gamma", "Gamma", [], pop=0, stats=_st(lost=3)),
            ],
            t=20,
            kills=[{"t": 19.5, "killer": "beta", "victim": "gamma", "text": "Beta killed 3 Gamma soldiers"}],
        )
    )
    spec = spectator_state(store.full)
    teams = store.full["teams"]
    assert kill_log_counts(teams, _dump_rows(spec.kills), None)[2].killed == 3
    assert kill_log_counts(teams, None, _dump_rows(spec.feed))[2].killed == 3
    named = [e.text for e in spec.feed if "Beta killed" in (e.text or "")]
    assert named.count("Beta killed 3 Gamma soldiers") == 1
    ev = [e for e in spec.events if getattr(e, "kind", None) == "kill" or (isinstance(e, dict) and e.get("kind") == "kill")]
    ev_logged = kill_log_counts(
        teams,
        [
            {
                "text": e.text if hasattr(e, "text") else e.get("text"),
                "killer": (getattr(e, "team", None) or (e.get("team") if isinstance(e, dict) else None) or (e.get("killer") if isinstance(e, dict) else None)),
                "victim": ((dict(getattr(e, "data", ())) or {}).get("victim") if not isinstance(e, dict) else (e.get("data") or {}).get("victim")),
            }
            for e in ev
        ],
        None,
    )
    assert ev_logged[2].killed == 3


def test_fill_does_not_name_uninvolved_team_as_victim(settings):
    """L1: gap fill must not say Beta killed Alpha when Alpha lost nothing."""
    store = Store(settings)
    alpha_u = [_unit(1 + i, 10, 10) for i in range(3)]
    beta_u = [_unit(20 + i, 40, 40) for i in range(3)]
    gamma_u = [_unit(30 + i, 90, 90) for i in range(3)]
    store.apply_snap(
        _snap(
            [
                _team(1, "alpha", "Alpha", alpha_u, stats=_st()),
                _team(2, "beta", "Beta", beta_u, stats=_st()),
                _team(3, "gamma", "Gamma", gamma_u, stats=_st()),
            ],
            t=10,
        )
    )
    store.apply_snap(
        _snap(
            [
                _team(1, "alpha", "Alpha", alpha_u, stats=_st()),
                _team(2, "beta", "Beta", beta_u, stats=_st(killed=5)),
                _team(3, "gamma", "Gamma", [], pop=0, stats=_st(lost=3)),
            ],
            t=20,
            kills=[{"t": 19.5, "killer": "beta", "victim": "gamma", "text": "Beta killed 3 Gamma soldiers"}],
        )
    )
    spec = spectator_state(store.full)
    teams = store.full["teams"]
    assert kill_log_counts(teams, _dump_rows(spec.kills), None)[2].killed == 5
    assert kill_log_counts(teams, None, _dump_rows(spec.feed))[2].killed == 5
    alpha = team_state(store.full, 1)
    blob = " ".join(k.text for k in alpha.kills) + " " + " ".join(e.text for e in alpha.feed)
    assert "killed 2 Alpha" not in blob
    assert "killed 5 Alpha" not in blob
    assert not any((k.victim or "").lower() == "alpha" for k in alpha.kills)
    assert all((k.victim or "").lower() != "alpha" for k in alpha.kills)
    beta = team_state(store.full, 2)
    assert any("Beta killed" in (k.text or "") for k in beta.kills)


def test_fake_many_snaps_feed_units_equal_engine(settings):
    """Live fake: many ticks, feed units == engine for every team, no false victims."""
    from web.fake import FakeMatch
    from web.store import ControlBus

    match = FakeMatch(settings, ControlBus(), seed=7)
    store = Store(settings)
    for _ in range(60):
        match.tick()
        store.apply_snap(match.snapshot())
    spec = spectator_state(store.full)
    teams = store.full["teams"]
    engine = {int(t["player"]): int((t.get("stats") or {}).get("enemyUnitsKilled") or 0) for t in teams}
    logged = kill_log_counts(teams, _dump_rows(spec.kills), None)
    feed_logged = kill_log_counts(teams, None, _dump_rows(spec.feed))
    for pid, n in engine.items():
        assert (logged.get(pid) or DeathCounts()).killed == n
        assert (feed_logged.get(pid) or DeathCounts()).killed == n
    for t in teams:
        view = team_state(store.full, int(t["player"]))
        lost = int((t.get("stats") or {}).get("unitsLost") or 0)
        aliases = {str(t.get("team") or "").lower(), str(t.get("name") or "").lower()}
        aliases.discard("")
        if lost:
            continue
        for row in list(view.kills) + list(view.feed):
            vic = str(getattr(row, "victim", None) or (row.get("victim") if isinstance(row, dict) else "") or "").lower()
            assert vic not in aliases
            text = str(getattr(row, "text", None) or (row.get("text") if isinstance(row, dict) else "") or "")
            if "killed" in text.lower() and vic in aliases:
                raise AssertionError(text)


def _event_kill_logged(spec, teams):
    return _kill_logged_from_events(getattr(spec, "events", spec), teams)


def _kill_logged_from_events(events, teams):
    ev = [
        e
        for e in (events or [])
        if getattr(e, "kind", None) == "kill" or (isinstance(e, dict) and e.get("kind") == "kill")
    ]
    rows = []
    for e in ev:
        data = dict(getattr(e, "data", ())) if not isinstance(e, dict) else (e.get("data") or {})
        if not isinstance(data, dict):
            data = dict(data or {})
        rows.append(
            {
                "text": e.text if hasattr(e, "text") else e.get("text"),
                "killer": (
                    getattr(e, "team", None)
                    or (e.get("team") if isinstance(e, dict) else None)
                    or (e.get("killer") if isinstance(e, dict) else None)
                    or data.get("killer")
                ),
                "victim": data.get("victim") if isinstance(data, dict) else None,
            }
        )
    return kill_log_counts(teams, rows, None)


def test_stat_first_then_named_line_counts_once(settings):
    """D3 / fg.py S10: engine 6 at t=104 with empty kills, named line at t=104.5."""
    store = Store(settings)
    alpha_u = [_unit(1 + i, 10, 10) for i in range(4)]
    beta_u = [_unit(20 + i, 40, 40) for i in range(4)]
    gamma_u = [_unit(30 + i, 90, 90) for i in range(8)]
    start = [
        _team(1, "alpha", "Alpha", alpha_u, stats=_st()),
        _team(2, "beta", "Beta", beta_u, stats=_st()),
        _team(3, "gamma", "Gamma", gamma_u, stats=_st()),
    ]
    store.apply_snap(_snap(start, t=103))
    store.apply_snap(
        _snap(
            [
                _team(1, "alpha", "Alpha", alpha_u, stats=_st()),
                _team(2, "beta", "Beta", beta_u, stats=_st(killed=6)),
                _team(3, "gamma", "Gamma", gamma_u, stats=_st()),
            ],
            t=104,
            kills=[],
        )
    )
    store.apply_snap(
        _snap(
            [
                _team(1, "alpha", "Alpha", alpha_u, stats=_st()),
                _team(2, "beta", "Beta", beta_u, stats=_st(killed=6)),
                _team(3, "gamma", "Gamma", gamma_u, stats=_st()),
            ],
            t=104.5,
            kills=[{"t": 104.5, "killer": "beta", "victim": "gamma", "text": "Beta killed 6 Gamma soldiers"}],
        )
    )
    spec = spectator_state(store.full)
    teams = store.full["teams"]
    assert kill_log_counts(teams, _dump_rows(spec.kills), None)[2].killed == 6
    assert kill_log_counts(teams, None, _dump_rows(spec.feed))[2].killed == 6
    assert _event_kill_logged(spec, teams)[2].killed == 6
    assert next(s for s in spec.standings if s.team == "beta").enemyUnitsKilled == 6
    texts = [k.text for k in spec.kills if "Beta killed" in (k.text or "")]
    assert "Beta killed 6 Gamma soldiers" in texts
    assert "Beta killed 6 soldiers" not in texts
    beta = team_state(store.full, 2)
    assert kill_log_counts(teams, _dump_rows(beta.kills), None)[2].killed == 6
    gamma = team_state(store.full, 3)
    g_texts = [k.text for k in gamma.kills if "killed" in (k.text or "").lower()]
    assert g_texts == ["Beta killed 6 Gamma soldiers"]
    alpha = team_state(store.full, 1)
    assert not any((k.victim or "").lower() == "alpha" for k in alpha.kills)
    assert not any("Beta killed" in (k.text or "") for k in alpha.kills)


def test_fake_fresh_start_named_absorbs_stat_first_fill(settings):
    """D3: first fake tick stamps named kills behind snap t; fill must not double them."""
    from web.fake import FakeMatch
    from web.store import ControlBus

    match = FakeMatch(settings, ControlBus(), seed=28)
    store = Store(settings)
    match.tick()
    store.apply_snap(match.snapshot())
    for _ in range(5):
        match.tick()
        store.apply_snap(match.snapshot())
    spec = spectator_state(store.full)
    teams = store.full["teams"]
    engine = {int(t["player"]): int((t.get("stats") or {}).get("enemyUnitsKilled") or 0) for t in teams}
    logged = kill_log_counts(teams, _dump_rows(spec.kills), None)
    feed_logged = kill_log_counts(teams, None, _dump_rows(spec.feed))
    ev_logged = _event_kill_logged(spec, teams)
    for pid, n in engine.items():
        assert (logged.get(pid) or DeathCounts()).killed == n
        assert (feed_logged.get(pid) or DeathCounts()).killed == n
        assert (ev_logged.get(pid) or DeathCounts()).killed == n
    texts = [k.text for k in spec.kills if "killed" in (k.text or "").lower()]
    assert not any(t == "Sparta killed 6 soldiers" for t in texts)
    assert any("Sparta killed 6 Gaul swordsmen" in t for t in texts)


def test_restart_omitted_kills_first_frame_does_not_double_feed(settings):
    """D3b / restart.py: persisted deaths + first runner frame kills [] must not show 12 vs 6."""
    from web.config import KeyRecord
    from web.fake import FakeMatch
    from web.store import ControlBus

    spec_rec = KeyRecord(key="s" * 24, role="spectator", slug="s", name="S", color="#fff")
    first = Store(settings)
    match = FakeMatch(settings, ControlBus(), seed=28)
    for i in range(8):
        if i:
            match.tick()
        first.apply_snap(match.snapshot())
    assert first.deaths_path.exists()

    restarted = Store(settings)
    match = FakeMatch(settings, ControlBus(), seed=28)
    for i in range(6):
        if i:
            match.tick()
        snap = match.snapshot()
        if i == 0:
            snap["kills"] = []
        restarted.apply_snap(snap)

    spec = spectator_state(restarted.full)
    teams = restarted.full["teams"]
    logged = kill_log_counts(teams, _dump_rows(spec.kills), None)
    feed_logged = kill_log_counts(teams, None, _dump_rows(spec.feed))
    ev_logged = _event_kill_logged(spec, teams)
    assert logged[1].killed == 6
    assert feed_logged[1].killed == 6
    assert ev_logged[1].killed == 6
    assert next(s for s in spec.standings if s.team == "sparta").enemyUnitsKilled == 6
    sparta_feed = [e.text for e in spec.feed if "Sparta killed" in (e.text or "")]
    assert "Sparta killed 6 Gaul swordsmen" in sparta_feed
    assert "Sparta killed 6 soldiers" not in sparta_feed
    full_feed = [e.get("text") for e in (restarted.full.get("feed") or []) if "Sparta killed" in str(e.get("text") or "")]
    assert "Sparta killed 6 soldiers" not in full_feed
    view = restarted.view_for(spec_rec)
    assert view is not None
    view_feed = [e["text"] for e in view["feed"] if "Sparta killed" in e["text"]]
    assert view_feed == ["Sparta killed 6 Gaul swordsmen"]
    sparta = team_state(restarted.full, 1)
    team_feed = [e.text for e in sparta.feed if "Sparta killed" in (e.text or "")]
    assert "Sparta killed 6 soldiers" not in team_feed
    assert any("Sparta killed 6 Gaul swordsmen" in t for t in team_feed)


def _assert_kill_surfaces(store: Store, engine: dict[int, int]) -> None:
    spec = spectator_state(store.full)
    teams = store.full["teams"]
    logged = kill_log_counts(teams, _dump_rows(spec.kills), None)
    feed_logged = kill_log_counts(teams, None, _dump_rows(spec.feed))
    ev_logged = _event_kill_logged(spec, teams)
    for pid, n in engine.items():
        assert (logged.get(pid) or DeathCounts()).killed == n, (pid, logged, spec.kills)
        assert (feed_logged.get(pid) or DeathCounts()).killed == n, (pid, feed_logged, spec.feed)
        assert (ev_logged.get(pid) or DeathCounts()).killed == n, (pid, ev_logged)
    for team in teams:
        pid = int(team["player"])
        view = team_state(store.full, pid)
        v_k = kill_log_counts(teams, _dump_rows(view.kills), None)
        v_f = kill_log_counts(teams, None, _dump_rows(view.feed))
        v_e = _kill_logged_from_events(view.events, teams)
        if pid in engine:
            assert (v_k.get(pid) or DeathCounts()).killed == engine[pid]
            assert (v_f.get(pid) or DeathCounts()).killed == engine[pid]
            assert (v_e.get(pid) or DeathCounts()).killed == engine[pid]
        aliases = {str(team.get("team") or "").lower(), str(team.get("name") or "").lower()}
        aliases.discard("")

        def _foreign(text, killer, vic) -> None:
            if not is_kill_credit_line(str(text or "")):
                return
            if killer in aliases or vic in aliases:
                return
            raise AssertionError(text)

        for row in list(view.kills) + list(view.feed):
            _foreign(
                getattr(row, "text", None),
                str(getattr(row, "killer", None) or getattr(row, "team", None) or "").lower(),
                str(getattr(row, "victim", None) or "").lower(),
            )
        for e in view.events:
            data = e.get("data") if isinstance(e, dict) else dict(getattr(e, "data", ()) or {})
            if not isinstance(data, dict):
                data = dict(data or {})
            _foreign(
                e.get("text") if isinstance(e, dict) else getattr(e, "text", ""),
                str(
                    (e.get("killer") if isinstance(e, dict) else None)
                    or (e.get("team") if isinstance(e, dict) else getattr(e, "team", None))
                    or data.get("killer")
                    or ""
                ).lower(),
                str((e.get("victim") if isinstance(e, dict) else None) or data.get("victim") or "").lower(),
            )


def _beta_gamma_line(n: int = 6, unit: str = "swordsmen") -> list[dict]:
    who = f"{n} Gamma {unit}" if unit else f"{n} Gamma soldiers"
    if unit == "soldiers":
        who = f"{n} Gamma soldiers"
    return [{"t": 104.0, "killer": "beta", "victim": "gamma", "text": f"Beta killed {who}"}]


@pytest.mark.parametrize(
    "order",
    [
        "engine_then_named",
        "named_then_engine",
        "together",
        "engine_then_partial",
        "partial_then_engine",
        "together_partial",
        "engine_only",
        "named_only_then_engine_bump",
    ],
)
def test_kill_ledger_permutes_engine_and_named_order(settings, order):
    """Property: feed = kills = events = engine for every arrival order (S10 / S10c)."""
    store = Store(settings)
    alpha_u = [_unit(1 + i, 10, 10) for i in range(4)]
    beta_u = [_unit(20 + i, 40, 40) for i in range(4)]
    gamma_u = [_unit(30 + i, 90, 90) for i in range(8)]

    def teams(bk=0, gk=0, gl=0):
        return [
            _team(1, "alpha", "Alpha", alpha_u, stats=_st()),
            _team(2, "beta", "Beta", beta_u, stats=_st(killed=bk)),
            _team(3, "gamma", "Gamma", gamma_u, stats=_st(lost=gl)),
        ]

    store.apply_snap(_snap(teams(), t=103))
    line6 = _beta_gamma_line(6, "swordsmen")
    if order == "engine_then_named":
        store.apply_snap(_snap(teams(bk=6), t=104, kills=[]))
        store.apply_snap(_snap(teams(bk=6), t=104.5, kills=line6))
        store.apply_snap(_snap(teams(bk=6), t=105, kills=line6))
        want = {2: 6}
    elif order == "named_then_engine":
        store.apply_snap(_snap(teams(), t=104, kills=line6))
        store.apply_snap(_snap(teams(bk=6), t=104.5, kills=line6))
        want = {2: 6}
    elif order == "together":
        store.apply_snap(_snap(teams(bk=6), t=104.5, kills=line6))
        store.apply_snap(_snap(teams(bk=6), t=105, kills=line6))
        want = {2: 6}
    elif order == "engine_then_partial":
        store.apply_snap(_snap(teams(bk=8), t=104, kills=[]))
        store.apply_snap(_snap(teams(bk=8), t=104.5, kills=line6))
        store.apply_snap(_snap(teams(bk=8), t=105, kills=line6))
        want = {2: 8}
    elif order == "partial_then_engine":
        store.apply_snap(_snap(teams(bk=6), t=104, kills=line6))
        store.apply_snap(_snap(teams(bk=8), t=104.5, kills=line6))
        want = {2: 8}
    elif order == "together_partial":
        store.apply_snap(_snap(teams(bk=8), t=104.5, kills=line6))
        store.apply_snap(_snap(teams(bk=8), t=105, kills=line6))
        want = {2: 8}
    elif order == "engine_only":
        store.apply_snap(_snap(teams(bk=4), t=104, kills=[]))
        store.apply_snap(_snap(teams(bk=4), t=105, kills=[]))
        want = {2: 4}
    else:
        store.apply_snap(_snap(teams(bk=6), t=104, kills=line6))
        store.apply_snap(_snap(teams(bk=8), t=104.5, kills=line6))
        store.apply_snap(_snap(teams(bk=8), t=105, kills=line6))
        want = {2: 8}
    _assert_kill_surfaces(store, want)
    spec = spectator_state(store.full)
    texts = [k.text for k in spec.kills]
    if order in ("engine_then_partial", "partial_then_engine", "together_partial", "named_only_then_engine_bump"):
        assert any("Beta killed 6 Gamma swordsmen" in t for t in texts)
        assert any(t == "Beta killed 2 soldiers" for t in texts)
        assert "Beta killed 8 soldiers" not in texts
    elif order in ("engine_then_named", "named_then_engine", "together"):
        assert any("Beta killed 6 Gamma swordsmen" in t for t in texts)
        assert "Beta killed 6 soldiers" not in texts
    alpha = team_state(store.full, 1)
    assert not any("Beta killed" in (k.text or "") for k in alpha.kills)
    assert not any("Beta killed" in (e.text or "") for e in alpha.feed)


def test_kill_ledger_restart_and_fresh_start_match_engine(settings):
    """S10 restart + FakeMatch fresh start: all surfaces equal engine, including wiped/razed."""
    from web.fake import FakeMatch
    from web.store import ControlBus

    first = Store(settings)
    match = FakeMatch(settings, ControlBus(), seed=28)
    for i in range(8):
        if i:
            match.tick()
        first.apply_snap(match.snapshot())
    restarted = Store(settings)
    match = FakeMatch(settings, ControlBus(), seed=28)
    for i in range(6):
        if i:
            match.tick()
        snap = match.snapshot()
        if i == 0:
            snap["kills"] = []
        restarted.apply_snap(snap)
    teams = restarted.full["teams"]
    engine = {int(t["player"]): int((t.get("stats") or {}).get("enemyUnitsKilled") or 0) for t in teams}
    _assert_kill_surfaces(restarted, engine)

    fresh = Store(settings)
    match = FakeMatch(settings, ControlBus(), seed=28)
    match.tick()
    fresh.apply_snap(match.snapshot())
    for _ in range(5):
        match.tick()
        fresh.apply_snap(match.snapshot())
    teams = fresh.full["teams"]
    engine = {int(t["player"]): int((t.get("stats") or {}).get("enemyUnitsKilled") or 0) for t in teams}
    _assert_kill_surfaces(fresh, engine)


def test_kill_ledger_wiped_razed_count_as_named(settings):
    """D5: wiped/razed credit is named; remainder fill must not sit beside it."""
    store = Store(settings)
    a = [_unit(1, 10, 10)]
    b = [_unit(20, 40, 40)]
    c = [_unit(30, 90, 90)]
    store.apply_snap(
        _snap(
            [
                _team(1, "persia", "Persia", a, stats=_st()),
                _team(2, "athens", "Athens", b, stats=_st()),
                _team(3, "rome", "Rome", c, stats=_st()),
            ],
            t=10,
        )
    )
    store.apply_snap(
        _snap(
            [
                _team(1, "persia", "Persia", a, stats=_st(killed=16)),
                _team(2, "athens", "Athens", b, stats=_st()),
                _team(3, "rome", "Rome", c, stats=_st(killed=10)),
            ],
            t=104,
            kills=[],
        )
    )
    store.apply_snap(
        _snap(
            [
                _team(1, "persia", "Persia", a, stats=_st(killed=16)),
                _team(2, "athens", "Athens", b, stats=_st()),
                _team(3, "rome", "Rome", c, stats=_st(killed=10)),
            ],
            t=104.5,
            kills=[
                {"t": 104.0, "killer": "persia", "victim": "athens", "text": "Persia wiped an Athenian pack"},
                {"t": 104.0, "killer": "rome", "victim": "britain", "text": "Rome razed a Britain house"},
            ],
        )
    )
    _assert_kill_surfaces(store, {1: 16, 3: 10})
    spec = spectator_state(store.full)
    texts = [k.text for k in spec.kills]
    assert any("wiped" in t for t in texts)
    assert any("razed" in t for t in texts)
    assert not any(t == "Persia killed 16 soldiers" for t in texts)
    assert any("Persia killed 15 soldiers" in t for t in texts)
    assert not any(t == "Rome killed 10 soldiers" for t in texts)
    assert any("Rome killed 9 soldiers" in t for t in texts)


def test_kill_ledger_permutes_row_order_on_every_surface():
    """Named + blank + wiped + razed: every input order yields the same ledger."""
    teams = [
        _team(1, "persia", "Persia", [_unit(1, 10, 10)], stats=_st(killed=16)),
        _team(2, "beta", "Beta", [_unit(20, 40, 40)], stats=_st(killed=8)),
        _team(3, "rome", "Rome", [_unit(30, 90, 90)], stats=_st(killed=10)),
        _team(4, "athens", "Athens", [_unit(40, 50, 50)], stats=_st()),
    ]
    named = {"t": 104.0, "killer": "beta", "victim": "gamma", "text": "Beta killed 6 Gamma swordsmen"}
    blank = {"t": 103.0, "killer": "beta", "victim": "", "text": "Beta killed 8 soldiers"}
    wiped = {"t": 104.0, "killer": "persia", "victim": "athens", "text": "Persia wiped an Athenian pack"}
    razed = {"t": 104.0, "killer": "rome", "victim": "britain", "text": "Rome razed a Britain house"}
    fill_p = {"t": 103.0, "killer": "persia", "victim": "", "text": "Persia killed 16 soldiers"}
    fill_r = {"t": 103.0, "killer": "rome", "victim": "", "text": "Rome killed 10 soldiers"}
    engine = {1: 16, 2: 8, 3: 10}
    expected_named = {
        "Beta killed 6 Gamma swordsmen",
        "Persia wiped an Athenian pack",
        "Rome razed a Britain house",
    }
    feed_copies = [
        {**named, "victim": "", "team": "beta", "kind": "kill"},
        {**wiped, "victim": "", "team": "persia", "kind": "kill"},
        {**razed, "victim": "", "team": "rome", "kind": "kill"},
    ]
    for rows in permutations([named, blank, wiped, razed, fill_p, fill_r]):
        mixed = list(rows) + feed_copies
        ledger = build_kill_ledger(mixed, teams, 104.0, engine=engine)
        by_pid = {}
        named_texts = set()
        blanks = []
        for ln in ledger.lines:
            if ln.player is not None:
                by_pid[ln.player] = by_pid.get(ln.player, 0) + ln.n
            if ln.blank:
                blanks.append(ln)
            else:
                named_texts.add(ln.text)
        assert by_pid == engine
        assert named_texts == expected_named
        assert {ln.text for ln in blanks} == {
            "Beta killed 2 soldiers",
            "Persia killed 15 soldiers",
            "Rome killed 9 soldiers",
        }
        feed, kills, events = project_kill_ledger(mixed, mixed, mixed, teams, 104.0)
        kill_texts = [k["text"] for k in kills]
        feed_texts = [f["text"] for f in feed if is_kill_credit_line(str(f.get("text") or ""))]
        event_texts = [e["text"] for e in events if is_kill_credit_line(str(e.get("text") or ""))]
        assert kill_texts == feed_texts == event_texts
        logged = kill_log_counts(teams, kills, None)
        for pid, n in engine.items():
            assert logged[pid].killed == n


def test_remainder_row_keeps_first_emission_t(settings):
    """E1: unmatched blank is stamped once and never restamped while the gap is unchanged."""
    store = Store(settings)
    alpha_u = [_unit(1 + i, 10, 10) for i in range(3)]
    beta_u = [_unit(20 + i, 40, 40) for i in range(3)]
    gamma_u = [_unit(30 + i, 90, 90) for i in range(3)]

    def teams(bk=0):
        return [
            _team(1, "alpha", "Alpha", alpha_u, stats=_st()),
            _team(2, "beta", "Beta", beta_u, stats=_st(killed=bk)),
            _team(3, "gamma", "Gamma", gamma_u, stats=_st()),
        ]

    store.apply_snap(_snap(teams(), t=10))
    store.apply_snap(_snap(teams(bk=4), t=20, kills=[]))
    first = spectator_state(store.full)
    rows = [k for k in first.kills if k.text == "Beta killed 4 soldiers"]
    assert len(rows) == 1
    stamp = rows[0].t
    assert stamp == 20
    key = (rows[0].t, rows[0].text, getattr(rows[0], "id", None) or rows[0].model_dump().get("id"))
    for later in (20.5, 21, 25, 40):
        store.apply_snap(_snap(teams(bk=4), t=later, kills=[]))
        spec = spectator_state(store.full)
        same = [k for k in spec.kills if k.text == "Beta killed 4 soldiers"]
        assert len(same) == 1, (later, spec.kills)
        assert same[0].t == stamp
        blob = same[0].model_dump() if hasattr(same[0], "model_dump") else dict(same[0])
        assert (same[0].t, same[0].text, blob.get("id")) == key
        _assert_kill_surfaces(store, {2: 4})
    store.apply_snap(_snap(teams(bk=7), t=45, kills=[]))
    spec = spectator_state(store.full)
    texts = {(k.t, k.text) for k in spec.kills if "Beta killed" in (k.text or "")}
    assert (20, "Beta killed 4 soldiers") in texts
    assert (45, "Beta killed 3 soldiers") in texts
    _assert_kill_surfaces(store, {2: 7})


def test_identical_text_kills_at_distinct_t_are_kept(settings):
    """E2: two real 'Beta killed 1 Gamma soldier' lines 1s apart are two events, not one."""
    store = Store(settings)
    alpha_u = [_unit(1, 10, 10)]
    beta_u = [_unit(20, 40, 40)]
    gamma_u = [_unit(30 + i, 90, 90) for i in range(4)]
    store.apply_snap(
        _snap(
            [
                _team(1, "alpha", "Alpha", alpha_u, stats=_st()),
                _team(2, "beta", "Beta", beta_u, stats=_st()),
                _team(3, "gamma", "Gamma", gamma_u, stats=_st()),
            ],
            t=10,
        )
    )
    lines = []
    for i in range(2):
        lines.append(
            {
                "t": 20.0 + i,
                "killer": "beta",
                "victim": "gamma",
                "text": "Beta killed 1 Gamma soldier",
            }
        )
        store.apply_snap(
            _snap(
                [
                    _team(1, "alpha", "Alpha", alpha_u, stats=_st()),
                    _team(2, "beta", "Beta", beta_u, stats=_st(killed=i + 1)),
                    _team(3, "gamma", "Gamma", gamma_u, stats=_st(lost=i + 1)),
                ],
                t=20.0 + i,
                kills=list(lines),
            )
        )
    spec = spectator_state(store.full)
    named = [k for k in spec.kills if k.text == "Beta killed 1 Gamma soldier"]
    assert len(named) == 2
    assert {round(k.t, 1) for k in named} == {20.0, 21.0}
    _assert_kill_surfaces(store, {2: 2})

    store = Store(settings)
    store.apply_snap(
        _snap(
            [
                _team(1, "alpha", "Alpha", alpha_u, stats=_st()),
                _team(2, "beta", "Beta", beta_u, stats=_st()),
                _team(3, "gamma", "Gamma", gamma_u, stats=_st()),
            ],
            t=10,
        )
    )
    many = []
    for i in range(60):
        many.append(
            {
                "t": 20.0 + i,
                "killer": "beta",
                "victim": "gamma",
                "text": "Beta killed 1 Gamma soldier",
            }
        )
        store.apply_snap(
            _snap(
                [
                    _team(1, "alpha", "Alpha", alpha_u, stats=_st()),
                    _team(2, "beta", "Beta", beta_u, stats=_st(killed=i + 1)),
                    _team(3, "gamma", "Gamma", gamma_u, stats=_st(lost=i + 1)),
                ],
                t=20.0 + i,
                kills=list(many),
            )
        )
    spec = spectator_state(store.full)
    named = [k for k in spec.kills if k.text == "Beta killed 1 Gamma soldier"]
    # 40-row cap on kills; events keep the full log.
    assert len(named) == 40
    ev = [
        e
        for e in spec.events
        if (getattr(e, "kind", None) == "kill" or (isinstance(e, dict) and e.get("kind") == "kill"))
        and "Beta killed 1 Gamma soldier" in str(getattr(e, "text", None) or (e.get("text") if isinstance(e, dict) else ""))
    ]
    assert len(ev) == 60
    assert not any(k.text == "Beta killed 30 soldiers" for k in spec.kills)


def test_text_only_runner_line_counts_once(settings):
    """E3: a kill line with only text is not duplicated on spectator or the victim's page."""
    store = Store(settings)
    alpha_u = [_unit(1, 10, 10)]
    beta_u = [_unit(20, 40, 40)]
    gamma_u = [_unit(30 + i, 90, 90) for i in range(3)]
    start = [
        _team(1, "alpha", "Alpha", alpha_u, stats=_st()),
        _team(2, "beta", "Beta", beta_u, stats=_st()),
        _team(3, "gamma", "Gamma", gamma_u, stats=_st()),
    ]
    store.apply_snap(_snap(start, t=18))
    store.apply_snap(
        _snap(
            [
                _team(1, "alpha", "Alpha", alpha_u, stats=_st()),
                _team(2, "beta", "Beta", beta_u, stats=_st(killed=3)),
                _team(3, "gamma", "Gamma", [], pop=0, stats=_st(lost=3)),
            ],
            t=20,
            kills=[],
            feed=[{"t": 19.5, "kind": "kill", "text": "Beta killed 3 Gamma soldiers"}],
        )
    )
    spec = spectator_state(store.full)
    named = [k for k in spec.kills if "Beta killed 3 Gamma" in (k.text or "")]
    assert len(named) == 1
    feed_named = [e for e in spec.feed if "Beta killed 3 Gamma" in (e.text or "")]
    assert len(feed_named) == 1
    _assert_kill_surfaces(store, {2: 3})
    gamma = team_state(store.full, 3)
    g_named = [k for k in gamma.kills if "Beta killed 3 Gamma" in (k.text or "")]
    assert len(g_named) == 1
    g_feed = [e for e in gamma.feed if "Beta killed 3 Gamma" in (e.text or "")]
    assert len(g_feed) == 1
    alpha = team_state(store.full, 1)
    assert not any("Beta killed" in (k.text or "") for k in alpha.kills)


def test_kill_row_dom_key_stable_across_ticks(settings):
    """Unabsorbed rows keep t, text, and id so kfKey does not churn every snapshot."""
    store = Store(settings)
    alpha_u = [_unit(1, 10, 10)]
    beta_u = [_unit(20, 40, 40)]
    gamma_u = [_unit(30, 90, 90)]
    teams0 = [
        _team(1, "alpha", "Alpha", alpha_u, stats=_st()),
        _team(2, "beta", "Beta", beta_u, stats=_st()),
        _team(3, "gamma", "Gamma", gamma_u, stats=_st()),
    ]
    store.apply_snap(_snap(teams0, t=10))
    later = [
        _team(1, "alpha", "Alpha", alpha_u, stats=_st()),
        _team(2, "beta", "Beta", beta_u, stats=_st(killed=4)),
        _team(3, "gamma", "Gamma", gamma_u, stats=_st()),
    ]
    store.apply_snap(_snap(later, t=20, kills=[]))
    spec = spectator_state(store.full)
    row = next(k for k in spec.kills if k.text == "Beta killed 4 soldiers")
    blob = row.model_dump()
    key = (blob.get("id"), row.t, row.text)
    assert blob.get("id")
    for t in (20.2, 21, 30):
        store.apply_snap(_snap(later, t=t, kills=[]))
        spec = spectator_state(store.full)
        again = next(k for k in spec.kills if "Beta killed 4" in (k.text or ""))
        again_blob = again.model_dump()
        assert (again_blob.get("id"), again.t, again.text) == key
        assert again.text == "Beta killed 4 soldiers"
