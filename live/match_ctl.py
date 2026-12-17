"""Live match control rules: frozen dataclasses, pure functions. No engine, no clock, no globals.

`server_three.py` owns the game thread and the RL handle. Every admin action is a
`Command`; `apply_command` turns (state, command) into (next state, effect). The game
thread executes the effect (`reset`, nothing else needs the engine). `tick` decides
auto-next after a win. `pace_sleep` is how sim speed really changes: the RL interface
ignores `Engine.SetSimRate`, so speed is the number of sim seconds we let the step loop
consume per wall second.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Literal, Mapping

Phase = Literal["idle", "starting", "running", "ended"]
Effect = Literal["reset"]

SPEED_LADDER: tuple[float, ...] = (0.5, 1.0, 2.0, 4.0, 8.0, 16.0)
SPEED_MIN = SPEED_LADDER[0]
SPEED_MAX = SPEED_LADDER[-1]
DEFAULT_AUTO_NEXT_S = 10.0
MAX_SLEEP_S = 0.25


@dataclass(frozen=True)
class Pin:
    """A bot pinned for a round. `sha` is the upload hash; `path` the immutable bot dir."""

    team: str
    sha: str
    path: str = ""
    source: str = "bot"


@dataclass(frozen=True)
class Control:
    phase: Phase = "idle"
    paused: bool = False
    speed: float = 1.0
    round_no: int = 0
    match_no: int = 0
    pins: tuple[Pin, ...] = ()
    auto_next_s: float = DEFAULT_AUTO_NEXT_S
    winner: str | None = None
    ended_at: float | None = None
    auto_hold: bool = False
    error: str | None = None
    last_action: str = ""
    last_action_at: float = 0.0
    generation: int = 0

    @property
    def match_id(self) -> str:
        if self.round_no <= 0 and self.match_no <= 0:
            return "A"
        return f"R{self.round_no}-M{max(self.match_no, 1)}"


@dataclass(frozen=True)
class Command:
    kind: str
    args: Mapping[str, Any]


@dataclass(frozen=True)
class Outcome:
    control: Control
    effect: Effect | None = None
    ok: bool = True
    message: str = ""


@dataclass(frozen=True)
class Pace:
    anchor_wall: float
    anchor_sim: float
    speed: float


def clamp_speed(speed: float) -> float:
    return min(SPEED_MAX, max(SPEED_MIN, float(speed)))


def step_speed(current: float, direction: str) -> float:
    """Next rung of the ladder up or down from `current`."""
    if direction == "up":
        return next((s for s in SPEED_LADDER if s > current + 1e-9), SPEED_MAX)
    if direction == "down":
        return next((s for s in reversed(SPEED_LADDER) if s < current - 1e-9), SPEED_MIN)
    raise ValueError(f"direction must be up or down, got {direction!r}")


def pins_from_json(raw: Any) -> tuple[Pin, ...]:
    """Accept {"sparta": {"sha": ..., "path": ...}} or a list of the same rows."""
    rows: list[Mapping[str, Any]] = []
    if isinstance(raw, Mapping):
        rows = [{**v, "team": k} for k, v in raw.items() if isinstance(v, Mapping)]
    elif isinstance(raw, (list, tuple)):
        rows = [r for r in raw if isinstance(r, Mapping)]
    return tuple(
        Pin(str(r["team"]), str(r.get("sha") or ""), str(r.get("path") or ""), str(r.get("source") or "bot"))
        for r in rows
        if r.get("team")
    )


def pins_to_json(pins: tuple[Pin, ...]) -> list[dict[str, str]]:
    return [{"team": p.team, "sha": p.sha, "path": p.path, "source": p.source} for p in pins]


def _begin(controller: Control, now: float, label: str, **changes: Any) -> Control:
    return replace(
        controller,
        phase="starting",
        paused=False,
        winner=None,
        ended_at=None,
        auto_hold=False,
        error=None,
        last_action=label,
        last_action_at=now,
        generation=controller.generation + 1,
        **changes,
    )


def apply_command(controller: Control, command: Command, now: float) -> Outcome:
    kind = command.kind
    args = command.args
    if kind == "start":
        round_no = int(args.get("round") or controller.round_no + 1)
        next_state = _begin(controller, now, f"start round {round_no}", round_no=round_no, match_no=1, pins=pins_from_json(args.get("pins")))
        return Outcome(next_state, "reset", True, f"round {round_no} starting as {next_state.match_id}")
    if kind == "next":
        next_state = _begin(controller, now, "next match", match_no=max(controller.match_no, 1) + 1)
        return Outcome(next_state, "reset", True, f"next match {next_state.match_id} starting")
    if kind == "restart":
        next_state = _begin(controller, now, "restart match", match_no=max(controller.match_no, 1))
        return Outcome(next_state, "reset", True, f"{next_state.match_id} restarting")
    if kind == "end":
        if controller.phase in ("idle", "ended"):
            return Outcome(controller, None, False, f"no running match (phase {controller.phase})")
        return Outcome(
            replace(controller, phase="ended", paused=False, ended_at=now, auto_hold=True, last_action="end match", last_action_at=now),
            None, True, f"{controller.match_id} ended by admin",
        )
    if kind == "pause":
        return Outcome(replace(controller, paused=True, last_action="pause", last_action_at=now), None, True, "paused")
    if kind == "resume":
        return Outcome(replace(controller, paused=False, last_action="resume", last_action_at=now), None, True, "resumed")
    if kind == "speed":
        if "step" in args:
            try:
                speed = step_speed(controller.speed, str(args["step"]))
            except ValueError as exc:
                return Outcome(controller, None, False, str(exc))
        else:
            try:
                speed = clamp_speed(float(args["speed"]))
            except (KeyError, TypeError, ValueError):
                return Outcome(controller, None, False, "speed number required")
        return Outcome(replace(controller, speed=speed, last_action=f"speed {speed:g}x", last_action_at=now), None, True, f"speed {speed:g}x")
    if kind == "config":
        try:
            delay = float(args["auto_next_s"])
        except (KeyError, TypeError, ValueError):
            return Outcome(controller, None, False, "auto_next_s number required")
        delay = max(0.0, delay)
        return Outcome(replace(controller, auto_next_s=delay, last_action=f"auto-next {delay:g}s", last_action_at=now), None, True, f"auto-next {delay:g}s")
    return Outcome(controller, None, False, f"unknown action {kind}")


def note_win(controller: Control, winner: str | None, now: float) -> Control:
    if controller.phase != "running":
        return controller
    return replace(controller, phase="ended", winner=winner, ended_at=now, auto_hold=False)


def note_started(controller: Control, generation: int) -> Control:
    """The reset for `generation` finished. A newer command can have superseded it."""
    if controller.generation != generation or controller.phase != "starting":
        return controller
    return replace(controller, phase="running", error=None)


def note_failed(controller: Control, generation: int, error: str, now: float) -> Control:
    if controller.generation != generation:
        return controller
    return replace(controller, phase="idle", error=error, last_action_at=now)


def is_auto_next_on(controller: Control) -> bool:
    """ARENA_AUTO_NEXT=0 (or negative) means off: the admin starts the next match."""
    return controller.auto_next_s > 0


def is_auto_next_due(controller: Control, now: float) -> bool:
    return (
        controller.phase == "ended"
        and controller.winner is not None
        and not controller.auto_hold
        and is_auto_next_on(controller)
        and controller.ended_at is not None
        and now - controller.ended_at >= controller.auto_next_s
    )


def auto_next_in(controller: Control, now: float) -> float | None:
    """Seconds until auto-next fires, for the admin page. None when it will not."""
    if controller.phase != "ended" or controller.winner is None or controller.auto_hold or controller.ended_at is None:
        return None
    if not is_auto_next_on(controller):
        return None
    return max(0.0, controller.auto_next_s - (now - controller.ended_at))


def tick(controller: Control, now: float) -> Outcome:
    if is_auto_next_due(controller, now):
        out = apply_command(controller, Command("next", {}), now)
        return Outcome(replace(out.control, last_action="auto next match"), out.effect, out.ok, f"auto: {out.message}")
    return Outcome(controller)


def rebase_pace(wall: float, simulation: float, speed: float) -> Pace:
    return Pace(anchor_wall=wall, anchor_sim=simulation, speed=speed)


def pace_sleep(pace: Pace, wall: float, simulation: float) -> float:
    """Seconds to wait so sim time advances `pace.speed` sim-seconds per wall-second.

    0 when we are behind (step again at once). The engine bounds the top speed."""
    due = (simulation - pace.anchor_sim) / pace.speed
    ahead = due - (wall - pace.anchor_wall)
    return min(MAX_SLEEP_S, max(0.0, ahead))


def measured_rate(samples: tuple[tuple[float, float], ...]) -> float | None:
    """Sim seconds per wall second over (wall, sim) samples, oldest first."""
    if len(samples) < 2:
        return None
    (w0, s0), (w1, s1) = samples[0], samples[-1]
    if w1 - w0 < 1e-6:
        return None
    return max(0.0, (s1 - s0) / (w1 - w0))


def push_sample(samples: tuple[tuple[float, float], ...], wall: float, simulation: float, window_s: float = 3.0) -> tuple[tuple[float, float], ...]:
    if samples and simulation < samples[-1][1]:
        samples = ()
    kept = tuple(s for s in samples if wall - s[0] <= window_s)
    return kept + ((wall, simulation),)


def status_json(controller: Control, now: float, *, sim_t: float | None, rate: float | None) -> dict[str, Any]:
    return {
        "phase": controller.phase,
        "paused": controller.paused,
        "speed": controller.speed,
        "round": controller.round_no,
        "match_no": controller.match_no,
        "match": controller.match_id,
        "pins": pins_to_json(controller.pins),
        "auto_next_s": controller.auto_next_s,
        "auto_next_in": auto_next_in(controller, now),
        "winner": controller.winner,
        "error": controller.error,
        "last_action": controller.last_action,
        "sim_t": sim_t,
        "measured_speed": None if rate is None else round(rate, 2),
        "generation": controller.generation,
    }


@dataclass(frozen=True)
class PaceTally:
    """Unpaused wall time of one match, for its measured speed (game seconds / unpaused wall seconds)."""

    unpaused_wall_s: float = 0.0
    last_wall_s: float | None = None


def tally_after(previous: PaceTally, now_wall_s: float, is_paused: bool) -> PaceTally:
    elapsed_s = 0.0 if previous.last_wall_s is None or is_paused else max(0.0, now_wall_s - previous.last_wall_s)
    return PaceTally(previous.unpaused_wall_s + elapsed_s, now_wall_s)


def measured_speed(tally: PaceTally, game_s: float) -> float | None:
    return None if tally.unpaused_wall_s <= 0 else game_s / tally.unpaused_wall_s

