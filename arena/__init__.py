"""Arena bot SDK (SPEC 4.2).

Bots implement ``def act(view: arena.View) -> list[arena.Order]``.
Allowed imports in a bot: the Python standard library, ``arena``, and ``numpy``.
The engine evaluate endpoint is not part of this package and is never reachable from bots.
"""

from arena.catalog import load_catalog, resolve_structure, resolve_unit
from arena.costs import (
    BUILDING_KINDS,
    UNIT_WORDS,
    WORKER_KIND,
    building_costs,
    can_afford,
    cost,
    house_room,
    soldier_kind,
)
from arena.orders import Order
from arena.validate import (
    MAX_ENTITIES_PER_ORDER,
    MAX_ORDERS_PER_TICK,
    OrderLimits,
    validate_orders,
)
from arena.nodes import ResourceNode
from arena.view import Entity, Me, PlayerInfo, View
from arena import orders

__version__ = "0.4.0"

__all__ = [
    "BUILDING_KINDS",
    "UNIT_WORDS",
    "WORKER_KIND",
    "building_costs",
    "can_afford",
    "cost",
    "house_room",
    "soldier_kind",
    "Entity",
    "MAX_ENTITIES_PER_ORDER",
    "MAX_ORDERS_PER_TICK",
    "Me",
    "Order",
    "PlayerInfo",
    "OrderLimits",
    "ResourceNode",
    "View",
    "load_catalog",
    "orders",
    "resolve_structure",
    "resolve_unit",
    "validate_orders",
]
