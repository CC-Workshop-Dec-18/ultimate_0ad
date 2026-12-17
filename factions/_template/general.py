"""Starter bot: boom, build houses and a barracks, fight, and rebuild if the army is wiped.

How it is built (copy this shape):
- `StarterPolicy` holds the tuning numbers. Change them first.
- `StarterState` is what the bot remembers between ticks. It is saved in `view.memory`.
- The functions below `act` are pure: same inputs, same answer. They are easy to test.
- `act(view)` only reads the view, calls them, saves the state and returns the orders.

The war plan: attack the nearest enemy in sight; else march on the nearest enemy civic
centre we have seen (then any other enemy building); else march on each enemy start in turn
(`view.enemy_starts()`: public, fog or not); else scout in a widening circle.
Gathering, houses and training never stop, even during the war.

Orders: gather, build, train and attack_move only. No diplomacy or tribute.
"""

import math
from dataclasses import dataclass, replace
from typing import Any, Mapping

import arena
from arena import Entity, Order, View

MEMORY_KEY = "starter"
# R28 civic centres train `support_civilian`; the catalog's "worker" kind still names
# `support_female_citizen`, which they can't train (the engine ignores that order silently).
WORKER_KIND = "civilian"

# Game data (R28 templates), not tuning: what things cost.
HOUSE_COST = {"wood": 150}  # +10 population (some civs: 75 wood for +5)
BARRACKS_COST = {"wood": 200, "stone": 100}
WORKER_COST = {"food": 50}
SPEARMAN_COST = {"food": 50, "wood": 50}  # javelineers cost the same
FIELD_COST = {"wood": 100}  # a farm: endless food for up to 5 workers once the berries are gone
# The basic spearman needs town phase for these civs; their javelineer trains from the start.
SOLDIER_KIND_BY_CIV = {"rome": "javelineer", "iber": "javelineer"}

# Words in an enemy's kind or classes that mean "a unit", not a building.
UNIT_WORDS = (
    "infantry", "cavalry", "champion", "hero", "support", "female", "citizen", "civilian", "worker",
    "siege", "ship", "spearman", "swordsman", "pikeman", "archer", "javelin", "slinger", "elephant",
)


@dataclass(frozen=True)
class StarterPolicy:
    # Tournament matches are 5 wall minutes, about 30 game minutes: attack early enough to win one.
    fight_at_military: int = 16  # start the attack once the army is this big...
    fight_after_game_s: float = 360.0  # ...or after 6 game minutes, whatever the army size
    train_batch: int = 3  # units per train order
    train_every_game_s: float = 10.0  # queue a new batch at most this often
    gather_batch: int = 6  # most workers sent in one gather order
    attack_group_size: int = 24  # units per attack_move order
    worker_target: int = 20  # keep training workers until we have this many
    house_room: int = 8  # build a house when free population is this low
    house_every_game_s: float = 25.0  # at most one new house this often
    population_ceiling: int = 300  # the engine's hard cap: no houses past this
    builders: int = 3  # workers per building
    barracks_after_game_s: float = 60.0  # build one barracks after this
    barracks_every_game_s: float = 60.0  # retry this often if it did not appear
    berry_radius_m: float = 180.0  # berries further than this from home: farm instead
    workers_per_field: int = 6  # one field for every this many workers (half of them farm)
    field_every_game_s: float = 30.0  # at most one new field this often
    field_ring_m: float = 80.0  # fields are big: their own ring, outside the houses
    building_ring_m: float = 34.0  # first ring of building spots around the civic centre
    building_ring_step_m: float = 16.0  # each next ring is this much further out
    scout_radius_m: float = 250.0  # how far from home to look for the enemy at first...
    scout_step_m: float = 120.0  # ...and how much further each full circle
    scout_max_m: float = 700.0
    scout_give_up_game_s: float = 90.0  # try the next scouting point after this long
    arrival_radius_m: float = 40.0  # close enough to say "we are there"
    retarget_m: float = 25.0  # re-order the whole army only when the target moves this far
    max_remembered: int = 40  # enemy buildings kept in memory


@dataclass(frozen=True)
class Sighting:
    """An enemy building we have seen."""

    x: float
    z: float
    is_civic: bool


