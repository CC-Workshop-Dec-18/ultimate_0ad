from __future__ import annotations

from arena.codec import to_jsonable
from arena.constants import MAX_ORDERS_PER_TICK
from arena.models import AttackOrder, OrderPolicy, WalkOrder
from arena.orders import attack, attack_move, walk
from runner.validate import parse_orders, validate_orders


def test_rejects_unowned_entities() -> None:
    result = validate_orders([walk([1, 2], 0, 0)], owned_entity_ids={1})
    assert result.accepted == ()
    assert any("not owned" in r for r in result.rejected)


def test_attack_requires_visible_target() -> None:
    orders = [attack([1], 99)]
    hidden = validate_orders(orders, owned_entity_ids={1}, visible_enemy_ids=set())
    assert hidden.accepted == ()
    seen = validate_orders(orders, owned_entity_ids={1}, visible_enemy_ids={99})
    assert len(seen.accepted) == 1


def test_caps_orders_per_tick() -> None:
    raw = [to_jsonable(walk([1], 0, 0)) for _ in range(MAX_ORDERS_PER_TICK + 5)]
    parsed = parse_orders(raw)
    assert len(parsed.accepted) == MAX_ORDERS_PER_TICK
    assert parsed.rejected


def test_unknown_command_rejected() -> None:
    parsed = parse_orders([{"type": "cheat-win", "entities": [1]}])
    assert parsed.accepted == ()
    assert parsed.rejected


def test_allow_listed_attack_walk() -> None:
    result = validate_orders([attack_move([7], 10, 20)], owned_entity_ids={7})
    assert [o.type for o in result.accepted] == ["attack-walk"]


def test_walk_order_types() -> None:
    assert isinstance(walk([1], 0, 0), WalkOrder)
    assert isinstance(attack([1], 2), AttackOrder)


def test_policy_is_an_argument() -> None:
    tight = OrderPolicy(max_orders_per_tick=1)
    parsed = parse_orders(
        [to_jsonable(walk([1], 0, 0)), to_jsonable(walk([1], 1, 1))],
        policy=tight,
    )
    assert len(parsed.accepted) == 1
