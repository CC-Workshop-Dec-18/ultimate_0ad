"""The tournament maker (docs/TOURNAMENT.md): the organiser's plan for a tournament and the workflow steps.

Set up → Open doors → Join → Prompts → Start → Rounds → Finished → Archive → Clear, then Set up again
for the next group. The organiser makes a plan on the Tournament tab ('New tournament'): which nations
play (2–8), rounds, match and review minutes, empty slots (house bot or sit out) and team size. The plan
is saved in SQLite (`tournament_plans`, migration 010) when it is made, so it survives a restart; the
teams, team size and empty-slot rule apply at once (so /join shows the right teams), the rounds and the
match and review minutes at Start. The env file (ARENA_ROUNDS, ARENA_MATCH_MIN, ...) only gives the
form's defaults.

Pure parts: `PlanLimits`, `parse_plan`, `default_plan_fields`, `WorkflowFacts`, `current_step`,
`allowed_actions`, `workflow_json`. Edge: `PlanStore`.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

EmptySlots = Literal["starter", "sit_out"]
EMPTY_SLOT_CHOICES: tuple[str, ...] = ("starter", "sit_out")
GAME_SPEED_CHOICES: tuple[float, ...] = (1.0, 2.0, 4.0, 8.0, 16.0)  # 16 = Max: as fast as the engine holds
MAX_GAME_SPEED = 16.0
NEXT_ROUND_CHOICES: tuple[str, ...] = ("auto", "manual")  # after a review: start by itself, or wait for the admin

STEPS: tuple[tuple[str, str, str], ...] = (
    ("setup", "Set up", "New tournament: teams, rounds, match and review minutes"),
    ("doors", "Open doors", "Show the Join QR code"),
    ("join", "Join", "People join a team on /join"),
    ("prompts", "Prompts", "Teams send round 1 prompts; agents build the bots"),
    ("start", "Start", "Every team is ready (or time is up): Start"),
    ("rounds", "Rounds", "Match, then review, round after round"),
    ("finished", "Finished", "Final standings"),
    ("archive", "Archive", "Download the tournament zip"),
    ("clear", "Clear", "Empty the teams for the next group"),
)
STEP_IDS = tuple(step_id for step_id, _, _ in STEPS)


@dataclass(frozen=True)
class PlanLimits:
    min_teams: int = 2
    max_teams: int = 8
    max_rounds: int = 30
    min_match_min: float = 1.0
    max_match_min: float = 60.0
    min_review_min: float = 0.5
    max_review_min: float = 60.0
    max_team_size: int = 20
    max_name_chars: int = 80


DEFAULT_LIMITS = PlanLimits()


@dataclass(frozen=True)
class TournamentPlan:
    id: str
    created_at: str
    teams: tuple[str, ...]
    rounds: int
    match_min: float
    review_min: float
    empty_slots: EmptySlots
    team_size: int
    started_at: str | None = None
    finished_at: str | None = None
    archived_at: str | None = None
    cleared_at: str | None = None
    name: str = ""  # the organiser's name for it ("Our First Tournament"); '' for a plan made before names
    next_round: str = "auto"  # 'auto' (the review ends, the next match starts) or 'manual' (the admin starts it)
    hidden_at: str | None = None  # archived on its page: no longer listed on /tournaments (nothing is deleted)
    game_speed: float = MAX_GAME_SPEED  # sent to the runner at every match start (GAME_SPEED_CHOICES)

    @property
    def review_s(self) -> float:
        return self.review_min * 60.0

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "created_at": self.created_at, "teams": list(self.teams), "rounds": self.rounds,
            "match_min": self.match_min, "review_min": self.review_min, "empty_slots": self.empty_slots,
            "team_size": self.team_size, "started_at": self.started_at, "finished_at": self.finished_at,
            "archived_at": self.archived_at, "cleared_at": self.cleared_at, "hidden_at": self.hidden_at,
            "next_round": self.next_round, "game_speed": self.game_speed,
        }


@dataclass(frozen=True)
class PlanRefusal:
    error: str
    http_status: int = 400


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_tournament_id(moment: datetime) -> str:
    return "T" + moment.astimezone(timezone.utc).strftime("%Y%m%d-%H%M%S")


def unique_tournament_id(candidate: str, existing: Callable[[str], Any]) -> str:
    """`candidate`, or `candidate-2`, `-3`, ... when a plan already has it (two set-ups in one second)."""
    tournament_id, suffix = candidate, 1
    while existing(tournament_id) is not None:
        suffix += 1
        tournament_id = f"{candidate}-{suffix}"
    return tournament_id


def number_in(raw: Any, name: str, low: float, high: float, *, whole: bool = False) -> float | PlanRefusal:
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return PlanRefusal(f"{name} must be a number")
    if value != value or not low <= value <= high:  # NaN or out of range
        return PlanRefusal(f"{name} must be {low:g} to {high:g}")
    if whole and value != int(value):
        return PlanRefusal(f"{name} must be a whole number")
    return value


def plan_name(raw: Any, limits: PlanLimits = DEFAULT_LIMITS) -> str | PlanRefusal:
    """The tournament's name: required, one line, spaces tidied, at most `max_name_chars`. Pure."""
    if raw is not None and not isinstance(raw, str):
        return PlanRefusal("name must be text, e.g. \"Our First Tournament\"")
    name = " ".join(str(raw or "").split())
    if not name:
        return PlanRefusal("give the tournament a name, e.g. \"Our First Tournament\"")
    if len(name) > limits.max_name_chars:
        return PlanRefusal(f"the name is too long: at most {limits.max_name_chars} characters")
    return name