@dataclass(frozen=True)
class StarterState:
    is_fighting: bool = False
    enemy_buildings: tuple[Sighting, ...] = ()
    assigned_worker_ids: tuple[int, ...] = ()
    attack_target: tuple[float, float] | None = None
    building_slot: int = 0
    last_house_game_s: float | None = None
    last_barracks_game_s: float | None = None
    last_train_game_s: float | None = None
    field_slot: int = 0
    last_field_game_s: float | None = None
    scout_turn: int = 0
    scout_started_game_s: float | None = None

    def to_memory(self) -> dict[str, Any]:
        return {
            "is_fighting": self.is_fighting,
            "enemy_buildings": [[sighting.x, sighting.z, sighting.is_civic] for sighting in self.enemy_buildings],
            "assigned_worker_ids": list(self.assigned_worker_ids),
            "attack_target": list(self.attack_target) if self.attack_target else None,
            "building_slot": self.building_slot,
            "last_house_game_s": self.last_house_game_s,
            "last_barracks_game_s": self.last_barracks_game_s,
            "last_train_game_s": self.last_train_game_s,
            "field_slot": self.field_slot,
            "last_field_game_s": self.last_field_game_s,
            "scout_turn": self.scout_turn,
            "scout_started_game_s": self.scout_started_game_s,
        }

    @classmethod
    def from_memory(cls, memory: Mapping[str, Any] | None) -> "StarterState":
        """Never raises: bad or missing memory gives a fresh state."""
        if not isinstance(memory, Mapping):
            return cls()
        try:
            target = memory.get("attack_target")
            return cls(
                is_fighting=bool(memory.get("is_fighting", False)),
                enemy_buildings=tuple(
                    Sighting(float(x), float(z), bool(is_civic)) for x, z, is_civic in memory.get("enemy_buildings") or ()
                ),
                assigned_worker_ids=tuple(int(i) for i in memory.get("assigned_worker_ids") or ()),
                attack_target=(float(target[0]), float(target[1])) if target else None,
                building_slot=int(memory.get("building_slot") or 0),
                last_house_game_s=optional_float(memory.get("last_house_game_s")),
                last_barracks_game_s=optional_float(memory.get("last_barracks_game_s")),
                last_train_game_s=optional_float(memory.get("last_train_game_s")),
                field_slot=int(memory.get("field_slot") or 0),
                last_field_game_s=optional_float(memory.get("last_field_game_s")),
                scout_turn=int(memory.get("scout_turn") or 0),
                scout_started_game_s=optional_float(memory.get("scout_started_game_s")),
            )
        except (TypeError, ValueError, IndexError):
            return cls()


def optional_float(value: Any) -> float | None:
    return None if value is None else float(value)


DEFAULT_POLICY = StarterPolicy()


def act(view: View) -> list[Order]:
    policy = DEFAULT_POLICY
    state = StarterState.from_memory(view.memory.get(MEMORY_KEY))
    next_state, orders = decide(view, state, policy)
    if next_state.is_fighting != state.is_fighting:
        view.log("starter: attack!" if next_state.is_fighting else "starter: army lost, rebuilding")
    view.memory[MEMORY_KEY] = next_state.to_memory()
    return orders


# ---- pure decision functions ---------------------------------------------------------------


def decide(view: View, state: StarterState, policy: StarterPolicy) -> tuple[StarterState, list[Order]]:
    """One tick: remember what we saw, build, gather, train, attack when ready."""
    military_units = military_of(view)
    game_s = view.t
    state = replace(
        state,
        enemy_buildings=remember_enemy_buildings(state.enemy_buildings, view.enemies(), military_units, policy),
    )
    if is_rebuilding(military_units):
        state = replace(state, is_fighting=False, attack_target=None)
    elif is_ready_to_fight(len(military_units), game_s, policy):
        state = replace(state, is_fighting=True)
    budget = dict(view.me.resources)
    state, orders, budget, builder_ids = building_orders(view, state, budget, policy)
    state, gather = economy_orders(view, state, builder_ids, policy)
    state, train = train_orders(view, state, budget, policy)
    orders += gather + train
    if state.is_fighting:
        capital = view.capital()
        home = (capital.x, capital.z) if capital is not None else (military_units[0].x, military_units[0].z)
        starts = view.enemy_starts()
        scout_turn, scout_started_game_s = advance_scouting(
            state.scout_turn, state.scout_started_game_s, military_units, home, game_s, policy, starts
        )
        state = replace(state, scout_turn=scout_turn, scout_started_game_s=scout_started_game_s)
        target = choose_attack_target(view.enemies(), military_units, capital, state, policy, starts)
        if target is not None:
            orders += attack_orders(military_units, target, state.attack_target, policy)
            state = replace(state, attack_target=target)
    return state, orders


