"""Tournament of rounds: frozen state and pure transitions. No disk, no clock, no network.

Each round is a MATCH (one 8-team game, ~ARENA_MATCH_MIN wall minutes, fog on) and then a
REVIEW (ARENA_REVIEW_MIN wall minutes) where everything about that match is revealed. When the
review ends the next match starts with each team's newest accepted upload. `web.round_director`
does the I/O: it asks `next_step` what to do each second and reports what happened back.

Stages: idle -> match -> review -> match -> ... -> finished. A round's match is revealed from the
moment it ends (`revealed_through`), never earlier.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Literal

Stage = Literal["idle", "match", "review", "finished"]
Step = Literal["none", "start_match", "finish"]
EXTEND_S = 120.0


@dataclass(frozen=True)
class Tournament:
    id: str | None = None
    stage: Stage = "idle"
    round: int = 0  # round of the current (or last) match
    rounds_total: int = 3
    review_s: float = 300.0
    review_deadline: float | None = None  # clock time the review ends (None while paused)
    paused_left_s: float | None = None  # review time left when paused in review
    is_paused: bool = False
    revealed_through: int = 0  # last round whose match has ended
    match_started_at: float | None = None
    match_paused_s: float = 0.0  # paused seconds of this match so far, like the runner's time cap (unpaused wall time)
    match_paused_at: float | None = None  # clock time this match was paused (None while it plays)


def started(tournament_id: str, rounds_total: int, review_s: float) -> Tournament:
    return Tournament(id=tournament_id, stage="match", round=1, rounds_total=max(1, rounds_total), review_s=max(0.0, review_s))


def is_running(tournament: Tournament) -> bool:
    return tournament.stage in ("match", "review")


def match_began(tournament: Tournament, round_no: int, now: float) -> Tournament:
    return replace(tournament, stage="match", round=round_no, review_deadline=None, paused_left_s=None, match_started_at=now,
                   match_paused_s=0.0, match_paused_at=now if tournament.is_paused else None)


def match_unpaused_s(tournament: Tournament, now: float) -> float | None:
    """Unpaused seconds since this match started: what the runner's time cap counts. None outside a match. Pure."""
    if tournament.stage != "match" or tournament.match_started_at is None:
        return None
    paused_now_s = 0.0 if tournament.match_paused_at is None else max(0.0, now - tournament.match_paused_at)
    return max(0.0, now - tournament.match_started_at - tournament.match_paused_s - paused_now_s)


def match_ended(tournament: Tournament, now: float) -> Tournament:
    """The runner reports this round's match over (win, time cap or admin end): reveal it, start the review."""
    if tournament.stage != "match":
        return tournament
    revealed = max(tournament.revealed_through, tournament.round)
    if tournament.round >= tournament.rounds_total:
        return replace(tournament, stage="finished", revealed_through=revealed, review_deadline=None, paused_left_s=None)
    if tournament.is_paused:
        return replace(tournament, stage="review", revealed_through=revealed, review_deadline=None, paused_left_s=tournament.review_s)
    return replace(tournament, stage="review", revealed_through=revealed, review_deadline=now + tournament.review_s, paused_left_s=None)


def review_left(tournament: Tournament, now: float) -> float | None:
    if tournament.stage != "review":
        return None
    if tournament.paused_left_s is not None:
        return tournament.paused_left_s
    if tournament.review_deadline is None:
        return None
    return max(0.0, tournament.review_deadline - now)


def next_step(tournament: Tournament, now: float, is_manual: bool = False) -> Step:
    """What the director must do now. In manual mode a review never ends by itself: the admin starts the next match."""
    if tournament.stage == "review" and not tournament.is_paused and not is_manual:
        left = review_left(tournament, now)
        if left is not None and left <= 0:
            return "start_match"
    return "none"


def next_round(tournament: Tournament) -> int:
    return tournament.round + 1


