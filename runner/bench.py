"""Match-level bot health: when a failing bot is benched and for how long. Pure, no clock.

A bot whose `act` crashes or misses its budget `crash_limit` ticks in a row sits out `bench_s`
seconds, then gets a fresh streak. Invalid orders never count: they are rejected one by one
(runner.orders). Process-level respawn is a separate layer (runner.sandbox.health).
"""

from __future__ import annotations

from dataclasses import dataclass, replace


@dataclass(frozen=True)
class BenchPolicy:
    crash_limit: int = 3
    bench_s: float = 30.0


@dataclass(frozen=True)
class BotHealth:
    crash_streak: int = 0
    benched_until_s: float = 0.0
    last_error: str | None = None

    def is_benched(self, now_s: float) -> bool:
        return self.benched_until_s > now_s


@dataclass(frozen=True)
class FailureOutcome:
    health: BotHealth
    failures_in_a_row: int
    is_newly_benched: bool


def health_after_failure(previous: BotHealth, error: str | None, now_s: float, policy: BenchPolicy) -> FailureOutcome:
    """One more crash/timeout. On the `crash_limit`-th in a row: bench and start a fresh streak."""
    failures = previous.crash_streak + 1
    if failures >= policy.crash_limit:
        return FailureOutcome(BotHealth(0, now_s + policy.bench_s, error), failures, True)
    return FailureOutcome(replace(previous, crash_streak=failures, last_error=error), failures, False)


def health_after_success(previous: BotHealth) -> BotHealth:
    return BotHealth(benched_until_s=previous.benched_until_s)


def health_after_admin_bench(previous: BotHealth, now_s: float, bench_s: float) -> BotHealth:
    return replace(previous, benched_until_s=now_s + bench_s)


def health_after_reset() -> BotHealth:
    """Unbench, new match, or new bot source: start clean."""
    return BotHealth()