def military_of(view: View) -> list[Entity]:
    return view.units("infantry") + view.units("cavalry")


def is_rebuilding(military_units: list[Entity]) -> bool:
    """No army left: go back to gathering and training."""
    return not military_units


def is_ready_to_fight(military_count: int, game_s: float, policy: StarterPolicy) -> bool:
    """Big enough army, or out of patience."""
    if military_count == 0:
        return False
    return military_count >= policy.fight_at_military or game_s >= policy.fight_after_game_s


# ---- money ---------------------------------------------------------------------------------


def can_afford(budget: Mapping[str, float], cost: Mapping[str, float], count: int = 1) -> bool:
    return all(budget.get(resource, 0) >= amount * count for resource, amount in cost.items())


def spend(budget: Mapping[str, float], cost: Mapping[str, float], count: int = 1) -> dict[str, float]:
    return {resource: amount - cost.get(resource, 0) * count for resource, amount in budget.items()}


# ---- buildings -----------------------------------------------------------------------------


def needs_house(pop: int, pop_limit: int, last_house_game_s: float | None, game_s: float, policy: StarterPolicy) -> bool:
    """Running out of room, not at the engine's cap, and no house ordered just now."""
    if pop_limit <= 0 or pop_limit >= policy.population_ceiling:
        return False
    if last_house_game_s is not None and game_s - last_house_game_s < policy.house_every_game_s:
        return False
    return pop_limit - pop <= policy.house_room


def needs_barracks(barracks_count: int, last_barracks_game_s: float | None, game_s: float, policy: StarterPolicy) -> bool:
    if barracks_count > 0 or game_s < policy.barracks_after_game_s:
        return False
    return last_barracks_game_s is None or game_s - last_barracks_game_s >= policy.barracks_every_game_s


def building_spot(capital: Entity, slot: int, policy: StarterPolicy) -> tuple[float, float]:
    """Spot number `slot` on rings around the civic centre: 8 per ring, each ring further out and turned.
    A spot that is blocked (trees, rocks) is simply skipped: the next order uses the next slot."""
    ring = slot // 8
    angle = (slot % 8) * math.pi / 4 + ring * math.pi / 8
    radius = policy.building_ring_m + ring * policy.building_ring_step_m
    return (capital.x + radius * math.cos(angle), capital.z + radius * math.sin(angle))


def nearest_workers(workers: list[Entity], spot: tuple[float, float], count: int) -> list[Entity]:
    return sorted(workers, key=lambda worker: distance((worker.x, worker.z), spot))[: max(1, count)]


