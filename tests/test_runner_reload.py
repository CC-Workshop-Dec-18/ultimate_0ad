import unittest

from runner.config import match_from_dict
from runner.reload import contract_test, try_reload
from runner.sandbox import InProcessSandbox
from runner.store import MemoryStore


class ReloadTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = match_from_dict(
            {
                "id": "r",
                "map": "m",
                "teams": [{"slug": "rome", "civ": "rome", "player_id": 1, "bot": "idle"}],
            }
        )
        self.team = self.cfg.teams[0]
        self.store = MemoryStore()
        view = {
            "json": {
                "units": [{"id": 1}],
                "buildings": [],
                "visible_enemies": [],
                "me": {"player": 1},
            }
        }
        self.store.write_snapshot("r", 1.0, "rome", view["json"])

    def test_swap_on_good_sha(self) -> None:
        old = InProcessSandbox(lambda v: [], sha="old")
        new_fn = lambda v: [{"type": "stop", "entities": [1]}]

        def opener(team, config, sha=None, **kwargs):
            return InProcessSandbox(new_fn, sha=sha or "new")

        box, outcome = try_reload(
            self.team, self.cfg, old, self.store, sha="new", open_fn=opener
        )
        self.assertTrue(outcome.swapped)
        self.assertEqual(box.sha, "new")
        live = [v for v in self.store.bot_versions if v["status"] == "live"]
        self.assertTrue(live)

    def test_keep_old_on_contract_failure(self) -> None:
        old = InProcessSandbox(lambda v: [], sha="old")

        def bad(view):
            return [{"type": "evaluate", "code": "nope"}]

        def opener(team, config, sha=None, **kwargs):
            return InProcessSandbox(bad, sha=sha or "bad")

        box, outcome = try_reload(
            self.team, self.cfg, old, self.store, sha="bad", open_fn=opener
        )
        self.assertFalse(outcome.swapped)
        self.assertTrue(outcome.kept_old)
        self.assertEqual(box.sha, "old")
        rejected = [v for v in self.store.bot_versions if v["status"] == "rejected"]
        self.assertTrue(rejected)

    def test_same_sha_noop(self) -> None:
        old = InProcessSandbox(lambda v: [], sha="same")
        box, outcome = try_reload(
            self.team, self.cfg, old, self.store, sha="same", open_fn=lambda *a, **k: old
        )
        self.assertFalse(outcome.swapped)
        self.assertEqual(box is old, True)

    def test_contract_empty_snapshots_still_requires_list(self) -> None:
        box = InProcessSandbox(lambda v: [], sha="x")
        ok, err = contract_test(box, [], player_id=1)
        self.assertTrue(ok, err)


if __name__ == "__main__":
    unittest.main()
