"""Order constructors. Bots return ``list[arena.Order]`` from ``act``.

Each helper (``attack_move``, ``gather``, ``train`` ...) returns a frozen ``Order``.
Unit arguments accept one entity, one id, or an iterable of either. The worker
turns orders into engine commands with ``Order.to_engine`` after ``act`` returns.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Iterable

from arena.catalog import resolve_structure, resolve_unit
from arena.nodes import ResourceNode
from arena.view import Entity, View, entity_ids

STANCES = ("aggressive", "defensive", "standground", "passive")
DIPLOMACY = ("ally", "neutral", "enemy")

Units = Entity | Iterable[Entity | int] | int


@dataclass(frozen=True)
class Order:
    """One command for your own entities. Build it with the helpers in this module."""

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
        """Map this order to a 0 A.D. RL-interface command dict.

        ``civ`` resolves unit and structure kinds to templates; ``view`` gives
        ``retreat`` the capital to walk back to.
        """
        if self.type == "retreat":
            return _retreat_command(self, view.capital() if view is not None else None)
        command: dict[str, Any] = {"type": self.type, "queued": False}
        if self.entities:
            command["entities"] = [int(entity_id) for entity_id in self.entities]
        add_fields = _ENGINE_FIELDS.get(self.type)
        if add_fields is not None:
            add_fields(self, command, civ)
        return command


def _retreat_command(order: Order, capital: Entity | None) -> dict[str, Any]:
    """``retreat`` walks home to the capital, or stops in place when there is none."""
    if capital is None:
        return {"type": "stop", "entities": list(order.entities), "queued": False}
    return {
        "type": "walk",
        "entities": list(order.entities),
        "x": float(capital.x),
        "z": float(capital.z),
        "queued": False,
    }


def _resolved_template(
    order: Order, kind: str | None, civ: str | None, resolve: Callable[[str, str], str]
) -> str | None:
    """Explicit ``template`` wins; else resolve ``kind`` for ``civ``; else the raw kind."""
    template = order.template
    if template is None and civ and kind:
        template = resolve(civ, kind)
    return template or kind


def _add_position(order: Order, command: dict[str, Any], civ: str | None) -> None:
    command["x"] = float(order.x)
    command["z"] = float(order.z)
    if order.type == "attack-walk":
        command["targetClasses"] = {"attack": ["Unit", "Structure"]}
        command["allowCapture"] = False


def _add_attack_target(order: Order, command: dict[str, Any], civ: str | None) -> None:
    command["target"] = int(order.target)
    command["allowCapture"] = False


def _add_target(order: Order, command: dict[str, Any], civ: str | None) -> None:
    command["target"] = int(order.target)


def _add_optional_target(order: Order, command: dict[str, Any], civ: str | None) -> None:
    if order.target is not None:
        command["target"] = int(order.target)


def _add_training(order: Order, command: dict[str, Any], civ: str | None) -> None:
    try:
        command["template"] = _resolved_template(order, order.unit_kind, civ, resolve_unit)
    except KeyError:
        command["template"] = order.unit_kind  # this civ has no such unit: the runner rejects it with the reason
    if order.unit_kind:
        command["kind"] = order.unit_kind  # the runner picks the unit this building can make now
    command["count"] = int(order.count or 1)


def _add_construction(order: Order, command: dict[str, Any], civ: str | None) -> None:
    command["template"] = _resolved_template(order, order.structure_kind, civ, resolve_structure)
    command["x"] = float(order.x)
    command["z"] = float(order.z)
    command["angle"] = float(order.angle or 0.0)
    # Without these the engine only places a foundation: the builders never start on it
    # (so houses never finish), and they would stop after it instead of helping on the next one.
    command["autorepair"] = True
    command["autocontinue"] = True


def _add_name(order: Order, command: dict[str, Any], civ: str | None) -> None:
    command["name"] = order.name


def _add_diplomacy(order: Order, command: dict[str, Any], civ: str | None) -> None:
    # 0 A.D. Commands.js reads `cmd.player` (the other player) and `cmd.to` (the stance).
    command.pop("entities", None)
    command["player"] = int(order.player_id)
    command["to"] = order.status


def _add_tribute(order: Order, command: dict[str, Any], civ: str | None) -> None:
    command.pop("entities", None)
    command["player"] = int(order.player_id)
    command["amounts"] = {resource: whole_amount(amount) for resource, amount in (order.amounts or {}).items()}


# Order type -> how its fields map onto the engine command. Types not listed
# (``stop``) carry only ``type``, ``entities`` and ``queued``.
_ENGINE_FIELDS: dict[str, Callable[[Order, dict[str, Any], str | None], None]] = {
    "walk": _add_position,
    "attack-walk": _add_position,
    "attack": _add_attack_target,
    "gather": _add_target,
    "train": _add_training,
    "construct": _add_construction,
    "stance": _add_name,
    "formation": _add_name,
    "diplomacy": _add_diplomacy,
    "tribute": _add_tribute,
    "garrison": _add_optional_target,
    "ungarrison": _add_optional_target,
}


def entity_id(entity: Entity | ResourceNode | int) -> int:
    """The id of an entity or node, or the id itself."""
    return entity.id if isinstance(entity, (Entity, ResourceNode)) else int(entity)


def attack_move(units: Units, x: float, z: float) -> Order:
    """Walk to ``(x, z)``, fighting any unit or structure met on the way."""
    return Order(type="attack-walk", entities=tuple(entity_ids(units)), x=float(x), z=float(z))


def walk(units: Units, x: float, z: float) -> Order:
    """Walk to ``(x, z)`` without stopping to fight."""
    return Order(type="walk", entities=tuple(entity_ids(units)), x=float(x), z=float(z))


def gather(
    workers: Units,
    resource_entity: Entity | ResourceNode | int,
) -> Order:
    """Gather from one node by id. Pass a ``ResourceNode`` from ``view.nearest`` etc."""
    return Order(type="gather", entities=tuple(entity_ids(workers)), target=entity_id(resource_entity))


def train(building: Entity | int, unit_kind: str, count: int = 1) -> Order:
    """Queue ``count`` units of ``unit_kind`` (a catalog kind like ``"spearman"``) at ``building``."""
    return Order(
        type="train", entities=(entity_id(building),), unit_kind=str(unit_kind), count=int(count)
    )


def build(
    workers: Units,
    structure_kind: str,
    x: float,
    z: float,
    angle: float = 0,
) -> Order:
    """Have ``workers`` construct ``structure_kind`` (e.g. ``"house"``) at ``(x, z)``."""
    return Order(
        type="construct",
        entities=tuple(entity_ids(workers)),
        structure_kind=str(structure_kind),
        x=float(x),
        z=float(z),
        angle=float(angle),
    )


def stance(units: Units, name: str) -> Order:
    """Set the combat stance: one of ``STANCES``."""
    if name not in STANCES:
        raise ValueError(f"stance must be one of {STANCES}, got {name!r}")
    return Order(type="stance", entities=tuple(entity_ids(units)), name=name)


def formation(units: Units, name: str) -> Order:
    """Put ``units`` in a named engine formation."""
    return Order(type="formation", entities=tuple(entity_ids(units)), name=str(name))


def retreat(units: Units) -> Order:
    """Walk back to your capital (or stop, if you have none)."""
    return Order(type="retreat", entities=tuple(entity_ids(units)))


def diplomacy(player_id: int, status: str) -> Order:
    """Set your stance toward another player: one of ``DIPLOMACY``."""
    if status not in DIPLOMACY:
        raise ValueError(f"diplomacy must be one of {DIPLOMACY}, got {status!r}")
    return Order(type="diplomacy", player_id=int(player_id), status=status)


def whole_amount(amount: Any) -> int | float:
    """The engine takes whole tribute amounts only: ``100.0`` -> ``100``; ``2.5`` stays (and is rejected with a reason)."""
    number = float(amount)
    return int(number) if number.is_integer() else number


def tribute(player_id: int, amounts: dict[str, float]) -> Order:
    """Send resources (``{"food": 100}``, whole numbers) to another player. Works with anyone still in the match."""
    return Order(
        type="tribute",
        player_id=int(player_id),
        amounts={str(resource): whole_amount(amount) for resource, amount in amounts.items()},
    )


def stop(units: Units) -> Order:
    """Cancel current orders."""
    return Order(type="stop", entities=tuple(entity_ids(units)))


def garrison(units: Units, building: Entity | int) -> Order:
    """Move ``units`` inside ``building``."""
    return Order(type="garrison", entities=tuple(entity_ids(units)), target=entity_id(building))


def ungarrison(building: Entity | int) -> Order:
    """Release every unit garrisoned in ``building``."""
    return Order(type="ungarrison", entities=(entity_id(building),))