def building_orders(
    view: View, state: StarterState, budget: dict[str, float], policy: StarterPolicy
) -> tuple[StarterState, list[Order], dict[str, float], set[int]]:
    """A house when room runs low, one barracks, and fields once the berries near home are gone.
    Returns the builders' ids so the economy leaves them alone this tick."""
    capital = view.capital()
    workers = view.units("worker")
    if capital is None or not workers:
        return state, [], budget, set()
    game_s = view.t
    orders: list[Order] = []
    builder_ids: set[int] = set()
    wanted: list[tuple[str, Mapping[str, float]]] = []
    if needs_house(view.me.pop, view.me.pop_limit, state.last_house_game_s, game_s, policy):
        wanted.append(("house", HOUSE_COST))
    if needs_barracks(len(view.buildings("barracks")), state.last_barracks_game_s, game_s, policy):
        wanted.append(("barracks", BARRACKS_COST))
    has_berries = bool(view.resources_near("berry", capital, policy.berry_radius_m))
    wanted_fields = fields_wanted(len(workers), has_berries, policy)
    if needs_field(len(view.buildings("field")), wanted_fields, state.last_field_game_s, game_s, policy):
        wanted.append(("field", FIELD_COST))
    for structure_kind, cost in wanted:
        if not can_afford(budget, cost):
            continue
        if structure_kind == "field":
            spot = field_spot(capital, state.field_slot, policy)
        else:
            spot = building_spot(capital, state.building_slot, policy)
        free = [worker for worker in workers if worker.id not in builder_ids]
        builders = nearest_workers(free, spot, policy.builders)
        orders.append(arena.orders.build([worker.id for worker in builders], structure_kind, spot[0], spot[1]))
        builder_ids |= {worker.id for worker in builders}
        budget = spend(budget, cost)
        if structure_kind == "field":
            state = replace(state, field_slot=state.field_slot + 1, last_field_game_s=game_s)
        elif structure_kind == "house":
            state = replace(state, building_slot=state.building_slot + 1, last_house_game_s=game_s)
        else:
            state = replace(state, building_slot=state.building_slot + 1, last_barracks_game_s=game_s)
    return state, orders, budget, builder_ids


def fields_wanted(worker_count: int, has_berries_near_home: bool, policy: StarterPolicy) -> int:
    """No fields while berries last; then one per `workers_per_field` workers (at least one)."""
    if has_berries_near_home:
        return 0
    return max(1, math.ceil(worker_count / policy.workers_per_field))


def needs_field(field_count: int, wanted: int, last_field_game_s: float | None, game_s: float, policy: StarterPolicy) -> bool:
    if field_count >= wanted:
        return False
    return last_field_game_s is None or game_s - last_field_game_s >= policy.field_every_game_s


def field_spot(capital: Entity, slot: int, policy: StarterPolicy) -> tuple[float, float]:
    """Fields on their own wider rings (8 per ring), between the house spots' directions."""
    ring = slot // 8
    angle = (slot % 8) * math.pi / 4 + math.pi / 8
    radius = policy.field_ring_m + ring * 32.0
    return (capital.x + radius * math.cos(angle), capital.z + radius * math.sin(angle))


def is_saving_for_house(view: View, state: StarterState, budget: Mapping[str, float], policy: StarterPolicy) -> bool:
    """Out of room and can't pay for a house yet: stop training so the wood piles up."""
    return needs_house(view.me.pop, view.me.pop_limit, state.last_house_game_s, view.t, policy) and not can_afford(
        budget, HOUSE_COST
    )


# ---- economy -------------------------------------------------------------------------------


def economy_orders(
    view: View, state: StarterState, builder_ids: set[int], policy: StarterPolicy
) -> tuple[StarterState, list[Order]]:
    """Send new or idle workers to food and wood. This tick's builders count as busy: they go
    back to gathering by themselves once the building is done and they stand idle."""
    orders: list[Order] = []
    capital = view.capital()
    workers = view.units("worker")
    living_ids = {worker.id for worker in workers}
    assigned_ids = [worker_id for worker_id in state.assigned_worker_ids if worker_id in living_ids]
    assigned_ids += sorted(worker_id for worker_id in builder_ids if worker_id not in assigned_ids)
    free_workers = [
        worker for worker in workers if worker.id not in builder_ids and (worker.idle or worker.id not in assigned_ids)
    ]
    home = capital if capital is not None else (workers[0] if workers else None)
    if free_workers and home is not None:
        batch = free_workers[: policy.gather_batch]
        food = choose_food_target(view, home, policy)
        wood = choose_gather_target(view, "wood", home)
        groups = split_between(batch, [node for node in (food, wood) if node is not None])
        for node, group in groups:
            orders.append(arena.orders.gather([worker.id for worker in group], node))
            assigned_ids += [worker.id for worker in group if worker.id not in assigned_ids]
    return replace(state, assigned_worker_ids=tuple(assigned_ids)), orders


