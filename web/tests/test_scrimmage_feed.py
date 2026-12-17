"""web/scrimmage_feed.py: a team sees its own practice games and its own rejects, newest first."""

from __future__ import annotations

from arena.team_records import ResultRow
from web.scrimmage_feed import BotEvent, build_scrimmage_games, is_own_row


def row(match_id, slot, team_id, kind="scrimmage", ended_at="2026-12-18T15:00:00Z", sha="a"):
    return ResultRow(match_id, slot, slot, team_id, kind, sha, 1, "win", 1.0, None, ended_at)


def test_a_joined_team_owns_rows_by_team_id_whatever_the_nation():
    assert is_own_row(row("s1", "gaul", 7), 7, "rome")
    assert not is_own_row(row("s1", "rome", 8), 7, "rome")


def test_a_key_with_no_team_owns_only_house_rows_of_its_slot():
    assert is_own_row(row("s1", "rome", None), None, "rome")
    assert not is_own_row(row("s1", "rome", 3), None, "rome")


def test_reject_events_are_told_apart_from_bot_errors():
    assert BotEvent(1.0, "order rejected: not yours").is_reject
    assert not BotEvent(1.0, "act() raised KeyError").is_reject


def test_games_are_newest_first_limited_and_live_games_excluded():
    rows = [
        row("s1", "rome", 7, ended_at="2026-12-18T15:00:00Z"),
        row("live1", "rome", 7, kind="live", ended_at="2026-12-18T15:05:00Z"),
        row("s2", "rome", 7, ended_at="2026-12-18T15:10:00Z", sha="b"),
        row("s3", "rome", 7, ended_at="2026-12-18T15:20:00Z", sha="b"),
    ]
    events = {("s3", "rome"): [BotEvent(5.0, "order rejected: x"), BotEvent(6.0, "timeout")]}
    games = build_scrimmage_games(rows, 7, "rome", {"s3": 8}, {"s3": (600.0, "cap")}, events, limit=2)
    assert [game.match_id for game in games] == ["s3", "s2"]
    assert games[0].version_no == 2 and games[0].reject_count == 1 and games[0].error_count == 1
    assert games[0].teams_in_match == 8 and games[0].ended_by == "cap"


def test_each_game_names_the_upload_it_played():
    """Regression: a team could not tell whether a practice game used its newest upload."""
    rows = [row("s1", "rome", 7, sha="hash-one"), row("s2", "rome", 7, ended_at="2026-12-18T15:10:00Z", sha="")]
    games = build_scrimmage_games(rows, 7, "rome", {}, {}, {})
    assert [(game.match_id, game.bot_hash) for game in games] == [("s2", None), ("s1", "hash-one")]
