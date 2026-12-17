"""Turtle starter: hold the civic centre. Gather food, wood and stone, build houses, a barracks
and towers, train, stay defensive. Late in the game (or with a big army) it counterattacks: the
nearest enemy in sight, else a remembered enemy civic centre, else it scouts."""

import math
from dataclasses import dataclass, replace
from typing import Any, Mapping

from arena import Entity, Order, View, orders

MEMORY_KEY = "turtle"

# Game data (R28 templates), not tuning.
HOUSE_COST = {"wood": 150}
BARRACKS_COST = {"wood": 200, "stone": 100}
UNIT_WORDS = (
    "infantry", "cavalry", "champion", "hero", "support", "female", "citizen", "civilian", "worker",
    "siege", "ship", "spearman", "swordsman", "pikeman", "archer", "javelin", "slinger", "elephant",
)


@dataclass(frozen=True)
class TurtlePolicy:
    gather_radius_m: float = 140.0
    worker_target: int = 16
    worker_food_cost: float = 50.0
    soldier_food_cost: float = 50.0
    soldier_wood_cost: float = 50.0
    tower_stone_cost: float = 100.0
    tower_wood_cost: float = 100.0
    tower_builders: int = 3
    tower_offset_m: float = 18.0  # towers go this far out (x and z) from the civic centre
    counterattack_at_military: int = 45  # hold at home until the army is this big...
    counterattack_after_game_s: float = 2400.0  # ...or this much game time has passed
    house_room: int = 8  # build a house when free population is this low
    house_every_game_s: float = 25.0
    population_ceiling: int = 300
    builders: int = 3
    barracks_after_game_s: float = 180.0
    barracks_every_game_s: float = 60.0
    building_ring_m: float = 34.0
    building_ring_step_m: float = 16.0
    scout_radius_m: float = 250.0
    scout_step_m: float = 120.0
    scout_max_m: float = 700.0
    scout_turn_every_game_s: float = 45.0
    arrival_radius_m: float = 40.0
    retarget_m: float = 25.0
    max_remembered: int = 40


@dataclass(frozen=True)
class Sighting:
    """An enemy building we have seen."""

    x: float
    z: float
    is_civic: bool


@dataclass(frozen=True)
class TurtleState:
    enemy_buildings: tuple[Sighting, ...] = ()
    attack_target: tuple[float, float] | None = None
    building_slot: int = 0
    last_house_game_s: float | None = None
    last_barracks_game_s: float | None = None

    def to_memory(self) -> dict[str, Any]:
        return {
            "enemy_buildings": [[sighting.x, sighting.z, sighting.is_civic] for sighting in self.enemy_buildings],
            "attack_target": list(self.attack_target) if self.attack_target else None,
            "building_slot": self.building_slot,
            "last_house_game_s": self.last_house_game_s,
            "last_barracks_game_s": self.last_barracks_game_s,
        }

    @classmethod
    def from_memory(cls, memory: Mapping[str, Any] | None) -> "TurtleState":
        """Never raises: bad or missing memory gives a fresh state."""
        if not isinstance(memory, Mapping):
            return cls()
        try:
            target = memory.get("attack_target")
            return cls(
                enemy_buildings=tuple(Sighting(float(x), float(z), bool(c)) for x, z, c in memory.get("enemy_buildings") or ()),
                attack_target=(float(target[0]), float(target[1])) if target else None,
                building_slot=int(memory.get("building_slot") or 0),
                last_house_game_s=optional_float(memory.get("last_house_game_s")),
                last_barracks_game_s=optional_float(memory.get("last_barracks_game_s")),
            )
        except (TypeError, ValueError, IndexError):
            return cls()


def optional_float(value: Any) -> float | None:
    return None if value is None else float(value)


DEFAULT_POLICY = TurtlePolicy()


def act(view: View) -> list[Order]:
    state = TurtleState.from_memory(view.memory.get(MEMORY_KEY))
    next_state, result = decide(view, state, DEFAULT_POLICY)
    view.memory[MEMORY_KEY] = next_state.to_memory()
    return result


