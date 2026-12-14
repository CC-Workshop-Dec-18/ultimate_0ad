"""Copy to factions/<your-slug>/general.py and replace act()."""
from __future__ import annotations

import arena
from arena import Order, View


def act(view: View) -> list[Order]:
    infantry = [u.id for u in view.units(cls="infantry")]
    if len(infantry) < 3:
        return []
    capital = view.capital()
    if capital is None:
        return []
    view.log("template: attack-move toward map center")
    return [arena.orders.attack_move(infantry[:12], capital.x + 50, capital.z)]