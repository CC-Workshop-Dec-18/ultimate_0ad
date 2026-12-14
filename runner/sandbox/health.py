"""Sandbox health: frozen state in, next state out."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class SandboxSettings:
    faction_dir: Path
    player_id: int
    budget_ms: int
    crash_limit: int
    bench_seconds: float
    use_bwrap: bool
    memory_bytes: int
    max_message_bytes: int
    startup_timeout_s: float
    python: str
    timeout_respawn_after: int


@dataclass(frozen=True)
class SandboxHealth:
    consecutive_crashes: int = 0
    consecutive_timeouts: int = 0
    benched_until: float = 0.0


def is_benched(health: SandboxHealth, now: float) -> bool:
    return now < health.benched_until


def after_success(health: SandboxHealth) -> SandboxHealth:
    return SandboxHealth(benched_until=health.benched_until)


def after_act_error(health: SandboxHealth) -> SandboxHealth:
    return SandboxHealth(
        consecutive_crashes=health.consecutive_crashes,
        consecutive_timeouts=0,
        benched_until=health.benched_until,
    )


def after_crash(health: SandboxHealth, settings: SandboxSettings, now: float) -> SandboxHealth:
    crashes = health.consecutive_crashes + 1
    if crashes >= settings.crash_limit:
        return SandboxHealth(benched_until=now + settings.bench_seconds)
    return SandboxHealth(
        consecutive_crashes=crashes,
        consecutive_timeouts=health.consecutive_timeouts,
        benched_until=health.benched_until,
    )


def after_timeout(
    health: SandboxHealth, settings: SandboxSettings, now: float
) -> tuple[SandboxHealth, bool]:
    """Next health after a budget miss. Second value is whether this counts as a crash."""
    timed = SandboxHealth(
        consecutive_crashes=health.consecutive_crashes,
        consecutive_timeouts=health.consecutive_timeouts + 1,
        benched_until=health.benched_until,
    )
    if timed.consecutive_timeouts >= settings.timeout_respawn_after:
        return after_crash(timed, settings, now), True
    return timed, False
