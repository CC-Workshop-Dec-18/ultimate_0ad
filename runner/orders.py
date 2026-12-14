"""Order validation (SPEC 4.3). Invalid orders are dropped, never sent."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from runner.resources import NodeSeen, gather_target_problem

ALLOWED_TYPES = frozenset(
    {
        "walk",
        "attack-walk",
        "attack",
        "gather",
        "train",
        "construct",
        "stance",
        "formation",
        "diplomacy",
        "tribute",
        "stop",
        "garrison",
        "ungarrison",
    }
)

# Keys copied through to the engine. Anything else is stripped.
_TYPE_KEYS: dict[str, frozenset[str]] = {
    "walk": frozenset({"type", "entities", "x", "z", "queued"}),
    "attack-walk": frozenset(
        {"type", "entities", "x", "z", "queued", "targetClasses", "allowCapture"}
    ),
    "attack": frozenset({"type", "entities", "target", "queued", "allowCapture"}),
    "gather": frozenset({"type", "entities", "target", "queued"}),
    "train": frozenset({"type", "entities", "template", "count"}),
    "construct": frozenset(
        {
            "type",
            "entities",
            "template",
            "x",
            "z",
            "angle",
            "autorepair",
            "autocontinue",
            "queued",
        }
    ),
    "stance": frozenset({"type", "entities", "name", "stance"}),
    "formation": frozenset({"type", "entities", "name", "formation"}),
    "diplomacy": frozenset({"type", "player", "player_id", "status", "source", "to"}),
    "tribute": frozenset({"type", "player", "player_id", "amounts", "resources"}),
    "stop": frozenset({"type", "entities"}),
    "garrison": frozenset({"type", "entities", "target", "queued"}),
    "ungarrison": frozenset({"type", "entities"}),
}

MAX_ORDERS_PER_TICK = 50
MAX_ENTITIES_PER_ORDER = 200

# Never accepted from bots. `/evaluate` is runner-only (SPEC 4.3).
_BLOCKED_TYPES = frozenset(
    {
        "evaluate",
        "aichat",
        "reveal-map",
        "cheat",
        "debug",
        "gamesetup",
        "reset",
    }
)


@dataclass(frozen=True)
class DroppedOrder:
    reason: str
    order: Any | None = None
    # Soft drops (stale resource targets) lose only that order, not the whole call.
    soft: bool = False


def orders_to_dicts(raw: Any) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if isinstance(raw, dict) and "orders" in raw:
        raw = raw["orders"]
    elif isinstance(raw, dict) and raw.get("type"):
        raw = [raw]
    if not isinstance(raw, list):
        raise TypeError("bot result is not a list of orders")
    out: list[dict[str, Any]] = []
    for item in raw:
        out.append(_to_dict(item))
    return out


def validate_orders(
    raw: Any,
    *,
    owned_ids: Iterable[int],
    visible_ids: Iterable[int] | None = None,
    player_id: int | None = None,
    nodes: Mapping[int, NodeSeen] | None = None,
) -> tuple[list[dict[str, Any]], list[DroppedOrder]]:
    """Return (accepted engine commands, drops).

    `visible_ids` is the set of entity ids this player may target with `attack`
    (own units plus currently visible enemies). If omitted, `attack` on a
    non-owned target is dropped. When `nodes` is given, `gather` targets must
    be an own entity or a node this team has explored and not seen depleted.
    """
    drops: list[DroppedOrder] = []
    try:
        orders = orders_to_dicts(raw)
    except TypeError as exc:
        return [], [DroppedOrder(str(exc), raw)]

    if len(orders) > MAX_ORDERS_PER_TICK:
        drops.append(
            DroppedOrder(
                f"too many orders ({len(orders)} > {MAX_ORDERS_PER_TICK})", None
            )
        )
        orders = orders[:MAX_ORDERS_PER_TICK]

    owned = {int(i) for i in owned_ids}
    visible = {int(i) for i in visible_ids} if visible_ids is not None else set(owned)

    accepted: list[dict[str, Any]] = []
    for order in orders:
        ok, reason, cleaned = _validate_one(
            order, owned=owned, visible=visible, player_id=player_id, nodes=nodes
        )
        if ok and cleaned is not None:
            accepted.append(cleaned)
        else:
            drops.append(
                DroppedOrder(reason or "invalid", order, soft=reason.startswith("gather target"))
            )
    return accepted, drops


def _to_dict(order: Any) -> dict[str, Any]:
    if isinstance(order, dict):
        return dict(order)
    if hasattr(order, "to_engine"):
        return dict(order.to_engine())
    if hasattr(order, "model_dump"):
        return dict(order.model_dump())
    if hasattr(order, "__dict__"):
        return {k: v for k, v in vars(order).items() if not k.startswith("_")}
    raise TypeError(f"cannot convert order {type(order)!r}")


def _validate_one(
    order: Mapping[str, Any],
    *,
    owned: set[int],
    visible: set[int],
    player_id: int | None,
    nodes: Mapping[int, NodeSeen] | None = None,
) -> tuple[bool, str, dict[str, Any] | None]:
    cmd_type = str(order.get("type") or "")
    if not cmd_type:
        return False, "missing type", None
    if cmd_type in _BLOCKED_TYPES or cmd_type == "evaluate":
        return False, f"blocked command type {cmd_type!r}", None
    if cmd_type not in ALLOWED_TYPES:
        return False, f"unsupported command type {cmd_type!r}", None

    entities = order.get("entities") or []
    if entities is None:
        entities = []
    if not isinstance(entities, list):
        return False, "entities must be a list", None
    if len(entities) > MAX_ENTITIES_PER_ORDER:
        return False, f"too many entities ({len(entities)} > {MAX_ENTITIES_PER_ORDER})", None

    ids: list[int] = []
    for ent in entities:
        try:
            ids.append(int(ent))
        except (TypeError, ValueError):
            return False, f"bad entity id {ent!r}", None
        if ids[-1] not in owned:
            return False, f"entity {ids[-1]} not owned by this player", None

    needs_units = cmd_type not in {"diplomacy", "tribute"}
    if needs_units and not ids:
        return False, "order has no entities", None

    if cmd_type == "attack":
        target = order.get("target")
        if target is None:
            return False, "attack missing target", None
        try:
            target_id = int(target)
        except (TypeError, ValueError):
            return False, "attack target is not an id", None
        if target_id not in visible:
            return False, f"attack target {target_id} is not visible", None

    if cmd_type == "gather" and nodes is not None:
        target = order.get("target")
        try:
            target_id = int(target)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return False, "gather needs an integer target id", None
        problem = gather_target_problem(target_id, nodes, owned)
        if problem:
            return False, problem, None

    allowed_keys = _TYPE_KEYS.get(cmd_type, frozenset({"type"}))
    cleaned = {k: v for k, v in order.items() if k in allowed_keys}
    cleaned["type"] = cmd_type
    if ids:
        cleaned["entities"] = ids
    if player_id is not None and cmd_type in {"diplomacy", "tribute"}:
        cleaned.setdefault("source", player_id)
    return True, "", cleaned
