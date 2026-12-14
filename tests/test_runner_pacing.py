import unittest

from runner.pacing import Pacer, STEP_GAME_SECONDS


class FakeClock:
    def __init__(self) -> None:
        self.t = 100.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.t += seconds


class PacingTests(unittest.TestCase):
    def test_no_drift_absolute_slots(self) -> None:
        clock = FakeClock()
        pacer = Pacer(speed=1.0, max_catchup_steps=5, clock=clock)
        for _ in range(10):
            pacer.wait()
        self.assertAlmostEqual(sum(clock.sleeps), 10 * STEP_GAME_SECONDS, places=6)
        self.assertAlmostEqual(clock.sleeps[0], clock.sleeps[-1], places=6)

    def test_speed_scales_interval(self) -> None:
        clock = FakeClock()
        pacer = Pacer(speed=4.0, max_catchup_steps=5, clock=clock)
        pacer.wait()
        self.assertAlmostEqual(clock.sleeps[0], STEP_GAME_SECONDS / 4.0, places=6)

    def test_catchup_limited(self) -> None:
        clock = FakeClock()
        pacer = Pacer(speed=1.0, max_catchup_steps=5, clock=clock)
        clock.t += 20  # 100 steps of lag at 0.2s
        result = pacer.wait()
        self.assertTrue(result.dropped_lag)
        self.assertEqual(clock.sleeps, [])

    def test_small_lag_does_not_sleep_or_drop(self) -> None:
        clock = FakeClock()
        pacer = Pacer(speed=1.0, max_catchup_steps=5, clock=clock)
        clock.t += 0.3  # a bit over one interval
        result = pacer.wait()
        self.assertFalse(result.dropped_lag)
        self.assertTrue(result.caught_up or result.lag_steps > 0)
        self.assertEqual(clock.sleeps, [])


if __name__ == "__main__":
    unittest.main()
