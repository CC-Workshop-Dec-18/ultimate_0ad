"""Starter bot: boom, then fight, then rebuild if the army is wiped.

How it is built (copy this shape):
- `StarterPolicy` holds the tuning numbers. Change them first.
- `StarterState` is what the bot remembers between ticks. It is saved in `view.memory`.
- The functions below `act` are pure: same inputs, same answer. They are easy to test.
- `act(view)` only reads the view, calls them, saves the state and returns the orders.

Orders: gather, train and attack_move only. No diplomacy or tribute (the live server rejects them).
"""

import math
from dataclasses import dataclass, replace
from typing import Any, Mapping

import arena
from arena import Entity, Order, View

MEMORY_KEY = "starter"


@dataclass(frozen=True)
class StarterPolicy:
    fight_at_military: int = 28  # start the attack once the army is this big...
    fight_after_game_s: float = 600.0  # ...or once this much game time has passed
    train_batch: int = 3  # units per train order
    gather_batch: int = 6  # most workers sent in one gather order
    attack_group_size: int = 24  # units per attack_move order
    worker_target: int = 16  # keep training workers until we have this many
    scout_radius_m: float = 250.0  # how far from home to look for the enemy
    scout_turn_every_game_s: float = 60.0  # pick the next scouting direction this often
    arrival_radius_m: float = 40.0  # close enough to say "we are there"


@dataclass(frozen=True)
class StarterState:
    is_fighting: bool = False
    enemy_civic_position: tuple[float, float] | None = None
    assigned_worker_ids: tuple[int, ...] = ()

    def to_memory(self) -> dict[str, Any]:
        return {
            "is_fighting": self.is_fighting,
            "enemy_civic_position": list(self.enemy_civic_position) if self.enemy_civic_position else None,
            "assigned_worker_ids": list(self.assigned_worker_ids),
        }

    @classmethod
    def from_memory(cls, memory: Mapping[str, Any] | None) -> "StarterState":
        """Never raises: bad or missing memory gives a fresh state."""
        if not isinstance(memory, Mapping):
            return cls()
        try:
            position = memory.get("enemy_civic_position")
            return cls(
                is_fighting=bool(memory.get("is_fighting", False)),
                enemy_civic_position=(float(position[0]), float(position[1])) if position else None,
                assigned_worker_ids=tuple(int(i) for i in memory.get("assigned_worker_ids") or ()),
            )
        except (TypeError, ValueError, IndexError):
            return cls()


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
    """One tick: remember what we saw, run the economy, attack when ready."""
    military_units = military_of(view)
    game_s = view.t
    state = remember_enemy_civic(state, view.enemies("civic"), military_units, policy)
    if is_rebuilding(military_units):
        state = replace(state, is_fighting=False)
    elif is_ready_to_fight(len(military_units), game_s, policy):
        state = replace(state, is_fighting=True)
    state, orders = economy_orders(view, state, policy)
    if state.is_fighting:
        target = choose_attack_target(view.enemies(), military_units, view.capital(), state, game_s, policy)
        if target is not None:
            orders += attack_orders(military_units, target, policy)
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


def economy_orders(view: View, state: StarterState, policy: StarterPolicy) -> tuple[StarterState, list[Order]]:
    """Send new or idle workers to food and wood, and keep training."""
    orders: list[Order] = []
    capital = view.capital()
    workers = view.units("worker")
    living_ids = {worker.id for worker in workers}
    assigned_ids = [worker_id for worker_id in state.assigned_worker_ids if worker_id in living_ids]
    free_workers = [worker for worker in workers if worker.idle or worker.id not in assigned_ids]
    home = capital if capital is not None else (workers[0] if workers else None)
    if free_workers and home is not None:
        batch = free_workers[: policy.gather_batch]
        food = choose_gather_target(view, "food", home)
        wood = choose_gather_target(view, "wood", home)
        groups = split_between(batch, [node for node in (food, wood) if node is not None])
        for node, group in groups:
            orders.append(arena.orders.gather([worker.id for worker in group], node))
            assigned_ids += [worker.id for worker in group if worker.id not in assigned_ids]
    if capital is not None and has_room_to_train(view):
        if len(workers) < policy.worker_target and not state.is_fighting:
            orders.append(arena.orders.train(capital.id, "worker", 1))
        orders.append(arena.orders.train(capital.id, "spearman", policy.train_batch))
    return replace(state, assigned_worker_ids=tuple(assigned_ids)), orders


def has_room_to_train(view: View) -> bool:
    return view.me.pop_limit <= 0 or view.me.pop < view.me.pop_limit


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


def remember_enemy_civic(
    state: StarterState,
    enemy_civics: list[Entity],
    military_units: list[Entity],
    policy: StarterPolicy,
) -> StarterState:
    """Keep the last place we saw an enemy civic centre; forget it once we stand there and it is gone."""
    if enemy_civics:
        seen = enemy_civics[0]
        return replace(state, enemy_civic_position=(seen.x, seen.z))
    if state.enemy_civic_position is None:
        return state
    if any(distance((unit.x, unit.z), state.enemy_civic_position) <= policy.arrival_radius_m for unit in military_units):
        return replace(state, enemy_civic_position=None)
    return state


def choose_attack_target(
    enemies: list[Entity],
    military_units: list[Entity],
    capital: Entity | None,
    state: StarterState,
    game_s: float,
    policy: StarterPolicy,
) -> tuple[float, float] | None:
    """Nearest visible enemy, else the last-seen enemy civic centre, else a scouting point."""
    if not military_units:
        return None
    centre = army_centre(military_units)
    visible = [enemy for enemy in enemies if not enemy.fogged]
    if visible:
        nearest = min(visible, key=lambda enemy: distance(centre, (enemy.x, enemy.z)))
        return (nearest.x, nearest.z)
    if state.enemy_civic_position is not None:
        return state.enemy_civic_position
    home = (capital.x, capital.z) if capital is not None else centre
    return scouting_point(home, game_s, policy)


def scouting_point(home: tuple[float, float], game_s: float, policy: StarterPolicy) -> tuple[float, float]:
    """Walk a circle around home, turning a quarter every `scout_turn_every_game_s`."""
    quarter_turns = int(game_s // policy.scout_turn_every_game_s) % 4
    angle = quarter_turns * math.pi / 2
    return (home[0] + policy.scout_radius_m * math.cos(angle), home[1] + policy.scout_radius_m * math.sin(angle))


def attack_orders(military_units: list[Entity], target: tuple[float, float], policy: StarterPolicy) -> list[Order]:
    """attack_move the whole army, `attack_group_size` units per order."""
    size = max(1, policy.attack_group_size)
    return [
        arena.orders.attack_move([unit.id for unit in military_units[start : start + size]], target[0], target[1])
        for start in range(0, len(military_units), size)
    ]


def army_centre(units: list[Entity]) -> tuple[float, float]:
    return (sum(unit.x for unit in units) / len(units), sum(unit.z for unit in units) / len(units))


def distance(start: tuple[float, float], end: tuple[float, float]) -> float:
    return math.hypot(start[0] - end[0], start[1] - end[1])
