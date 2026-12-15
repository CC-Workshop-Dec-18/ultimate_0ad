"""Build tiny scratch databases that look like one finished (or running) 2-player game."""

from __future__ import annotations

import json
from pathlib import Path

from arena.db import connect, migrate

SLUG_PLAYER = {"alpha": 1, "bravo": 2, "charlie": 3, "delta": 4, "rome": 5, "gaul": 6, "sparta": 7, "carthage": 8}


def make_scratch(
    path: Path,
    match_id: str,
    a: str,
    b: str,
    *,
    a_sha: str = "starter",
    b_sha: str = "starter",
    winner: str | None = None,
    a_kills: int = 5,
    b_kills: int = 3,
    status: str = "ended",
    ended_at: str = "2026-12-18T18:10:00Z",
) -> Path:
    for suffix in ("", "-wal", "-shm"):
        Path(f"{path}{suffix}").unlink(missing_ok=True)
    conn = connect(path)
    migrate(conn)
    winner = a if winner is None else winner
    conn.execute(
        "INSERT INTO matches (id, status, map, size, seed, speed, started_at, ended_at, winner_team) "
        "VALUES (?, ?, 'Mainland 256', 256, 7, 10.0, '2026-12-18T18:00:00Z', ?, ?)",
        (match_id, status, ended_at if status == "ended" else None, winner if status == "ended" else None),
    )
    ids: dict[str, int] = {}
    for slug, sha, kills in ((a, a_sha, a_kills), (b, b_sha, b_kills)):
        cur = conn.execute(
            "INSERT INTO teams (slug, name, color, civ, match_id, player_id, key_hash) "
            "VALUES (?, ?, '#888888', 'rome', ?, ?, 'sha256:secret')",
            (slug, slug.title(), match_id, SLUG_PLAYER[slug]),
        )
        ids[slug] = cur.lastrowid
        conn.execute(
            "INSERT INTO bot_versions (team_id, git_sha, status) VALUES (?, ?, 'live')",
            (cur.lastrowid, sha),
        )
        for t in (0.0, 30.0, 60.0):
            frac = t / 60.0
            stats = {
                "enemyUnitsKilled": int(kills * frac),
                "unitsLost": int((8 - kills) * frac) if kills < 8 else 0,
                "resourcesGathered": {"food": int(100 * frac), "wood": int(60 * frac), "stone": 0, "metal": 0},
            }
            conn.execute(
                "INSERT INTO stats (match_id, t_game, team_id, json) VALUES (?, ?, ?, ?)",
                (match_id, t, cur.lastrowid, json.dumps(stats)),
            )
            snap = {"me": {"pop": 10 + int(20 * frac) if slug == winner else 5}, "units": [], "buildings": []}
            conn.execute(
                "INSERT INTO snapshots (match_id, t_game, team_id, json) VALUES (?, ?, ?, ?)",
                (match_id, t, cur.lastrowid, json.dumps(snap)),
            )
    conn.execute(
        "INSERT INTO events (match, t_game, t_wall, team, kind, text) VALUES (?, 1.0, '0', ?, 'bot', ?)",
        (match_id, a, "secret strategy: rush with hoplites"),
    )
    conn.commit()
    conn.close()
    return path
