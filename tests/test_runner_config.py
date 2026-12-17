import json
import unittest
from pathlib import Path

from runner.config import load_match, match_from_dict

ROOT = Path(__file__).resolve().parent.parent


class MatchConfigTests(unittest.TestCase):
    def test_load_two(self) -> None:
        cfg = load_match(ROOT / "match" / "two.json")
        self.assertEqual(cfg.id, "two")
        self.assertEqual(len(cfg.teams), 2)
        self.assertEqual(cfg.decision_interval_steps, 5)
        self.assertTrue(cfg.teams_locked)
        self.assertEqual(cfg.starting_resources_value, 300)
        scenario = json.loads(cfg.to_scenario_json())
        self.assertEqual(scenario["map"], "maps/scenarios/arcadia")
        self.assertEqual(len(scenario["settings"]["PlayerData"]), 2)
        self.assertTrue(scenario["settings"]["LockTeams"])
        self.assertEqual(scenario["settings"]["Ceasefire"], 0)
        self.assertEqual(scenario["gameSpeed"], 1)

    def test_load_eight(self) -> None:
        cfg = load_match(ROOT / "match" / "eight.json")
        self.assertEqual(len(cfg.teams), cfg.engine_player_cap)
        self.assertEqual(cfg.ceasefire, 2)
        self.assertEqual(cfg.victory, ["conquest_units"])
        scenario = json.loads(cfg.to_scenario_json())
        self.assertEqual(scenario["settings"]["StartingResources"], 300)

    def test_rejects_over_cap(self) -> None:
        data = {
            "id": "too-many",
            "map": "maps/random/mainland",
            "engine_player_cap": 8,
            "teams": [
                {"slug": f"t{i}", "civ": "rome", "player_id": i} for i in range(1, 10)
            ],
        }
        with self.assertRaises(ValueError):
            match_from_dict(data)

    def test_speed_and_interval_must_be_positive(self) -> None:
        base = {
            "id": "x",
            "map": "m",
            "teams": [{"slug": "a", "civ": "rome", "player_id": 1}],
        }
        with self.assertRaises(ValueError):
            match_from_dict({**base, "speed": 0})
        with self.assertRaises(ValueError):
            match_from_dict({**base, "decision_interval_steps": 0})


if __name__ == "__main__":
    unittest.main()


def test_random_map_reset_carries_script_biome_and_placement():
    """Without attribs.script / PlayerPlacement the real 0.28.0 engine aborts on /reset (dress rehearsal, Dec 16)."""
    import json as _json

    from runner.config import load_match as _load

    payload = _json.loads(_load(ROOT / "match" / "eight.json").to_scenario_json())
    assert payload["mapType"] == "random" and payload["script"] == "mainland.js"
    settings = payload["settings"]
    assert settings["Script"] == "mainland.js"
    assert settings["Biome"].startswith("generic/")
    assert settings["PlayerPlacement"] == "circle"
    assert len(settings["PlayerData"]) == 8
