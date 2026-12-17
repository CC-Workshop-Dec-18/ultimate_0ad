"""JSON for the tournament pages, read from `arena_public.db` only (ended games, stats only)."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any

from arena.public_sql import QueryLimits, QueryRejected, QueryResult, run_query

_LIMITS = QueryLimits(max_rows=200_000, timeout_s=10.0)


def _dicts(path: Path, sql: str) -> list[dict[str, Any]]:
    result: QueryResult = run_query(path, sql, _LIMITS)
    return [dict(zip(result.columns, row)) for row in result.rows]


def _sql_literal(value: str) -> str:
    """``value`` as a single-quoted SQL string literal."""
    return "'" + value.replace("'", "''") + "'"


def pick_tournament(tournaments: list[dict[str, Any]], standings_ids: list[str], requested: str | None) -> str | None:
    """The requested id if known; else the running tournament; else the newest; else any with games."""
    ids = [tournament["id"] for tournament in tournaments]
    if requested and (requested in ids or requested in standings_ids):
        return requested
    running = [tournament["id"] for tournament in tournaments if tournament["status"] == "running"]
    if running:
        return running[0]
    if ids:
        return ids[-1]
    return standings_ids[0] if standings_ids else None


def trends(history: list[dict[str, Any]], current_round: int | None) -> dict[str, int]:
    """Rank change versus the last game of the previous round (positive = moved up)."""
    if current_round is None:
        return {}
    earlier = [row for row in history if row["round"] is not None and row["round"] < current_round]
    if not earlier:
        return {}
    last_seq = max(row["seq"] for row in earlier)
    before = {row["slug"]: row["rank"] for row in earlier if row["seq"] == last_seq}
    latest_seq = max(row["seq"] for row in history)
    now = {row["slug"]: row["rank"] for row in history if row["seq"] == latest_seq}
    return {slug: before[slug] - rank for slug, rank in now.items() if slug in before}


TEAM_KINDS = ("live", "scrimmage")


def team_boards(path: Path) -> dict[str, Any]:
    """Teams of people: records split by kind (main `live` vs `scrimmage`) and per bot version.

    An older public database without the team tables gives empty boards.
    """
    try:
        records = _dicts(path, "SELECT * FROM team_records ORDER BY kind, wins DESC, average_score DESC, name")
        versions = _dicts(path, "SELECT * FROM team_version_records ORDER BY team_id, kind, version_no")
    except QueryRejected:
        records, versions = [], []
    return {
        "teams": {kind: [row for row in records if row["kind"] == kind] for kind in TEAM_KINDS},
        "team_versions": versions,
    }


def payload(public_db: str | Path, requested: str | None = None) -> dict[str, Any]:
    """Everything the tournament page shows for one tournament (``requested`` or the default)."""
    path = Path(public_db)
    meta = {row["name"]: row["value"] for row in _dicts(path, "SELECT name, value FROM meta")}
    tournaments = _dicts(path, "SELECT * FROM tournaments_public ORDER BY started_at IS NULL, started_at, id")
    standings_ids = [row["tournament_id"] for row in _dicts(path, "SELECT DISTINCT tournament_id FROM leaderboard ORDER BY 1")]
    tournament_id = pick_tournament(tournaments, standings_ids, requested)
    base: dict[str, Any] = {
        "revision": int(meta.get("public_revision", 0)),
        "built_at": meta.get("built_at"),
        "quota": int(meta.get("standings_quota", 4)),
        "tournaments": tournaments,
        "tournament": (
            next(
                (tournament for tournament in tournaments if tournament["id"] == tournament_id),
                {"id": tournament_id, "name": tournament_id, "status": "none"},
            )
            if tournament_id
            else None
        ),
    }
    live = _dicts(
        path,
        "SELECT m.match_id, m.ended_at, m.duration_s, m.winner, r.slug, r.name, r.placement, r.kills, r.losses "
        "FROM matches_public m JOIN team_results r USING (match_id) WHERE m.kind = 'live' "
        "ORDER BY m.ended_at DESC, m.match_id, r.placement",
    )
    live_cards: dict[str, dict[str, Any]] = {}
    for row in live:
        card = live_cards.setdefault(
            row["match_id"],
            {"match_id": row["match_id"], "ended_at": row["ended_at"], "duration_s": row["duration_s"], "winner": row["winner"], "teams": []},
        )
        card["teams"].append({key: row[key] for key in ("slug", "name", "placement", "kills", "losses")})
    base["live_matches"] = list(live_cards.values())[:5]
    base.update(team_boards(path))
    if tournament_id is None:
        return {**base, "rounds": [], "leaderboard": [], "head_to_head": [], "versions": [], "recent": [], "history": {}}

    quoted_id = _sql_literal(tournament_id)
    rounds = _dicts(path, f"SELECT n, status, opened_at, closed_at FROM tournament_rounds_public WHERE tournament_id = {quoted_id} ORDER BY n")
    board = _dicts(path, f"SELECT * FROM leaderboard WHERE tournament_id = {quoted_id} ORDER BY rank")
    history = _dicts(path, f"SELECT seq, match_id, round, ended_at, slug, rank, score, provisional FROM leaderboard_history WHERE tournament_id = {quoted_id} ORDER BY seq, rank")
    open_round = next(
        (round_row["n"] for round_row in rounds if round_row["status"] == "open"),
        rounds[-1]["n"] if rounds else None,
    )
    moved = trends(history, open_round)
    for row in board:
        row["provisional"] = bool(row["provisional"])
        row["trend"] = moved.get(row["slug"])
    series: dict[str, list[float]] = defaultdict(list)
    for row in history:
        series[row["slug"]].append(round(row["score"], 4))
    recent_rows = _dicts(
        path,
        "SELECT m.match_id, m.ended_at, m.ended_by, m.round, m.winner, r.slug, r.name, r.version_no, r.placement, r.kills, r.losses "
        f"FROM matches_public m JOIN team_results r USING (match_id) WHERE m.kind = 'headless' AND m.tournament_id = {quoted_id} "
        "AND m.match_id IN (SELECT match_id FROM matches_public WHERE kind = 'headless' AND tournament_id = "
        f"{quoted_id} ORDER BY ended_at DESC, match_id DESC LIMIT 30) ORDER BY m.ended_at DESC, m.match_id, r.placement",
    )
    games: dict[str, dict[str, Any]] = {}
    for row in recent_rows:
        game = games.setdefault(
            row["match_id"],
            {key: row[key] for key in ("match_id", "ended_at", "ended_by", "round", "winner")} | {"sides": []},
        )
        game["sides"].append(
            {key: row[key] for key in ("slug", "name", "version_no", "placement", "kills", "losses")}
        )
    return {
        **base,
        "rounds": rounds,
        "leaderboard": board,
        "head_to_head": [
            {**row, "provisional": bool(row["provisional"])}
            for row in _dicts(path, f"SELECT * FROM head_to_head WHERE tournament_id = {quoted_id} ORDER BY slug, rival")
        ],
        "versions": _dicts(path, f"SELECT * FROM version_summary WHERE tournament_id = {quoted_id} ORDER BY slug, version"),
        "recent": list(games.values()),
        "history": series,
    }
