"""Kills and losses from the recorded snapshots (the engine's counters read 0 all match)."""
import json
import shutil
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "live"))

from snapshot_deaths import Frame, Sighting, match_deaths, tally_deaths  # noqa: E402
from team_results import with_snapshot_deaths  # noqa: E402

REAL_MATCH = Path.home() / ".cache/arena-rehearsal-upload5/home/.local/share/arena/arena.db"


def frame(t, **slots):
    return Frame(t, {slot: tuple(Sighting(*unit) for unit in units) for slot, units in slots.items()})


def test_a_unit_that_vanishes_is_lost_and_the_nearest_rival_gets_the_kill():
    frames = [
        frame(0, rome=[(1, 100, 100), (2, 500, 500)], gaul=[(9, 120, 100)], persia=[(7, 150, 100)]),
        frame(5, rome=[(2, 500, 500)], gaul=[(9, 120, 100)], persia=[(7, 150, 100)]),
        frame(10, rome=[(2, 500, 500)], gaul=[(9, 120, 100)], persia=[(7, 150, 100)]),
    ]
    tally = tally_deaths(frames)
    assert tally.lost == {"rome": 1} and tally.killed == {"gaul": 1} and tally.unattributed == 0


def test_units_alive_at_the_end_are_not_lost_and_a_lonely_death_is_unattributed():
    frames = [frame(0, rome=[(1, 0, 0), (2, 900, 900)], gaul=[(9, 0, 10)]), frame(5, rome=[(1, 0, 0)], gaul=[(9, 0, 10)])]
    tally = tally_deaths(frames)
    assert tally.lost == {"rome": 1} and tally.killed == {} and tally.unattributed == 1


def test_a_promoted_soldier_or_finished_foundation_is_not_a_death():
    frames = [frame(0, rome=[(1, 50, 50)], gaul=[(9, 60, 50)]), frame(5, rome=[(44, 50.5, 50)], gaul=[(9, 60, 50)]), frame(10, rome=[(44, 50.5, 50)], gaul=[(9, 60, 50)])]
    assert tally_deaths(frames).lost == {}


def test_a_real_engine_count_wins_and_zeros_are_filled():
    filled = with_snapshot_deaths({"units_killed": 0, "units_lost": None, "buildings_lost": 4, "food_gathered": 900},
                                  {"units_killed": 12, "units_lost": 7, "buildings_lost": 1})
    assert filled == {"units_killed": 12, "units_lost": 7, "buildings_lost": 4, "food_gathered": 900}


def test_match_deaths_reads_snapshot_json_rows():
    unit = lambda uid, x: {"id": uid, "x": x, "z": 0, "hp": 1.0}  # noqa: E731
    rows = [
        (0.0, "rome", json.dumps({"units": [unit(1, 0)], "buildings": [{"id": 50, "x": 5, "z": 0}]})),
        (0.0, "gaul", json.dumps({"units": [unit(9, 10)], "buildings": []})),
        (5.0, "rome", json.dumps({"units": [], "buildings": []})),
        (5.0, "gaul", json.dumps({"units": [unit(9, 10)], "buildings": []})),
    ]
    deaths = match_deaths(rows)
    four = ("units_killed", "units_lost", "buildings_destroyed", "buildings_lost")
    assert {name: deaths.columns("rome")[name] for name in four} == {"units_killed": 0, "units_lost": 1, "buildings_destroyed": 0, "buildings_lost": 1}
    assert {name: deaths.columns("gaul")[name] for name in four} == {"units_killed": 1, "units_lost": 0, "buildings_destroyed": 1, "buildings_lost": 0}


@pytest.mark.skipif(not REAL_MATCH.is_file(), reason="needs the Dec 17 rehearsal recording")
def test_a_real_recorded_match_gets_its_kills_and_losses_back(tmp_path):
    """Rehearsal upload5 (8 teams, 26 game-min): the engine said 0 kills for everyone; ~600 units died."""
    from team_results import record_team_results

    copy = tmp_path / "arena.db"
    shutil.copy(REAL_MATCH, copy)
    connection = sqlite3.connect(copy)
    record_team_results(connection, "R1-M1")
    rows = {row[0]: row[1:] for row in connection.execute("SELECT slot, units_killed, units_lost, buildings_destroyed, buildings_lost FROM team_match_results")}
    assert len(rows) == 8
    killed, lost = sum(row[0] for row in rows.values()), sum(row[1] for row in rows.values())
    assert 500 <= lost <= 700 and 0.9 * lost <= killed <= lost
    # Under the stock ConquestUnits a team's buildings went to Gaia when its last unit died: lost, but
    # destroyed by nobody (they used to be credited to whoever stood near).
    assert 0 < sum(row[2] for row in rows.values()) < sum(row[3] for row in rows.values())
    assert rows["gaul"][0] > rows["gaul"][1]  # the winner killed more than it lost


