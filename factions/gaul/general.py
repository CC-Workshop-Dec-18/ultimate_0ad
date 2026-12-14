"""Starter Gaul bot. Replace this file through a merged PR during the workshop."""

from __future__ import annotations

import arena
from arena import orders


def act(view: arena.View) -> list[arena.Order]:
    barracks_or_cc = view.capital()
    workers = view.idle_workers()
    if barracks_or_cc and view.me.resources.food >= 50:
        view.log("training spearmen at the capital")
        return [orders.train(barracks_or_cc, "spearman", 2)]
    army = view.units(cls="infantry")
    if army and barracks_or_cc:
        return [orders.stance(army, "defensive"), orders.formation(army, "box")]
    if workers and barracks_or_cc:
        return [orders.walk(workers, barracks_or_cc.x, barracks_or_cc.z)]
    return []
