"""`POST /api/orders` on the public web app (HTTP sidecars).

Order of checks: key → the team's player id in the live match → order schema
(SPEC §4.3: ≤50 orders, ≤200 own entity ids per order, allowed types) → forward
to the runner on loopback. Ownership and visibility need live game state, so the
runner still validates those and reports rejects on the team feed.

The forward is behind `OrderSink`. Today's implementations:

- `LiveRunnerSink`: `live/server_three.py` `POST /api/orders?key=<runner key>`.
  The runner mints its own keys (WORKSHOP_READINESS G3), so the sink maps our
  player id to the runner key from the runner's key file. Loopback URLs only.
- `NoSink`: no runner intake configured → 503 with a clear message. The
  sandboxed runner (`python -m runner`) has no HTTP order intake yet.

Pure parts (`validate_orders_body`, `match_player`) are frozen-dataclass in/out.
"""

from __future__ import annotations

import json
import math
import os
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import quote, urlparse

# SPEC §4.3. Kept in step with runner/orders.py ALLOWED_TYPES (a test checks it).
ALLOWED_TYPES = frozenset(
    {
        "walk", "attack-walk", "attack", "gather", "train", "construct", "stance",
        "formation", "diplomacy", "tribute", "stop", "garrison", "ungarrison",
    }
)
MAX_ORDERS = 50
MAX_ENTITIES = 200
MAX_NOTE = 200
MAX_STR = 128
_ID_MAX = 2**31 - 1

# Fields each type may carry (mirrors runner/orders.py); anything else is refused.
TYPE_FIELDS: Mapping[str, frozenset[str]] = {
    "walk": frozenset({"type", "entities", "x", "z", "queued"}),
    "attack-walk": frozenset({"type", "entities", "x", "z", "queued", "targetClasses", "allowCapture"}),
    "attack": frozenset({"type", "entities", "target", "queued", "allowCapture"}),
    "gather": frozenset({"type", "entities", "target", "queued"}),
    "train": frozenset({"type", "entities", "template", "count"}),
    "construct": frozenset({"type", "entities", "template", "x", "z", "angle", "autorepair", "autocontinue", "queued"}),
    "stance": frozenset({"type", "entities", "name", "stance"}),
    "formation": frozenset({"type", "entities", "name", "formation"}),
    "diplomacy": frozenset({"type", "player", "player_id", "status", "source", "to"}),
    "tribute": frozenset({"type", "player", "player_id", "amounts", "resources"}),
    "stop": frozenset({"type", "entities"}),
    "garrison": frozenset({"type", "entities", "target", "queued"}),
    "ungarrison": frozenset({"type", "entities"}),
}
_NEEDS_ENTITIES = frozenset(TYPE_FIELDS) - {"diplomacy", "tribute"}


@dataclass(frozen=True)
class OrdersCheck:
    orders: tuple[dict[str, Any], ...]
    note: str | None
    problems: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.problems


