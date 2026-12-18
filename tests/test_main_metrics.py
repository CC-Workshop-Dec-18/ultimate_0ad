"""Live R1-M1 (Dec 17) bugs: turtles wiped at t=188 with "by": null, and every kill counter 0.

1. The stock ConquestUnits.js defeats a player at its last unit of any kind, even with its civic
   centre standing; the engine then hands everything to Gaia ("lost a civic centre", by nobody).
   The arena's conquest_units is "no military units AND no civic centre" (ArenaConquestUnits.js).
2. 0 A.D. R28's StatisticsTracker never raises `total` for kills and losses, only the per-class
   counts, so every `enemyUnitsKilled.total` read 0.
3. The main standings metrics: infantry kills, civilian kills, civic centres destroyed, rounds won.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "live"))

import history_rows  # noqa: E402
from team_results import backfill_series_kills, engine_kill_counts, engine_stat_columns  # noqa: E402

from runner.config import MatchConfig, TeamConfig  # noqa: E402

# One player's StatisticsTracker after a fight, as R28 really reports it: `total` stays 0.
R28_COUNTERS = {
    "enemyUnitsKilled": {"total": 0, "Unit": 9, "Infantry": 5, "Cavalry": 1, "Siege": 0, "Ship": 0, "Worker": 7, "Civilian": 0},
    "unitsLost": {"total": 0, "Unit": 4, "Infantry": 4},
    "enemyBuildingsDestroyed": {"total": 0, "Structure": 3, "CivCentre": 1, "House": 2},
    "buildingsLost": {"total": 0, "Structure": 1},
    "unitsTrained": {"total": 30, "Unit": 30},
    "resourcesGathered": {"food": 900},
}


def test_conquest_units_defeats_only_with_no_military_and_no_civic_centre():
    teams = (TeamConfig("gaul", "Gaul", "gaul", 1), TeamConfig("sparta", "Sparta", "spart", 2))
    scenario = json.loads(MatchConfig(id="m", map="maps/random/mainland", teams=teams, victory=["conquest_units"]).to_scenario_json())
    scripts = scenario["settings"]["TriggerScripts"] if "settings" in scenario else scenario["TriggerScripts"]
    assert "scripts/ArenaConquestUnits.js" in scripts and "scripts/ConquestUnits.js" not in scripts
    script = (ROOT / "ops/0ad-mod/user/maps/scripts/ArenaConquestUnits.js").read_text()
    assert '"classFilter": "Soldier Siege Warship CivilCentre+!Foundation"' in script


def test_engine_counts_read_the_per_class_counters_not_the_zero_total():
    counts = engine_kill_counts(R28_COUNTERS)
    assert counts["enemyUnitsKilled"] == 9 and counts["unitsLost"] == 4
    assert counts["enemyBuildingsDestroyed"] == 3 and counts["buildingsLost"] == 1
    assert (counts["infantryKilled"], counts["civiliansKilled"], counts["civicCentresDestroyed"]) == (5, 3, 1)
    columns = engine_stat_columns(R28_COUNTERS)
    assert (columns["units_killed"], columns["infantry_killed"], columns["civilians_killed"], columns["civic_centres_destroyed"]) == (9, 5, 3, 1)
    assert columns["units_trained"] == 30


def test_an_older_engine_with_a_real_total_still_reads():
    assert engine_kill_counts({"enemyUnitsKilled": {"total": 4}})["enemyUnitsKilled"] == 4
    assert engine_kill_counts({})["infantryKilled"] is None


def test_the_runner_per_tick_read_sends_the_class_counters():
    import runner.service as service

    class Engine:
        def evaluate(self, js):
            assert ".total" not in js
            return {"1": R28_COUNTERS}

    stats = service.engine_statistics(Engine(), (TeamConfig("rome", "Rome", "rome", 1),))
    assert stats["rome"]["enemyUnitsKilled"] == 9 and stats["rome"]["civicCentresDestroyed"] == 1


def test_the_live_spectator_snapshot_carries_the_kill_counts_for_the_web_ledger():
    import runner.service as service

    class Sink:
        enabled, last_t, every_s = False, None, 5.0

        def sample(self, *args):
            pass

    config = MatchConfig(id="m", map="maps/random/mainland", teams=(TeamConfig("rome", "Rome", "rome", 1),))
    store = service.HistoryStore(Sink(), config, lambda: {"rome": {"enemyUnitsKilled": 9, "infantryKilled": 5, "resourcesGathered": {}}})
    spectator = {"players": {"1": {"stats": {}}}}
    store.write_snapshot("m", 10.0, None, spectator)
    assert spectator["players"]["1"]["stats"] == {"enemyUnitsKilled": 9, "infantryKilled": 5}


def view(slug, units, centres, stats=None):
    return history_rows.TeamView(slug, slug.title(), len(units), tuple({"id": unit} for unit in units),
                                 tuple({"id": centre, "kind": "civic_centre"} for centre in centres), engine_stats=stats)


def test_a_lost_civic_centre_names_the_team_whose_engine_counter_rose():
    start = [view("gaul", [1], [50], {"civicCentresDestroyed": 0}), view("sparta", [2], [60], {"civicCentresDestroyed": 0}),
             view("rome", [3], [70], {"civicCentresDestroyed": 0})]
    track, _ = history_rows.advance_track(history_rows.Track(), start)
    after = [view("gaul", [1], [], {"civicCentresDestroyed": 0}), view("sparta", [2], [60], {"civicCentresDestroyed": 1}),
             view("rome", [3], [70], {"civicCentresDestroyed": 0})]
    _, events = history_rows.advance_track(track, after)
    lost = [event for event in events if event.data.get("building") == "civic_centre"]
    assert lost[0].team == "gaul" and lost[0].data["by"] == "sparta"


def test_a_civic_centre_handed_to_gaia_is_credited_to_nobody():
    start = [view(slug, [n], [50 + n], {"civicCentresDestroyed": 0}) for n, slug in enumerate(("gaul", "sparta", "rome"))]
    track, _ = history_rows.advance_track(history_rows.Track(), start)
    after = [view("gaul", [], [], {"civicCentresDestroyed": 0}), *start[1:]]
    _, events = history_rows.advance_track(track, after)
    assert [event.data["by"] for event in events if event.data.get("building") == "civic_centre"] == [None]


def test_the_past_matches_kills_series_is_filled_from_the_ledger_where_the_engine_said_zero(tmp_path):
    connection = sqlite3.connect(tmp_path / "arena.db")
    connection.executescript(
        "CREATE TABLE teams (id INTEGER PRIMARY KEY, slug TEXT, match_id TEXT);"
        "CREATE TABLE snapshots (match_id TEXT, t_game REAL, team_id INTEGER, json TEXT);"
        "CREATE TABLE history_series (match_id TEXT, slug TEXT, t_game REAL, kills INTEGER, losses INTEGER);"
        "CREATE TABLE history_results (match_id TEXT, slug TEXT, kills INTEGER, losses INTEGER);"
    )
    connection.executemany("INSERT INTO teams VALUES (?, ?, 'M')", [(1, "rome"), (2, "gaul")])
    unit = lambda uid, x: {"id": uid, "kind": "unit", "cls": ["infantry"], "x": x, "z": 0, "hp": 1.0}  # noqa: E731
    snapshots = {0.0: ([unit(1, 0)], [unit(9, 10), unit(8, 12)]), 5.0: ([unit(1, 0)], [unit(8, 12)]), 10.0: ([unit(1, 0)], [unit(8, 12)])}
    for t_game, (rome, gaul) in snapshots.items():
        connection.execute("INSERT INTO snapshots VALUES ('M', ?, 1, ?)", (t_game, json.dumps({"units": rome, "buildings": []})))
        connection.execute("INSERT INTO snapshots VALUES ('M', ?, 2, ?)", (t_game, json.dumps({"units": gaul, "buildings": []})))
        for slug in ("rome", "gaul"):
            connection.execute("INSERT INTO history_series VALUES ('M', ?, ?, 0, 0)", (slug, t_game))
    connection.executemany("INSERT INTO history_results VALUES ('M', ?, 0, 0)", [("rome",), ("gaul",)])
    assert backfill_series_kills(connection, "M") == 2
    series = connection.execute("SELECT t_game, kills FROM history_series WHERE slug = 'rome' ORDER BY t_game").fetchall()
    assert series == [(0.0, 0), (5.0, 1), (10.0, 1)]
    assert connection.execute("SELECT kills, losses FROM history_results WHERE slug = 'rome'").fetchone() == (1, 0)
    assert connection.execute("SELECT kills, losses FROM history_results WHERE slug = 'gaul'").fetchone() == (0, 1)
    assert backfill_series_kills(connection, "M") == 0  # a filled series is measured now: left alone


def test_a_civic_centre_lost_between_engine_reads_is_credited_at_the_next_read():
    """Headless repro: Britain's centre vanished at t=1203, the engine was read at 1201 and 1206."""
    start = [view(slug, [n], [50 + n], {"civicCentresDestroyed": 0}) for n, slug in enumerate(("britain", "athens", "rome"))]
    track, _ = history_rows.advance_track(history_rows.Track(), start)
    between = [view("britain", [0], []), view("athens", [1], [51]), view("rome", [2], [52])]  # no engine read
    track, events = history_rows.advance_track(track, between)
    assert not [event for event in events if event.data.get("building")]
    read = [view("britain", [0], [], {"civicCentresDestroyed": 0}), view("athens", [1], [51], {"civicCentresDestroyed": 1}),
            view("rome", [2], [52], {"civicCentresDestroyed": 0})]
    _, events = history_rows.advance_track(track, read)
    assert [(event.team, event.data["by"]) for event in events if event.data.get("building")] == [("britain", "athens")]


def test_the_history_row_takes_the_engines_civic_centre_count():
    """Run 4 finding #17: cc_destroyed (events with a killer) said 0 while civic_centres_destroyed said 1."""
    from team_results import align_centre_counts

    connection = sqlite3.connect(":memory:")
    connection.executescript(
        "CREATE TABLE history_results (match_id TEXT, slug TEXT, cc_destroyed INTEGER);"
        "CREATE TABLE team_match_results (match_id TEXT, slot TEXT, civic_centres_destroyed INTEGER);"
        "INSERT INTO history_results VALUES ('M', 'athens', 0), ('M', 'rome', 2), ('M', 'gaul', 0);"
        "INSERT INTO team_match_results VALUES ('M', 'athens', 1), ('M', 'rome', 2), ('M', 'gaul', NULL);"
    )
    assert align_centre_counts(connection, "M") == 1
    assert dict(connection.execute("SELECT slug, cc_destroyed FROM history_results")) == {"athens": 1, "rome": 2, "gaul": 0}
