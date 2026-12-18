"""Order validation (SPEC 4.3). Invalid orders are dropped, never sent."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping

from runner.resources import NodeSeen, gather_target_problem

ALLOWED_TYPES = frozenset(
    {
        "walk",
        "attack-walk",
        "attack",
        "gather",
        "train",
        "construct",
        "stance",
        "formation",
        "diplomacy",
        "tribute",
        "stop",
        "garrison",
        "ungarrison",
    }
)

# Keys copied through to the engine. Anything else is stripped.
_TYPE_KEYS: dict[str, frozenset[str]] = {
    "walk": frozenset({"type", "entities", "x", "z", "queued"}),
    "attack-walk": frozenset(
        {"type", "entities", "x", "z", "queued", "targetClasses", "allowCapture"}
    ),
    "attack": frozenset({"type", "entities", "target", "queued", "allowCapture"}),
    "gather": frozenset({"type", "entities", "target", "queued"}),
    "train": frozenset({"type", "entities", "template", "count"}),
    "construct": frozenset(
        {
            "type",
            "entities",
            "template",
            "x",
            "z",
            "angle",
            "autorepair",
            "autocontinue",
            "queued",
        }
    ),
    "stance": frozenset({"type", "entities", "name", "stance"}),
    "formation": frozenset({"type", "entities", "name", "formation"}),
    "diplomacy": frozenset({"type", "player", "player_id", "status", "source", "to"}),
    "tribute": frozenset({"type", "player", "player_id", "amounts", "resources"}),
    "stop": frozenset({"type", "entities"}),
    "garrison": frozenset({"type", "entities", "target", "queued"}),
    "ungarrison": frozenset({"type", "entities"}),
}

MAX_ORDERS_PER_TICK = 50
MAX_ENTITIES_PER_ORDER = 200

# Never accepted from bots. `/evaluate` is runner-only (SPEC 4.3).
_BLOCKED_TYPES = frozenset(
    {
        "evaluate",
        "aichat",
        "reveal-map",
        "cheat",
        "debug",
        "gamesetup",
        "reset",
    }
)


@dataclass(frozen=True)
class DroppedOrder:
    reason: str
    order: Any | None = None
    # Soft drops (stale resource targets) lose only that order, not the whole call.
    soft: bool = False


def orders_to_dicts(raw: Any) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if isinstance(raw, dict) and "orders" in raw:
        raw = raw["orders"]
    elif isinstance(raw, dict) and raw.get("type"):
        raw = [raw]
    if not isinstance(raw, list):
        raise TypeError("bot result is not a list of orders")
    out: list[dict[str, Any]] = []
    for item in raw:
        out.append(_to_dict(item))
    return out


def validate_orders(
    raw: Any,
    *,
    owned_ids: Iterable[int],
    visible_ids: Iterable[int] | None = None,
    player_id: int | None = None,
    nodes: Mapping[int, NodeSeen] | None = None,
    players: Iterable[int] | None = None,
    train_choice: Callable[[int, str | None, str | None], Any] | None = None,
) -> tuple[list[dict[str, Any]], list[DroppedOrder]]:
    """Return (accepted engine commands, drops).

    `train_choice(building_id, kind, template)` -> `runner.training.TrainChoice`: the unit the
    building can make now, or why not (wrong building, later phase, foundation, no such unit).

    `visible_ids` is the set of entity ids this player may target with `attack`
    (own units plus currently visible enemies). If omitted, `attack` on a
    non-owned target is dropped. When `nodes` is given, `gather` targets must
    be an own entity or a node this team has explored and not seen depleted.
    """
    drops: list[DroppedOrder] = []
    try:
        orders = orders_to_dicts(raw)
    except TypeError as exc:
        return [], [DroppedOrder(str(exc), raw)]

    if len(orders) > MAX_ORDERS_PER_TICK:
        drops.append(
            DroppedOrder(
                f"too many orders ({len(orders)} > {MAX_ORDERS_PER_TICK})", None
            )
        )
        orders = orders[:MAX_ORDERS_PER_TICK]

    owned = {int(i) for i in owned_ids}
    visible = {int(i) for i in visible_ids} if visible_ids is not None else set(owned)

    accepted: list[dict[str, Any]] = []
    for order in orders:
        ok, reason, cleaned = _validate_one(
            order, owned=owned, visible=visible, player_id=player_id, nodes=nodes,
            players=None if players is None else {int(p) for p in players}, train_choice=train_choice,
        )
        if ok and cleaned is not None:
            accepted.append(cleaned)
        else:
            drops.append(
                DroppedOrder(reason or "invalid", order, soft=reason.startswith("gather target"))
            )
    return accepted, drops


_DIPLOMACY_STATUSES = frozenset({"ally", "neutral", "enemy"})
_TRIBUTE_RESOURCES = frozenset({"food", "wood", "stone", "metal"})


def _diplomacy_target(order: Mapping[str, Any]) -> Any:
    """The other player: `player` (engine shape), `player_id` (SDK), or an old-style numeric `to`."""
    for key in ("player", "player_id", "to"):
        value = order.get(key)
        if value is not None and str(value) not in _DIPLOMACY_STATUSES:
            return value
    return None


def _diplomacy_stance(order: Mapping[str, Any]) -> str:
    """The stance: `to` in the engine shape (`{"player": 3, "to": "ally"}`), else `status`."""
    to = order.get("to")
    return str(to) if str(to) in _DIPLOMACY_STATUSES else str(order.get("status") or "")


def _diplomacy_problem(
    order: Mapping[str, Any], cmd_type: str, player_id: int | None, players: set[int] | None
) -> str:
    """Target must be another player in this match; status/amounts must be sane."""
    target = _diplomacy_target(order)
    try:
        target_id = int(target)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return f"{cmd_type} needs a target player id (see view.players)"
    if player_id is not None and target_id == player_id:
        return f"{cmd_type} target is yourself"
    if players is not None and target_id not in players:
        return f"{cmd_type} target player {target_id} is not in this match (players: {', '.join(str(p) for p in sorted(players))})"
    if cmd_type == "diplomacy":
        if _diplomacy_stance(order) not in _DIPLOMACY_STATUSES:
            return "diplomacy status must be ally, neutral or enemy"
        return ""
    amounts = order.get("amounts", order.get("resources"))
    if not isinstance(amounts, Mapping) or not amounts:
        return "tribute needs amounts like {\"food\": 100}"
    for k, v in amounts.items():
        if k not in _TRIBUTE_RESOURCES:
            return f"tribute resource {k!r} is not food/wood/stone/metal"
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0:
            return f"tribute amount for {k} must be a non-negative number"
        if not float(v).is_integer():
            return f"tribute amount for {k} must be a whole number (got {v})"
    if not any(float(v) > 0 for v in amounts.values()):
        return "tribute sends nothing (every amount is 0)"
    return ""


def engine_diplomacy_command(order: Mapping[str, Any], cmd_type: str) -> dict[str, Any]:
    """The exact command 0 A.D. reads (Commands.js): diplomacy `{player, to}`, tribute `{player, amounts}`. Pure."""
    target = int(_diplomacy_target(order))  # type: ignore[arg-type]
    if cmd_type == "diplomacy":
        return {"type": "diplomacy", "player": target, "to": _diplomacy_stance(order)}
    amounts = order.get("amounts", order.get("resources")) or {}
    return {"type": "tribute", "player": target, "amounts": {str(k): int(v) for k, v in amounts.items() if float(v) > 0}}


def _to_dict(order: Any) -> dict[str, Any]:
    if isinstance(order, dict):
        return dict(order)
    if hasattr(order, "to_engine"):
        return dict(order.to_engine())
    if hasattr(order, "model_dump"):
        return dict(order.model_dump())
    if hasattr(order, "__dict__"):
        return {k: v for k, v in vars(order).items() if not k.startswith("_")}
    raise TypeError(f"cannot convert order {type(order)!r}")


def _validate_one(
    order: Mapping[str, Any],
    *,
    owned: set[int],
    visible: set[int],
    player_id: int | None,
    nodes: Mapping[int, NodeSeen] | None = None,
    players: set[int] | None = None,
    train_choice: Callable[[int, str | None, str | None], Any] | None = None,
) -> tuple[bool, str, dict[str, Any] | None]:
    cmd_type = str(order.get("type") or "")
    if not cmd_type:
        return False, "missing type", None
    if cmd_type in _BLOCKED_TYPES or cmd_type == "evaluate":
        return False, f"blocked command type {cmd_type!r}", None
    if cmd_type not in ALLOWED_TYPES:
        return False, f"unsupported command type {cmd_type!r}", None

    entities = order.get("entities") or []
    if entities is None:
        entities = []
    if not isinstance(entities, list):
        return False, "entities must be a list", None
    if len(entities) > MAX_ENTITIES_PER_ORDER:
        return False, f"too many entities ({len(entities)} > {MAX_ENTITIES_PER_ORDER})", None

    ids: list[int] = []
    for entity in entities:
        try:
            ids.append(int(entity))
        except (TypeError, ValueError):
            return False, f"bad entity id {entity!r}", None
        if ids[-1] not in owned:
            return False, f"entity {ids[-1]} not owned by this player", None

    needs_units = cmd_type not in {"diplomacy", "tribute"}
    if needs_units and not ids:
        return False, "order has no entities", None

    if cmd_type == "attack":
        target = order.get("target")
        if target is None:
            return False, "attack missing target", None
        try:
            target_id = int(target)
        except (TypeError, ValueError):
            return False, "attack target is not an id", None
        if target_id not in visible:
            return False, f"attack target {target_id} is not visible", None

    if cmd_type in {"diplomacy", "tribute"}:
        problem = _diplomacy_problem(order, cmd_type, player_id, players)
        if problem:
            return False, problem, None

    if cmd_type == "gather" and nodes is not None:
        target = order.get("target")
        try:
            target_id = int(target)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return False, "gather needs an integer target id", None
        problem = gather_target_problem(target_id, nodes, owned)
        if problem:
            return False, problem, None

    chosen_template: str | None = None
    if cmd_type == "train" and train_choice is not None:
        kind = order.get("kind")
        template = order.get("template")
        for building_id in ids:
            choice = train_choice(building_id, str(kind) if kind else None, str(template) if template else None)
            if choice.problem:
                return False, choice.problem, None
            chosen_template = chosen_template or choice.template

    allowed_keys = _TYPE_KEYS.get(cmd_type, frozenset({"type"}))
    if cmd_type in {"diplomacy", "tribute"}:
        cleaned = engine_diplomacy_command(order, cmd_type)
        if player_id is not None:
            cleaned["source"] = player_id
        return True, "", cleaned
    cleaned = {k: v for k, v in order.items() if k in allowed_keys}
    if chosen_template:
        cleaned["template"] = chosen_template
    cleaned["type"] = cmd_type
    if ids:
        cleaned["entities"] = ids
    if player_id is not None and cmd_type in {"diplomacy", "tribute"}:
        cleaned.setdefault("source", player_id)
    return True, "", cleaned
