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
    1: tr.TeamIdentity(1, "Rome", ("Ana", "Bo"), "rome"),
    2: tr.TeamIdentity(2, "Gaul", ("Cy",), "gaul"),
    3: tr.TeamIdentity(3, "Carthage", ("Di",), "carthage"),
}


def result(match_id, round_no, slot, team_id, sha, placement, result_text, *, points=None, killed=None, food=None, spent=None, peak=None,
           eliminated_t=None, tournament="T1", kind="live", infantry=None, civilians=None, centres=None):
    base = tr.ResultRow(match_id, slot, slot, team_id, kind, sha, placement, result_text, 1.0 if placement == 1 else 0.0, eliminated_t, f"2026-12-18T15:{round_no:02d}:00Z")
    return replace(
        base, tournament_id=tournament, round=round_no, points=points, ended_by="win" if result_text == "win" else "cap",
        units_killed=killed, food_gathered=food, food_spent=spent, wood_spent=spent, peak_population=peak,
        infantry_killed=infantry, civilians_killed=civilians, civic_centres_destroyed=centres,
    )


ROWS = (
    result("R1-M1", 1, "rome", 1, "a1", 1, "win", points=3, killed=10, food=500, spent=100, peak=40, infantry=6, civilians=3, centres=1),
    result("R1-M1", 1, "gaul", 2, "b1", 2, "loss", points=2, killed=4, food=300, spent=50, peak=30, infantry=4, civilians=0, centres=0),
    result("R1-M1", 1, "sparta", None, "", 3, "eliminated", points=1, eliminated_t=600.0, infantry=9, civilians=0, centres=0),
    result("R2-M1", 2, "gaul", 2, "b2", 1, "win", points=3, killed=5, food=200, peak=55, infantry=2, civilians=1, centres=1),
    result("R2-M1", 2, "rome", 1, "a1", 2, "loss", points=2, killed=9, infantry=3, civilians=0, centres=0),
    result("R2-M1", 2, "sparta", None, "", 3, "eliminated", points=1, eliminated_t=420.0, infantry=0, civilians=0, centres=0),
    # Other tournament and the practice lane: never mixed in.
    result("OLD", 1, "rome", 1, "a0", 1, "win", points=3, tournament="T0", infantry=50),
    result("S1", 1, "rome", 1, "a2", 1, "win", points=3, kind="scrimmage", infantry=50),
)


def standings(rows=ROWS, **options):
    return {row.slot: row for row in tr.tournament_standings(rows, TEAMS, "T1", slot_names={"sparta": "Sparta"}, **options)}


def test_the_four_main_metrics_are_summed_per_team_and_rank_by_rounds_won_then_points_then_kills():
    """Mason, Dec 17: the main metrics are infantry kills, civilian kills, civic centres destroyed, rounds won.
    Run 4 finding #5: ranked by infantry first, round 1's winner was listed 8th of 8. The rank follows
    rounds won, then points, then the three kill metrics."""
    table = standings()
    rome, gaul, sparta = table["rome"], table["gaul"], table["sparta"]
    assert (rome.infantry_killed, rome.civilians_killed, rome.civic_centres_destroyed, rome.rounds_won) == (9, 3, 1, 1)
    assert (gaul.infantry_killed, gaul.civilians_killed, gaul.civic_centres_destroyed, gaul.rounds_won) == (6, 1, 1, 1)
    assert (sparta.infantry_killed, sparta.rounds_won) == (9, 0)
    # rome and gaul: 1 round won and 5 points each, rome's 9 infantry beat gaul's 6; sparta's 9 infantry won no round.
    assert [row.slot for row in sorted(table.values(), key=lambda row: row.rank)] == ["rome", "gaul", "sparta"]


def test_the_name_breaks_a_tie_on_rounds_points_and_kills():
    rows = tuple(replace(row, infantry_killed=0, civilians_killed=0, civic_centres_destroyed=0) for row in ROWS)
    table = standings(rows)
    rome, gaul = table["rome"], table["gaul"]
    assert (rome.points, rome.rounds_won, gaul.points, gaul.rounds_won) == (5, 1, 5, 1)
    assert [row.slot for row in sorted(table.values(), key=lambda row: row.rank)] == ["gaul", "rome", "sparta"]  # then name


