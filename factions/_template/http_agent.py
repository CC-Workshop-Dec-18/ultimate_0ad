#!/usr/bin/env python3
"""Sidecar agent: GET /api/state, POST /api/orders. Team key from env ARENA_TEAM_KEY.

The key goes in the X-Team-Key header, not the URL, so it stays out of proxy logs and
browser history. `?key=` still works; servers that only read `?key=` (a runner that
answers 403/422 to a header-only request) are retried that way once, then remembered.

`decide` is pure (state in, orders out); `ArenaClient` and `main` are the thin HTTP edge.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode


@dataclass(frozen=True)
class Config:
    base_url: str
    team_key: str


@dataclass(frozen=True)
class SidecarPolicy:
    order_every_ticks: int = 5
    attack_group_size: int = 20
    target_x: float = 400.0  # the target drifts east by one metre per game second
    target_z: float = 380.0


@dataclass
class ArenaClient:
    """HTTP edge. Remembers which paths only accepted `?key=`."""

    config: Config
    query_key_paths: set[str] = field(default_factory=set)

    def get(self, path: str, **params: Any) -> dict[str, Any]:
        return self.request(path, None, **params)

    def post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        return self.request(path, body)

    def request(self, path: str, body: dict[str, Any] | None = None, **params: Any) -> dict[str, Any]:
        """GET (body None) or POST JSON to base_url + path, key in the X-Team-Key header."""
        use_query_key = path in self.query_key_paths
        query = dict(params, key=self.config.team_key) if use_query_key else dict(params)
        url = self.config.base_url + path + ("?" + urlencode(query) if query else "")
        headers = {"X-Team-Key": self.config.team_key}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, headers=headers, method="GET" if body is None else "POST")
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return json.loads(response.read().decode())
        except urllib.error.HTTPError as error:
            if use_query_key or error.code not in (403, 422):
                raise
            self.query_key_paths.add(path)  # this server wants ?key=; retry once that way
            return self.request(path, body, **params)


def my_unit_ids(state: dict[str, Any]) -> list[int]:
    """Our infantry ids, from the team view (`units`) or the older `factions` layout."""
    units = state.get("units")
    if units:
        return [int(unit["id"]) for unit in units if "infantry" in (unit.get("cls") or [])]
    my_player = state.get("me", {}).get("player")
    factions = state.get("factions", {})
    faction = factions.get(str(my_player)) or factions.get(my_player) or {}
    return [int(unit["id"]) for unit in faction.get("units", []) if unit.get("c") in ("infantry", "cavalry")]


def decide(state: dict[str, Any], tick: int, policy: SidecarPolicy = SidecarPolicy()) -> list[dict[str, Any]]:
    """Every few ticks, attack-walk the first infantry group toward a drifting point."""
    if tick % policy.order_every_ticks:
        return []
    unit_ids = my_unit_ids(state)
    if not unit_ids:
        return []
    game_s = float(state.get("t", 0))
    return [{
        "type": "attack-walk",
        "entities": unit_ids[: policy.attack_group_size],
        "x": policy.target_x + game_s,
        "z": policy.target_z,
        "targetClasses": {"attack": ["Unit", "Structure"]},
        "queued": False,
    }]


def main() -> None:
    base_url = os.environ.get("ARENA_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
    team_key = os.environ.get("ARENA_TEAM_KEY")
    if not team_key:
        print("set ARENA_TEAM_KEY", file=sys.stderr)
        sys.exit(2)
    client = ArenaClient(Config(base_url, team_key))
    tick = 0
    last_error_id = 0
    while True:
        try:
            state = client.get("/api/state")
            if state.get("error"):
                time.sleep(0.5)
                continue
            for arena_error in state.get("errors") or []:
                if int(arena_error.get("id", 0)) > last_error_id:
                    print("arena error:", arena_error.get("kind"), arena_error.get("text"), file=sys.stderr)
                    last_error_id = int(arena_error["id"])
            orders = decide(state, tick)
            if orders:
                try:
                    client.post("/api/orders", {"orders": orders, "note": "http_agent"})
                except urllib.error.HTTPError as error:
                    print("orders rejected:", error.code, error.read().decode(), file=sys.stderr)
                    recent = client.get("/api/errors", since=last_error_id)
                    for arena_error in recent.get("errors") or []:
                        print("  ", arena_error.get("text"), file=sys.stderr)
                        last_error_id = max(last_error_id, int(arena_error.get("id", 0)))
            tick += 1
        except Exception as error:
            print("loop:", error, file=sys.stderr)
        time.sleep(1.0)


if __name__ == "__main__":
    main()
