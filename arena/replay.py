"""Engine-replay ingest and share-out reconstruction from snapshots."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

def hash_replay_dir(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    total = 0
    files = sorted(p for p in path.rglob("*") if p.is_file())
    for file in files:
        rel = file.relative_to(path).as_posix().encode()
        data = file.read_bytes()
        digest.update(rel)
        digest.update(b"\0")
        digest.update(data)
        total += len(data)
    return digest.hexdigest(), total


def inspect_engine_replay(path: str | None) -> dict:
    if not path:
        return {"present": False, "path": None, "files": [], "has_commands": False}
    p = Path(path)
    if not p.exists():
        return {
            "present": False,
            "path": str(p),
            "files": [],
            "has_commands": False,
        }
    files = sorted(f.name for f in p.iterdir() if f.is_file()) if p.is_dir() else [p.name]
    commands = (p / "commands.txt").is_file() if p.is_dir() else p.name == "commands.txt"
    return {
        "present": True,
        "path": str(p),
        "files": files,
        "has_commands": commands,
    }


def attach_engine_replay(
    conn: sqlite3.Connection, match_id: str, path: str | Path
) -> dict:
    """Record a 0 A.D. saveReplay directory on the match row (DB side only)."""
    replay = Path(path).resolve()
    if replay.is_file() and replay.name == "commands.txt":
        replay = replay.parent
    if not (replay / "commands.txt").is_file():
        raise FileNotFoundError(
            f"0 A.D. replay needs commands.txt under {replay} "
            "(runner: POST /reset?saveReplay, then copy the replay dir)"
        )
    sha, nbytes = hash_replay_dir(replay)
    cur = conn.execute(
        """
        UPDATE matches
        SET engine_replay_path = ?, engine_replay_sha256 = ?, engine_replay_bytes = ?
        WHERE id = ?
        """,
        (str(replay), sha, nbytes, match_id),
    )
    if cur.rowcount != 1:
        raise KeyError(f"no match {match_id}")
    conn.commit()
    return {"path": str(replay), "sha256": sha, "bytes": nbytes}


def _row(row: sqlite3.Row) -> dict:
    return {k: row[k] for k in row.keys()}


def _parse_event(row: dict) -> dict:
    out = dict(row)
    raw = out.get("data_json")
    if raw:
        out["data"] = json.loads(raw)
    return out


def reconstruct(conn: sqlite3.Connection, match_id: str) -> dict:
    """Rebuild the share-out timeline from snapshots, stats, events, and the engine replay."""
    match = conn.execute("SELECT * FROM matches WHERE id = ?", (match_id,)).fetchone()
    if match is None:
        raise KeyError(f"no match {match_id}")
    match_d = _row(match)
    teams = [
        _row(r)
        for r in conn.execute(
            "SELECT * FROM teams WHERE match_id = ? ORDER BY player_id", (match_id,)
        )
    ]
    slug_by_id = {t["id"]: t["slug"] for t in teams}

    members = [
        _row(r)
        for r in conn.execute(
            """
            SELECT members.* FROM members
            JOIN teams ON teams.id = members.team_id
            WHERE teams.match_id = ?
            ORDER BY members.id
            """,
            (match_id,),
        )
    ]
    bot_versions = [
        _row(r)
        for r in conn.execute(
            """
            SELECT bot_versions.* FROM bot_versions
            JOIN teams ON teams.id = bot_versions.team_id
            WHERE teams.match_id = ?
            ORDER BY bot_versions.loaded_at, bot_versions.id
            """,
            (match_id,),
        )
    ]
    events = [
        _parse_event(_row(r))
        for r in conn.execute(
            "SELECT * FROM events WHERE match = ? ORDER BY t_game, id",
            (match_id,),
        )
    ]
    snaps = list(
        conn.execute(
            "SELECT * FROM snapshots WHERE match_id = ? ORDER BY t_game, id",
            (match_id,),
        )
    )
    stats_rows = list(
        conn.execute(
            "SELECT * FROM stats WHERE match_id = ? ORDER BY t_game, id",
            (match_id,),
        )
    )
    orders = [
        _row(r)
        for r in conn.execute(
            "SELECT * FROM orders_log WHERE match_id = ? ORDER BY step, id",
            (match_id,),
        )
    ]
    prs = [
        _row(r)
        for r in conn.execute(
            """
            SELECT prs.* FROM prs
            JOIN teams ON teams.id = prs.team_id
            WHERE teams.match_id = ?
            ORDER BY prs.number
            """,
            (match_id,),
        )
    ]
    issues = [
        _row(r)
        for r in conn.execute(
            """
            SELECT issues.* FROM issues
            JOIN teams ON teams.id = issues.team_id
            WHERE teams.match_id = ?
            ORDER BY issues.identifier
            """,
            (match_id,),
        )
    ]

    tick_times = sorted({row["t_game"] for row in snaps})
    ticks: list[dict] = []
    prev: float | None = None
    for t in tick_times:
        snapshots: dict[str, object] = {}
        for row in snaps:
            if row["t_game"] != t:
                continue
            key = "spectator" if row["team_id"] is None else slug_by_id[row["team_id"]]
            snapshots[key] = json.loads(row["json"])
        stats_map: dict[str, object] = {}
        for row in stats_rows:
            if row["t_game"] != t:
                continue
            stats_map[slug_by_id[row["team_id"]]] = json.loads(row["json"])
        bucket = []
        for ev in events:
            tg = ev["t_game"]
            if prev is None:
                if tg <= t:
                    bucket.append(ev)
            elif prev < tg <= t:
                bucket.append(ev)
        ticks.append(
            {
                "t_game": t,
                "snapshots": snapshots,
                "stats": stats_map,
                "events": bucket,
            }
        )
        prev = t
    trailing = [ev for ev in events if tick_times and ev["t_game"] > tick_times[-1]]

    engine = inspect_engine_replay(match_d.get("engine_replay_path"))
    engine["sha256"] = match_d.get("engine_replay_sha256")
    engine["bytes"] = match_d.get("engine_replay_bytes")

    return {
        "match": match_d,
        "teams": teams,
        "members": members,
        "bot_versions": bot_versions,
        "prs": prs,
        "issues": issues,
        "orders_log": orders,
        "engine_replay": engine,
        "ticks": ticks,
        "trailing_events": trailing,
        "events": events,
        "winner_team": match_d.get("winner_team"),
    }