def train_orders(
    view: View, state: StarterState, budget: dict[str, float], policy: StarterPolicy
) -> tuple[StarterState, list[Order]]:
    """Every `train_every_game_s`: a worker (until `worker_target`) and a batch of spearmen at the
    civic centre and at each finished barracks. Paused while saving up for a house."""
    capital = view.capital()
    game_s = view.t
    if capital is None or not has_room_to_train(view) or is_saving_for_house(view, state, budget, policy):
        return state, []
    if state.last_train_game_s is not None and game_s - state.last_train_game_s < policy.train_every_game_s:
        return state, []
    orders: list[Order] = []
    if len(view.units("worker")) < policy.worker_target and can_afford(budget, WORKER_COST):
        orders.append(arena.orders.train(capital.id, WORKER_KIND, 1))
        budget = spend(budget, WORKER_COST)
    for building in [capital] + ready_barracks(view):
        if can_afford(budget, SPEARMAN_COST, policy.train_batch):
            orders.append(arena.orders.train(building.id, soldier_kind(view.me.civ), policy.train_batch))
            budget = spend(budget, SPEARMAN_COST, policy.train_batch)
    if not orders:
        return state, []
    return replace(state, last_train_game_s=game_s), orders


def soldier_kind(civ: str) -> str:
    """The cheap soldier this civ can train from the start."""
    return SOLDIER_KIND_BY_CIV.get(civ, "spearman")


def ready_barracks(view: View) -> list[Entity]:
    """Finished barracks: a foundation can't train yet."""
    return [building for building in view.buildings("barracks") if building.is_complete]


def has_room_to_train(view: View) -> bool:
    return view.me.pop_limit <= 0 or view.me.pop < view.me.pop_limit


def choose_food_target(view: View, home: Any, policy: StarterPolicy) -> Any:
    """Berries near home; else our nearest finished field; else the nearest food we know of.
    Workers can't hunt ("game" is for cavalry)."""
    berries = view.resources_near("berry", home, policy.berry_radius_m)
    if berries:
        return berries[0]
    fields = [field for field in view.buildings("field") if field.is_complete]
    if fields:
        return min(fields, key=lambda field: distance((field.x, field.z), (home.x, home.z)))
    return choose_gather_target(view, "food", home)


def choose_gather_target(view: View, kind: str, home: Any) -> Any:
    """Nearest explored node of this kind. Workers can't hunt ("game" is for cavalry),
    so for food try berries first, then any food."""
    for candidate in (("berry", "food") if kind == "food" else (kind,)):
        node = view.nearest(candidate, home)
        if node is not None:
            return node
        piles = view.resources_near(candidate, home, 180)
        if piles:
            return piles[0]
    return None


def split_between(workers: list[Entity], targets: list[Any]) -> list[tuple[Any, list[Entity]]]:
    """Share workers out as evenly as possible, first target first."""
    if not targets:
        return []
    groups = [(target, workers[index :: len(targets)]) for index, target in enumerate(targets)]
    return [(target, group) for target, group in groups if group]


# ---- war -----------------------------------------------------------------------------------


def is_enemy_building(enemy: Entity) -> bool:
    if enemy.has_class("civic"):
        return True
    words = (enemy.kind.lower(),) + tuple(name.lower() for name in enemy.cls)
    return not any(unit_word in word for word in words for unit_word in UNIT_WORDS)


def remember_enemy_buildings(
    remembered: tuple[Sighting, ...],
    enemies: list[Entity],
    military_units: list[Entity],
    policy: StarterPolicy,
) -> tuple[Sighting, ...]:
    """Add every enemy building in view (seen now or last seen in the fog). Forget a remembered
    one once our army stands there and nothing is left. Civic centres first."""
    seen = [Sighting(enemy.x, enemy.z, enemy.has_class("civic")) for enemy in enemies if is_enemy_building(enemy)]
    near = policy.arrival_radius_m

    def is_seen_now(sighting: Sighting) -> bool:
        return any(distance((sighting.x, sighting.z), (other.x, other.z)) <= near / 4 for other in seen)

    def is_cleared(sighting: Sighting) -> bool:
        is_reached = any(distance((unit.x, unit.z), (sighting.x, sighting.z)) <= near for unit in military_units)
        return is_reached and not is_seen_now(sighting)

    kept = [sighting for sighting in remembered if not is_seen_now(sighting) and not is_cleared(sighting)]
    merged = seen + kept
    civics_first = [sighting for sighting in merged if sighting.is_civic] + [s for s in merged if not s.is_civic]
    return tuple(civics_first[: policy.max_remembered])


