"""Tournament standings (Mason's tournament of rounds): per team of people, per match and cumulative.

Rules in `arena/team_records.py` (`tournament_standings`), published to `arena_public.db` as
`tournament_standings` and the 006 columns of `team_match_results_public`. No hashes, no keys.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import replace

from arena import team_records as tr
from arena.db import connect, migrate
from arena.public_db import build_public_db, public_columns

TEAMS = {
    1: tr.TeamIdentity(1, "Red Wolves", ("Ana", "Bo"), "rome"),
    2: tr.TeamIdentity(2, "Blue Herons", ("Cy",), "gaul"),
    3: tr.TeamIdentity(3, "Late Joiners", ("Di",), "sparta"),
}


def result(match_id, round_no, slot, team_id, sha, placement, result_text, *, points=None, killed=None, food=None, spent=None, peak=None, eliminated_t=None, tournament="T1", kind="live"):
    base = tr.ResultRow(match_id, slot, slot, team_id, kind, sha, placement, result_text, 1.0 if placement == 1 else 0.0, eliminated_t, f"2026-12-18T15:{round_no:02d}:00Z")
    return replace(
        base, tournament_id=tournament, round=round_no, points=points, ended_by="win" if result_text == "win" else "cap",
        units_killed=killed, food_gathered=food, food_spent=spent, wood_spent=spent, peak_population=peak,
    )


ROWS = (
    result("R1-M1", 1, "rome", 1, "a1", 1, "win", points=3, killed=10, food=500, spent=100, peak=40),
    result("R1-M1", 1, "gaul", 2, "b1", 2, "loss", points=2, killed=4, food=300, spent=50, peak=30),
    result("R1-M1", 1, "sparta", None, "", 3, "eliminated", points=1, eliminated_t=600.0),
    result("R2-M1", 2, "gaul", 1, "a2", 2, "loss", points=2, killed=5, food=200, peak=55),
    result("R2-M1", 2, "rome", 2, "b1", 1, "win", points=3, killed=9),
    result("R2-M1", 2, "sparta", None, "", 3, "eliminated", points=1, eliminated_t=420.0),
    # Same team, other tournament and the practice lane: never mixed in.
    result("OLD", 1, "rome", 2, "b0", 1, "win", points=3, tournament="T0"),
    result("S1", 1, "rome", 1, "a2", 1, "win", points=3, kind="scrimmage"),
)


def standings(rows=ROWS, **options):
    return {row.name: row for row in tr.tournament_standings(rows, TEAMS, "T1", **options)}


def test_points_are_summed_across_rounds_and_rank_breaks_ties_on_wins_then_score():
    table = standings()
    red, blue = table["Red Wolves"], table["Blue Herons"]
    assert (red.points, red.wins, blue.points, blue.wins) == (5, 1, 5, 1)
    assert [row.rank for row in sorted(table.values(), key=lambda row: row.rank)] == [1, 2]
    assert red.rank == 1  # same points and wins; more units killed (15 vs 13)


def test_stats_sum_only_what_was_measured_and_unknown_stays_unknown():
    red = standings()["Red Wolves"]
    assert (red.units_killed, red.food_gathered, red.peak_population) == (15, 700, 55)
    assert red.food_spent == 100 and red.resources_spent == 200
    assert red.buildings_lost is None and red.stone_gathered is None


def test_house_bots_other_tournaments_and_the_practice_lane_do_not_count():
    table = standings()
    assert set(table) == {"Red Wolves", "Blue Herons"}
    assert table["Blue Herons"].matches == 2 and table["Red Wolves"].matches == 2


def test_bot_versions_and_nations_follow_the_team():
    red = standings()["Red Wolves"]
    assert red.versions == (1, 2) and red.nations == ("rome", "gaul")
    assert [(r.round, r.placement, r.points, r.version_no) for r in red.rounds] == [(1, 1, 3, 1), (2, 2, 2, 2)]


def test_missing_points_fall_back_to_placement_points():
    rows = tuple(replace(row, points=None) for row in ROWS)
    assert standings(rows)["Red Wolves"].points == 5
    assert tr.placement_points(1, 8) == 8 and tr.placement_points(8, 8) == 1


def test_joined_teams_without_a_match_get_an_empty_line_at_the_bottom():
    table = standings(include_team_ids=[3])
    late = table["Late Joiners"]
    assert late.matches == 0 and late.points == 0 and late.rank == 3 and late.average_score is None


def test_latest_tournament_is_the_one_of_the_newest_main_result():
    assert tr.latest_tournament_id(ROWS) == "T1"
    assert tr.latest_tournament_id(ROWS, kind="scrimmage") == "T1"
    assert tr.latest_tournament_id(()) is None


def test_standing_json_has_names_and_versions_but_no_hash():
    text = json.dumps(tr.standing_to_json(standings()["Red Wolves"]))
    assert "Red Wolves" in text and '"versions": [1, 2]' in text
    assert '"a1"' not in text and '"a2"' not in text


def seed(path) -> sqlite3.Connection:
    connection = connect(path)
    migrate(connection)
    for team_id, team in TEAMS.items():
        connection.execute(
            "INSERT INTO workshop_teams (id, name, name_folded, members_json, key_slug, slot) VALUES (?, ?, ?, ?, ?, ?)",
            (team_id, team.name, team.name.casefold(), json.dumps(list(team.members)), team.slot, team.slot),
        )
    for match_id, kind, ended_at in {(row.match_id, row.kind, row.ended_at) for row in ROWS}:
        connection.execute("INSERT INTO matches (id, status, kind, ended_at, ended_by) VALUES (?, 'ended', ?, ?, 'win')", (match_id, kind, ended_at))
    for row in ROWS:
        values = {column: getattr(row, column) for column in tr.RESULT_COLUMNS}
        connection.execute(
            f"INSERT INTO team_match_results ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})", tuple(values.values())
        )
    connection.commit()
    return connection


def test_old_databases_without_the_006_columns_still_load(tmp_path):
    connection = sqlite3.connect(tmp_path / "old.db")
    connection.execute(f"CREATE TABLE team_match_results ({', '.join(tr.BASE_COLUMNS)})")
    connection.execute("INSERT INTO team_match_results VALUES ('m', 'rome', 'rome', 1, 'live', '', 1, 'win', 1.0, NULL, NULL)")
    loaded = tr.load_result_rows(connection)
    assert loaded[0].tournament_id is None and loaded[0].units_killed is None


def test_public_db_publishes_standings_and_the_006_columns_without_hashes(tmp_path):
    connection = seed(tmp_path / "arena.db")
    assert tr.load_result_rows(connection, kind="live")[0].tournament_id in ("T0", "T1")
    build_public_db(connection, tmp_path / "arena_public.db")
    connection.close()
    public = sqlite3.connect(tmp_path / "arena_public.db")
    board = public.execute(
        "SELECT rank, name, members, points, wins, units_killed, resources_spent, versions FROM tournament_standings "
        "WHERE tournament_id = 'T1' AND kind = 'live' ORDER BY rank"
    ).fetchall()
    assert board[0] == (1, "Red Wolves", "Ana, Bo", 5, 1, 15, 200, "1, 2")
    scopes = set(public.execute("SELECT tournament_id, kind FROM tournament_standings"))
    assert scopes == {("T1", "live"), ("T0", "live"), ("T1", "scrimmage")}
    per_match = public.execute(
        "SELECT round, points, units_killed, food_gathered, peak_population FROM team_match_results_public WHERE match_id = 'R1-M1' AND slot = 'rome'"
    ).fetchone()
    assert per_match == (1, 3, 10, 500, 40)
    everything = " ".join(str(value) for table in ("tournament_standings", "team_match_results_public") for found in public.execute(f"SELECT * FROM {table}") for value in found)
    assert not {"a1", "a2", "b1", "b0"} & set(everything.replace(",", " ").split())
    public.close()


def test_public_columns_include_every_006_statistic():
    columns = public_columns()
    for name in tr.STAT_COLUMNS:
        assert name in columns["team_match_results_public"], name
    assert {"points", "wins", "resources_spent", "versions"} <= set(columns["tournament_standings"])
