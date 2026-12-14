import unittest
from dataclasses import replace
from pathlib import Path

from runner.config import load_match, match_from_dict
from runner.fake_engine import FakeGame
from runner.loop import MatchRunner
from runner.bot_io import InProcessSandbox
from runner.store import MemoryStore

ROOT = Path(__file__).resolve().parent.parent


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def monotonic(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += max(0.0, seconds)


class RecordingGame(FakeGame):
    def __init__(self, config):
        super().__init__(config)
        self.steps: list[list[tuple[int, dict]]] = []
        self.evaluate_codes: list[str] = []

    def step(self, commands):
        self.steps.append(list(commands))
        return super().step(commands)

    def evaluate(self, code: str):
        self.evaluate_codes.append(code)
        return super().evaluate(code)


class FakeMatchTests(unittest.TestCase):
    def test_two_bot_fake_match(self) -> None:
        cfg = replace(load_match(ROOT / "match" / "two.json"), speed=50)
        game = RecordingGame(cfg)
        store = MemoryStore()
        runner = MatchRunner(
            cfg, game=game, store=store, clock=FakeClock(), force_fake=True
        )
        status = runner.run(max_steps=20)
        self.assertEqual(status["step"], 20)
        self.assertGreaterEqual(game.state["timeElapsed"], 20 * 200)
        self.assertNotIn("1+1", game.evaluate_codes)  # runner-side fog may evaluate; bot code never does
        self.assertTrue(any(e["kind"] == "runner" for e in store.events))
        self.assertTrue(store.snapshots)
        wander_orders = [o for o in store.orders_log if o["team_id"] == "sparta"]
        self.assertTrue(wander_orders)
        for batch in wander_orders:
            for cmd in batch["json"]:
                self.assertNotEqual(cmd["type"], "evaluate")

    def test_evaluate_order_never_reaches_engine(self) -> None:
        cfg = match_from_dict(
            {
                "id": "cheat",
                "map": "maps/scenarios/arcadia",
                "decision_interval_steps": 1,
                "teams": [
                    {"slug": "bad", "civ": "rome", "player_id": 1, "bot": "idle"},
                    {"slug": "ok", "civ": "gaul", "player_id": 2, "bot": "idle"},
                ],
            }
        )
        game = RecordingGame(cfg)

        def cheat(_view):
            return [{"type": "evaluate", "code": "1+1"}, {"type": "walk", "entities": [1], "x": 0, "z": 0}]

        def opener(team, config, sha=None, **kwargs):
            fn = cheat if team.slug == "bad" else (lambda v: [])
            return InProcessSandbox(fn, sha=sha or "t")

        runner = MatchRunner(
            cfg,
            game=game,
            store=MemoryStore(),
            clock=FakeClock(),
            open_sandbox=opener,
        )
        runner.run(max_steps=5)
        flat = [cmd for batch in game.steps for cmd in batch]
        self.assertFalse(any(cmd[1].get("type") == "evaluate" for cmd in flat))
        self.assertNotIn("1+1", game.evaluate_codes)  # runner-side fog may evaluate; bot code never does

    def test_pause_resume_end(self) -> None:
        cfg = load_match(ROOT / "match" / "two.json")
        runner = MatchRunner(
            cfg, game=RecordingGame(cfg), store=MemoryStore(), clock=FakeClock()
        )
        runner.pause()
        runner.resume()
        runner.set_speed(2.0)
        runner.end_match()
        status = runner.run(max_steps=100)
        self.assertEqual(status["step"], 0)
        self.assertEqual(status["status"], "ended")

    def test_bench_and_starter(self) -> None:
        cfg = replace(load_match(ROOT / "match" / "two.json"), decision_interval_steps=1)
        store = MemoryStore()
        runner = MatchRunner(
            cfg, game=RecordingGame(cfg), store=store, clock=FakeClock()
        )
        runner.bench("sparta", seconds=30)
        runner.swap_starter("gaul")
        status = runner.run(max_steps=6)
        self.assertEqual(status["bots"]["gaul"]["sha"], "starter:idle")
        self.assertTrue(status["bots"]["sparta"]["benched"])

    def test_multi_match_ports(self) -> None:
        from runner.manager import MatchManager

        a = load_match(ROOT / "match" / "two.json")
        b = replace(load_match(ROOT / "match" / "two.json"), id="two-b")
        manager = MatchManager(
            [a, b],
            force_fake=True,
            assign_ports=True,
            base_game_port=6000,
            base_publish_port=8100,
            enable_publish=False,
            enable_admin=False,
        )
        self.assertEqual(manager.runners["two"].config.game_port, 6000)
        self.assertEqual(manager.runners["two-b"].config.game_port, 6001)
        self.assertEqual(manager.runners["two-b"].config.publish_port, 8101)
        for runner in manager.runners.values():
            runner.game = RecordingGame(runner.config)
            runner.clock = FakeClock()
            runner._owns_game = True
        results = manager.run_all(max_steps=5, join=True)
        self.assertEqual(len(results), 2)
        self.assertTrue(all(r["step"] == 5 for r in results))


if __name__ == "__main__":
    unittest.main()
