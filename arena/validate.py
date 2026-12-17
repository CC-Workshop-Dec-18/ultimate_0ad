"""Order validation (SPEC 4.3). Used by the sandbox before orders leave a tick."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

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

MAX_ORDERS_PER_TICK = 50
MAX_ENTITIES_PER_ORDER = 200
# ``evaluate`` is runner-only. Reject it by name even though it is already
# outside ALLOWED_TYPES, so a leak is obvious in tests and logs.
FORBIDDEN_TYPES = frozenset({"evaluate", "research", "cheat", "dev-command"})
TYPES_WITHOUT_ENTITIES = frozenset({"diplomacy", "tribute"})


@dataclass(frozen=True)
class OrderLimits:
    """Per-tick order caps. The defaults are the contract: 50 orders, 200 ids each."""

    max_orders_per_tick: int = MAX_ORDERS_PER_TICK
    max_entities_per_order: int = MAX_ENTITIES_PER_ORDER


DEFAULT_LIMITS = OrderLimits()


class InvalidOrders(ValueError):
    """The whole decision tick must be dropped."""


def as_entity_id(index: int, raw_id: Any) -> int:
    """An entity id as an int, or ``InvalidOrders`` naming the order."""
    try:
        return int(raw_id)
    except (TypeError, ValueError) as exc:
        raise InvalidOrders(f"order {index} has a non-integer entity id") from exc


def check_order(
    index: int,
    raw: Any,
    *,
    owned_ids: set[int],
    visible_enemy_ids: set[int],
    limits: OrderLimits,
) -> dict[str, Any]:
    """Return a copy of one order if it is legal, else raise ``InvalidOrders``."""
    if not isinstance(raw, dict):
        raise InvalidOrders(f"order {index} is not an object")
    order_type = str(raw.get("type") or "")
    if order_type in FORBIDDEN_TYPES:
        raise InvalidOrders(f"order {index} uses forbidden type {order_type!r}")
    if order_type not in ALLOWED_TYPES:
        raise InvalidOrders(f"order {index} has unsupported type {order_type!r}")

    entities = raw.get("entities") or []
    if not isinstance(entities, list):
        raise InvalidOrders(f"order {index} entities must be a list")
    if len(entities) > limits.max_entities_per_order:
        raise InvalidOrders(
            f"order {index} has too many entities "
            f"({len(entities)} > {limits.max_entities_per_order})"
        )
    if order_type not in TYPES_WITHOUT_ENTITIES and not entities:
        raise InvalidOrders(f"order {index} type {order_type!r} requires entities")

    for raw_id in entities:
        entity_id = as_entity_id(index, raw_id)
        if entity_id not in owned_ids:
            raise InvalidOrders(f"order {index} entity {entity_id} is not owned by this player")

    if order_type == "attack":
        try:
            target_id = int(raw.get("target"))
        except (TypeError, ValueError) as exc:
            raise InvalidOrders(f"order {index} attack target is missing") from exc
        if target_id not in visible_enemy_ids:
            raise InvalidOrders(f"order {index} attack target {target_id} is not visible")

    return dict(raw)


def validate_orders(
    orders: Iterable[dict[str, Any]],
    *,
    owned_ids: set[int],
    visible_enemy_ids: set[int] | None = None,
    limits: OrderLimits = DEFAULT_LIMITS,
) -> list[dict[str, Any]]:
    """Return a copy of ``orders`` if every order is legal.

    Raises InvalidOrders if any order is illegal; the caller drops the tick.
    Only your own ids may be commanded; ``attack`` needs a visible enemy target.
    """
    items = list(orders)
    if len(items) > limits.max_orders_per_tick:
        raise InvalidOrders(f"too many orders ({len(items)} > {limits.max_orders_per_tick})")
    return [
        check_order(
            index,
            raw,
            owned_ids=owned_ids,
            visible_enemy_ids=visible_enemy_ids or set(),
            limits=limits,
        )
        for index, raw in enumerate(items)
    ]
