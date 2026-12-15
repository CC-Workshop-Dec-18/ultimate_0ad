"""Build `arena_public.db`: ended-match stats only, safe for every team to query.

The file is rebuilt from the main database after each ingest and swapped in with an
atomic rename. It contains no code, prompts, strategy text, bot hashes, orders,
rejects, events, snapshots, replays or queue state, so a query layer bug cannot leak
them: they are simply not in the file. Live (in-progress) matches are not in it.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import astuple, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from arena import history_db
from arena.history import MatchRecord
from arena.ingest import public_revision
from arena.standings import (
    MatchMeta,
    Standings,
    StandingsSettings,
    compute_standings,
    games_from_records,
    standings_history,
)

PUBLIC_TABLES = (
    "meta",
    "tournaments_public",
    "matches_public",
    "team_results",
    "team_series",
    "version_summary",
    "head_to_head",
    "leaderboard",
    "leaderboard_history",
    "tournament_rounds_public",
)

_DDL = {
    "meta": "name TEXT PRIMARY KEY, value TEXT NOT NULL",
    "tournaments_public": "id TEXT PRIMARY KEY, name TEXT, status TEXT, started_at TEXT, ended_at TEXT",
    "matches_public": (
        "match_id TEXT PRIMARY KEY, kind TEXT, tournament_id TEXT, round INTEGER, "
        "pairing_id TEXT, map TEXT, seed INTEGER, ended_by TEXT, duration_s REAL, "
        "ended_at TEXT, winner TEXT"
    ),
    "team_results": (
        "match_id TEXT, kind TEXT, tournament_id TEXT, slug TEXT, name TEXT, civ TEXT, "
        "version_no INTEGER, placement INTEGER, result TEXT, kills INTEGER, losses INTEGER, "
        "gathered INTEGER, food INTEGER, wood INTEGER, stone INTEGER, metal INTEGER, "
        "pop_peak INTEGER, army_peak INTEGER, buildings_peak INTEGER, "
        "cc_destroyed INTEGER, cc_lost INTEGER, PRIMARY KEY (match_id, slug)"
    ),
    "team_series": (
        "match_id TEXT, slug TEXT, t_game REAL, food INTEGER, wood INTEGER, stone INTEGER, "
        "metal INTEGER, gathered INTEGER, pop INTEGER, army INTEGER, buildings INTEGER, "
        "kills INTEGER, losses INTEGER, cc_destroyed INTEGER, cc_lost INTEGER, "
        "PRIMARY KEY (match_id, slug, t_game)"
    ),
    "version_summary": (
        "tournament_id TEXT, slug TEXT, version INTEGER, accepted_at TEXT, games INTEGER, "
        "wins INTEGER, losses INTEGER, draws INTEGER, win_rate REAL, mean_kills REAL, "
        "mean_losses REAL, mean_gathered REAL, PRIMARY KEY (tournament_id, slug, version)"
    ),
    "head_to_head": (
        "tournament_id TEXT, slug TEXT, rival TEXT, my_version INTEGER, rival_version INTEGER, "
        "games INTEGER, wins INTEGER, losses INTEGER, draws INTEGER, pair_rate REAL, "
        "kills_for INTEGER, kills_against INTEGER, provisional INTEGER, "
        "PRIMARY KEY (tournament_id, slug, rival)"
    ),
    "leaderboard": (
        "tournament_id TEXT, rank INTEGER, slug TEXT, name TEXT, version INTEGER, score REAL, "
        "wins INTEGER, losses INTEGER, draws INTEGER, games INTEGER, games_vs_each_min INTEGER, "
        "kill_diff_per_game REAL, provisional INTEGER, PRIMARY KEY (tournament_id, slug)"
    ),
    "leaderboard_history": (
        "tournament_id TEXT, seq INTEGER, match_id TEXT, round INTEGER, ended_at TEXT, "
        "slug TEXT, rank INTEGER, score REAL, provisional INTEGER, "
        "PRIMARY KEY (tournament_id, seq, slug)"
    ),
    "tournament_rounds_public": (
        "tournament_id TEXT, n INTEGER, status TEXT, opened_at TEXT, closed_at TEXT, "
        "PRIMARY KEY (tournament_id, n)"
    ),
}


@dataclass(frozen=True)
class PublicBuild:
    path: Path
    revision: int
    counts: dict[str, int]


@dataclass(frozen=True)
class MatchRow:
    match_id: str
    kind: str
    tournament_id: str
    round: int | None
    pairing_id: str | None
    map: str | None
    seed: int | None
    ended_by: str | None
    duration_s: float
    ended_at: str | None
    winner: str | None


def standings_settings(conn: sqlite3.Connection) -> StandingsSettings:
    state = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM league_state")}
    return StandingsSettings(
        quota=int(state.get("standings_quota", 4)),
        shrink=float(state.get("standings_shrink", 2)),
    )


def match_metas(conn: sqlite3.Connection) -> dict[str, MatchMeta]:
    return {
        r["id"]: MatchMeta(r["kind"], r["tournament_id"], r["ended_by"], r["pairing_id"], r["ended_at"])
        for r in conn.execute(
            "SELECT id, kind, tournament_id, ended_by, pairing_id, ended_at FROM matches "
            "WHERE status = 'ended'"
        )
    }


def version_map(conn: sqlite3.Connection) -> dict[str, int]:
    return {
        r["upload_hash"]: r["version_no"]
        for r in conn.execute("SELECT upload_hash, version_no FROM strategy_versions")
    }


def standings_from_db(conn: sqlite3.Connection) -> Standings:
    records = history_db.load_ended_records(conn)
    games = games_from_records(records, match_metas(conn), version_map(conn))
    return compute_standings(games, standings_settings(conn))


def _bool_row(row: Iterable[Any]) -> tuple[Any, ...]:
    return tuple(int(v) if isinstance(v, bool) else v for v in row)


def _insert(out: sqlite3.Connection, table: str, rows: Iterable[Sequence[Any]]) -> int:
    rows = [_bool_row(r) for r in rows]
    if rows:
        marks = ", ".join("?" * len(rows[0]))
        out.executemany(f"INSERT INTO {table} VALUES ({marks})", rows)
    return len(rows)


def _match_rows(records: Sequence[MatchRecord], metas: dict[str, MatchMeta]) -> list[MatchRow]:
    return [
        MatchRow(
            r.id, metas[r.id].kind, metas[r.id].tournament_id, r.round, metas[r.id].pairing_id,
            r.map, r.seed, metas[r.id].ended_by, r.duration_s, r.ended_at, r.winner,
        )
        for r in records
        if r.id in metas
    ]


def build_public_db(conn: sqlite3.Connection, out_path: str | Path) -> PublicBuild:
    """Write ended-match stats to `out_path` atomically and return what was written."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(out_path.name + ".tmp")
    tmp.unlink(missing_ok=True)

    metas = match_metas(conn)
    versions = version_map(conn)
    settings = standings_settings(conn)
    records = tuple(r for r in history_db.load_ended_records(conn) if r.id in metas)
    games = games_from_records(records, metas, versions)
    standings = compute_standings(games, settings)
    accepted = {
        (r["team_slug"], r["version_no"]): r["accepted_at"]
        for r in conn.execute("SELECT team_slug, version_no, accepted_at FROM strategy_versions")
    }
    revision = public_revision(conn)

    out = sqlite3.connect(str(tmp))
    counts: dict[str, int] = {}
    try:
        out.execute("PRAGMA journal_mode = DELETE")
        for table in PUBLIC_TABLES:
            out.execute(f"CREATE TABLE {table} ({_DDL[table]})")
        counts["meta"] = _insert(
            out,
            "meta",
            [
                ("public_revision", str(revision)),
                ("built_at", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")),
                ("standings_quota", str(settings.quota)),
                ("standings_shrink", str(settings.shrink)),
            ],
        )
        counts["tournaments_public"] = _insert(
            out,
            "tournaments_public",
            [
                (r["id"], r["name"], r["status"], r["started_at"], r["ended_at"])
                for r in conn.execute(
                    "SELECT id, name, status, started_at, ended_at FROM tournaments ORDER BY id"
                )
            ],
        )
        counts["matches_public"] = _insert(
            out, "matches_public", [astuple(m) for m in _match_rows(records, metas)]
        )
        counts["team_results"] = _insert(
            out,
            "team_results",
            [
                (
                    rec.id, metas[rec.id].kind, metas[rec.id].tournament_id, r.slug, r.name, r.civ,
                    versions.get(r.bot_sha or "", 0), r.placement, r.result, r.kills, r.losses,
                    r.gathered, r.food, r.wood, r.stone, r.metal, r.pop_peak, r.army_peak,
                    r.buildings_peak, r.cc_destroyed, r.cc_lost,
                )
                for rec in records
                for r in rec.results
            ],
        )
        counts["team_series"] = _insert(
            out,
            "team_series",
            [
                (
                    rec.id, slug, p.t, p.food, p.wood, p.stone, p.metal, p.gathered, p.pop,
                    p.army, p.buildings, p.kills, p.losses, p.cc_destroyed, p.cc_lost,
                )
                for rec in records
                for slug, pts in rec.series.items()
                for p in pts
            ],
        )
        counts["version_summary"] = _insert(
            out,
            "version_summary",
            [
                (v.tournament_id, v.slug, v.version, accepted.get((v.slug, v.version)),
                 *astuple(v)[3:])
                for v in standings.versions
            ],
        )
        counts["head_to_head"] = _insert(out, "head_to_head", [astuple(h) for h in standings.head_to_head])
        counts["leaderboard"] = _insert(out, "leaderboard", [astuple(r) for r in standings.rows])
        counts["leaderboard_history"] = _insert(
            out, "leaderboard_history", [astuple(h) for h in standings_history(games, settings)]
        )
        counts["tournament_rounds_public"] = _insert(
            out,
            "tournament_rounds_public",
            [
                (r["tournament_id"], r["n"], r["status"], r["opened_at"], r["closed_at"])
                for r in conn.execute(
                    "SELECT tournament_id, n, status, opened_at, closed_at FROM tournament_rounds "
                    "ORDER BY tournament_id, n"
                )
            ],
        )
        out.commit()
    finally:
        out.close()
    os.replace(tmp, out_path)
    return PublicBuild(out_path, revision, counts)


def public_columns() -> dict[str, tuple[str, ...]]:
    """Column names per public table, for allow-lists and docs."""
    mem = sqlite3.connect(":memory:")
    try:
        for table in PUBLIC_TABLES:
            mem.execute(f"CREATE TABLE {table} ({_DDL[table]})")
        return {
            t: tuple(r[1] for r in mem.execute(f"PRAGMA table_info({t})")) for t in PUBLIC_TABLES
        }
    finally:
        mem.close()