def parse_plan(raw: Mapping[str, Any], nation_order: Sequence[str], tournament_id: str, created_at: str,
               limits: PlanLimits = DEFAULT_LIMITS) -> TournamentPlan | PlanRefusal:
    """The New tournament form → a plan, or why it is refused. Teams keep the fixed nation order. Pure."""
    tournament_name = plan_name(raw.get("name"), limits)
    if isinstance(tournament_name, PlanRefusal):
        return tournament_name
    chosen = raw.get("teams")
    if not isinstance(chosen, (list, tuple)) or not all(isinstance(slug, str) for slug in chosen):
        return PlanRefusal("teams must be a list of nations, e.g. [\"rome\", \"athens\"]")
    wanted = {slug.strip().lower() for slug in chosen}
    unknown = sorted(wanted - set(nation_order))
    if unknown:
        return PlanRefusal(f"unknown nation: {', '.join(unknown)}")
    teams = tuple(slug for slug in nation_order if slug in wanted)
    if not limits.min_teams <= len(teams) <= min(limits.max_teams, len(nation_order)):
        return PlanRefusal(f"pick {limits.min_teams} to {min(limits.max_teams, len(nation_order))} teams")
    values: dict[str, float] = {}
    for name, label, low, high, whole in (
        ("rounds", "rounds", 1, limits.max_rounds, True),
        ("match_min", "match minutes", limits.min_match_min, limits.max_match_min, False),
        ("review_min", "review minutes", limits.min_review_min, limits.max_review_min, False),
        ("team_size", "team size", 1, limits.max_team_size, True),
    ):
        value = number_in(raw.get(name), label, low, high, whole=whole)
        if isinstance(value, PlanRefusal):
            return value
        values[name] = value
    # Mason (Dec 17): always the starter bot for a team with nobody in it or no bot for a round. The field is still
    # accepted (older forms send it) but ignored.
    empty_slots = "starter"
    next_round = str(raw.get("next_round") or "auto").strip().lower()
    if next_round not in NEXT_ROUND_CHOICES:
        return PlanRefusal("next round must be 'auto' (starts after the review) or 'manual' (the admin starts it)")
    game_speed = parse_game_speed(raw.get("game_speed", MAX_GAME_SPEED))
    if isinstance(game_speed, PlanRefusal):
        return game_speed
    return TournamentPlan(
        id=tournament_id, created_at=created_at, teams=teams, rounds=int(values["rounds"]),
        match_min=values["match_min"], review_min=values["review_min"], empty_slots=empty_slots,  # type: ignore[arg-type]
        team_size=int(values["team_size"]), name=tournament_name, next_round=next_round, game_speed=game_speed,
    )


def parse_game_speed(raw: Any) -> float | PlanRefusal:
    """1, 2, 4, 8, or 16 / 'max' (as fast as the engine holds). Pure."""
    if isinstance(raw, str) and raw.strip().lower() == "max":
        return MAX_GAME_SPEED
    try:
        speed = float(str(raw).strip().lower().rstrip("x"))
    except (TypeError, ValueError):
        speed = -1.0
    if speed not in GAME_SPEED_CHOICES:
        return PlanRefusal("game speed must be 1, 2, 4, 8 or max")
    return speed


