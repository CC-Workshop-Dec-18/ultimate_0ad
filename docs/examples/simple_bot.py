"""The smallest useful Arena bot: gather, train, and attack once the army is big enough.

A reference for the teams' agents (participants send a prompt from their team page
https://arena.gameplan-science.com/team/<slug>; the team's agent writes strategy.py from it).

A team's bot plays in the next match. For a stronger start (houses, a barracks, farms, rebuilding after a
wipe), copy factions/_template/strategy.py instead.
"""

from dataclasses import dataclass

import arena
from arena import Order, View


@dataclass(frozen=True)
class Plan:
    """The numbers to tune first."""

    workers_wanted: int = 20
    attack_at_army: int = 15
    train_batch: int = 3


PLAN = Plan()


def act(view: View) -> list[Order]:
    """Called every tick with what your team can see. Returns this tick's orders."""
    capital = view.capital()
    if capital is None:  # no civic centre left: nothing to train from
        return []
    return gather_orders(view, capital) + train_orders(view, capital, PLAN) + attack_orders(view, PLAN)


def gather_orders(view: View, capital) -> list[Order]:
    """Idle workers: half to food (berries), half to wood, at the nearest ones we know of."""
    workers = view.idle_workers()
    orders = []
    for kind, group in (("berry", workers[0::2]), ("wood", workers[1::2])):
        node = view.nearest(kind, capital)
        if group and node is not None:
            orders.append(arena.orders.gather(group, node))
    return orders


def train_orders(view: View, capital, plan: Plan) -> list[Order]:
    """Workers until we have enough, then soldiers. A train order we cannot afford is just rejected."""
    workers = view.units("worker") + view.units("civilian")
    kind = "civilian" if len(workers) < plan.workers_wanted else "spearman"
    if view.me.civ in ("rome", "iber") and kind == "spearman":
        kind = "javelineer"  # these civs have no village-phase spearman
    return [arena.orders.train(capital.id, kind, plan.train_batch)]


def attack_orders(view: View, plan: Plan) -> list[Order]:
    """Once the army is big enough, attack-move it at the nearest enemy we have seen."""
    army = view.units("infantry") + view.units("cavalry")
    enemies = view.enemies()
    if len(army) < plan.attack_at_army or not enemies:
        return []
    target = enemies[0]
    return [arena.orders.attack_move(army, target.x, target.z)]