def test_stats_sum_only_what_was_measured_and_unknown_stays_unknown():
    rome = standings()["rome"]
    assert (rome.units_killed, rome.food_gathered, rome.peak_population) == (19, 500, 40)
    assert rome.food_spent == 100 and rome.resources_spent == 200
    assert rome.buildings_lost is None and rome.stone_gathered is None


def test_every_slot_is_a_team_people_or_not_and_other_tournaments_and_practice_do_not_count():
    """Live R1-M1: nobody had joined, so the standings were empty. A team IS the nation slot."""
    table = standings()
    assert set(table) == {"rome", "gaul", "sparta"}
    assert table["sparta"].name == "Sparta" and table["sparta"].members == () and table["sparta"].workshop_team_id is None
    assert table["rome"].name == "Rome" and table["rome"].members == ("Ana", "Bo") and table["rome"].matches == 2


def test_bot_versions_follow_the_team():
    gaul = standings()["gaul"]
    assert gaul.versions == (1, 2) and gaul.nations == ("gaul",)
    assert [(r.round, r.placement, r.points, r.version_no) for r in gaul.rounds] == [(1, 2, 2, 1), (2, 1, 3, 2)]


def test_missing_points_fall_back_to_placement_points():
    rows = tuple(replace(row, points=None) for row in ROWS)
    assert standings(rows)["rome"].points == 5
    assert tr.placement_points(1, 8) == 8 and tr.placement_points(8, 8) == 1


def test_playing_teams_without_a_match_get_an_empty_line_at_the_bottom():
    table = standings(include_slots=["carthage"])
    late = table["carthage"]
    assert late.matches == 0 and late.points == 0 and late.rank == 4 and late.average_score is None
    assert late.members == ("Di",)


def test_latest_tournament_is_the_one_of_the_newest_main_result():
    assert tr.latest_tournament_id(ROWS) == "T1"
    assert tr.latest_tournament_id(ROWS, kind="scrimmage") == "T1"
    assert tr.latest_tournament_id(()) is None


def test_standing_json_has_names_and_versions_but_no_hash():
    text = json.dumps(tr.standing_to_json(standings()["rome"]))
    assert '"Rome"' in text and '"versions": [2]' in text and '"infantry_killed": 9' in text and '"rounds_won": 1' in text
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
        "SELECT rank, slot, name, members, infantry_killed, civilians_killed, civic_centres_destroyed, rounds_won, points, "
        "units_killed, resources_spent, versions FROM tournament_standings WHERE tournament_id = 'T1' AND kind = 'live' ORDER BY rank"
    ).fetchall()
    assert board[0] == (1, "rome", "Rome", "Ana, Bo", 9, 3, 1, 1, 5, 19, 200, "2")  # a0 (tournament T0) was its version 1
    assert [row[1] for row in board] == ["rome", "gaul", "sparta"]
    scopes = set(public.execute("SELECT tournament_id, kind FROM tournament_standings"))
    assert scopes == {("T1", "live"), ("T0", "live"), ("T1", "scrimmage")}
    per_match = public.execute(
        "SELECT round, points, units_killed, food_gathered, peak_population, infantry_killed, civilians_killed, civic_centres_destroyed "
        "FROM team_match_results_public WHERE match_id = 'R1-M1' AND slot = 'rome'"
    ).fetchone()
    assert per_match == (1, 3, 10, 500, 40, 6, 3, 1)
    everything = " ".join(str(value) for table in ("tournament_standings", "team_match_results_public") for found in public.execute(f"SELECT * FROM {table}") for value in found)
    assert not {"a0", "a1", "a2", "b1", "b2"} & set(everything.replace(",", " ").split())
    public.close()


def test_public_columns_include_every_006_statistic():
    columns = public_columns()
    for name in tr.STAT_COLUMNS:
        assert name in columns["team_match_results_public"], name
    assert {"points", "wins", "resources_spent", "versions"} <= set(columns["tournament_standings"])
