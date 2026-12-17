"""Economy starter: gather, keep a stockpile, train, defend at home; attack only what comes into sight."""

from dataclasses import dataclass
from typing import Any

from arena import Entity, Order, View, orders


@dataclass(frozen=True)
class EconomyPolicy:
    gather_radius_m: float = 180.0
    worker_target: int = 10
    worker_food_cost: float = 100.0  # train a worker only with this much food banked
    soldier_food_cost: float = 120.0  # ...and a spearman only with this much food and wood
    soldier_wood_cost: float = 120.0


DEFAULT_POLICY = EconomyPolicy()


def act(view: View) -> list[Order]:
    return decide(view, DEFAULT_POLICY)


def decide(view: View, policy: EconomyPolicy) -> list[Order]:
    capital = view.capital()
    home = (capital.x, capital.z) if capital is not None else (0.0, 0.0)
    military_units = view.units("infantry") + view.units("cavalry")
    return (
        gather_orders(view, view.idle_workers(), home, policy)
        + train_orders(view, capital, policy)
        + army_orders(military_units, visible_enemies(view), capital)
    )


def gather_orders(view: View, idle_workers: list[Entity], home: tuple[float, float], policy: EconomyPolicy) -> list[Order]:
    """Half the idle workers to food, half to wood; all to whichever exists if only one does."""
    if not idle_workers:
        return []
    food = resource_piles(view, "food", home, policy.gather_radius_m)
    wood = resource_piles(view, "wood", home, policy.gather_radius_m)
    half = len(idle_workers) // 2
    if food and wood and len(idle_workers) > 1:
        return [orders.gather(idle_workers[:half], food[0]), orders.gather(idle_workers[half:], wood[0])]
    if food:
        return [orders.gather(idle_workers, food[0])]
    if wood:
        return [orders.gather(idle_workers, wood[0])]
    return []


def train_orders(view: View, capital: Entity | None, policy: EconomyPolicy) -> list[Order]:
    """Workers first up to the target, then spearmen, always keeping a stockpile."""
    if capital is None or view.me.pop >= view.me.pop_limit:
        return []
    food = view.me.resources.get("food", 0)
    wood = view.me.resources.get("wood", 0)
    if food >= policy.worker_food_cost and len(view.units("worker")) < policy.worker_target:
        return [orders.train(capital, "worker", 1)]
    if food >= policy.soldier_food_cost and wood >= policy.soldier_wood_cost:
        return [orders.train(capital, "spearman", 1)]
    return []


def army_orders(military_units: list[Entity], enemies_in_sight: list[Entity], capital: Entity | None) -> list[Order]:
    """Attack what we can see; otherwise stay home in a defensive stance."""
    if not military_units:
        return []
    if enemies_in_sight:
        target = enemies_in_sight[0]
        return [orders.attack_move(military_units, target.x, target.z)]
    if capital is not None:
        return [orders.stance(military_units, "defensive"), orders.walk(military_units, capital.x, capital.z)]
    return []


def visible_enemies(view: View) -> list[Entity]:
    return [enemy for enemy in view.enemies() if not enemy.fogged]


def resource_piles(view: View, kind: str, home: tuple[float, float], radius_m: float) -> list[Any]:
    """Piles near home, nearest first. Workers can't hunt ("game" is for cavalry): food means berries first."""
    if kind == "food":
        return view.resources_near("berry", home, radius_m) or view.resources_near("food", home, radius_m)
    return view.resources_near(kind, home, radius_m)
