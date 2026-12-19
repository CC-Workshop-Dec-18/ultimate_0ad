"""The organiser's End match (admin POST /api/admin/action/end) gives the round to placement 1 by the score
tiebreak, like the time cap (T20261219-011632 R1-M1-7: Athens placed 1st, 2 points, 0 round wins)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "live"))

from arena import db as arena_db  # noqa: E402
from runner.service import ORGANISER_END_TEXT, match_ended_by  # noqa: E402
from tools import fix_admin_ended_round as fix  # noqa: E402
from web import tournament_pages as tp  # noqa: E402


def test_end_match_is_stored_as_the_score_tiebreak_the_schema_allows():
    assert match_ended_by(True, False, "rome") == "cap"
    assert match_ended_by(False, True, "athens") == "cap"  # End match: decided on score
    assert match_ended_by(False, True, None) is None  # nobody standing: nobody wins
    assert match_ended_by(False, False, "rome") == "win" and match_ended_by(False, False, None) is None
    assert ORGANISER_END_TEXT == tp.ORGANISER_END_TEXT == fix.ORGANISER_END_TEXT


def test_how_an_organiser_ended_match_reads():
    assert tp.how_it_ended("admin", "athens") == "Ended by organiser: score tiebreak"
    assert tp.how_it_ended("admin", None) == "Stopped by the organiser"
    assert tp.how_it_ended("cap", "rome") == "Time cap: score tiebreak"


def seeded(tmp_path):
    connection = arena_db.connect(tmp_path / "arena.db")
    arena_db.migrate(connection)
    for match_id, round_no in (("R1-M1-7", 1), ("R2-M1-5", 2)):
        connection.execute("INSERT INTO matches (id, status, round, kind, tournament_id) VALUES (?, 'ended', ?, 'live', 'T1')", (match_id, round_no))
        connection.execute("INSERT INTO events (match, t_game, t_wall, kind, text) VALUES (?, 600, '0', 'runner', 'match started')", (match_id,))
    present = {row[1] for row in connection.execute("PRAGMA table_info(history_results)")}
    for slug, name, placement in (("athens", "Athens", 1), ("rome", "Rome", 2)):
        row = {"match_id": "R1-M1-7", "slug": slug, "name": name, "placement": placement, "result": "loss",
               **dict.fromkeys(("kills", "losses", "food", "wood", "stone", "metal", "pop_peak", "army_peak",
                                "buildings_peak", "cc_destroyed", "cc_lost"), 0)}
        row = {key: value for key, value in row.items() if key in present}
        connection.execute(f"INSERT INTO history_results ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
        connection.execute("INSERT INTO team_match_results (match_id, slot, placement, result, points, kind, round, tournament_id, score) "
                           "VALUES ('R1-M1-7', ?, ?, 'loss', ?, 'live', 1, 'T1', 0.0)", (slug, placement, 3 - placement))
    connection.execute("UPDATE matches SET winner_team = 'rome', ended_by = 'cap' WHERE id = 'R2-M1-5'")
    connection.commit()
    return connection


def test_the_fix_gives_an_old_organiser_ended_match_its_round_win(tmp_path):
    connection = seeded(tmp_path)
    plan = fix.plan_fix(fix.read_facts(connection, "R1-M1-7"))
    assert plan == fix.FixPlan("R1-M1-7", "athens")
    assert "already has a winner" in fix.plan_fix(fix.read_facts(connection, "R2-M1-5"))
    fix.apply_fix(connection, plan, 1797645000.0)
    results = {row[0]: (row[1], row[2], row[3]) for row in connection.execute(
        "SELECT slot, result, points, ended_by FROM team_match_results WHERE match_id = 'R1-M1-7'")}
    assert results == {"athens": ("win", 2, "cap"), "rome": ("loss", 1, "cap")}  # points unchanged
    rounds = {match.round: (match.winner, tp.how_it_ended(match.ended_by, match.winner)) for match in tp.load_round_matches(connection, "T1")}
    assert rounds == {1: ("athens", "Ended by organiser: score tiebreak"), 2: ("rome", "Time cap: score tiebreak")}
    assert "already has a winner" in fix.plan_fix(fix.read_facts(connection, "R1-M1-7"))  # running it twice does nothing


def test_the_fix_refuses_a_running_match_or_an_eliminated_first(tmp_path):
    assert "not ended" in fix.plan_fix(fix.MatchFacts("R4", "running", None, None, "rome", "loss"))
    assert "eliminated" in fix.plan_fix(fix.MatchFacts("R5", "ended", None, None, "rome", "eliminated"))
    assert "not by the organiser" in fix.plan_fix(fix.MatchFacts("R6", "ended", None, "win", "rome", "loss"))