def _is_id(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= _ID_MAX


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _order_problem(i: int, o: Any, player: int, players: frozenset[int]) -> str | None:
    at = f"order {i}"
    if not isinstance(o, dict):
        return f"{at}: must be an object"
    typ = o.get("type")
    if typ not in ALLOWED_TYPES:
        return f"{at}: type {typ!r} not allowed (use one of {', '.join(sorted(ALLOWED_TYPES))})"
    extra = set(o) - TYPE_FIELDS[typ]
    if extra:
        return f"{at}: unknown field(s) {', '.join(sorted(map(str, extra)))} for {typ}"
    if typ in _NEEDS_ENTITIES:
        ents = o.get("entities")
        if not isinstance(ents, list) or not ents:
            return f"{at}: entities must be a non-empty list of your unit ids"
        if len(ents) > MAX_ENTITIES:
            return f"{at}: too many entities ({len(ents)} > {MAX_ENTITIES})"
        if not all(_is_id(e) for e in ents):
            return f"{at}: entities must be integer ids"
    for k in ("x", "z", "angle"):
        if k in o and not _is_num(o[k]):
            return f"{at}: {k} must be a number"
    if "target" in o and not _is_id(o["target"]):
        return f"{at}: target must be an integer entity id"
    for k in ("template", "name", "stance", "formation", "status"):
        if k in o and not (isinstance(o[k], str) and 0 < len(o[k]) <= MAX_STR):
            return f"{at}: {k} must be a short string"
    if typ == "train":
        if not isinstance(o.get("template"), str):
            return f"{at}: train needs template"
        c = o.get("count", 1)
        if not (isinstance(c, int) and not isinstance(c, bool) and 1 <= c <= 50):
            return f"{at}: count must be 1..50"
    if typ in ("diplomacy", "tribute"):
        other = o.get("player", o.get("player_id", o.get("to")))
        if not _is_id(other) or other not in players or other == player:
            return f"{at}: {typ} needs another player id in this match"
    return None


def validate_orders_body(body: Any, player: int, players: frozenset[int]) -> OrdersCheck:
    """Schema-check a sidecar body `{"orders": [...], "note"?: str}`. All or nothing."""
    if not isinstance(body, dict):
        return OrdersCheck((), None, ('body must be a JSON object: {"orders": [...]}',))
    orders = body.get("orders")
    if not isinstance(orders, list):
        return OrdersCheck((), None, ('"orders" must be a list',))
    note = body.get("note")
    if note is not None and not isinstance(note, str):
        return OrdersCheck((), None, ('"note" must be a string',))
    note = (note or "")[:MAX_NOTE] or None
    if len(orders) > MAX_ORDERS:
        return OrdersCheck((), note, (f"too many orders ({len(orders)} > {MAX_ORDERS})",))
    problems = tuple(p for i, o in enumerate(orders) if (p := _order_problem(i, o, player, players)))
    if problems:
        return OrdersCheck((), note, problems)
    return OrdersCheck(tuple(dict(o) for o in orders), note, ())


def match_player(full: Mapping[str, Any] | None, slug: str) -> int | None:
    """This team's player id in the live snapshot (by slug), or None if not playing."""
    for t in (full or {}).get("teams") or ():
        if isinstance(t, dict) and (t.get("team") or t.get("slug")) == slug and _is_id(t.get("player")):
            return int(t["player"])
    return None


def match_players(full: Mapping[str, Any] | None) -> frozenset[int]:
    return frozenset(int(t["player"]) for t in (full or {}).get("teams") or () if isinstance(t, dict) and _is_id(t.get("player")))


# ---- forwarding ----------------------------------------------------------------


@dataclass(frozen=True)
class SinkReply:
    status: int
    payload: Mapping[str, Any]


class OrderSink(Protocol):
    name: str

    def submit(self, player: int, orders: tuple[dict[str, Any], ...], note: str | None) -> SinkReply: ...


@dataclass(frozen=True)
class NoSink:
    name: str = "none"

    def submit(self, player: int, orders: tuple[dict[str, Any], ...], note: str | None) -> SinkReply:
        return SinkReply(
            503,
            {
                "error": "HTTP orders are not enabled on this arena; upload general.py with POST /api/submit instead",
                "accepted": 0,
            },
        )


def is_loopback_url(url: str) -> bool:
    try:
        u = urlparse(url)
    except ValueError:
        return False
    return u.scheme == "http" and (u.hostname or "") in ("127.0.0.1", "localhost", "::1")


@dataclass(frozen=True)
class LiveRunnerSink:
    """Forward to `live/server_three.py` `POST /api/orders?key=<runner key>` on loopback."""

    base_url: str
    keys_file: Path
    timeout_s: float = 2.0
    name: str = "live"

    def runner_key(self, player: int) -> str | None:
        try:
            data = json.loads(self.keys_file.read_text())
        except (OSError, ValueError):
            return None
        teams = data.get("teams") if isinstance(data, dict) else None
        key = (teams or {}).get(str(player))
        return key if isinstance(key, str) and key else None

    def submit(self, player: int, orders: tuple[dict[str, Any], ...], note: str | None) -> SinkReply:
        key = self.runner_key(player)
        if key is None:
            return SinkReply(503, {"error": "runner is not ready for orders (no runner key for your player yet)", "accepted": 0})
        url = f"{self.base_url.rstrip('/')}/api/orders?key={quote(key, safe='')}"
        body = json.dumps({"orders": list(orders), "note": note}).encode()
        req = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                return SinkReply(resp.status, _json_or(resp.read()))
        except urllib.error.HTTPError as exc:
            payload = _json_or(exc.read())
            # Never pass a runner 403/404 (its own key problem) through as "your key is wrong".
            status = exc.code if exc.code in (400, 409, 422, 429) else 502
            return SinkReply(status, {"error": str(payload.get("error") or f"runner returned {exc.code}"), "accepted": 0})
        except (urllib.error.URLError, TimeoutError, OSError):
            return SinkReply(503, {"error": "runner is not reachable; try again in a few seconds", "accepted": 0})


def _json_or(raw: bytes) -> dict[str, Any]:
    try:
        out = json.loads(raw or b"{}")
    except ValueError:
        return {}
    return out if isinstance(out, dict) else {"result": out}


def sink_from_env() -> OrderSink:
    """`ARENA_ORDERS_URL=http://127.0.0.1:<runner port>` turns on forwarding (loopback only)."""
    url = os.environ.get("ARENA_ORDERS_URL", "").strip()
    if not url:
        return NoSink()
    if not is_loopback_url(url):
        raise ValueError("ARENA_ORDERS_URL must be http://127.0.0.1:<port> (the runner stays on loopback)")
    keys = Path(os.environ.get("ARENA_RUNNER_KEYS_FILE", "/tmp/arena-duel-keys.json"))
    return LiveRunnerSink(url, keys)
