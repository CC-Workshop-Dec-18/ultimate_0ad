"""JSON for the tournament pages, read from `arena_public.db` only (ended games, stats only)."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any

from arena.public_sql import QueryLimits, QueryResult, run_query

_LIMITS = QueryLimits(max_rows=200_000, timeout_s=10.0)


def _dicts(path: Path, sql: str) -> list[dict[str, Any]]:
    res: QueryResult = run_query(path, sql, _LIMITS)
    return [dict(zip(res.columns, row)) for row in res.rows]


def _q(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def pick_tournament(tournaments: list[dict[str, Any]], standings_ids: list[str], requested: str | None) -> str | None:
    """The requested id if known; else the running tournament; else the newest; else any with games."""
    ids = [t["id"] for t in tournaments]
    if requested and (requested in ids or requested in standings_ids):
        return requested
    running = [t["id"] for t in tournaments if t["status"] == "running"]
    if running:
        return running[0]
    if ids:
        return ids[-1]
    return standings_ids[0] if standings_ids else None


def trends(history: list[dict[str, Any]], current_round: int | None) -> dict[str, int]:
    """Rank change versus the last game of the previous round (positive = moved up)."""
    if current_round is None:
        return {}
    earlier = [h for h in history if h["round"] is not None and h["round"] < current_round]
    if not earlier:
        return {}
    last_seq = max(h["seq"] for h in earlier)
    before = {h["slug"]: h["rank"] for h in earlier if h["seq"] == last_seq}
    latest_seq = max(h["seq"] for h in history)
    now = {h["slug"]: h["rank"] for h in history if h["seq"] == latest_seq}
    return {slug: before[slug] - rank for slug, rank in now.items() if slug in before}


def payload(public_db: str | Path, requested: str | None = None) -> dict[str, Any]:
    path = Path(public_db)
    meta = {r["name"]: r["value"] for r in _dicts(path, "SELECT name, value FROM meta")}
    tournaments = _dicts(path, "SELECT * FROM tournaments_public ORDER BY started_at IS NULL, started_at, id")
    standings_ids = [r["tournament_id"] for r in _dicts(path, "SELECT DISTINCT tournament_id FROM leaderboard ORDER BY 1")]
    tid = pick_tournament(tournaments, standings_ids, requested)
    base: dict[str, Any] = {
        "revision": int(meta.get("public_revision", 0)),
        "built_at": meta.get("built_at"),
        "quota": int(meta.get("standings_quota", 4)),
        "tournaments": tournaments,
        "tournament": next((t for t in tournaments if t["id"] == tid), {"id": tid, "name": tid, "status": "none"}) if tid else None,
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
        card["teams"].append({k: row[k] for k in ("slug", "name", "placement", "kills", "losses")})
    base["live_matches"] = list(live_cards.values())[:5]
    if tid is None:
        return {**base, "rounds": [], "leaderboard": [], "head_to_head": [], "versions": [], "recent": [], "history": {}}

    t = _q(tid)
    rounds = _dicts(path, f"SELECT n, status, opened_at, closed_at FROM tournament_rounds_public WHERE tournament_id = {t} ORDER BY n")
    board = _dicts(path, f"SELECT * FROM leaderboard WHERE tournament_id = {t} ORDER BY rank")
    history = _dicts(path, f"SELECT seq, match_id, round, ended_at, slug, rank, score, provisional FROM leaderboard_history WHERE tournament_id = {t} ORDER BY seq, rank")
    open_round = next((r["n"] for r in rounds if r["status"] == "open"), rounds[-1]["n"] if rounds else None)
    moved = trends(history, open_round)
    for row in board:
        row["provisional"] = bool(row["provisional"])
        row["trend"] = moved.get(row["slug"])
    series: dict[str, list[float]] = defaultdict(list)
    for h in history:
        series[h["slug"]].append(round(h["score"], 4))
    recent_rows = _dicts(
        path,
        "SELECT m.match_id, m.ended_at, m.ended_by, m.round, m.winner, r.slug, r.name, r.version_no, r.placement, r.kills, r.losses "
        f"FROM matches_public m JOIN team_results r USING (match_id) WHERE m.kind = 'headless' AND m.tournament_id = {t} "
        "AND m.match_id IN (SELECT match_id FROM matches_public WHERE kind = 'headless' AND tournament_id = "
        f"{t} ORDER BY ended_at DESC, match_id DESC LIMIT 30) ORDER BY m.ended_at DESC, m.match_id, r.placement",
    )
    games: dict[str, dict[str, Any]] = {}
    for row in recent_rows:
        g = games.setdefault(
            row["match_id"],
            {k: row[k] for k in ("match_id", "ended_at", "ended_by", "round", "winner")} | {"sides": []},
        )
        g["sides"].append({k: row[k] for k in ("slug", "name", "version_no", "placement", "kills", "losses")})
    return {
        **base,
        "rounds": rounds,
        "leaderboard": board,
        "head_to_head": [
            {**h, "provisional": bool(h["provisional"])}
            for h in _dicts(path, f"SELECT * FROM head_to_head WHERE tournament_id = {t} ORDER BY slug, rival")
        ],
        "versions": _dicts(path, f"SELECT * FROM version_summary WHERE tournament_id = {t} ORDER BY slug, version"),
        "recent": list(games.values()),
        "history": series,
    }
