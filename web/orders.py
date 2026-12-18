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

Pure parts (`validate_orders_body`, `resolve_order_player`, `OrderPolicy`) are frozen-dataclass in/out.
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

from web.config import KeyRecord

# SPEC §4.3. Kept in step with runner/orders.py ALLOWED_TYPES (a test checks it).
ALLOWED_TYPES = frozenset(
    {
        "walk", "attack-walk", "attack", "gather", "train", "construct", "stance",
        "formation", "diplomacy", "tribute", "stop", "garrison", "ungarrison",
    }
)
# Largest entity id the engine hands out (32-bit signed).
MAX_ENTITY_ID = 2**31 - 1


@dataclass(frozen=True)
class OrderPolicy:
    """SPEC §4.3 limits for one sidecar POST."""

    max_orders: int = 50
    max_entities_per_order: int = 200
    max_note_chars: int = 200
    max_text_chars: int = 128
    max_train_count: int = 50


DEFAULT_ORDER_POLICY = OrderPolicy()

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
TYPES_WITHOUT_ENTITIES = frozenset({"diplomacy", "tribute"})
NUMBER_FIELDS = ("x", "z", "angle")
TEXT_FIELDS = ("template", "name", "stance", "formation", "status")


@dataclass(frozen=True)
class OrdersCheck:
    orders: tuple[dict[str, Any], ...]
    note: str | None
    problems: tuple[str, ...]

    @property
    def is_ok(self) -> bool:
        return not self.problems


def is_entity_id(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_ENTITY_ID


def is_finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def order_problem(
    index: int, order: Any, player: int, players_in_match: frozenset[int], policy: OrderPolicy = DEFAULT_ORDER_POLICY
) -> str | None:
    """Why one order is refused, or None if its shape is fine."""
    where = f"order {index}"
    if not isinstance(order, dict):
        return f"{where}: must be an object"
    order_type = order.get("type")
    if order_type not in ALLOWED_TYPES:
        return f"{where}: type {order_type!r} not allowed (use one of {', '.join(sorted(ALLOWED_TYPES))})"
    unknown_fields = set(order) - TYPE_FIELDS[order_type]
    if unknown_fields:
        return f"{where}: unknown field(s) {', '.join(sorted(map(str, unknown_fields)))} for {order_type}"
    if order_type not in TYPES_WITHOUT_ENTITIES:
        entity_ids = order.get("entities")
        if not isinstance(entity_ids, list) or not entity_ids:
            return f"{where}: entities must be a non-empty list of your unit ids"
        if len(entity_ids) > policy.max_entities_per_order:
            return f"{where}: too many entities ({len(entity_ids)} > {policy.max_entities_per_order})"
        if not all(is_entity_id(entity_id) for entity_id in entity_ids):
            return f"{where}: entities must be integer ids"
    for field_name in NUMBER_FIELDS:
        if field_name in order and not is_finite_number(order[field_name]):
            return f"{where}: {field_name} must be a number"
    if "target" in order and not is_entity_id(order["target"]):
        return f"{where}: target must be an integer entity id"
    for field_name in TEXT_FIELDS:
        value = order.get(field_name)
        if field_name in order and not (isinstance(value, str) and 0 < len(value) <= policy.max_text_chars):
            return f"{where}: {field_name} must be a short string"
    if order_type == "train":
        if not isinstance(order.get("template"), str):
            return f"{where}: train needs template"
        count = order.get("count", 1)
        if not (isinstance(count, int) and not isinstance(count, bool) and 1 <= count <= policy.max_train_count):
            return f"{where}: count must be 1..{policy.max_train_count}"
    if order_type in TYPES_WITHOUT_ENTITIES:
        other_player = order.get("player", order.get("player_id", order.get("to")))
        if not is_entity_id(other_player) or other_player not in players_in_match or other_player == player:
            return f"{where}: {order_type} needs another player id in this match"
    return None


def validate_orders_body(
    body: Any, player: int, players_in_match: frozenset[int], policy: OrderPolicy = DEFAULT_ORDER_POLICY
) -> OrdersCheck:
    """Schema-check a sidecar body `{"orders": [...], "note"?: str}`. All or nothing."""
    if not isinstance(body, dict):
        return OrdersCheck((), None, ('body must be a JSON object: {"orders": [...]}',))
    orders = body.get("orders")
    if not isinstance(orders, list):
        return OrdersCheck((), None, ('"orders" must be a list',))
    note = body.get("note")
    if note is not None and not isinstance(note, str):
        return OrdersCheck((), None, ('"note" must be a string',))
    note = (note or "")[: policy.max_note_chars] or None
    if len(orders) > policy.max_orders:
        return OrdersCheck((), note, (f"too many orders ({len(orders)} > {policy.max_orders})",))
    problems = tuple(
        problem
        for index, order in enumerate(orders)
        if (problem := order_problem(index, order, player, players_in_match, policy))
    )
    if problems:
        return OrdersCheck((), note, problems)
    return OrdersCheck(tuple(dict(order) for order in orders), note, ())


def find_match_player(snapshot: Mapping[str, Any] | None, slug: str) -> int | None:
    """This team's player id in the live snapshot (by slug), or None if not playing."""
    for team in (snapshot or {}).get("teams") or ():
        if isinstance(team, dict) and (team.get("team") or team.get("slug")) == slug and is_entity_id(team.get("player")):
            return int(team["player"])
    return None


def players_in_match(snapshot: Mapping[str, Any] | None) -> frozenset[int]:
    return frozenset(
        int(team["player"])
        for team in (snapshot or {}).get("teams") or ()
        if isinstance(team, dict) and is_entity_id(team.get("player"))
    )


@dataclass(frozen=True)
class PlayerResolution:
    """Who an order POST acts for, or why it is refused (`http_status` + `error`)."""

    player: int | None
    http_status: int = 200
    error: str = ""


def resolve_order_player(key_record: KeyRecord | None, snapshot: Mapping[str, Any] | None) -> PlayerResolution:
    """Key → this team's player id in the live match. Refuse rather than guess."""
    if key_record is None or key_record.role != "team" or key_record.player is None:
        return PlayerResolution(None, 403, "team key required (X-Team-Key header)")
    if snapshot is None:
        return PlayerResolution(None, 503, "no match running yet")
    player = find_match_player(snapshot, key_record.slug)
    if player is None:
        return PlayerResolution(None, 409, f"team {key_record.slug} is not in the current match")
    if player != key_record.player:
        # Roster and runner disagree about who is who: never move someone else's units.
        return PlayerResolution(None, 409, "arena roster mismatch; tell the organiser")
    return PlayerResolution(player)


# ---- forwarding ----------------------------------------------------------------


@dataclass(frozen=True)
class SinkReply:
    http_status: int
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
                "error": "HTTP orders are not enabled on this arena; upload strategy.py with POST /api/submit instead",
                "accepted": 0,
            },
        )


LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
# Runner statuses passed through as-is; anything else (its own 403/404 key trouble) is a 502.
PASSED_THROUGH_STATUSES = frozenset({400, 409, 422, 429})


def is_loopback_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    return parsed.scheme == "http" and (parsed.hostname or "") in LOOPBACK_HOSTS


@dataclass(frozen=True)
class LiveRunnerSink:
    """Forward to `live/server_three.py` `POST /api/orders?key=<runner key>` on loopback."""

    base_url: str
    keys_file: Path
    timeout_s: float = 2.0
    name: str = "live"

    def find_runner_key(self, player: int) -> str | None:
        try:
            stored = json.loads(self.keys_file.read_text())
        except (OSError, ValueError):
            return None
        team_keys = stored.get("teams") if isinstance(stored, dict) else None
        runner_key = (team_keys or {}).get(str(player))
        return runner_key if isinstance(runner_key, str) and runner_key else None

    def submit(self, player: int, orders: tuple[dict[str, Any], ...], note: str | None) -> SinkReply:
        runner_key = self.find_runner_key(player)
        if runner_key is None:
            return SinkReply(503, {"error": "runner is not ready for orders (no runner key for your player yet)", "accepted": 0})
        url = f"{self.base_url.rstrip('/')}/api/orders?key={quote(runner_key, safe='')}"
        body = json.dumps({"orders": list(orders), "note": note}).encode()
        request = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_s) as response:
                return SinkReply(response.status, _json_object_or_empty(response.read()))
        except urllib.error.HTTPError as error:
            payload = _json_object_or_empty(error.read())
            http_status = error.code if error.code in PASSED_THROUGH_STATUSES else 502
            return SinkReply(http_status, {"error": str(payload.get("error") or f"runner returned {error.code}"), "accepted": 0})
        except (urllib.error.URLError, TimeoutError, OSError):
            return SinkReply(503, {"error": "runner is not reachable; try again in a few seconds", "accepted": 0})


@dataclass(frozen=True)
class ServiceRunnerSink:
    """Forward to the workshop runner's loopback intake: `python -m runner.service` `POST /orders`.

    Contract (docs/WORKSHOP_READINESS.md §7): body `{"player", "orders", "note"}` →
    `{"ok", "queued", "dropped", "player", "note"}`; 409 when no match is running.
    """

    base_url: str
    timeout_s: float = 2.0
    name: str = "runner"

    def submit(self, player: int, orders: tuple[dict[str, Any], ...], note: str | None) -> SinkReply:
        url = f"{self.base_url.rstrip('/')}/orders"
        body = json.dumps({"player": player, "orders": list(orders), "note": note or ""}).encode()
        request = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_s) as response:
                reply = _json_object_or_empty(response.read())
                return SinkReply(
                    response.status,
                    {
                        "ok": bool(reply.get("ok")),
                        "accepted": int(reply.get("queued") or 0),
                        "dropped": int(reply.get("dropped") or 0),
                        "note": "queued for the next decision tick; rejects show in /api/errors",
                    },
                )
        except urllib.error.HTTPError as error:
            payload = _json_object_or_empty(error.read())
            http_status = error.code if error.code in PASSED_THROUGH_STATUSES else 502
            return SinkReply(http_status, {"error": str(payload.get("error") or f"runner returned {error.code}"), "accepted": 0})
        except (urllib.error.URLError, TimeoutError, OSError):
            return SinkReply(503, {"error": "runner is not reachable; try again in a few seconds", "accepted": 0})


def _json_object_or_empty(raw: bytes) -> dict[str, Any]:
    try:
        parsed = json.loads(raw or b"{}")
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {"result": parsed}


def sink_from_env(environ: Mapping[str, str] = os.environ) -> OrderSink:
    """`ARENA_ORDERS_URL=http://127.0.0.1:<runner admin port>` turns on forwarding (loopback only)."""
    url = environ.get("ARENA_ORDERS_URL", "").strip()
    if not url:
        return NoSink()
    if not is_loopback_url(url):
        raise ValueError("ARENA_ORDERS_URL must be http://127.0.0.1:<port> (the runner stays on loopback)")
    legacy_keys_file = environ.get("ARENA_RUNNER_KEYS_FILE", "").strip()
    if legacy_keys_file:
        # Deprecated live/server_three.py runner (its own per-player keys).
        return LiveRunnerSink(url, Path(legacy_keys_file))
    # The workshop runner (`python -m runner.service`): point at its admin port, e.g. http://127.0.0.1:8200.
    return ServiceRunnerSink(url)
