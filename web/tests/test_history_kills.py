"""History pages read kills and losses from team_match_results, like the standings and the round reveal."""

from __future__ import annotations

import sqlite3

from arena.history import MatchRecord, TeamResult
from arena.season import match_highlights
from web.history import kill_counts_by_match, with_kill_counts, with_kills_from_results


def result(slug: str, placement: int, kills: int = 0, losses: int = 0) -> TeamResult:
    return TeamResult(slug, slug.title(), "#888", "", placement, "win" if placement == 1 else "loss", None,
                      kills, losses, 0, 0, 0, 0, 0, 0, 0, 0, 0)


def record(*results: TeamResult) -> MatchRecord:
    return MatchRecord("R1-M1", "map", 1, "ended", None, None, None, 300.0, results[0].slug, results)


def database() -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:")
    connection.execute("CREATE TABLE team_match_results (match_id TEXT, slot TEXT, units_killed INTEGER, units_lost INTEGER)")
    connection.executemany("INSERT INTO team_match_results VALUES (?, ?, ?, ?)",
                           [("R1-M1", "gaul", 111, 31), ("R1-M1", "rome", 12, 90), ("R1-M1", "persia", None, None)])
    return connection


def test_kills_come_from_the_team_results_not_the_death_ledger():
    shown = with_kills_from_results(database(), [record(result("gaul", 1), result("rome", 2), result("persia", 3, kills=4, losses=5))])[0]
    assert [(team.slug, team.kills, team.losses) for team in shown.results] == [("gaul", 111, 31), ("rome", 12, 90), ("persia", 4, 5)]
    top = match_highlights(shown).top_killer
    assert top is not None and top.slug == "gaul" and top.value == 111


def test_unmeasured_or_missing_rows_keep_what_the_record_had():
    original = record(result("gaul", 1, kills=7, losses=2))
    assert with_kill_counts(original, {}) is original
    assert with_kill_counts(original, {"gaul": (None, None)}).results[0].kills == 7
    assert kill_counts_by_match(None, ["R1-M1"]) == {}
    assert kill_counts_by_match(sqlite3.connect(":memory:"), ["R1-M1"]) == {}  # before the table exists
