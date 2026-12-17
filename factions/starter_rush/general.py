"""Rush starter: cheap spearmen non-stop, aggressive stance, march on the first enemy in sight."""

from dataclasses import dataclass
from typing import Any

from arena import Entity, Order, View, orders


@dataclass(frozen=True)
class RushPolicy:
    gather_radius_m: float = 180.0
    food_share_divisor: int = 3  # one idle worker in this many goes to food, the rest to wood
    soldier_food_cost: float = 50.0
    soldier_wood_cost: float = 50.0
    march_offset_m: float = 80.0  # with no enemy in sight, push this far out (x and z) from home


DEFAULT_POLICY = RushPolicy()


def act(view: View) -> list[Order]:
    return decide(view, DEFAULT_POLICY)


def decide(view: View, policy: RushPolicy) -> list[Order]:
    capital = view.capital()
    home = (capital.x, capital.z) if capital is not None else (0.0, 0.0)
    military_units = view.units("infantry") + view.units("cavalry")
    return (
        gather_orders(view, view.idle_workers(), home, policy)
        + train_orders(view, capital, policy)
        + army_orders(military_units, visible_enemies(view), capital, policy)
    )


def gather_orders(view: View, idle_workers: list[Entity], home: tuple[float, float], policy: RushPolicy) -> list[Order]:
    """A third of the idle workers on food, the rest on wood (wood pays for spearmen)."""
    if not idle_workers:
        return []
    food = resource_piles(view, "food", home, policy.gather_radius_m)
    wood = resource_piles(view, "wood", home, policy.gather_radius_m)
    food_count = max(1, len(idle_workers) // policy.food_share_divisor)
    result: list[Order] = []
    if food:
        result.append(orders.gather(idle_workers[:food_count], food[0]))
    wood_workers = idle_workers[food_count:] if food else idle_workers
    if wood and wood_workers:
        result.append(orders.gather(wood_workers, wood[0]))
    elif wood and not food:
        result.append(orders.gather(idle_workers, wood[0]))
    return result


def train_orders(view: View, capital: Entity | None, policy: RushPolicy) -> list[Order]:
    """A spearman whenever we can afford one and have room."""
    if capital is None or view.me.pop >= view.me.pop_limit:
        return []
    food = view.me.resources.get("food", 0)
    wood = view.me.resources.get("wood", 0)
    if food >= policy.soldier_food_cost and wood >= policy.soldier_wood_cost:
        return [orders.train(capital, "spearman", 1)]
    return []


def army_orders(
    military_units: list[Entity],
    enemies_in_sight: list[Entity],
    capital: Entity | None,
    policy: RushPolicy,
) -> list[Order]:
    """Always aggressive: attack the first enemy in sight, else push out from home."""
    if not military_units:
        return []
    result = [orders.stance(military_units, "aggressive")]
    if enemies_in_sight:
        target = enemies_in_sight[0]
        result.append(orders.attack_move(military_units, target.x, target.z))
    elif capital is not None:
        result.append(orders.attack_move(military_units, capital.x + policy.march_offset_m, capital.z + policy.march_offset_m))
    return result


def visible_enemies(view: View) -> list[Entity]:
    return [enemy for enemy in view.enemies() if not enemy.fogged]


def resource_piles(view: View, kind: str, home: tuple[float, float], radius_m: float) -> list[Any]:
    """Piles near home, nearest first. Workers can't hunt ("game" is for cavalry): food means berries first."""
    if kind == "food":
        return view.resources_near("berry", home, radius_m) or view.resources_near("food", home, radius_m)
    return view.resources_near(kind, home, radius_m)
