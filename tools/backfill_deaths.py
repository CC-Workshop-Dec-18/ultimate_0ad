"""Fill kills and losses for matches already stored, from their snapshots (the engine's counters read 0).

    python tools/backfill_deaths.py data/arena.db            # every ended match
    python tools/backfill_deaths.py data/arena.db R1-M1 R2-M1

Only kill and loss columns the engine did not count change: `team_match_results` (with the main metrics:
infantry and civilians killed, civic centres destroyed) and the Past matches kills series and totals
(`history_series`, `history_results`). In a match where the engine's counters worked (some team has a
kill or a loss), only empty columns are filled: an engine 0 is a team that killed nothing and stays 0.
Where they read 0 for every team (the Dec 17 rehearsals), 0s are filled too. Every other column is left alone. Safe to run twice, and while
the web app runs (one short write per match). The standings view follows at once.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "live"))

from team_results import align_centre_counts, backfill_deaths, backfill_series_kills  # noqa: E402


def ended_matches(connection: sqlite3.Connection) -> list[str]:
    return [row[0] for row in connection.execute(
        "SELECT DISTINCT match_id FROM team_match_results ORDER BY ended_at, match_id")]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("database", type=Path)
    parser.add_argument("matches", nargs="*", help="match ids (default: every match with results)")
    arguments = parser.parse_args(argv)
    if not arguments.database.is_file():
        print(f"no database at {arguments.database}", file=sys.stderr)
        return 2
    connection = sqlite3.connect(arguments.database, timeout=30)
    try:
        matches = arguments.matches or ended_matches(connection)
        total = 0
        for match_id in matches:
            changed = backfill_deaths(connection, match_id)
            series = backfill_series_kills(connection, match_id)
            align_centre_counts(connection, match_id)
            total += changed
            print(f"{match_id}: {changed} team rows filled, {series} teams' kills series filled")
        print(f"done: {total} team rows in {len(matches)} matches")
    finally:
        connection.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
