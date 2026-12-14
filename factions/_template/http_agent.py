#!/usr/bin/env python3
"""Sidecar agent: GET /api/state, POST /api/orders. Team key from env ARENA_TEAM_KEY."""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Config:
    base_url: str
    team_key: str


def _get(url: str) -> dict[str, Any]:
    with urllib.request.urlopen(url, timeout=10) as resp:
        return json.loads(resp.read().decode())


def _post(url: str, body: dict[str, Any]) -> dict[str, Any]:
    data = json.dumps(body).encode()
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode())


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
    state_url = f"{base}/api/state?key={key}"
    order_url = f"{base}/api/orders?key={key}"
    errors_url = f"{base}/api/errors?key={key}"
    tick = 0
    last_error_id = 0
    while True:
        try:
            state = _get(state_url)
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
                    _post(order_url, {"orders": orders, "note": "http_agent"})
                except urllib.error.HTTPError as e:
                    body = e.read().decode()
                    print("orders rejected:", e.code, body, file=sys.stderr)
                    err_snap = _get(f"{errors_url}&since={last_error_id}")
                    for err in err_snap.get("errors") or []:
                        print("  ", err.get("text"), file=sys.stderr)
                        last_error_id = max(last_error_id, int(err.get("id", 0)))
            tick += 1
        except Exception as e:
            print("loop:", e, file=sys.stderr)
        time.sleep(1.0)


if __name__ == "__main__":
    main()