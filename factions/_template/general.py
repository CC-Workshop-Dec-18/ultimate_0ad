"""Copy to factions/<your-slug>/general.py — workshop pacing, economy, diplomacy."""
from __future__ import annotations

import arena
from arena import Order, View

# Workshop duels: boom, then fight (~10 min sim); matches target ~20 min wall clock.
FIGHT_AT_MIL = 28
FIGHT_AFTER_S = 600.0


def act(view: View) -> list[Order]:
    orders: list[Order] = []
    mil = list(view.units(cls="infantry"))
    workers = view.idle_workers()
    cap = view.capital()
    t = view.t

    if int(t) % 300 == 0:
        for other_id, stance in view.diplomacy.items():
            if stance == "neutral":
                orders.append(arena.orders.diplomacy(other_id, "ally"))
                break

    rebuilding = len(mil) == 0
    booming = len(mil) < FIGHT_AT_MIL and t < FIGHT_AFTER_S
    if (booming or rebuilding) and cap:
        orders.append(arena.orders.train(cap.id, "spearman", 3))
        # Workers can't hunt ("game" is for cavalry): send them to berries, else any food.
        piles = view.resources_near("berry", (cap.x, cap.z), 120) or view.resources_near("food", (cap.x, cap.z), 90)
        if workers and piles:
            orders.append(arena.orders.gather([w.id for w in workers[:6]], piles[0].id))
        if orders:
            view.log("template: economy" if booming else "template: rebuild after wipe")
            return orders

    if not mil or cap is None:
        return orders

    if int(t) % 5 == 0:
        orders.append(arena.orders.train(cap.id, "spearman", 2))
    orders.append(arena.orders.attack_move([u.id for u in mil[:24]], cap.x + 60, cap.z))
    return orders