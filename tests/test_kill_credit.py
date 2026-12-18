"""The main metrics credit the KILLER's team (regression: "infantry kills are not properly counted").

Athens holds its civic centre; its arrows kill three Roman soldiers and a Roman woman, and Athens
destroys the Roman civic centre. Rome kills nothing. Persia kills nothing either, but one of its
soldiers stands right where the Romans fall, so the snapshot ledger (nearest rival unit) would credit
Persia. The engine's counters say who really made each kill (0 A.D. R28 Health.KilledBy credits the
killer's player: units, towers and civic centres alike), and a real engine 0 stays 0.
"""

import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "live"))
sys.path.insert(0, str(ROOT))

from arena import db, team_records  # noqa: E402
from team_results import backfill_deaths, engine_stat_columns, record_team_results  # noqa: E402

MAIN = ("infantry_killed", "civilians_killed", "civic_centres_destroyed")

# StatisticsTracker.GetStatistics() as R28 reports it (`total` stays 0, the class counters count).
ENGINE = {
    "athens": {
        "enemyUnitsKilled": {"total": 0, "Unit": 4, "Infantry": 3, "Worker": 4, "Cavalry": 0, "Siege": 0, "Ship": 0},
        "unitsLost": {"total": 0, "Unit": 0},
        "enemyBuildingsDestroyed": {"total": 0, "Structure": 1, "CivCentre": 1},
        "buildingsLost": {"total": 0, "Structure": 0},
    },
    "rome": {
        "enemyUnitsKilled": {"total": 0, "Unit": 0, "Infantry": 0, "Worker": 0, "Cavalry": 0, "Siege": 0, "Ship": 0},
        "unitsLost": {"total": 0, "Unit": 4, "Infantry": 3},
        "enemyBuildingsDestroyed": {"total": 0, "Structure": 0, "CivCentre": 0},
        "buildingsLost": {"total": 0, "Structure": 1, "CivCentre": 1},
    },
    "persia": {
        "enemyUnitsKilled": {"total": 0, "Unit": 0, "Infantry": 0, "Worker": 0, "Cavalry": 0, "Siege": 0, "Ship": 0},
        "unitsLost": {"total": 0, "Unit": 0},
        "enemyBuildingsDestroyed": {"total": 0, "Structure": 0, "CivCentre": 0},
        "buildingsLost": {"total": 0, "Structure": 0},
    },
}


def test_engine_counters_credit_the_killer_and_a_team_that_killed_nothing_has_zero():
    athens, rome = engine_stat_columns(ENGINE["athens"]), engine_stat_columns(ENGINE["rome"])
    assert tuple(athens[name] for name in MAIN) == (3, 1, 1)
    assert tuple(rome[name] for name in MAIN) == (0, 0, 0)
    assert (rome["units_lost"], rome["buildings_lost"]) == (4, 1)


def test_a_captured_civic_centre_counts_as_destroyed_for_the_capturer():
    stats = {"enemyBuildingsDestroyed": {"Structure": 0, "CivCentre": 0}, "buildingsCaptured": {"Structure": 1, "CivCentre": 1}}
    assert engine_stat_columns(stats)["civic_centres_destroyed"] == 1


def unit(uid, x, cls):
    return {"id": uid, "kind": "unit", "cls": list(cls), "x": x, "z": 0, "hp": 1.0}


def match_database(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    db.migrate(connection)
    connection.execute(
        "INSERT INTO matches (id, status, ended_at, kind, tournament_id, round, ended_by) "
        "VALUES ('M', 'ended', '2026-12-18T10:05:00Z', 'live', 'T1', 1, 'win')"
    )
    for player, (slug, placement, result) in enumerate((("athens", 1, "win"), ("persia", 2, "loss"), ("rome", 3, "loss")), start=1):
        connection.execute("INSERT INTO teams (id, slug, name, match_id, player_id) VALUES (?, ?, ?, 'M', ?)", (player, slug, slug.title(), player))
        connection.execute(
            "INSERT INTO history_results VALUES ('M', ?, ?, NULL, ?, ?, ?, NULL, 0, 0, 0, 0, 0, 0, 5, 3, 1, 0, 0)",
            (slug, slug.title(), slug, placement, result),
        )
    athens = {"units": [unit(1, 900, ("infantry", "melee"))], "buildings": [{"id": 10, "kind": "civic_centre", "x": 40, "z": 0, "hp": 1.0}]}
    persia = {"units": [unit(2, 12, ("infantry", "ranged"))], "buildings": [{"id": 20, "kind": "civic_centre", "x": 1500, "z": 0}]}
    rome_then = {
        "units": [unit(30, 10, ("infantry", "ranged")), unit(31, 11, ("infantry", "ranged")), unit(32, 13, ("infantry", "melee")),
                  unit(33, 14, ("worker",)), unit(34, 800, ("worker",))],
        "buildings": [{"id": 39, "kind": "civic_centre", "x": 15, "z": 0, "hp": 0.1}],
    }
    rome_after = {"units": [unit(34, 800, ("worker",))], "buildings": []}
    for t_game, rome in ((0.0, rome_then), (5.0, rome_after), (10.0, rome_after)):
        for team_id, snapshot in ((1, athens), (2, persia), (3, rome)):
            connection.execute("INSERT INTO snapshots (match_id, t_game, team_id, json) VALUES ('M', ?, ?, ?)", (t_game, team_id, json.dumps(snapshot)))
    connection.commit()
    return connection


def main_metrics(connection: sqlite3.Connection) -> dict[str, tuple]:
    return {row[0]: tuple(row[1:]) for row in connection.execute(f"SELECT slot, {', '.join(MAIN)} FROM team_match_results")}


def test_recorded_results_and_standings_credit_the_killer_not_the_bystander(tmp_path):
    connection = match_database(tmp_path / "arena.db")
    assert record_team_results(connection, "M", ENGINE) == 3
    assert main_metrics(connection) == {"athens": (3, 1, 1), "rome": (0, 0, 0), "persia": (0, 0, 0)}

    standings = team_records.tournament_standings(team_records.load_result_rows(connection), {}, "T1")
    by_slot = {row.slot: row for row in standings}
    assert (by_slot["athens"].infantry_killed, by_slot["athens"].civilians_killed, by_slot["athens"].civic_centres_destroyed) == (3, 1, 1)
    assert (by_slot["rome"].infantry_killed, by_slot["persia"].infantry_killed) == (0, 0)

    assert backfill_deaths(connection, "M") == 0  # the backfill leaves real engine zeros alone too
    assert main_metrics(connection)["persia"] == (0, 0, 0)


def test_with_dead_engine_counters_the_snapshot_ledger_still_fills_in(tmp_path):
    """The Dec 17 rehearsals: every engine counter read 0. Then the snapshots are all there is."""
    connection = match_database(tmp_path / "arena.db")
    dead = {slug: {"enemyUnitsKilled": {"Unit": 0}, "unitsLost": {"Unit": 0}} for slug in ENGINE}
    record_team_results(connection, "M", dead)
    losses = {row[0]: row[1] for row in connection.execute("SELECT slot, units_lost FROM team_match_results")}
    assert losses["rome"] == 4 and sum(main_metrics(connection)["persia"]) > 0
