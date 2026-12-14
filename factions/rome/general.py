"""Starter Rome bot. Replace this file through a merged PR during the workshop."""

from __future__ import annotations

import arena
from arena import orders


def act(view: arena.View) -> list[arena.Order]:
    army = view.units(cls="infantry") + view.units(cls="cavalry")
    enemies = view.enemies()
    if army and enemies:
        target = enemies[0]
        view.log(f"army of {len(army)} marching on spotted enemy")
        return [orders.attack_move(army, target.x, target.z)]
    capital = view.capital()
    if army and capital:
        return [orders.walk(army, capital.x + 20, capital.z + 20)]
    return []
