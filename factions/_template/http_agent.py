#!/usr/bin/env python3
"""Sidecar agent: GET /api/state, POST /api/orders. Team key from env ARENA_TEAM_KEY.

The key goes in the X-Team-Key header, not the URL, so it stays out of proxy logs and
browser history. `?key=` still works; servers that only read `?key=` (a runner that
answers 403/422 to a header-only request) are retried that way once, then remembered.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode


@dataclass(frozen=True)
class Config:
    base_url: str
    team_key: str


# Paths whose server only accepted ?key= (filled in at runtime).
_QUERY_KEY_PATHS: set[str] = set()


def _request(cfg: Config, path: str, body: dict[str, Any] | None = None, **params: Any) -> dict[str, Any]:
    """GET (body None) or POST JSON to base_url + path, key in the X-Team-Key header."""
    use_query = path in _QUERY_KEY_PATHS
    query = dict(params, key=cfg.team_key) if use_query else dict(params)
    url = cfg.base_url + path + ("?" + urlencode(query) if query else "")
    headers = {"X-Team-Key": cfg.team_key}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method="GET" if body is None else "POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        if use_query or e.code not in (403, 422):
            raise
        _QUERY_KEY_PATHS.add(path)  # this server wants ?key=; retry once that way
        return _request(cfg, path, body, **params)


def _get(cfg: Config, path: str, **params: Any) -> dict[str, Any]:
    return _request(cfg, path, None, **params)


def _post(cfg: Config, path: str, body: dict[str, Any]) -> dict[str, Any]:
    return _request(cfg, path, body)


def my_unit_ids(state: dict[str, Any]) -> list[int]:
    rows = state.get("units")
    if rows:
        return [int(u["id"]) for u in rows if "infantry" in (u.get("cls") or [])]
    me_player = state.get("me", {}).get("player")
    factions = state.get("factions", {})
    fac = factions.get(str(me_player)) or factions.get(me_player) or {}
    return [int(u["id"]) for u in fac.get("units", []) if u.get("c") in ("infantry", "cavalry")]


def decide(state: dict[str, Any], tick: int) -> list[dict[str, Any]]:
    if tick % 5:
        return []
    ids = my_unit_ids(state)
    if not ids:
        return []
    t = float(state.get("t", 0))
    return [{
        "type": "attack-walk",
        "entities": ids[:20],
        "x": 400.0 + t,
        "z": 380.0,
        "targetClasses": {"attack": ["Unit", "Structure"]},
        "queued": False,
    }]


def main() -> None:
    base = os.environ.get("ARENA_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
    key = os.environ.get("ARENA_TEAM_KEY")
    if not key:
        print("set ARENA_TEAM_KEY", file=sys.stderr)
        sys.exit(2)
    cfg = Config(base, key)
    tick = 0
    last_error_id = 0
    while True:
        try:
            state = _get(cfg, "/api/state")
            if state.get("error"):
                time.sleep(0.5)
                continue
            for err in state.get("errors") or []:
                if int(err.get("id", 0)) > last_error_id:
                    print("arena error:", err.get("kind"), err.get("text"), file=sys.stderr)
                    last_error_id = int(err["id"])
            orders = decide(state, tick)
            if orders:
                try:
                    _post(cfg, "/api/orders", {"orders": orders, "note": "http_agent"})
                except urllib.error.HTTPError as e:
                    body = e.read().decode()
                    print("orders rejected:", e.code, body, file=sys.stderr)
                    err_snap = _get(cfg, "/api/errors", since=last_error_id)
                    for err in err_snap.get("errors") or []:
                        print("  ", err.get("text"), file=sys.stderr)
                        last_error_id = max(last_error_id, int(err.get("id", 0)))
            tick += 1
        except Exception as e:
            print("loop:", e, file=sys.stderr)
        time.sleep(1.0)


if __name__ == "__main__":
    main()