@pytest.mark.skipif(not REAL_MATCH.is_file(), reason="needs the Dec 17 rehearsal recording")
def test_backfill_fills_only_kills_and_losses_of_a_stored_match_and_runs_twice_safely(tmp_path):
    copy = tmp_path / "arena.db"
    shutil.copy(REAL_MATCH, copy)
    tools = Path(__file__).resolve().parent.parent / "tools"
    sys.path.insert(0, str(tools))
    from backfill_deaths import main

    before = sqlite3.connect(copy).execute("SELECT slot, food_gathered, units_trained FROM team_match_results ORDER BY slot").fetchall()
    assert main([str(copy)]) == 0 and main([str(copy)]) == 0
    connection = sqlite3.connect(copy)
    assert connection.execute("SELECT slot, food_gathered, units_trained FROM team_match_results ORDER BY slot").fetchall() == before
    killed, lost = connection.execute("SELECT SUM(units_killed), SUM(units_lost) FROM team_match_results").fetchone()
    assert 500 <= lost <= 700 and killed >= 0.9 * lost


def test_backfill_leaves_a_real_engine_count_and_unsampled_matches_alone(tmp_path):
    from team_results import backfill_deaths

    connection = sqlite3.connect(tmp_path / "arena.db")
    connection.execute("CREATE TABLE teams (id INTEGER PRIMARY KEY, slug TEXT, match_id TEXT)")
    connection.execute("CREATE TABLE snapshots (match_id TEXT, t_game REAL, team_id INTEGER, json TEXT)")
    connection.execute("CREATE TABLE team_match_results (match_id TEXT, slot TEXT, units_killed INT, units_lost INT, buildings_destroyed INT, buildings_lost INT)")
    connection.execute("INSERT INTO team_match_results VALUES ('M', 'rome', 5, 2, NULL, NULL)")
    assert backfill_deaths(connection, "M") == 0  # no snapshots: nothing measured, nothing written
    assert connection.execute("SELECT units_killed, units_lost, buildings_lost FROM team_match_results").fetchone() == (5, 2, None)


def test_a_defeated_teams_handover_to_gaia_is_lost_but_credited_to_nobody():
    """Live R1-M1: Gaul's civic centre went to Gaia ("by": null) with Sparta's army standing at it."""
    def row(t, slot, units, buildings):
        return (t, slot, json.dumps({"units": units, "buildings": buildings}))

    def unit(uid, x, cls=("worker",)):
        return {"id": uid, "kind": "unit", "cls": list(cls), "x": x, "z": 0, "hp": 1.0}

    def house(bid, x, kind="house"):
        return {"id": bid, "kind": kind, "x": x, "z": 0, "hp": 1.0}

    sparta = [unit(90, 12, ("infantry", "melee")), unit(91, 14, ("infantry", "melee"))]
    rows = [
        row(0.0, "gaul", [unit(1, 10), unit(2, 11)], [house(50, 5, "civic_centre"), house(51, 20)]),
        row(0.0, "sparta", sparta, []),
        row(5.0, "gaul", [], []),  # all at once: defeated, handed over
        row(5.0, "sparta", sparta, []),
        row(10.0, "gaul", [], []),
        row(10.0, "sparta", sparta, []),
    ]
    deaths = match_deaths(rows)
    assert deaths.columns("gaul")["units_lost"] == 2 and deaths.columns("gaul")["buildings_lost"] == 2
    assert deaths.columns("sparta")["units_killed"] == 0 and deaths.columns("sparta")["civic_centres_destroyed"] == 0


def test_kills_count_by_what_was_killed():
    def row(t, slot, units, buildings=()):
        return (t, slot, json.dumps({"units": list(units), "buildings": list(buildings)}))

    def unit(uid, x, cls):
        return {"id": uid, "kind": "unit", "cls": list(cls), "x": x, "z": 0, "hp": 1.0}

    rome = [unit(90, 12, ("infantry", "ranged"))]
    gaul_then = [unit(1, 10, ("infantry", "melee")), unit(2, 11, ("worker",)), unit(3, 13, ("cavalry", "ranged")), unit(4, 15, ("worker",))]
    cc = {"id": 50, "kind": "civic_centre", "x": 5, "z": 0, "hp": 0.2}
    rows = [
        row(0.0, "gaul", gaul_then, [cc]), row(0.0, "rome", rome),
        row(5.0, "gaul", gaul_then[3:]), row(5.0, "rome", rome),
        row(10.0, "gaul", gaul_then[3:]), row(10.0, "rome", rome),
    ]
    rome_columns = match_deaths(rows).columns("rome")
    assert (rome_columns["infantry_killed"], rome_columns["civilians_killed"], rome_columns["civic_centres_destroyed"]) == (1, 1, 1)
    assert rome_columns["units_killed"] == 3
