"""Order builders bots call (SPEC section 4.2).

Each helper is a pure constructor: inputs in, a frozen Order out. No globals.
``/evaluate`` is not available here.
"""

from __future__ import annotations

from typing import Any, Iterable

from arena.models import (
    AttackOrder,
    AttackWalkOrder,
    Building,
    ConstructOrder,
    DiplomacyOrder,
    FormationOrder,
    GatherOrder,
    Order,
    StanceOrder,
    StopOrder,
    TrainOrder,
    TributeOrder,
    WalkOrder,
)


def entity_ids(entities: Any) -> tuple[int, ...]:
    if entities is None:
        return ()
    if isinstance(entities, (int, str)):
        return (int(entities),)
    if hasattr(entities, "id") and not isinstance(entities, (list, tuple)):
        return (int(entities.id),)
    return tuple(int(item.id) if hasattr(item, "id") else int(item) for item in entities)


def attack_move(units: Any, x: float, z: float) -> AttackWalkOrder:
    """Move and fight: engine ``attack-walk``. Prefer this over a direct ``attack``."""
    return AttackWalkOrder(
        type="attack-walk",
        entities=entity_ids(units),
        x=float(x),
        z=float(z),
        targetClasses={"attack": ("Unit", "Structure")},
        queued=False,
        allowCapture=False,
    )


def walk(units: Any, x: float, z: float) -> WalkOrder:
    return WalkOrder(type="walk", entities=entity_ids(units), x=float(x), z=float(z), queued=False)


def gather(workers: Any, resource_entity: Any) -> GatherOrder:
    target = int(resource_entity.id) if hasattr(resource_entity, "id") else int(resource_entity)
    return GatherOrder(type="gather", entities=entity_ids(workers), target=target, queued=False)


def train(building: Any, unit_kind: str, count: int = 1) -> TrainOrder:
    """``unit_kind`` is a catalog key (e.g. ``"spearman"``), resolved per civ by the runner."""
    return TrainOrder(
        type="train",
        entities=entity_ids(building),
        unit_kind=unit_kind,
        count=int(count),
    )


def build(
    workers: Any, structure_kind: str, x: float, z: float, angle: float = 0
) -> ConstructOrder:
    return ConstructOrder(
        type="construct",
        entities=entity_ids(workers),
        structure_kind=structure_kind,
        x=float(x),
        z=float(z),
        angle=float(angle),
    )


def stance(units: Any, name: str) -> StanceOrder:
    return StanceOrder(type="stance", entities=entity_ids(units), stance=name)  # type: ignore[arg-type]


def formation(units: Any, name: str) -> FormationOrder:
    return FormationOrder(type="formation", entities=entity_ids(units), name=name)


def retreat(units: Any, capital: Building | None) -> WalkOrder | StopOrder:
    """Walk units to the civic centre. Pass ``view.capital()`` — no bound global view."""
    if capital is None:
        return StopOrder(type="stop", entities=entity_ids(units))
    return walk(units, capital.x, capital.z)


def diplomacy(player_id: int, stance_name: str) -> DiplomacyOrder:
    return DiplomacyOrder(type="diplomacy", player_id=int(player_id), stance=stance_name)  # type: ignore[arg-type]


def tribute(player_id: int, amounts: dict[str, float]) -> TributeOrder:
    return TributeOrder(type="tribute", player_id=int(player_id), amounts=dict(amounts))


def stop(units: Any) -> StopOrder:
    return StopOrder(type="stop", entities=entity_ids(units))


def attack(units: Any, target: Any) -> AttackOrder:
    """Direct attack. The runner rejects this if the target is not visible; prefer :func:`attack_move`."""
    tid = int(target.id) if hasattr(target, "id") else int(target)
    return AttackOrder(type="attack", entities=entity_ids(units), target=tid, queued=False)


def as_order_list(orders: Iterable[Order] | Order | None) -> list[Order]:
    if orders is None:
        return []
    if isinstance(orders, (list, tuple)):
        return list(orders)
    return [orders]
