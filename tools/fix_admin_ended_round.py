"""Give a match the organiser ended (admin 'End match', before the fix) its round win.

Before the fix, End match recorded winner=None: the placement-1 team got its points but no round win
(T20261219-011632 round 1, R1-M1-7: Athens 1st, 2 points, 0 round wins). The fix makes End match
award the round to placement 1 by the score tiebreak, like the time cap: ended_by='cap' (the matches
CHECK allows only 'win' and 'cap') plus a runner event "ended by the organiser: <team> wins on score",
from which the pages say "Ended by organiser: score tiebreak". This tool applies the same to one old match.

    python tools/fix_admin_ended_round.py --db <arena.db> --match R1-M1-7            # dry run: prints the plan
    python tools/fix_admin_ended_round.py --db <arena.db> --match R1-M1-7 --apply    # backup, then write

--apply first copies the database to <db>.bak-fix-<HHMMSS> (SQLite online backup, safe while the web app
and runner have it open), then in one transaction: matches.winner_team/ended_by, history_results.result,
team_match_results.result/ended_by and the runner event. Points and placements don't change. Give --public <arena_public.db>
to rebuild the public copy too (the runner rebuilds it after every match anyway). Run between matches.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@dataclass(frozen=True)
class MatchFacts:
    match_id: str
    status: str
    winner_team: str | None
    ended_by: str | None
    first_slug: str | None  # placement 1 in history_results
    first_result: str | None


@dataclass(frozen=True)
class FixPlan:
    match_id: str
    winner_slug: str


def plan_fix(facts: MatchFacts) -> FixPlan | str:
    """The fix for one match, or why it doesn't apply. Pure."""
    if facts.status != "ended":
        return f"{facts.match_id} is {facts.status}, not ended"
    if facts.winner_team:
        return f"{facts.match_id} already has a winner ({facts.winner_team})"
    if facts.ended_by is not None:
        return f"{facts.match_id} ended by {facts.ended_by!r}, not by the organiser"
    if not facts.first_slug:
        return f"{facts.match_id} has no results"
    if facts.first_result == "eliminated":
        return f"{facts.match_id}: placement 1 ({facts.first_slug}) was eliminated; nobody wins on score"
    return FixPlan(facts.match_id, facts.first_slug)


def read_facts(connection: sqlite3.Connection, match_id: str) -> MatchFacts | None:
    match = connection.execute("SELECT status, winner_team, ended_by FROM matches WHERE id = ?", (match_id,)).fetchone()
    if match is None:
        return None
    first = connection.execute(
        "SELECT slug, result FROM history_results WHERE match_id = ? ORDER BY placement LIMIT 1", (match_id,)
    ).fetchone()
    return MatchFacts(match_id, match[0], match[1], match[2], first[0] if first else None, first[1] if first else None)


ORGANISER_END_TEXT = "ended by the organiser"  # the same words as runner/service.py and web/tournament_pages.py


def apply_fix(connection: sqlite3.Connection, plan: FixPlan, wall_now_s: float) -> None:
    name_row = connection.execute("SELECT name FROM history_results WHERE match_id = ? AND slug = ?", (plan.match_id, plan.winner_slug)).fetchone()
    name = name_row[0] if name_row and name_row[0] else plan.winner_slug
    end_row = connection.execute("SELECT COALESCE(MAX(t_game), 0) FROM events WHERE match = ?", (plan.match_id,)).fetchone()
    with connection:  # one transaction
        connection.execute("UPDATE matches SET winner_team = ?, ended_by = 'cap' WHERE id = ?", (plan.winner_slug, plan.match_id))
        connection.execute("UPDATE history_results SET result = 'win' WHERE match_id = ? AND slug = ?", (plan.match_id, plan.winner_slug))
        connection.execute("UPDATE team_match_results SET ended_by = 'cap' WHERE match_id = ?", (plan.match_id,))
        connection.execute("UPDATE team_match_results SET result = 'win' WHERE match_id = ? AND slot = ?", (plan.match_id, plan.winner_slug))
        connection.execute(
            "INSERT INTO events (match, t_game, t_wall, team, kind, text) VALUES (?, ?, ?, NULL, 'runner', ?)",
            (plan.match_id, float(end_row[0]), f"{wall_now_s:.3f}", f"{ORGANISER_END_TEXT}: {name} wins on score"),
        )


def back_up(connection: sqlite3.Connection, db_path: Path, clock_text: str) -> Path:
    target = db_path.with_name(f"{db_path.name}.bak-fix-{clock_text}")
    copy = sqlite3.connect(target)
    try:
        connection.backup(copy)
    finally:
        copy.close()
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--match", required=True)
    parser.add_argument("--apply", action="store_true", help="write (after a backup); without it, a dry run")
    parser.add_argument("--public", type=Path, help="also rebuild this arena_public.db")
    args = parser.parse_args(argv)
    if not args.db.exists():
        print(f"no database at {args.db}", file=sys.stderr)
        return 2
    connection = sqlite3.connect(args.db, timeout=30)
    try:
        facts = read_facts(connection, args.match)
        if facts is None:
            print(f"no match {args.match}", file=sys.stderr)
            return 2
        plan = plan_fix(facts)
        if isinstance(plan, str):
            print(f"nothing to do: {plan}", file=sys.stderr)
            return 1
        print(f"{plan.match_id}: winner {plan.winner_slug} (placement 1), ended_by 'cap' + organiser event, its result 'win'")
        if not args.apply:
            print("dry run: add --apply to write")
            return 0
        backup = back_up(connection, args.db, time.strftime("%H%M%S"))
        print(f"backup: {backup}")
        apply_fix(connection, plan, time.time())
        if args.public:
            from arena import db as arena_db
            from arena import public_db

            full = arena_db.connect(str(args.db))  # the connection build_public_db expects (Row factory)
            try:
                public_db.build_public_db(full, str(args.public))
            finally:
                full.close()
            print(f"rebuilt {args.public}")
        print("done:", read_facts(connection, args.match))
    finally:
        connection.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
