"""Order validation (SPEC 4.3). Used by the sandbox before orders leave a tick."""

from __future__ import annotations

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


class InvalidOrders(ValueError):
    """The whole decision tick must be dropped."""


def validate_orders(
    orders: Iterable[dict[str, Any]],
    *,
    owned_ids: set[int],
    visible_enemy_ids: set[int] | None = None,
) -> list[dict[str, Any]]:
    """Return a copy of ``orders`` if every order is legal.

    Raises InvalidOrders if any order is illegal; the caller drops the tick.
    """
    visible_enemy_ids = visible_enemy_ids or set()
    items = list(orders)
    if len(items) > MAX_ORDERS_PER_TICK:
        raise InvalidOrders(f"too many orders ({len(items)} > {MAX_ORDERS_PER_TICK})")

    cleaned: list[dict[str, Any]] = []
    for i, raw in enumerate(items):
        if not isinstance(raw, dict):
            raise InvalidOrders(f"order {i} is not an object")
        cmd_type = str(raw.get("type") or "")
        if cmd_type in FORBIDDEN_TYPES or cmd_type == "evaluate":
            raise InvalidOrders(f"order {i} uses forbidden type {cmd_type!r}")
        if cmd_type not in ALLOWED_TYPES:
            raise InvalidOrders(f"order {i} has unsupported type {cmd_type!r}")

        entities = raw.get("entities") or []
        if not isinstance(entities, list):
            raise InvalidOrders(f"order {i} entities must be a list")
        if len(entities) > MAX_ENTITIES_PER_ORDER:
            raise InvalidOrders(
                f"order {i} has too many entities ({len(entities)} > {MAX_ENTITIES_PER_ORDER})"
            )

        needs_entities = cmd_type not in {"diplomacy", "tribute"}
        if needs_entities and not entities:
            raise InvalidOrders(f"order {i} type {cmd_type!r} requires entities")

        for eid in entities:
            try:
                ent_id = int(eid)
            except (TypeError, ValueError) as exc:
                raise InvalidOrders(f"order {i} has a non-integer entity id") from exc
            if ent_id not in owned_ids:
                raise InvalidOrders(f"order {i} entity {ent_id} is not owned by this player")

        if cmd_type == "attack":
            target = raw.get("target")
            try:
                target_id = int(target)
            except (TypeError, ValueError) as exc:
                raise InvalidOrders(f"order {i} attack target is missing") from exc
            if target_id not in visible_enemy_ids:
                raise InvalidOrders(f"order {i} attack target {target_id} is not visible")

        cleaned.append(dict(raw))
    return cleaned