def decide(view: View, state: TurtleState, policy: TurtlePolicy) -> tuple[TurtleState, list[Order]]:
    capital = view.capital()
    home = (capital.x, capital.z) if capital is not None else (0.0, 0.0)
    military_units = view.units("infantry") + view.units("cavalry")
    state = replace(
        state,
        enemy_buildings=remember_enemy_buildings(state.enemy_buildings, view.enemies(), military_units, policy),
    )
    state, build, builder_ids, is_saving = building_orders(view, state, policy)
    idle_workers = [worker for worker in view.idle_workers() if worker.id not in builder_ids]
    train = [] if is_saving else train_orders(view, capital, policy)
    army, target = army_orders(military_units, visible_enemies(view), capital, state, view.t, policy)
    state = replace(state, attack_target=target)
    towers = [] if is_saving else tower_orders(view, idle_workers, capital, policy)
    return state, build + gather_orders(view, idle_workers, home, policy) + train + army + towers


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
    """Workers up to the target, then spearmen (civic centre and each finished barracks)."""
    if capital is None or view.me.pop >= view.me.pop_limit:
        return []
    food = view.me.resources.get("food", 0)
    wood = view.me.resources.get("wood", 0)
    if food >= policy.worker_food_cost and len(view.units("worker")) < policy.worker_target:
        return [orders.train(capital, "worker", 1)]
    result: list[Order] = []
    for building in [capital] + ready_barracks(view):
        if food >= policy.soldier_food_cost and wood >= policy.soldier_wood_cost:
            result.append(orders.train(building, "spearman", 1))
            food, wood = food - policy.soldier_food_cost, wood - policy.soldier_wood_cost
    return result


def army_orders(
    military_units: list[Entity],
    enemies_in_sight: list[Entity],
    capital: Entity | None,
    state: TurtleState,
    game_s: float,
    policy: TurtlePolicy,
) -> tuple[list[Order], tuple[float, float] | None]:
    """Never chase while small: defensive stance and fall back to the civic centre. Big army (or
    late game): counterattack the nearest enemy in sight, else a remembered building, else scout."""
    if not military_units:
        return [], None
    is_counterattacking = (
        len(military_units) >= policy.counterattack_at_military or game_s >= policy.counterattack_after_game_s
    )
    if not is_counterattacking:
        return [
            order
            for group in in_groups(military_units)
            for order in (orders.stance(group, "defensive"), orders.retreat(group))
        ], None
    home = (capital.x, capital.z) if capital is not None else army_centre(military_units)
    target = march_target(enemies_in_sight, state.enemy_buildings, military_units, home, game_s, policy)
    return attack_orders(military_units, target, state.attack_target, policy), target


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


def visible_enemies(view: View) -> list[Entity]:
    return [enemy for enemy in view.enemies() if not enemy.fogged]


def resource_piles(view: View, kind: str, home: tuple[float, float], radius_m: float) -> list[Any]:
    """Piles near home, nearest first. Workers can't hunt ("game" is for cavalry): food means berries first."""
    if kind == "food":
        return view.resources_near("berry", home, radius_m) or view.resources_near("food", home, radius_m)
    return view.resources_near(kind, home, radius_m)


# ---- houses and barracks (same rules as the template) --------------------------------------


def needs_house(pop: int, pop_limit: int, last_house_game_s: float | None, game_s: float, policy: TurtlePolicy) -> bool:
    if pop_limit <= 0 or pop_limit >= policy.population_ceiling:
        return False
    if last_house_game_s is not None and game_s - last_house_game_s < policy.house_every_game_s:
        return False
    return pop_limit - pop <= policy.house_room


def needs_barracks(barracks_count: int, last_barracks_game_s: float | None, game_s: float, policy: TurtlePolicy) -> bool:
    if barracks_count > 0 or game_s < policy.barracks_after_game_s:
        return False
    return last_barracks_game_s is None or game_s - last_barracks_game_s >= policy.barracks_every_game_s


def can_afford(resources: Mapping[str, float], cost: Mapping[str, float]) -> bool:
    return all(resources.get(resource, 0) >= amount for resource, amount in cost.items())


def building_spot(capital: Entity, slot: int, policy: TurtlePolicy) -> tuple[float, float]:
    """8 spots per ring around the civic centre; a blocked spot is skipped by the next order."""
    ring = slot // 8
    angle = (slot % 8) * math.pi / 4 + ring * math.pi / 8
    radius = policy.building_ring_m + ring * policy.building_ring_step_m
    return (capital.x + radius * math.cos(angle), capital.z + radius * math.sin(angle))


def building_orders(view: View, state: TurtleState, policy: TurtlePolicy) -> tuple[TurtleState, list[Order], set[int], bool]:
    """A house when room runs low (the house is paid first), one barracks. Returns the new state,
    the orders, the builders' ids, and whether training should wait to save wood for a house."""
    capital, workers, game_s = view.capital(), view.units("worker"), view.t
    if capital is None or not workers:
        return state, [], set(), False
    budget = dict(view.me.resources)
    result: list[Order] = []
    builder_ids: set[int] = set()
    is_saving = False
    wanted = []
    if needs_house(view.me.pop, view.me.pop_limit, state.last_house_game_s, game_s, policy):
        wanted.append(("house", HOUSE_COST))
    if needs_barracks(len(view.buildings("barracks")), state.last_barracks_game_s, game_s, policy):
        wanted.append(("barracks", BARRACKS_COST))
    for structure_kind, cost in wanted:
        if not can_afford(budget, cost):
            is_saving = is_saving or structure_kind == "house"
            continue
        spot = building_spot(capital, state.building_slot, policy)
        free = [worker for worker in workers if worker.id not in builder_ids]
        builders = sorted(free, key=lambda worker: distance((worker.x, worker.z), spot))[: policy.builders]
        result.append(orders.build(builders, structure_kind, spot[0], spot[1]))
        builder_ids |= {worker.id for worker in builders}
        budget = {resource: amount - cost.get(resource, 0) for resource, amount in budget.items()}
        state = replace(state, building_slot=state.building_slot + 1)
        state = replace(state, last_house_game_s=game_s) if structure_kind == "house" else replace(state, last_barracks_game_s=game_s)
    return state, result, builder_ids, is_saving


