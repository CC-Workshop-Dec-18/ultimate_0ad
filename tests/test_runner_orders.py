import unittest

from runner.orders import (
    ALLOWED_TYPES,
    MAX_ENTITIES_PER_ORDER,
    MAX_ORDERS_PER_TICK,
    validate_orders,
)


class OrderValidationTests(unittest.TestCase):
    def test_walk_owned(self) -> None:
        accepted, drops = validate_orders(
            [{"type": "walk", "entities": [1, 2], "x": 10, "z": 20}],
            owned_ids={1, 2, 3},
        )
        self.assertEqual(drops, [])
        self.assertEqual(accepted[0]["type"], "walk")
        self.assertEqual(accepted[0]["entities"], [1, 2])

    def test_drops_foreign_entity(self) -> None:
        accepted, drops = validate_orders(
            [{"type": "walk", "entities": [1, 99], "x": 0, "z": 0}],
            owned_ids={1, 2},
        )
        self.assertEqual(accepted, [])
        self.assertTrue(drops)
        self.assertIn("not owned", drops[0].reason)

    def test_evaluate_never_accepted(self) -> None:
        accepted, drops = validate_orders(
            [{"type": "evaluate", "code": "Engine.GetSimulation()"}],
            owned_ids={1},
        )
        self.assertEqual(accepted, [])
        self.assertIn("blocked", drops[0].reason)

    def test_unknown_and_cheat_types_dropped(self) -> None:
        for kind in ("reveal-map", "aichat", "cheat", "explode", "debug"):
            accepted, drops = validate_orders(
                [{"type": kind, "entities": [1]}], owned_ids={1}
            )
            self.assertEqual(accepted, [], kind)
            self.assertTrue(drops, kind)

    def test_attack_requires_visible_target(self) -> None:
        order = {"type": "attack", "entities": [1], "target": 50}
        accepted, drops = validate_orders(order, owned_ids={1}, visible_ids={1, 50})
        self.assertEqual(len(accepted), 1)
        accepted, drops = validate_orders(order, owned_ids={1}, visible_ids={1})
        self.assertEqual(accepted, [])
        self.assertIn("not visible", drops[0].reason)

    def test_caps(self) -> None:
        too_many = [{"type": "stop", "entities": [1]} for _ in range(MAX_ORDERS_PER_TICK + 3)]
        accepted, drops = validate_orders(too_many, owned_ids={1})
        self.assertEqual(len(accepted), MAX_ORDERS_PER_TICK)
        self.assertTrue(any("too many orders" in d.reason for d in drops))

        huge = {"type": "stop", "entities": list(range(MAX_ENTITIES_PER_ORDER + 1))}
        owned = set(huge["entities"])
        accepted, drops = validate_orders([huge], owned_ids=owned)
        self.assertEqual(accepted, [])
        self.assertIn("too many entities", drops[0].reason)

    def test_strips_unknown_keys(self) -> None:
        accepted, drops = validate_orders(
            [{"type": "walk", "entities": [1], "x": 1, "z": 2, "js": "bad", "evaluate": True}],
            owned_ids={1},
        )
        self.assertEqual(drops, [])
        self.assertNotIn("js", accepted[0])
        self.assertNotIn("evaluate", accepted[0])

    def test_allowed_set_matches_spec(self) -> None:
        spec = {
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
        self.assertEqual(set(ALLOWED_TYPES), spec)


if __name__ == "__main__":
    unittest.main()
