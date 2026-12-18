#!/usr/bin/env python3
"""Read-only watcher: prints a one-line summary of your team each second, plus new rejects.

Bots play only by upload. There are no live orders (`POST /api/orders` answers 410) and no
keys: every read is public, and `?team=<slug>` picks your team's fogged view.

    ARENA_BASE_URL=https://arena.gameplan-science.com ARENA_TEAM=rome python http_agent.py

It polls `GET /api/state?team=<slug>` and `GET /api/errors?team=<slug>&since=<id>`.
`summary_line` and `new_rejects` are pure (state in, text out); `ArenaReader` and `main` are
the thin HTTP edge.
"""

import json
import os
import sys
import time
import urllib.request
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode


@dataclass(frozen=True)
class Config:
    base_url: str
    team: str


@dataclass(frozen=True)
class WatchPolicy:
    poll_every_s: float = 1.0
    timeout_s: float = 10.0


@dataclass(frozen=True)
class RejectFeed:
    last_seen_id: int = 0


@dataclass(frozen=True)
class ArenaReader:
    """HTTP edge: GET base_url + path with the team in the query string."""

    config: Config
    policy: WatchPolicy = WatchPolicy()

    def get(self, path: str, **params: Any) -> dict[str, Any]:
        query = urlencode({"team": self.config.team, **params})
        request = urllib.request.Request(f"{self.config.base_url}{path}?{query}", method="GET", headers={"User-Agent": "arena-client"})  # the firewall refuses Python's default user agent
        with urllib.request.urlopen(request, timeout=self.policy.timeout_s) as response:
            return json.loads(response.read().decode())


def summary_line(state: dict[str, Any]) -> str:
    """One line: game time, resources, population, own units and buildings, visible enemies."""
    me = state.get("me") or {}
    resources = me.get("res") or me.get("resources") or {}
    resource_text = " ".join(f"{kind}={int(amount)}" for kind, amount in sorted(resources.items()))
    return (
        f"t={float(state.get('t', 0)):.0f}s pop={me.get('pop', '?')}/{me.get('popLimit', me.get('pop_limit', '?'))} "
        f"units={len(state.get('units') or [])} buildings={len(state.get('buildings') or [])} "
        f"enemies_seen={len(state.get('visible_enemies') or [])} {resource_text}".rstrip()
    )


def new_rejects(feed: RejectFeed, errors: list[dict[str, Any]]) -> tuple[RejectFeed, list[str]]:
    """The rejects newer than the feed's last id, as text, and the advanced feed."""
    fresh = [error for error in errors if int(error.get("id", 0)) > feed.last_seen_id]
    if not fresh:
        return feed, []
    lines = [f"reject: {error.get('kind', '?')} {error.get('text', '')}".rstrip() for error in fresh]
    return RejectFeed(last_seen_id=max(int(error.get("id", 0)) for error in fresh)), lines


def main() -> None:
    base_url = os.environ.get("ARENA_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
    team = os.environ.get("ARENA_TEAM", "").strip()
    if not team:
        print("set ARENA_TEAM to your team's slug, e.g. ARENA_TEAM=rome", file=sys.stderr)
        sys.exit(2)
    reader = ArenaReader(Config(base_url, team))
    feed = RejectFeed()
    while True:
        try:
            state = reader.get("/api/state")
            print(state["error"] if state.get("error") else summary_line(state))
            errors = reader.get("/api/errors", since=feed.last_seen_id).get("errors") or []
            feed, lines = new_rejects(feed, errors)
            for line in lines:
                print(line, file=sys.stderr)
        except Exception as error:
            print("watch:", error, file=sys.stderr)
        time.sleep(reader.policy.poll_every_s)


if __name__ == "__main__":
    main()
