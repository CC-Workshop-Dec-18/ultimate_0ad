"""Load WS6 fixture snapshots into a migrated database."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from arena.db import connect, migrate
from arena.replay import attach_engine_replay

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "replays" / "match_A"


def migrated_db(path: Path) -> sqlite3.Connection:
    conn = connect(path)
    migrate(conn)
    return conn


def _load(name: str):
    return json.loads((FIXTURE_DIR / name).read_text(encoding="utf-8"))


def seed_match_a(conn: sqlite3.Connection, *, attach_replay: bool = True) -> str:
    match = _load("match.json")
    payload = match["reset_payload_json"]
    conn.execute(
        """
        INSERT INTO matches (
          id, status, map, size, seed, speed, started_at, ended_at, winner_team,
          reset_payload_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            match["id"],
            match["status"],
            match["map"],
            match["size"],
            match["seed"],
            match["speed"],
            match["started_at"],
            match["ended_at"],
            match["winner_team"],
            json.dumps(payload),
        ),
    )
    team_ids: dict[str, int] = {}
    for team in _load("teams.json"):
        cur = conn.execute(
            """
            INSERT INTO teams (
              slug, name, color, civ, match_id, player_id, key_hash, repo_url, linear_team_key
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                team["slug"],
                team["name"],
                team["color"],
                team["civ"],
                match["id"],
                team["player_id"],
                team["key_hash"],
                team["repo_url"],
                team["linear_team_key"],
            ),
        )
        team_ids[team["slug"]] = cur.lastrowid
    for member in _load("members.json"):
        conn.execute(
            "INSERT INTO members (team_id, name, github_login) VALUES (?, ?, ?)",
            (team_ids[member["team"]], member["name"], member["github_login"]),
        )
    for bot in _load("bot_versions.json"):
        conn.execute(
            """
            INSERT INTO bot_versions (team_id, git_sha, loaded_at, status, error)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                team_ids[bot["team"]],
                bot["git_sha"],
                bot["loaded_at"],
                bot["status"],
                bot["error"],
            ),
        )
    for snap in _load("snapshots.json"):
        team_id = None if snap["team"] is None else team_ids[snap["team"]]
        conn.execute(
            "INSERT INTO snapshots (match_id, t_game, team_id, json) VALUES (?, ?, ?, ?)",
            (match["id"], snap["t_game"], team_id, json.dumps(snap["json"])),
        )
    for ev in _load("events.json"):
        conn.execute(
            """
            INSERT INTO events (match, t_game, t_wall, team, kind, text, data_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                match["id"],
                ev["t_game"],
                ev["t_wall"],
                ev["team"],
                ev["kind"],
                ev["text"],
                json.dumps(ev["data"]) if ev.get("data") is not None else None,
            ),
        )
    for st in _load("stats.json"):
        conn.execute(
            "INSERT INTO stats (match_id, t_game, team_id, json) VALUES (?, ?, ?, ?)",
            (
                match["id"],
                st["t_game"],
                team_ids[st["team"]],
                json.dumps(st["json"]),
            ),
        )
    for order in _load("orders_log.json"):
        conn.execute(
            "INSERT INTO orders_log (match_id, step, team_id, json) VALUES (?, ?, ?, ?)",
            (
                match["id"],
                order["step"],
                team_ids[order["team"]],
                json.dumps(order["json"]),
            ),
        )
    for pr in _load("prs.json"):
        conn.execute(
            """
            INSERT INTO prs (
              team_id, number, title, author, state, check_state, merged_at, linear_issue
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                team_ids[pr["team"]],
                pr["number"],
                pr["title"],
                pr["author"],
                pr["state"],
                pr["check_state"],
                pr["merged_at"],
                pr["linear_issue"],
            ),
        )
    for issue in _load("issues.json"):
        conn.execute(
            """
            INSERT INTO issues (team_id, identifier, title, state, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                team_ids[issue["team"]],
                issue["identifier"],
                issue["title"],
                issue["state"],
                issue["updated_at"],
            ),
        )
    conn.commit()
    if attach_replay:
        attach_engine_replay(conn, match["id"], FIXTURE_DIR / "engine")
    return match["id"]
