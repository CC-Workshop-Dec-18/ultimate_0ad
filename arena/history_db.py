"""SQLite I/O for match history. The only module here that touches the database."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from dataclasses import asdict, is_dataclass
from typing import Any

from arena.history import (
    KeyEvent,
    MatchRecord,
    MatchSummary,
    RawEvent,
    RawMatch,
    RawSample,
    RawTeam,
    SeriesPoint,
    TeamResult,
    build_match_record,
    summarize,
)

SERIES_COLUMNS = (
    "food", "wood", "stone", "metal", "pop", "army", "buildings",
    "kills", "losses", "cc_destroyed", "cc_lost",
)
RESULT_COLUMNS = (
    "slug", "name", "color", "civ", "placement", "result", "bot_sha", "kills",
    "losses", "food", "wood", "stone", "metal", "pop_peak", "army_peak",
    "buildings_peak", "cc_destroyed", "cc_lost",
)


def _json(text: str | None) -> dict[str, Any]:
    if not text:
        return {}
    value = json.loads(text)
    return value if isinstance(value, dict) else {}


def load_raw_match(conn: sqlite3.Connection, match_id: str) -> RawMatch | None:
    m = conn.execute("SELECT * FROM matches WHERE id = ?", (match_id,)).fetchone()
    if m is None:
        return None
    teams = conn.execute(
        """
        SELECT t.id, t.slug, t.name, t.color, t.civ, t.player_id,
               (SELECT git_sha FROM bot_versions b WHERE b.team_id = t.id
                ORDER BY (b.status = 'live') DESC, b.loaded_at DESC, b.id DESC LIMIT 1) AS sha
        FROM teams t WHERE t.match_id = ? ORDER BY t.player_id
        """,
        (match_id,),
    ).fetchall()
    slug_of = {t["id"]: t["slug"] for t in teams}
    stats = conn.execute(
        "SELECT t_game, team_id, json FROM stats WHERE match_id = ? ORDER BY t_game",
        (match_id,),
    ).fetchall()
    snaps = conn.execute(
        "SELECT t_game, team_id, json FROM snapshots WHERE match_id = ? AND team_id IS NOT NULL ORDER BY t_game",
        (match_id,),
    ).fetchall()
    events = conn.execute(
        "SELECT t_game, team, kind, text, data_json FROM events WHERE match = ? ORDER BY t_game, id",
        (match_id,),
    ).fetchall()
    return RawMatch(
        id=m["id"],
        map=m["map"],
        round=m["round"],
        status=m["status"],
        seed=m["seed"],
        started_at=m["started_at"],
        ended_at=m["ended_at"],
        winner=m["winner_team"],
        teams=tuple(
            RawTeam(t["slug"], t["name"], t["color"] or "#888888", t["civ"] or "", t["player_id"], t["sha"])
            for t in teams
        ),
        stats=tuple(
            RawSample(r["t_game"], slug_of[r["team_id"]], _json(r["json"])) for r in stats
        ),
        snapshots=tuple(
            RawSample(r["t_game"], slug_of[r["team_id"]], _json(r["json"])) for r in snaps
        ),
        events=tuple(
            RawEvent(r["t_game"], r["team"], r["kind"], r["text"], _json(r["data_json"]))
            for r in events
        ),
    )


def save_record(conn: sqlite3.Connection, rec: MatchRecord) -> None:
    for table in ("history_results", "history_series", "history_events"):
        conn.execute(f"DELETE FROM {table} WHERE match_id = ?", (rec.id,))
    conn.execute("UPDATE matches SET duration_s = ? WHERE id = ?", (rec.duration_s, rec.id))
    for r in rec.results:
        cols = ", ".join(("match_id",) + RESULT_COLUMNS)
        marks = ", ".join("?" * (len(RESULT_COLUMNS) + 1))
        conn.execute(
            f"INSERT INTO history_results ({cols}) VALUES ({marks})",
            (rec.id, *(getattr(r, c) for c in RESULT_COLUMNS)),
        )
    for slug, pts in rec.series.items():
        for p in pts:
            cols = ", ".join(("match_id", "slug", "t_game") + SERIES_COLUMNS)
            marks = ", ".join("?" * (len(SERIES_COLUMNS) + 3))
            conn.execute(
                f"INSERT OR REPLACE INTO history_series ({cols}) VALUES ({marks})",
                (rec.id, slug, p.t, *(getattr(p, c) for c in SERIES_COLUMNS)),
            )
    for e in rec.events:
        conn.execute(
            "INSERT INTO history_events (match_id, t_game, team, kind, text) VALUES (?, ?, ?, ?, ?)",
            (rec.id, e.t, e.team, e.kind, e.text),
        )
    conn.commit()


def record_match(
    conn: sqlite3.Connection, match_id: str, *, round_n: int | None = None
) -> MatchRecord:
    """Derive and store history for an ended match. Idempotent."""
    if round_n is not None:
        conn.execute("UPDATE matches SET round = ? WHERE id = ?", (round_n, match_id))
        conn.commit()
    raw = load_raw_match(conn, match_id)
    if raw is None:
        raise KeyError(f"unknown match {match_id}")
    if raw.status != "ended":
        raise ValueError(f"match {match_id} is {raw.status}; history is recorded after it ends")
    rec = build_match_record(raw)
    save_record(conn, rec)
    return rec


def load_record(conn: sqlite3.Connection, match_id: str) -> MatchRecord | None:
    m = conn.execute("SELECT * FROM matches WHERE id = ?", (match_id,)).fetchone()
    if m is None:
        return None
    results = tuple(
        TeamResult(**{c: r[c] for c in RESULT_COLUMNS})
        for r in conn.execute(
            "SELECT * FROM history_results WHERE match_id = ? ORDER BY placement", (match_id,)
        )
    )
    series: dict[str, list[SeriesPoint]] = {r.slug: [] for r in results}
    for r in conn.execute(
        "SELECT * FROM history_series WHERE match_id = ? ORDER BY t_game", (match_id,)
    ):
        series.setdefault(r["slug"], []).append(
            SeriesPoint(t=r["t_game"], **{c: r[c] for c in SERIES_COLUMNS})
        )
    events = tuple(
        KeyEvent(r["t_game"], r["team"], r["kind"], r["text"])
        for r in conn.execute(
            "SELECT * FROM history_events WHERE match_id = ? ORDER BY t_game, id", (match_id,)
        )
    )
    return MatchRecord(
        id=m["id"],
        map=m["map"],
        round=m["round"],
        status=m["status"],
        seed=m["seed"],
        started_at=m["started_at"],
        ended_at=m["ended_at"],
        duration_s=m["duration_s"] or 0.0,
        winner=m["winner_team"],
        results=results,
        series={k: tuple(v) for k, v in series.items()},
        events=events,
    )


def list_summaries(conn: sqlite3.Connection) -> tuple[MatchSummary, ...]:
    out: list[MatchSummary] = []
    for m in conn.execute(
        "SELECT id FROM matches ORDER BY COALESCE(ended_at, started_at, created_at) DESC, id DESC"
    ).fetchall():
        rec = load_record(conn, m["id"])
        if rec is not None:
            teams = rec.results or ()
            summary = summarize(rec)
            if not teams:
                slugs = tuple(
                    r["slug"]
                    for r in conn.execute(
                        "SELECT slug FROM teams WHERE match_id = ? ORDER BY player_id", (rec.id,)
                    )
                )
                summary = MatchSummary(
                    rec.id, rec.map, rec.round, rec.status, rec.ended_at,
                    rec.duration_s, rec.winner, slugs,
                )
            out.append(summary)
    return tuple(out)


def load_ended_records(conn: sqlite3.Connection) -> tuple[MatchRecord, ...]:
    ids = [
        r["id"]
        for r in conn.execute(
            "SELECT id FROM matches WHERE status = 'ended' ORDER BY round, id"
        )
    ]
    recs = (load_record(conn, i) for i in ids)
    return tuple(r for r in recs if r is not None and r.results)


def is_revealed(conn: sqlite3.Connection) -> bool:
    row = conn.execute("SELECT value FROM league_state WHERE key = 'revealed'").fetchone()
    return bool(row and row["value"] == "1")


def set_revealed(conn: sqlite3.Connection, revealed: bool = True) -> None:
    conn.execute(
        "INSERT INTO league_state (key, value) VALUES ('revealed', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        ("1" if revealed else "0",),
    )
    conn.commit()


def to_json(obj: Any) -> Any:
    """Frozen dataclasses to plain JSON data, adding the derived `gathered` total."""
    if is_dataclass(obj) and not isinstance(obj, type):
        return to_json(asdict(obj))
    if isinstance(obj, dict):
        data = {k: to_json(v) for k, v in obj.items()}
        if all(k in data for k in ("food", "wood", "stone", "metal")):
            data["gathered"] = sum(data[k] for k in ("food", "wood", "stone", "metal"))
        return data
    if isinstance(obj, (list, tuple)):
        return [to_json(v) for v in obj]
    return obj


def rounds_of(records: Sequence[MatchRecord]) -> tuple[int, ...]:
    return tuple(sorted({r.round for r in records if r.round is not None}))