def paused(tournament: Tournament, now: float) -> Tournament:
    if tournament.stage == "review" and tournament.paused_left_s is None:
        return replace(tournament, is_paused=True, paused_left_s=review_left(tournament, now), review_deadline=None)
    if tournament.stage == "match" and tournament.match_paused_at is None:
        return replace(tournament, is_paused=True, match_paused_at=now)
    return replace(tournament, is_paused=True)


def resumed(tournament: Tournament, now: float) -> Tournament:
    if tournament.stage == "review" and tournament.paused_left_s is not None:
        return replace(tournament, is_paused=False, review_deadline=now + tournament.paused_left_s, paused_left_s=None)
    if tournament.stage == "match" and tournament.match_paused_at is not None:
        return replace(tournament, is_paused=False, match_paused_at=None,
                       match_paused_s=tournament.match_paused_s + max(0.0, now - tournament.match_paused_at))
    return replace(tournament, is_paused=False)


def extended(tournament: Tournament, now: float, seconds: float = EXTEND_S) -> Tournament:
    if tournament.stage != "review":
        return tournament
    if tournament.paused_left_s is not None:
        return replace(tournament, paused_left_s=tournament.paused_left_s + seconds)
    return replace(tournament, review_deadline=(tournament.review_deadline or now) + seconds)


def review_skipped(tournament: Tournament, now: float) -> Tournament:
    """Admin 'start the next match now': the review is over (also when paused)."""
    if tournament.stage != "review":
        return tournament
    return replace(tournament, is_paused=False, review_deadline=now, paused_left_s=None)


def finished(tournament: Tournament) -> Tournament:
    """End the tournament. A running match is ended too, and like any ended match it is revealed."""
    revealed = max(tournament.revealed_through, tournament.round) if tournament.stage == "match" else tournament.revealed_through
    return replace(tournament, stage="finished", review_deadline=None, paused_left_s=None, is_paused=False, revealed_through=revealed)


def to_json(tournament: Tournament, now: float) -> dict[str, Any]:
    left = review_left(tournament, now)
    elapsed_s = match_unpaused_s(tournament, now)
    return {
        "id": tournament.id,
        "stage": tournament.stage,
        "round": tournament.round,
        "rounds_total": tournament.rounds_total,
        "review_s": tournament.review_s,
        "review_left_s": None if left is None else round(left, 1),
        "is_paused": tournament.is_paused,
        "revealed_through": tournament.revealed_through,
        "next_match_round": next_round(tournament) if tournament.stage == "review" else (1 if tournament.stage == "idle" else None),
        # Unpaused seconds since this match started, as the runner's time cap counts them (for a countdown against
        # match_min); stops while paused. None outside a match or after a restart.
        "match_elapsed_s": None if elapsed_s is None else round(elapsed_s, 1),
    }


def to_disk(tournament: Tournament, now: float, wall_now: float) -> dict[str, Any]:
    """Saved form. Clock times become wall times so a restarted web app resumes the countdown."""
    left = review_left(tournament, now)
    return {
        "id": tournament.id, "stage": tournament.stage, "round": tournament.round, "rounds_total": tournament.rounds_total,
        "review_s": tournament.review_s, "is_paused": tournament.is_paused, "revealed_through": tournament.revealed_through,
        "review_ends_wall": None if left is None or tournament.paused_left_s is not None else wall_now + left,
        "paused_left_s": tournament.paused_left_s,
    }


def from_disk(raw: dict[str, Any], now: float, wall_now: float) -> Tournament:
    ends = raw.get("review_ends_wall")
    return Tournament(
        id=raw.get("id"), stage=raw.get("stage") or "idle", round=int(raw.get("round") or 0),
        rounds_total=int(raw.get("rounds_total") or 3), review_s=float(raw.get("review_s") or 300.0),
        is_paused=bool(raw.get("is_paused")), revealed_through=int(raw.get("revealed_through") or 0),
        review_deadline=None if ends is None else now + max(0.0, float(ends) - wall_now),
        paused_left_s=None if raw.get("paused_left_s") is None else float(raw["paused_left_s"]),
    )
