"""Round flow rules: frozen dataclasses, pure functions. No disk, no clock, no network.

A round collects one bot per team, then starts a match with those bots pinned.
`team_round_status` turns upload rows into the admin panel. `plan_round` decides
whether the countdown arms, disarms or fires. The disk and runner calls live in
`web.round_director`.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Iterable, Literal, Mapping

from web.submissions import Submission

Phase = Literal["open", "starting", "live"]
EmptySlotMode = Literal["starter", "sit_out"]
TeamStatus = Literal["none", "older", "building", "passed", "failed"]
Fingerprint = tuple[tuple[str, str], ...]

DEFAULT_COUNTDOWN_S = 15.0
DEFAULT_AUTO_NEXT_S = 10.0


@dataclass(frozen=True)
class TeamRound:
    slug: str
    name: str
    status: TeamStatus
    updated: str | None = None
    upload_id: str | None = None
    hash: str | None = None
    errors: tuple[str, ...] = ()
    external: str | None = None


@dataclass(frozen=True)
class Pin:
    team: str
    sha: str
    path: str
    source: Literal["bot", "starter", "idle"]  # idle: a slot with no team sits out
    upload_id: str | None = None


@dataclass(frozen=True)
class RoundState:
    round_no: int = 1
    phase: Phase = "open"
    opened_at: str | None = None
    auto_start: bool = True
    countdown_s: float = DEFAULT_COUNTDOWN_S
    auto_next_s: float = DEFAULT_AUTO_NEXT_S
    countdown_deadline: float | None = None
    cancelled_fp: Fingerprint | None = None
    pins: tuple[Pin, ...] = ()
    last_error: str | None = None
    pinned_at: str | None = None  # when this round's pins were taken; later uploads belong to the next round

    @property
    def locked(self) -> bool:
        return self.phase in ("starting", "live")


@dataclass(frozen=True)
class Plan:
    state: RoundState
    start: bool = False


def instant(text: str) -> datetime:
    """An ISO time as an aware UTC datetime: join times ("...43Z") and upload times
    ("...43.711+00:00") must compare as instants, not as text ("Z" sorts after ".")."""
    moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def is_at_or_after(time_text: str, since_text: str | None) -> bool:
    return since_text is None or instant(time_text) >= instant(since_text)


def _by_time(rows: Iterable[Submission]) -> list[Submission]:
    return sorted(rows, key=lambda r: (r.time, r.id))


def team_round_status(
    rows: Iterable[Submission],
    slug: str,
    name: str,
    *,
    opened_at: str | None,
    building: bool,
    external: str | None = None,
) -> TeamRound:
    """Status of one team for the open round. Only uploads since `opened_at` count as this round's."""
    mine = _by_time(r for r in rows if r.team == slug)
    this_round = [r for r in mine if is_at_or_after(r.time, opened_at)]
    if building:
        return TeamRound(slug, name, "building", this_round[-1].time if this_round else None, external=external)
    if this_round:
        last = this_round[-1]
        status: TeamStatus = "passed" if last.status == "accepted" else "failed"
        return TeamRound(slug, name, status, last.time, last.id, last.hash or None, last.errors, external)
    if any(r.status == "accepted" for r in mine):
        old = next(r for r in reversed(mine) if r.status == "accepted")
        return TeamRound(slug, name, "older", old.time, old.id, old.hash or None, (), external)
    return TeamRound(slug, name, "none", mine[-1].time if mine else None, external=external)


def round_panel(
    rows: Iterable[Submission],
    teams: Iterable[tuple[str, str]],
    *,
    opened_at: str | None,
    building: Iterable[str] = (),
    external: Mapping[str, str] | None = None,
) -> tuple[TeamRound, ...]:
    rows = tuple(rows)
    busy = frozenset(building)
    ext = external or {}
    return tuple(
        team_round_status(rows, slug, name, opened_at=opened_at, building=slug in busy, external=ext.get(slug))
        for slug, name in teams
    )


def all_passing(panel: tuple[TeamRound, ...]) -> bool:
    return bool(panel) and all(t.status == "passed" for t in panel)


def passing_fingerprint(panel: tuple[TeamRound, ...]) -> Fingerprint:
    return tuple(sorted((t.slug, t.hash or "") for t in panel if t.status == "passed"))


def newest_accepted(rows: Iterable[Submission], slug: str) -> Submission | None:
    mine = [r for r in _by_time(rows) if r.team == slug and r.status == "accepted"]
    return mine[-1] if mine else None


