"""Snapshot / stats / events / orders_log writers.

WS6 owns `arena.db`. Until that merges, this is an in-memory stub with the
same method names the match loop calls. If `db.store.ArenaStore` exists, we
use that instead.
"""

from __future__ import annotations

import time
from collections import defaultdict, deque
from typing import Any


class MemoryStore:
    def __init__(self, maxlen: int = 500):
        self.snapshots: dict[str, deque[dict[str, Any]]] = defaultdict(
            lambda: deque(maxlen=maxlen)
        )
        self.stats: list[dict[str, Any]] = []
        self.events: list[dict[str, Any]] = []
        self.orders_log: list[dict[str, Any]] = []
        self.bot_versions: list[dict[str, Any]] = []
        self.matches: dict[str, dict[str, Any]] = {}

    def upsert_match(self, match_id: str, **fields: Any) -> None:
        row = self.matches.setdefault(match_id, {"id": match_id})
        row.update(fields)

    def write_snapshot(
        self,
        match_id: str,
        t_game: float,
        team_id: str | None,
        payload: dict[str, Any],
    ) -> None:
        key = f"{match_id}:{team_id or 'spec'}"
        self.snapshots[key].append(
            {"match_id": match_id, "t_game": t_game, "team_id": team_id, "json": payload}
        )

    def write_stats(
        self, match_id: str, t_game: float, team_id: str, payload: dict[str, Any]
    ) -> None:
        self.stats.append(
            {"match_id": match_id, "t_game": t_game, "team_id": team_id, "json": payload}
        )

    def write_event(
        self,
        match_id: str,
        t_game: float,
        kind: str,
        text: str,
        team: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> None:
        self.events.append(
            {
                "match": match_id,
                "t_game": t_game,
                "t_wall": time.time(),
                "team": team,
                "kind": kind,
                "text": text,
                "data_json": data or {},
            }
        )

    def write_orders(
        self, match_id: str, step: int, team_id: str, payload: Any
    ) -> None:
        self.orders_log.append(
            {"match_id": match_id, "step": step, "team_id": team_id, "json": payload}
        )

    def record_bot_version(
        self, team_id: str, git_sha: str, status: str, error: str | None = None
    ) -> None:
        self.bot_versions.append(
            {
                "team_id": team_id,
                "git_sha": git_sha,
                "status": status,
                "error": error,
                "loaded_at": time.time(),
            }
        )

    def latest_snapshots(self, match_id: str, team_id: str, n: int = 3) -> list[dict[str, Any]]:
        key = f"{match_id}:{team_id}"
        rows = list(self.snapshots.get(key, []))
        return rows[-n:]


def open_store() -> MemoryStore:
    for target in (
        "db.store.ArenaStore",
        "arena.store.ArenaStore",
    ):
        mod_name, cls_name = target.rsplit(".", 1)
        try:
            module = __import__(mod_name, fromlist=[cls_name])
            cls = getattr(module, cls_name)
            return cls()
        except (ImportError, AttributeError):
            continue
    return MemoryStore()
