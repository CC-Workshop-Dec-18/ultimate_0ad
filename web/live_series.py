"""Per-team series of the match on the map: population, army and resources gathered over time.

The same samples `arena.history.build_series` turns into `history_series` when a match ends (the
`stats` rows: `pop`, `army`, `resourcesGathered`), read while the match plays, so the map's
tooltips can draw sparklines. `GET /api/live/series` (no key; `?team=<slug>` for one team).
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, Query

from web import round_reveal as rv
from web.config import Settings

MAX_POINTS = 90  # per team: enough for a 90-pixel sparkline
CACHE_SECONDS = 2.0
SERIES_COLUMNS = ("t", "pop", "army", "gathered")


@dataclass(frozen=True)
class Sample:
    t: float
    slug: str
    pop: int
    army: int
    gathered: int


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def sample_from_stats(t_game: float, slug: str, stats: Mapping[str, Any]) -> Sample:
    """One stats row, read the way `arena.history.build_series` reads it."""
    gathered = stats.get("resourcesGathered") or {}
    return Sample(
        t=float(t_game), slug=slug, pop=_int(stats.get("pop")), army=_int(stats.get("army")),
        gathered=sum(_int(gathered.get(kind)) for kind in ("food", "wood", "stone", "metal")),
    )


def thinned(points: Sequence[Sample], limit: int = MAX_POINTS) -> list[Sample]:
    """At most `limit` points, evenly spaced, always keeping the first and the last."""
    if len(points) <= limit:
        return list(points)
    step = (len(points) - 1) / (limit - 1)
    return [points[round(index * step)] for index in range(limit)]


def out_at(points: Sequence[Sample]) -> float | None:
    """When a team went out: the first sample after which it never had anyone again (None if it still has)."""
    if not points or points[-1].pop > 0 or points[-1].army > 0:
        return None
    if not any(point.pop > 0 for point in points):
        return None
    for index in range(len(points) - 1, -1, -1):
        if points[index].pop > 0 or points[index].army > 0:
            return points[index + 1].t
    return None


def series_payload(match_id: str | None, samples: Iterable[Sample], team: str = "", is_live: bool = True) -> dict[str, Any]:
    """The JSON for the map: per team `[t, pop, army, gathered]` rows and `out_at`.

    During a match a team page asks for its own team only (`team`), so it never draws a rival's curve."""
    by_team: dict[str, list[Sample]] = {}
    for sample in sorted(samples, key=lambda sample: sample.t):
        by_team.setdefault(sample.slug, []).append(sample)
    if team and is_live:
        by_team = {slug: points for slug, points in by_team.items() if slug == team}
    return {
        "match_id": match_id,
        "is_live": is_live,
        "columns": list(SERIES_COLUMNS),
        "teams": {
            slug: {
                "points": [[point.t, point.pop, point.army, point.gathered] for point in thinned(points)],
                "out_at": out_at(points),
            }
            for slug, points in sorted(by_team.items())
        },
    }


# ---- I/O ------------------------------------------------------------------------------------


def current_match(connection: sqlite3.Connection) -> tuple[str | None, bool]:
    """The main lane's running match, else the last one that started: (id, is it running)."""
    columns = rv.has_columns(connection, "matches")
    lane = "AND kind = 'live'" if "kind" in columns else ""
    row = connection.execute(
        f"SELECT id, status FROM matches WHERE 1 = 1 {lane} ORDER BY (status = 'running') DESC, started_at DESC LIMIT 1"
    ).fetchone()
    return (None, False) if row is None else (str(row["id"]), row["status"] == "running")


def load_samples(connection: sqlite3.Connection, match_id: str) -> list[Sample]:
    rows = connection.execute(
        "SELECT stats.t_game, teams.slug, stats.json FROM stats JOIN teams ON teams.id = stats.team_id "
        "WHERE stats.match_id = ? ORDER BY stats.t_game",
        (match_id,),
    )
    return [sample_from_stats(row["t_game"], str(row["slug"]), json.loads(row["json"])) for row in rows]


def read_series(settings: Settings, team: str) -> dict[str, Any]:
    connection = rv.open_read_only(settings.history_db)
    if connection is None:
        return series_payload(None, [])
    try:
        match_id, is_live = current_match(connection)
        if match_id is None:
            return series_payload(None, [])
        return series_payload(match_id, load_samples(connection, match_id), team, is_live)
    except sqlite3.Error:
        return series_payload(None, [])
    finally:
        connection.close()


def live_series_router(settings: Settings) -> APIRouter:
    router = APIRouter()
    cache: dict[str, tuple[float, dict[str, Any]]] = {}

    @router.get("/api/live/series")
    async def api_live_series(team: str = Query("", max_length=32)):
        now = time.monotonic()
        hit = cache.get(team)
        if hit is not None and now - hit[0] < CACHE_SECONDS:
            return hit[1]
        payload = await asyncio.to_thread(read_series, settings, team)
        if team in cache or len(cache) < 16:  # "" plus the eight teams; never grows on junk
            cache[team] = (now, payload)
        return payload

    return router