def pins_for(
    rows: Iterable[Submission],
    slugs: Iterable[str],
    bot_path: Mapping[str, str] | None = None,
    *,
    joined_at: Mapping[str, str] | None = None,
    empty_slot_mode: EmptySlotMode = "starter",
) -> tuple[Pin, ...]:
    """Each slot's newest accepted bot, or the starter bot when it has none. `bot_path` maps upload id to dir.

    With `joined_at` (slot -> when its current team joined), only that team's uploads count. A slot
    with no team and no upload gets the starter bot or sits out (`empty_slot_mode`); a slot with no
    joined team but an upload (per-slot key cards) plays that upload.
    """
    rows = tuple(rows)
    paths = bot_path or {}
    pins: list[Pin] = []
    for slug in slugs:
        is_empty_slot = joined_at is not None and slug not in joined_at
        since = (joined_at or {}).get(slug)
        row = newest_accepted((r for r in rows if is_at_or_after(r.time, since)), slug)
        if row is None:
            pins.append(Pin(slug, "", "", "idle" if is_empty_slot and empty_slot_mode == "sit_out" else "starter"))
        else:
            pins.append(Pin(slug, row.hash, paths.get(row.id, ""), "bot", row.id))
    return tuple(pins)


def countdown_left(state: RoundState, now: float) -> float | None:
    if state.countdown_deadline is None:
        return None
    return max(0.0, state.countdown_deadline - now)


def plan_round(state: RoundState, panel: tuple[TeamRound, ...], now: float) -> Plan:
    """One tick. Arms the countdown when every team passes, disarms when that stops, fires at zero."""
    if state.phase != "open" or not state.auto_start:
        if state.countdown_deadline is not None:
            return Plan(replace(state, countdown_deadline=None))
        return Plan(state)
    ready = all_passing(panel) and passing_fingerprint(panel) != state.cancelled_fp
    if not ready:
        if state.countdown_deadline is not None:
            return Plan(replace(state, countdown_deadline=None))
        return Plan(state)
    if state.countdown_deadline is None:
        return Plan(replace(state, countdown_deadline=now + state.countdown_s))
    if now >= state.countdown_deadline:
        return Plan(replace(state, countdown_deadline=None), start=True)
    return Plan(state)


def cancel_countdown(state: RoundState, panel: tuple[TeamRound, ...]) -> RoundState:
    """Stay cancelled until some team uploads a different passing bot."""
    return replace(state, countdown_deadline=None, cancelled_fp=passing_fingerprint(panel))


def begin_start(state: RoundState, pins: tuple[Pin, ...], pinned_at: str | None = None) -> RoundState:
    return replace(state, phase="starting", countdown_deadline=None, pins=pins, last_error=None, pinned_at=pinned_at)


def start_succeeded(state: RoundState) -> RoundState:
    return replace(state, phase="live", last_error=None)


def start_failed(state: RoundState, error: str, panel: tuple[TeamRound, ...]) -> RoundState:
    """Unlock and do not retry on its own: Mason sees the error and decides."""
    return replace(state, phase="open", pins=(), last_error=error, countdown_deadline=None, cancelled_fp=passing_fingerprint(panel))


def open_next_round(state: RoundState, now_iso: str) -> RoundState:
    """Uploads made while the last round was live already count for this one: it opened when those pins were taken."""
    return replace(state, round_no=state.round_no + 1, phase="open", opened_at=state.pinned_at or now_iso, pins=(), cancelled_fp=None, countdown_deadline=None, last_error=None, pinned_at=None)


def pin_to_json(pin: Pin) -> dict[str, Any]:
    return {"team": pin.team, "sha": pin.sha, "path": pin.path, "source": pin.source, "upload_id": pin.upload_id}


def team_round_to_json(team_round: TeamRound) -> dict[str, Any]:
    return {
        "slug": team_round.slug,
        "name": team_round.name,
        "status": team_round.status,
        "updated": team_round.updated,
        "upload_id": team_round.upload_id,
        "hash": team_round.hash[:12] if team_round.hash else None,
        "errors": list(team_round.errors),
        "external": team_round.external,
    }


def state_to_json(state: RoundState, panel: tuple[TeamRound, ...], now: float) -> dict[str, Any]:
    return {
        "round": state.round_no,
        "phase": state.phase,
        "locked": state.locked,
        "opened_at": state.opened_at,
        "auto_start": state.auto_start,
        "countdown_s": state.countdown_s,
        "auto_next_s": state.auto_next_s,
        "countdown_left": countdown_left(state, now),
        "all_passing": all_passing(panel),
        "pins": [pin_to_json(p) for p in state.pins],
        "error": state.last_error,
        "teams": [team_round_to_json(t) for t in panel],
    }