def default_plan_fields(nation_order: Sequence[str], rounds: int, match_min: float, review_s: float,
                        empty_slots: str, team_size: int, next_round: str = "manual", game_speed: float = MAX_GAME_SPEED) -> dict[str, Any]:
    """The Create form's starting values: every nation, and the settings' times (workshop defaults; ARENA_* env for dev
    and stage). Nothing comes from an earlier tournament: a 3-team rehearsal must not make the next one 3 teams. Pure."""
    return {
        "name": "", "next_round": next_round if next_round in NEXT_ROUND_CHOICES else "manual",
        "game_speed": game_speed if game_speed in GAME_SPEED_CHOICES else MAX_GAME_SPEED,
        "teams": list(nation_order),
        "rounds": rounds, "match_min": match_min, "review_min": round(review_s / 60.0, 2),
        "empty_slots": empty_slots if empty_slots in EMPTY_SLOT_CHOICES else "starter", "team_size": team_size,
    }


# ---- the workflow (pure) ------------------------------------------------------------------------


@dataclass(frozen=True)
class WorkflowFacts:
    """What the step bar needs to know. `plan` is the current tournament's plan (None before any)."""

    stage: str
    plan: TournamentPlan | None
    people: int = 0
    teams_with_people: int = 0
    teams_prompted: int = 0
    teams_ready: int = 0


def current_step(facts: WorkflowFacts) -> str:
    """The step the organiser is on now (docs/TOURNAMENT.md, section 1)."""
    if facts.stage in ("match", "review"):
        return "rounds"
    plan = facts.plan
    if facts.stage == "finished":
        if plan is not None and plan.cleared_at:
            return "setup"
        if plan is not None and plan.archived_at:
            return "clear"
        return "finished"
    if plan is None or plan.started_at:
        return "setup"  # idle and nothing made yet (or an old plan already played)
    if facts.people == 0:
        return "doors"
    if facts.teams_prompted == 0:
        return "join"
    if facts.teams_ready < facts.teams_with_people:
        return "prompts"
    return "start"


def allowed_actions(facts: WorkflowFacts) -> tuple[str, ...]:
    """The tournament-maker buttons the stage allows (the round buttons are on the tournament card)."""
    if facts.stage in ("match", "review"):
        return ("archive",) if facts.plan is not None else ()
    has_fresh_plan = facts.plan is not None and not facts.plan.started_at and facts.stage != "finished"
    actions = ["new", "clear"]
    if has_fresh_plan:
        actions.append("start")
    if facts.stage == "finished":
        actions.append("archive")
    return tuple(actions)


def workflow_json(facts: WorkflowFacts) -> dict[str, Any]:
    current = current_step(facts)
    index = STEP_IDS.index(current)
    return {
        "current": current,
        "steps": [{"id": step_id, "label": label, "hint": hint, "state": "done" if i < index else "current" if i == index else "todo"}
                  for i, (step_id, label, hint) in enumerate(STEPS)],
        "actions": list(allowed_actions(facts)),
    }


def is_upload_for_plan(upload_time_iso: str, plan: TournamentPlan | None) -> bool:
    """Only uploads made after the tournament was set up play in it (not the last group's bots). Pure."""
    if plan is None:
        return True
    try:
        upload = datetime.fromisoformat(upload_time_iso.replace("Z", "+00:00"))
        made = datetime.fromisoformat(plan.created_at.replace("Z", "+00:00"))
    except ValueError:
        return True
    return upload >= made


# ---- SQLite edge --------------------------------------------------------------------------------


PLAN_COLUMNS = ("id, created_at, teams_json, rounds, match_min, review_min, empty_slots, team_size, "
                "started_at, finished_at, archived_at, cleared_at, name, hidden_at, next_round, game_speed")
MILESTONES = ("started_at", "finished_at", "archived_at", "cleared_at", "hidden_at")


def plan_from_row(row: sqlite3.Row) -> TournamentPlan:
    return TournamentPlan(
        id=row["id"], created_at=row["created_at"], teams=tuple(json.loads(row["teams_json"] or "[]")), rounds=int(row["rounds"]),
        match_min=float(row["match_min"]), review_min=float(row["review_min"]), empty_slots=row["empty_slots"],
        team_size=int(row["team_size"]), started_at=row["started_at"], finished_at=row["finished_at"],
        archived_at=row["archived_at"], cleared_at=row["cleared_at"], name=str(row["name"] or ""),
        hidden_at=row["hidden_at"], next_round=str(row["next_round"] or "auto"),
        game_speed=float(row["game_speed"] if row["game_speed"] is not None else MAX_GAME_SPEED),
    )