def choose_attack_target(
    enemies: list[Entity],
    military_units: list[Entity],
    capital: Entity | None,
    state: StarterState,
    policy: StarterPolicy,
    enemy_starts: list[tuple[float, float]] = (),
) -> tuple[float, float] | None:
    """Nearest visible enemy; else the nearest remembered civic centre; else the nearest
    remembered building; else the enemy starts in turn; else a scouting point."""
    if not military_units:
        return None
    centre = army_centre(military_units)
    visible = [enemy for enemy in enemies if not enemy.fogged]
    if visible:
        nearest = min(visible, key=lambda enemy: distance(centre, (enemy.x, enemy.z)))
        return (nearest.x, nearest.z)
    for wanted_civic in (True, False):
        choices = [sighting for sighting in state.enemy_buildings if sighting.is_civic == wanted_civic]
        if choices:
            nearest_sighting = min(choices, key=lambda sighting: distance(centre, (sighting.x, sighting.z)))
            return (nearest_sighting.x, nearest_sighting.z)
    home = (capital.x, capital.z) if capital is not None else centre
    return scouting_target(home, state.scout_turn, policy, enemy_starts)


def scouting_target(
    home: tuple[float, float], scout_turn: int, policy: StarterPolicy, enemy_starts: list[tuple[float, float]] = ()
) -> tuple[float, float]:
    """Where to look next: the enemy starts in turn (their civic centres began there), else a scouting point."""
    if enemy_starts:
        return tuple(enemy_starts[scout_turn % len(enemy_starts)])
    return scouting_point(home, scout_turn, policy)


def scouting_point(home: tuple[float, float], scout_turn: int, policy: StarterPolicy) -> tuple[float, float]:
    """Scouting point number `scout_turn`: 8 directions around home, each full circle
    `scout_step_m` further out, up to `scout_max_m`."""
    angle = (scout_turn % 8) * math.pi / 4
    radius = min(policy.scout_max_m, policy.scout_radius_m + (scout_turn // 8) * policy.scout_step_m)
    return (home[0] + radius * math.cos(angle), home[1] + radius * math.sin(angle))


def advance_scouting(
    scout_turn: int,
    scout_started_game_s: float | None,
    military_units: list[Entity],
    home: tuple[float, float],
    game_s: float,
    policy: StarterPolicy,
    enemy_starts: list[tuple[float, float]] = (),
) -> tuple[int, float]:
    """Go on to the next scouting point once the army has reached this one, or after
    `scout_give_up_game_s` (the point may be off the map or blocked)."""
    if scout_started_game_s is None or not military_units:
        return scout_turn, game_s if scout_started_game_s is None else scout_started_game_s
    point = scouting_target(home, scout_turn, policy, enemy_starts)
    is_there = distance(army_centre(military_units), point) <= 2 * policy.arrival_radius_m
    if is_there or game_s - scout_started_game_s >= policy.scout_give_up_game_s:
        return scout_turn + 1, game_s
    return scout_turn, scout_started_game_s

def attack_orders(
    military_units: list[Entity],
    target: tuple[float, float],
    previous_target: tuple[float, float] | None,
    policy: StarterPolicy,
) -> list[Order]:
    """attack_move in groups of `attack_group_size`. A new target re-orders the whole army; the same
    target only re-orders idle units (so fighting units are not interrupted every tick)."""
    is_new_target = previous_target is None or distance(previous_target, target) > policy.retarget_m
    movers = military_units if is_new_target else [unit for unit in military_units if unit.idle]
    size = max(1, policy.attack_group_size)
    return [
        arena.orders.attack_move([unit.id for unit in movers[start : start + size]], target[0], target[1])
        for start in range(0, len(movers), size)
    ]


def army_centre(units: list[Entity]) -> tuple[float, float]:
    return (sum(unit.x for unit in units) / len(units), sum(unit.z for unit in units) / len(units))


def distance(start: tuple[float, float], end: tuple[float, float]) -> float:
    return math.hypot(start[0] - end[0], start[1] - end[1])
