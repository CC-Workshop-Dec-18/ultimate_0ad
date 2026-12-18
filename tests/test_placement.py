"""Build orders the engine would drop silently (live 1v1, Dec 17: 10 of Rome's 12 barracks orders vanished)."""

from __future__ import annotations

from runner import placement as pl


def construct(x, z, template="structures/rome/barracks"):
    return {"type": "construct", "entities": [7], "template": template, "x": x, "z": z, "angle": 0.0}


def test_candidates_start_at_the_asked_spot_and_ring_out_nearest_first():
    spots = pl.candidate_spots(100.0, 200.0)
    assert spots[0] == (100.0, 200.0) and len(spots) == 1 + 8 * pl.RINGS
    distances = [round(((x - 100) ** 2 + (z - 200) ** 2) ** 0.5, 1) for x, z in spots]
    assert distances == sorted(distances) and max(distances) <= pl.MAX_SHIFT_M + 0.01


def test_a_blocked_spot_moves_a_bad_one_is_rejected_with_the_reason_and_others_pass():
    commands = [(1, construct(384, 210)), (1, {"type": "gather", "entities": [3], "target": 9}), (2, construct(5, 5)), (1, construct(500, 500))]
    answers = [
        pl.Placement(True, (392.0, 210.0), "Barracks cannot be built on another building or resource"),
        pl.Placement(False, None, "Barracks cannot be built in neutral territory. Valid territories: own"),
        pl.Placement(True, (500.0, 500.0)),
    ]
    outcome = pl.apply_answers(commands, answers)
    assert [command["type"] for _, command in outcome.commands] == ["construct", "gather", "construct"]
    assert (outcome.commands[0][1]["x"], outcome.commands[0][1]["z"]) == (392.0, 210.0)
    assert outcome.rejects == ((2, "build barracks at (5, 5): Barracks cannot be built in neutral territory. Valid territories: own"),)
    assert len(outcome.moved) == 1 and "placed 8 m away at (392, 210)" in outcome.moved[0][1]


def test_an_engine_that_cannot_answer_changes_nothing():
    commands = [(1, construct(1, 2))]
    for evaluate in (None, lambda js: {}, lambda js: [{"ok": True}, {"ok": True}], lambda js: 1 / 0):
        assert pl.check_constructs(evaluate, commands).commands == tuple(commands)
    assert pl.check_constructs(lambda js: 1 / 0, [(1, {"type": "walk"})]).commands == ((1, {"type": "walk"}),)


def test_one_batched_query_per_tick_with_every_check():
    seen = []

    def evaluate(js):
        seen.append(js)
        return [{"ok": True, "spot": [10, 20]}, {"ok": False, "reason": "not enough resources (need wood 50 more)"}]

    outcome = pl.check_constructs(evaluate, [(1, construct(10, 20, "structures/rome/house")), (1, construct(30, 40, "structures/rome/house"))])
    assert len(seen) == 1 and seen[0].startswith("(function(){") and "AddLocalEntity('preview|'" in seen[0]
    assert "CheckPlacement" in seen[0] and "CanProduce" in seen[0] and "AllowedToBuild" in seen[0]
    assert outcome.rejects == ((1, "build house at (30, 40): not enough resources (need wood 50 more)"),) and not outcome.moved


def test_the_runner_puts_a_dropped_build_on_the_teams_rejects_feed():
    from runner.config import MatchConfig, TeamConfig
    from runner.loop import MatchRunner
    from runner.store import MemoryStore

    config = MatchConfig(id="m", map="maps/random/mainland", teams=(TeamConfig("rome", "Rome", "rome", 1), TeamConfig("athens", "Athens", "athen", 2)))

    class Engine:
        def evaluate(self, js):
            return [{"ok": False, "reason": "Barracks cannot be built on another building or resource"}, {"ok": True, "spot": [9.0, 9.0], "reason": "blocked"}]

    runner = MatchRunner(config, store=MemoryStore(), game=Engine())
    kept = runner._checked_builds([(1, construct(384, 210)), (2, construct(1, 1, "structures/athen/house"))])
    assert kept == [(2, {**construct(1, 1, "structures/athen/house"), "x": 9.0, "z": 9.0})]
    assert runner._rejects["rome"][0]["error"] == "build barracks at (384, 210): Barracks cannot be built on another building or resource"