class PlanStore:
    """`tournament_plans` in the full database. Short connections, one writer lock."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.lock = threading.Lock()
        self.is_migrated = False
        # Counts writes that change what /tournaments lists (made, renamed, archived): the response cache keys on it,
        # so an archive shows at once even while a finished tournament's list is cached.
        self.revision = 0

    def connection(self) -> sqlite3.Connection:
        from arena.db import connect, migrate

        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        connection = connect(self.db_path)
        if not self.is_migrated:
            migrate(connection)
            self.is_migrated = True
        connection.row_factory = sqlite3.Row
        return connection

    def save(self, plan: TournamentPlan) -> TournamentPlan:
        with self.lock:
            connection = self.connection()
            try:
                connection.execute(
                    f"INSERT OR REPLACE INTO tournament_plans ({PLAN_COLUMNS}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (plan.id, plan.created_at, json.dumps(list(plan.teams)), plan.rounds, plan.match_min, plan.review_min,
                     plan.empty_slots, plan.team_size, plan.started_at, plan.finished_at, plan.archived_at, plan.cleared_at,
                     plan.name, plan.hidden_at, plan.next_round, plan.game_speed))
                if plan.name:  # the name wins over the history sink's placeholder (it inserts ON CONFLICT DO NOTHING)
                    connection.execute(
                        "INSERT INTO tournaments (id, name, created_at) VALUES (?, ?, ?) ON CONFLICT(id) DO UPDATE SET name = excluded.name",
                        (plan.id, plan.name, plan.created_at))
                connection.commit()
                self.revision += 1
            finally:
                connection.close()
        return plan

    def get(self, plan_id: str | None) -> TournamentPlan | None:
        if not plan_id:
            return None
        connection = self.connection()
        try:
            row = connection.execute(f"SELECT {PLAN_COLUMNS} FROM tournament_plans WHERE id = ?", (plan_id,)).fetchone()
        finally:
            connection.close()
        return plan_from_row(row) if row else None

    def latest(self) -> TournamentPlan | None:
        connection = self.connection()
        try:
            row = connection.execute(f"SELECT {PLAN_COLUMNS} FROM tournament_plans ORDER BY created_at DESC, id DESC LIMIT 1").fetchone()
        finally:
            connection.close()
        return plan_from_row(row) if row else None

    def is_known(self, connection: sqlite3.Connection, tournament_id: str) -> bool:
        """A plan, a tournaments row or a match of this tournament exists."""
        return any(connection.execute(query, (tournament_id,)).fetchone() for query in (
            "SELECT 1 FROM tournament_plans WHERE id = ?", "SELECT 1 FROM tournaments WHERE id = ?",
            "SELECT 1 FROM matches WHERE tournament_id = ? LIMIT 1"))

    def rename(self, tournament_id: str, name: str) -> bool:
        """The tournament's name, any time (Setup, running or finished): on its plan and its tournaments row.
        False when no plan, tournaments row or match knows this id."""
        with self.lock:
            connection = self.connection()
            try:
                if not self.is_known(connection, tournament_id):
                    return False
                connection.execute("UPDATE tournament_plans SET name = ? WHERE id = ?", (name, tournament_id))
                connection.execute(
                    "INSERT INTO tournaments (id, name, created_at) VALUES (?, ?, ?) ON CONFLICT(id) DO UPDATE SET name = excluded.name",
                    (tournament_id, name, utc_now_iso()))
                connection.commit()
                self.revision += 1
                return True
            finally:
                connection.close()

    def hide(self, tournament_id: str, when: str | None = None) -> bool:
        """Archive a finished tournament: it leaves /tournaments; nothing is deleted. A plan nobody finished counts as
        finished from now (so /join stops offering it). False when the id is unknown."""
        moment = when or utc_now_iso()
        with self.lock:
            connection = self.connection()
            try:
                if not self.is_known(connection, tournament_id):
                    return False
                connection.execute("UPDATE tournament_plans SET hidden_at = COALESCE(hidden_at, ?), finished_at = COALESCE(finished_at, ?) "
                                   "WHERE id = ?", (moment, moment, tournament_id))
                connection.execute(
                    "INSERT INTO tournaments (id, name, created_at, hidden_at) VALUES (?, '', ?, ?) "
                    "ON CONFLICT(id) DO UPDATE SET hidden_at = COALESCE(tournaments.hidden_at, excluded.hidden_at)",
                    (tournament_id, moment, moment))
                connection.commit()
                self.revision += 1
                return True
            finally:
                connection.close()

    def mark(self, plan_id: str | None, milestone: str, when: str | None = None) -> TournamentPlan | None:
        """Set one milestone (started_at, finished_at, archived_at, cleared_at) once; later calls keep the first time."""
        if milestone not in MILESTONES:
            raise ValueError(milestone)
        plan = self.get(plan_id)
        if plan is None or getattr(plan, milestone):
            return plan
        return self.save(replace(plan, **{milestone: when or utc_now_iso()}))
