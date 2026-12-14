"""Arena SDK: what faction bots import.

Entry point for a bot::

    def act(view: arena.View) -> list[arena.Order]:
        army = view.units(cls="infantry")
        return [arena.orders.attack_move(army, x, z)]

Contracts are frozen dataclasses. Updates are pure functions (last state in,
next state out; settings as an argument). Allowed imports inside a faction
folder: the Python standard library, ``arena``, and ``numpy``.

``/evaluate`` is not part of this package. The runner uses it internally and
must never expose it to bots or HTTP clients.
"""

from arena import orders
from arena.models import Event, Order, TeamState
from arena.view import View

__all__ = ["View", "Order", "TeamState", "Event", "orders"]
