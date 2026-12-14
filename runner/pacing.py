"""Lockstep wall-clock pacing: no drift, catch-up limited.

One engine `/step` is 200 ms of game time (SPEC §1). Match `speed` is how
fast the runner issues those steps, not an engine gameSpeed multiplier.
"""

from __future__ import annotations

from dataclasses import dataclass

STEP_GAME_SECONDS = 0.2


class Clock:
    """Wall clock used by the pacer. Tests inject a fake."""

    def monotonic(self) -> float:
        import time

        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        import time

        if seconds > 0:
            time.sleep(seconds)


@dataclass(frozen=True)
class PaceResult:
    slept: float
    lag_steps: float
    caught_up: bool
    dropped_lag: bool


class Pacer:
    def __init__(
        self,
        speed: float = 1.0,
        max_catchup_steps: int = 5,
        clock: Clock | None = None,
        step_game_seconds: float = STEP_GAME_SECONDS,
    ):
        if speed <= 0:
            raise ValueError("speed must be > 0")
        self.speed = speed
        self.max_catchup_steps = max(0, int(max_catchup_steps))
        self.clock = clock or Clock()
        self.step_game_seconds = step_game_seconds
        self._next = self.clock.monotonic()

    @property
    def interval(self) -> float:
        return self.step_game_seconds / self.speed

    def set_speed(self, speed: float) -> None:
        if speed <= 0:
            raise ValueError("speed must be > 0")
        now = self.clock.monotonic()
        remaining = max(0.0, self._next - now)
        ratio = self.interval / (self.step_game_seconds / speed) if speed else 1.0
        self.speed = speed
        # Keep the unused portion of the current slot, scaled to the new rate.
        self._next = now + remaining * ratio

    def reset(self) -> None:
        """Call after pause/resume so we do not burst to catch up."""
        self._next = self.clock.monotonic()

    def wait(self) -> PaceResult:
        """Sleep until the next absolute slot. Drop lag beyond max_catchup_steps."""
        interval = self.interval
        self._next += interval
        now = self.clock.monotonic()
        lag_steps = (now - self._next) / interval if interval else 0.0
        dropped = False
        caught = False
        slept = 0.0
        if lag_steps > self.max_catchup_steps:
            self._next = now
            dropped = True
            lag_steps = 0.0
        elif now < self._next:
            slept = self._next - now
            self.clock.sleep(slept)
        else:
            caught = lag_steps > 0
        return PaceResult(
            slept=slept, lag_steps=max(0.0, lag_steps), caught_up=caught, dropped_lag=dropped
        )
