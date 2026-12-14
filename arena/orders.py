"""Order constructors. Bots return ``list[arena.Order]`` from ``act``."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from arena.catalog import resolve_structure, resolve_unit
from arena.nodes import ResourceNode
from arena.view import Entity, View, entity_ids

STANCES = ("aggressive", "defensive", "standground", "passive")
DIPLOMACY = ("ally", "neutral", "enemy")


@dataclass(frozen=True)
class Order:
    type: str
    entities: tuple[int, ...] = ()
    x: float | None = None
    z: float | None = None
    target: int | None = None
    unit_kind: str | None = None
    structure_kind: str | None = None
    template: str | None = None
    count: int | None = None
    angle: float | None = None
    name: str | None = None
    player_id: int | None = None
    status: str | None = None
    amounts: dict[str, float] | None = None

    def to_engine(self, *, civ: str | None = None, view: View | None = None) -> dict[str, Any]:
        """Map this order to a 0 A.D. RL-interface command dict."""
        if self.type == "retreat":
            capital = view.capital() if view is not None else None
            if capital is None:
                return {"type": "stop", "entities": list(self.entities), "queued": False}
            return {
                "type": "walk",
                "entities": list(self.entities),
                "x": float(capital.x),
                "z": float(capital.z),
                "queued": False,
            }

        cmd: dict[str, Any] = {"type": self.type, "queued": False}
        if self.entities:
            cmd["entities"] = [int(e) for e in self.entities]

        if self.type in {"walk", "attack-walk"}:
            cmd["x"] = float(self.x)
            cmd["z"] = float(self.z)
            if self.type == "attack-walk":
                cmd["targetClasses"] = {"attack": ["Unit", "Structure"]}
                cmd["allowCapture"] = False
        elif self.type == "attack":
            cmd["target"] = int(self.target)
            cmd["allowCapture"] = False
        elif self.type == "gather":
            cmd["target"] = int(self.target)
        elif self.type == "train":
            kind = self.unit_kind
            template = self.template
            if template is None and civ and kind:
                template = resolve_unit(civ, kind)
            cmd["template"] = template or kind
            cmd["count"] = int(self.count or 1)
        elif self.type == "construct":
            kind = self.structure_kind
            template = self.template
            if template is None and civ and kind:
                template = resolve_structure(civ, kind)
            cmd["template"] = template or kind
            cmd["x"] = float(self.x)
            cmd["z"] = float(self.z)
            cmd["angle"] = float(self.angle or 0.0)
        elif self.type == "stance":
            cmd["name"] = self.name
        elif self.type == "formation":
            cmd["name"] = self.name
        elif self.type == "diplomacy":
            cmd.pop("entities", None)
            cmd["to"] = int(self.player_id)
            cmd["status"] = self.status
        elif self.type == "tribute":
            cmd.pop("entities", None)
            cmd["player"] = int(self.player_id)
            cmd["amounts"] = dict(self.amounts or {})
        elif self.type in {"garrison", "ungarrison"} and self.target is not None:
            cmd["target"] = int(self.target)
        elif self.type == "stop":
            pass
        return cmd


def attack_move(units: Entity | Iterable[Entity | int] | int, x: float, z: float) -> Order:
    return Order(type="attack-walk", entities=tuple(entity_ids(units)), x=float(x), z=float(z))


def walk(units: Entity | Iterable[Entity | int] | int, x: float, z: float) -> Order:
    return Order(type="walk", entities=tuple(entity_ids(units)), x=float(x), z=float(z))


def gather(
    workers: Entity | Iterable[Entity | int] | int,
    resource_entity: Entity | ResourceNode | int,
) -> Order:
    """Gather from one node by id. Pass a ``ResourceNode`` from ``view.nearest`` etc."""
    target = resource_entity if isinstance(resource_entity, int) else resource_entity.id
    return Order(type="gather", entities=tuple(entity_ids(workers)), target=target)


def train(building: Entity | int, unit_kind: str, count: int = 1) -> Order:
    bid = building.id if isinstance(building, Entity) else int(building)
    return Order(type="train", entities=(bid,), unit_kind=str(unit_kind), count=int(count))


def build(
    workers: Entity | Iterable[Entity | int] | int,
    structure_kind: str,
    x: float,
    z: float,
    angle: float = 0,
) -> Order:
    return Order(
        type="construct",
        entities=tuple(entity_ids(workers)),
        structure_kind=str(structure_kind),
        x=float(x),
        z=float(z),
        angle=float(angle),
    )


def stance(units: Entity | Iterable[Entity | int] | int, name: str) -> Order:
    if name not in STANCES:
        raise ValueError(f"stance must be one of {STANCES}, got {name!r}")
    return Order(type="stance", entities=tuple(entity_ids(units)), name=name)


def formation(units: Entity | Iterable[Entity | int] | int, name: str) -> Order:
    return Order(type="formation", entities=tuple(entity_ids(units)), name=str(name))


def retreat(units: Entity | Iterable[Entity | int] | int) -> Order:
    return Order(type="retreat", entities=tuple(entity_ids(units)))


def diplomacy(player_id: int, status: str) -> Order:
    if status not in DIPLOMACY:
        raise ValueError(f"diplomacy must be one of {DIPLOMACY}, got {status!r}")
    return Order(type="diplomacy", player_id=int(player_id), status=status)


def tribute(player_id: int, amounts: dict[str, float]) -> Order:
    return Order(
        type="tribute",
        player_id=int(player_id),
        amounts={str(k): float(v) for k, v in amounts.items()},
    )


def stop(units: Entity | Iterable[Entity | int] | int) -> Order:
    return Order(type="stop", entities=tuple(entity_ids(units)))


def garrison(units: Entity | Iterable[Entity | int] | int, building: Entity | int) -> Order:
    target = building.id if isinstance(building, Entity) else int(building)
    return Order(type="garrison", entities=tuple(entity_ids(units)), target=target)


def ungarrison(building: Entity | int) -> Order:
    bid = building.id if isinstance(building, Entity) else int(building)
    return Order(type="ungarrison", entities=(bid,))
