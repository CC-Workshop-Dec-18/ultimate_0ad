"""Stats roll up by team of people (arena/team_records.py) and reach arena_public.db without hashes."""

from __future__ import annotations

import json
import sqlite3

from arena import team_records as tr
from arena.db import connect, migrate
from arena.public_db import build_public_db
from arena.tournament_view import payload

TEAMS = {
    1: tr.TeamIdentity(1, "Red Wolves", ("Ana", "Bo"), "rome"),
    2: tr.TeamIdentity(2, "Blue Herons", ("Cy",), "gaul"),
}


def row(match_id, slot, team_id, kind, sha, placement, result, score, ended_at):
    return tr.ResultRow(match_id, slot, slot[:4], team_id, kind, sha, placement, result, score, None, ended_at)


ROWS = (
    row("m1", "rome", 1, "live", "a1", 1, "win", 1.0, "2026-12-18T15:00:00Z"),
    row("m1", "gaul", 2, "live", "b1", 2, "eliminated", 0.0, "2026-12-18T15:00:00Z"),
    row("s1", "rome", 1, "scrimmage", "a2", 2, "eliminated", 0.0, "2026-12-18T15:05:00Z"),
    row("s1", "gaul", 2, "scrimmage", "b1", 1, "win", 1.0, "2026-12-18T15:05:00Z"),
    # Next round the teams swapped nations: stats still follow the team.
    row("m2", "gaul", 1, "live", "a2", 1, "win", 1.0, "2026-12-18T15:30:00Z"),
    row("m2", "rome", 2, "live", "b1", 2, "loss", 0.0, "2026-12-18T15:30:00Z"),
    row("m2", "sparta", None, "live", "", 3, "eliminated", 0.0, "2026-12-18T15:30:00Z"),
)


def records_by(rows=ROWS):
    return {(record.workshop_team_id, record.kind): record for record in tr.team_records(rows, TEAMS)}


def test_records_follow_the_team_across_nations():
    red_live = records_by()[(1, "live")]
    assert (red_live.games, red_live.wins, red_live.losses) == (2, 2, 0)
    assert red_live.nations == ("rome", "gaul") and red_live.members == ("Ana", "Bo")


def test_main_and_scrimmage_records_are_kept_apart():
    records = records_by()
    assert records[(2, "scrimmage")].wins == 1 and records[(2, "live")].wins == 0


def test_average_score_and_placement():
    blue_live = records_by()[(2, "live")]
    assert blue_live.average_score == 0.0 and blue_live.average_placement == 2.0 and blue_live.best_placement == 2


def test_house_bot_rows_count_for_no_team():
    assert all(record.workshop_team_id in TEAMS for record in tr.team_records(ROWS, TEAMS))


def test_versions_are_numbered_per_team_by_first_appearance_across_kinds():
    numbers = tr.version_numbers(ROWS)
    assert numbers[(1, "a1")] == 1 and numbers[(1, "a2")] == 2 and numbers[(2, "b1")] == 1
    assert tr.version_of(ROWS[-1], numbers) == tr.STARTER_VERSION


def test_version_records_split_by_kind():
    versions = {(v.workshop_team_id, v.kind, v.version_no): v for v in tr.version_records(ROWS, TEAMS)}
    assert versions[(1, "live", 1)].wins == 1 and versions[(1, "live", 2)].wins == 1
    assert versions[(1, "scrimmage", 2)].losses == 1


def seed(path) -> sqlite3.Connection:
    connection = connect(path)
    migrate(connection)
    for team_id, team in TEAMS.items():
        connection.execute(
            "INSERT INTO workshop_teams (id, name, name_folded, members_json, key_slug, slot) VALUES (?, ?, ?, ?, ?, ?)",
            (team_id, team.name, team.name.casefold(), json.dumps(list(team.members)), team.slot, team.slot),
        )
    for match_id, kind, ended_at in {(r.match_id, r.kind, r.ended_at) for r in ROWS}:
        connection.execute("INSERT INTO matches (id, status, kind, ended_at, ended_by) VALUES (?, 'ended', ?, ?, 'win')", (match_id, kind, ended_at))
    connection.execute("INSERT INTO matches (id, status, kind) VALUES ('running1', 'running', 'live')")
    for r in ROWS:
        connection.execute(
            f"INSERT INTO team_match_results ({', '.join(tr.BASE_COLUMNS)}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (r.match_id, r.slot, r.civ, r.workshop_team_id, r.kind, r.bot_sha256, r.placement, r.result, r.score, r.eliminated_t, r.ended_at),
        )
    connection.execute(
        f"INSERT INTO team_match_results ({', '.join(tr.BASE_COLUMNS)}) VALUES ('running1', 'rome', 'rome', 1, 'live', 'a2', 1, 'win', 1.0, NULL, NULL)"
    )
    connection.commit()
    return connection


def test_public_db_has_team_tables_by_name_and_no_hashes(tmp_path):
    connection = seed(tmp_path / "arena.db")
    build = build_public_db(connection, tmp_path / "arena_public.db")
    connection.close()
    public = sqlite3.connect(tmp_path / "arena_public.db")
    records = public.execute("SELECT name, members, kind, games, wins, losses FROM team_records ORDER BY name, kind").fetchall()
    assert ("Red Wolves", "Ana, Bo", "live", 2, 2, 0) in records
    assert ("Blue Herons", "Cy", "scrimmage", 1, 1, 0) in records
    match_ids = {match_id for (match_id,) in public.execute("SELECT match_id FROM team_match_results_public")}
    assert "running1" not in match_ids and build.counts["team_match_results_public"] == len(ROWS)
    everything = " ".join(
        str(value)
        for table in ("workshop_teams_public", "team_match_results_public", "team_records", "team_version_records")
        for found in public.execute(f"SELECT * FROM {table}")
        for value in found
    )
    assert "a1" not in everything.split() and "b1" not in everything.split()
    versions = public.execute("SELECT version_no FROM team_version_records WHERE name = 'Red Wolves' AND kind = 'live' ORDER BY 1").fetchall()
    assert versions == [(1,), (2,)]
    public.close()


def test_tournament_page_shows_team_boards_per_kind(tmp_path):
    connection = seed(tmp_path / "arena.db")
    build_public_db(connection, tmp_path / "arena_public.db")
    connection.close()
    page = payload(tmp_path / "arena_public.db")
    assert [team["name"] for team in page["teams"]["live"]] == ["Red Wolves", "Blue Herons"]
    assert [team["name"] for team in page["teams"]["scrimmage"]][0] == "Blue Herons"
    assert page["team_versions"]


def test_the_runners_starter_marker_is_not_a_team_version():
    """Regression: a starter pin is recorded as bot_sha 'starter'; it was counted as the team's v1,
    so a later real upload became v2 and practice results showed the starter as 'bot v1'."""
    rows = [
        tr.ResultRow("S1", "maurya", "maur", 5, "scrimmage", "starter", 5, "loss", 0.4, None, "2026-12-17T17:04:00Z"),
        tr.ResultRow("R1", "maurya", "maur", 5, "live", "64e98ba6", 3, "loss", 0.7, None, "2026-12-17T17:05:00Z"),
    ]
    numbers = tr.version_numbers(rows)
    assert tr.is_starter_bot("starter") and tr.is_starter_bot(None) and not tr.is_starter_bot("64e98ba6")
    assert [tr.version_of(row, numbers) for row in rows] == [tr.STARTER_VERSION, 1]
