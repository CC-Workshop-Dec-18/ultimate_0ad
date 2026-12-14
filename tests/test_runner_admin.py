import unittest

from runner.admin import AdminAPI
from runner.config import load_match
from runner.fake_engine import FakeGame
from runner.loop import MatchRunner
from runner.manager import MatchManager
from runner.store import MemoryStore
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def monotonic(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += max(0.0, seconds)


class AdminTests(unittest.TestCase):
    def test_dispatch(self) -> None:
        cfg = load_match(ROOT / "match" / "two.json")
        manager = MatchManager(
            [cfg], force_fake=True, assign_ports=False, enable_publish=False, enable_admin=False
        )
        runner = manager.get("two")
        assert runner is not None
        runner.game = FakeGame(cfg)
        runner.clock = FakeClock()
        api = AdminAPI(manager)
        code, body = api.dispatch("GET", "/matches")
        self.assertEqual(code, 200)
        self.assertEqual(body["matches"][0]["id"], "two")
        code, body = api.dispatch("POST", "/matches/two/pause")
        self.assertEqual(code, 200)
        code, body = api.dispatch("POST", "/matches/two/speed", {"speed": 3})
        self.assertEqual(code, 200)
        code, body = api.dispatch("POST", "/matches/two/bench", {"team": "sparta"})
        self.assertEqual(code, 200)
        code, body = api.dispatch("POST", "/matches/two/swap-starter", {"team": "gaul"})
        self.assertEqual(code, 200)
        code, body = api.dispatch("POST", "/matches/missing/end")
        self.assertEqual(code, 404)


if __name__ == "__main__":
    unittest.main()
