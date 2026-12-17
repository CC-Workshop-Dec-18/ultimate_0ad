"""Turtle starter: hold the civic centre. Gather food, wood and stone, train, stay defensive, build towers."""

from dataclasses import dataclass
from typing import Any

from arena import Entity, Order, View, orders


@dataclass(frozen=True)
class TurtlePolicy:
    gather_radius_m: float = 140.0
    worker_target: int = 10
    worker_food_cost: float = 50.0
    soldier_food_cost: float = 50.0
    soldier_wood_cost: float = 50.0
    tower_stone_cost: float = 100.0
    tower_wood_cost: float = 100.0
    tower_builders: int = 3
    tower_offset_m: float = 18.0  # towers go this far out (x and z) from the civic centre


DEFAULT_POLICY = TurtlePolicy()


def act(view: View) -> list[Order]:
    return decide(view, DEFAULT_POLICY)


def decide(view: View, policy: TurtlePolicy) -> list[Order]:
    capital = view.capital()
    home = (capital.x, capital.z) if capital is not None else (0.0, 0.0)
    military_units = view.units("infantry") + view.units("cavalry")
    return (
        gather_orders(view, view.idle_workers(), home, policy)
        + train_orders(view, capital, policy)
        + army_orders(military_units)
        + tower_orders(view, view.idle_workers(), capital, policy)
    )


def gather_orders(view: View, idle_workers: list[Entity], home: tuple[float, float], policy: TurtlePolicy) -> list[Order]:
    """Half the idle workers to food; of the rest, half to wood and half to stone."""
    if not idle_workers:
        return []
    food = resource_piles(view, "food", home, policy.gather_radius_m)
    wood = resource_piles(view, "wood", home, policy.gather_radius_m)
    stone = resource_piles(view, "stone", home, policy.gather_radius_m)
    food_count = max(1, len(idle_workers) // 2)
    result: list[Order] = []
    if food:
        result.append(orders.gather(idle_workers[:food_count], food[0]))
    rest = idle_workers[food_count:] if food else idle_workers
    wood_count = max(1, len(rest) // 2)
    if wood and rest:
        result.append(orders.gather(rest[:wood_count], wood[0]))
    stone_workers = rest[wood_count:] if wood and rest else rest
    if stone and stone_workers:
        result.append(orders.gather(stone_workers, stone[0]))
    elif wood and not food:
        result.append(orders.gather(idle_workers, wood[0]))
    return result


def train_orders(view: View, capital: Entity | None, policy: TurtlePolicy) -> list[Order]:
    """Workers up to the target, then spearmen."""
    if capital is None or view.me.pop >= view.me.pop_limit:
        return []
    food = view.me.resources.get("food", 0)
    wood = view.me.resources.get("wood", 0)
    if food >= policy.worker_food_cost and len(view.units("worker")) < policy.worker_target:
        return [orders.train(capital, "worker", 1)]
    if food >= policy.soldier_food_cost and wood >= policy.soldier_wood_cost:
        return [orders.train(capital, "spearman", 1)]
    return []


def army_orders(military_units: list[Entity]) -> list[Order]:
    """Never chase: defensive stance and fall back to the civic centre."""
    if not military_units:
        return []
    return [orders.stance(military_units, "defensive"), orders.retreat(military_units)]


def tower_orders(view: View, builders: list[Entity], capital: Entity | None, policy: TurtlePolicy) -> list[Order]:
    """With stone and wood banked, idle workers put a tower next to the civic centre."""
    if capital is None or not builders:
        return []
    stone = view.me.resources.get("stone", 0)
    wood = view.me.resources.get("wood", 0)
    if stone < policy.tower_stone_cost or wood < policy.tower_wood_cost:
        return []
    position = (capital.x + policy.tower_offset_m, capital.z + policy.tower_offset_m)
    return [orders.build(builders[: policy.tower_builders], "tower", position[0], position[1])]


def resource_piles(view: View, kind: str, home: tuple[float, float], radius_m: float) -> list[Any]:
    """Piles near home, nearest first. Workers can't hunt ("game" is for cavalry): food means berries first."""
    if kind == "food":
        return view.resources_near("berry", home, radius_m) or view.resources_near("food", home, radius_m)
    return view.resources_near(kind, home, radius_m)
