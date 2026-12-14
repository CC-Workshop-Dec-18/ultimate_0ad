"""Order validation (SPEC 4.3). Pure: orders + ownership + policy in, result out."""

from __future__ import annotations

from dataclasses import dataclass

from arena.models import (
    DEFAULT_ORDER_POLICY,
    AttackOrder,
    GarrisonOrder,
    Order,
    OrderPolicy,
    dataclasses_is_order,
    is_attack_target_visible,
    is_command_allow_listed,
    is_entity_owned,
    is_over_entity_cap,
    is_over_order_cap,
    parsed_order,
)


@dataclass(frozen=True)
class ValidationResult:
    accepted: tuple[Order, ...] = ()
    rejected: tuple[str, ...] = ()


def parse_orders(
    raw: object, policy: OrderPolicy = DEFAULT_ORDER_POLICY
) -> ValidationResult:
    if raw is None:
        return ValidationResult()
    if not isinstance(raw, list):
        return ValidationResult(rejected=("bot must return a list of orders",))
    rejected: list[str] = []
    work = raw
    if is_over_order_cap(len(work), policy):
        rejected.append(
            f"dropped {len(work) - policy.max_orders_per_tick} orders over the {policy.max_orders_per_tick} cap"
        )
        work = work[: policy.max_orders_per_tick]
    accepted: list[Order] = []
    for item in work:
        try:
            if dataclasses_is_order(item):
                accepted.append(parsed_order(item, policy))
            elif isinstance(item, dict):
                accepted.append(parsed_order(item, policy))
            else:
                rejected.append(f"rejected order {item!r:.120}")
        except (TypeError, ValueError, KeyError) as exc:
            rejected.append(f"rejected order: {exc}")
    return ValidationResult(accepted=tuple(accepted), rejected=tuple(rejected))


def validate_orders(
    orders: list[Order] | tuple[Order, ...],
    *,
    owned_entity_ids: set[int],
    visible_enemy_ids: set[int] | None = None,
    owned_building_ids: set[int] | None = None,
    policy: OrderPolicy = DEFAULT_ORDER_POLICY,
) -> ValidationResult:
    """Drop orders that cheat or exceed caps. Never calls /evaluate."""
    visible_enemy_ids = visible_enemy_ids or set()
    owned_building_ids = owned_building_ids or owned_entity_ids
    rejected: list[str] = []
    work = list(orders)
    if is_over_order_cap(len(work), policy):
        rejected.append(
            f"truncated to {policy.max_orders_per_tick} orders (got {len(work)})"
        )
        work = work[: policy.max_orders_per_tick]
    accepted: list[Order] = []
    for order in work:
        cmd = order.type
        if not is_command_allow_listed(cmd, policy):
            rejected.append(f"command {cmd!r} is not allow-listed")
            continue
        entities = tuple(getattr(order, "entities", ()) or ())
        if is_over_entity_cap(len(entities), policy):
            rejected.append(f"{cmd}: more than {policy.max_entities_per_order} entity ids")
            continue
        if entities and not all(is_entity_owned(eid, owned_entity_ids) for eid in entities):
            rejected.append(f"{cmd}: entity is not owned by this player")
            continue
        if isinstance(order, AttackOrder) and not is_attack_target_visible(
            order.target, visible_enemy_ids
        ):
            rejected.append("attack: target is not visible")
            continue
        if isinstance(order, GarrisonOrder) and not is_entity_owned(
            order.target, owned_building_ids
        ):
            rejected.append("garrison: target building is not owned")
            continue
        accepted.append(order)
    return ValidationResult(accepted=tuple(accepted), rejected=tuple(rejected))