def ready_barracks(view: View) -> list[Entity]:
    """Finished barracks (a foundation has low hit points until it is built)."""
    return [building for building in view.buildings("barracks") if building.hp >= 0.99]


# ---- remembered enemy buildings and the march (same rules as the template) -----------------


def is_enemy_building(enemy: Entity) -> bool:
    if enemy.has_class("civic"):
        return True
    words = (enemy.kind.lower(),) + tuple(name.lower() for name in enemy.cls)
    return not any(unit_word in word for word in words for unit_word in UNIT_WORDS)


def remember_enemy_buildings(
    remembered: tuple[Sighting, ...], enemies: list[Entity], military_units: list[Entity], policy: TurtlePolicy
) -> tuple[Sighting, ...]:
    """Add enemy buildings in view (also fogged ones); forget one once our army stands there and it is gone."""
    seen = [Sighting(enemy.x, enemy.z, enemy.has_class("civic")) for enemy in enemies if is_enemy_building(enemy)]

    def is_seen_now(sighting: Sighting) -> bool:
        return any(distance((sighting.x, sighting.z), (other.x, other.z)) <= policy.arrival_radius_m / 4 for other in seen)

    def is_cleared(sighting: Sighting) -> bool:
        return not is_seen_now(sighting) and any(
            distance((unit.x, unit.z), (sighting.x, sighting.z)) <= policy.arrival_radius_m for unit in military_units
        )

    merged = seen + [sighting for sighting in remembered if not is_seen_now(sighting) and not is_cleared(sighting)]
    civics_first = [s for s in merged if s.is_civic] + [s for s in merged if not s.is_civic]
    return tuple(civics_first[: policy.max_remembered])


def march_target(
    enemies_in_sight: list[Entity],
    remembered: tuple[Sighting, ...],
    military_units: list[Entity],
    home: tuple[float, float],
    game_s: float,
    policy: TurtlePolicy,
) -> tuple[float, float]:
    """Nearest enemy in sight; else nearest remembered civic centre; else nearest remembered building; else scout."""
    centre = army_centre(military_units)
    if enemies_in_sight:
        nearest = min(enemies_in_sight, key=lambda enemy: distance(centre, (enemy.x, enemy.z)))
        return (nearest.x, nearest.z)
    for wanted_civic in (True, False):
        choices = [sighting for sighting in remembered if sighting.is_civic == wanted_civic]
        if choices:
            nearest_sighting = min(choices, key=lambda sighting: distance(centre, (sighting.x, sighting.z)))
            return (nearest_sighting.x, nearest_sighting.z)
    return scouting_point(home, game_s, policy)


def scouting_point(home: tuple[float, float], game_s: float, policy: TurtlePolicy) -> tuple[float, float]:
    """8 directions around home, a new one every `scout_turn_every_game_s`, wider each full circle."""
    turn = int(game_s // policy.scout_turn_every_game_s)
    angle = (turn % 8) * math.pi / 4
    radius = min(policy.scout_max_m, policy.scout_radius_m + (turn // 8) * policy.scout_step_m)
    return (home[0] + radius * math.cos(angle), home[1] + radius * math.sin(angle))


def attack_orders(
    military_units: list[Entity], target: tuple[float, float], previous_target: tuple[float, float] | None, policy: TurtlePolicy
) -> list[Order]:
    """A new target moves the whole army; the same target only re-orders idle units."""
    is_new_target = previous_target is None or distance(previous_target, target) > policy.retarget_m
    movers = military_units if is_new_target else [unit for unit in military_units if unit.idle]
    return [orders.attack_move(group, target[0], target[1]) for group in in_groups(movers)]


def in_groups(units: list[Entity], size: int = 100) -> list[list[Entity]]:
    """An order takes at most 200 ids: split a big army."""
    return [units[start : start + size] for start in range(0, len(units), size)]


def army_centre(units: list[Entity]) -> tuple[float, float]:
    return (sum(unit.x for unit in units) / len(units), sum(unit.z for unit in units) / len(units))


def distance(start: tuple[float, float], end: tuple[float, float]) -> float:
    return math.hypot(start[0] - end[0], start[1] - end[1])
