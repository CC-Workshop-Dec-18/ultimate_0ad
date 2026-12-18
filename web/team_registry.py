"""Pre-named teams and the people on them: join, move, remove, team count, the empty-slot setting.

Mason, Dec 17: the teams ARE the nations (rome, athens, sparta, ...). The admin sets how many play
(the first N of TEAM_ORDER). A person joins on `/join` with their name and picks a team that still
has room, or "put me anywhere" (the team with the fewest people). Everyone on a team shares its key
`ccworkshop_<slug>_<PIN>`. A team with nobody on it is filled by the house bot.

- Pure rules first (`decide_person_join`, `team_with_room`, `parse_person_name`, ...): frozen
  dataclasses in, frozen dataclasses out, no I/O.
- `TeamRegistry` is the thin I/O edge: `workshop_people` and `workshop_teams` in the full database
  (migration 007) and a small JSON settings file next to it (team count, empty-slot mode).

Team identity for stats: one `workshop_teams` row per nation (name = nation, key_slug = slot = slug),
created when its first person joins. Its `members_json` mirrors the people on it, and its slot is set
while it has people (a team nobody is on holds no key and the house bot plays it).
"""

from __future__ import annotations

import json
import os
import random
import re
import sqlite3
import threading
import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from web.config import LINEAR_PROJECTS_HOME, linear_project_urls, slack_channel_ids

EmptySlotMode = Literal["starter", "sit_out"]
EMPTY_SLOT_MODES: tuple[str, ...] = ("starter", "sit_out")
DEFAULT_EMPTY_SLOT_MODE: EmptySlotMode = "starter"
SETTINGS_FILE_NAME = "workshop_settings.json"



@dataclass(frozen=True)
class TeamPolicy:
    """Length caps for what a team types on /join."""

    min_name_chars: int = 2
    max_name_chars: int = 32
    min_members: int = 1
    max_members: int = 8
    max_member_chars: int = 24


DEFAULT_TEAM_POLICY = TeamPolicy()


@dataclass(frozen=True)
class WorkshopTeam:
    """One team of people. `slot` is the nation it plays now (None when freed or removed)."""

    id: int
    name: str
    members: tuple[str, ...]
    key_slug: str
    slot: str | None
    created_at: str
    removed_at: str | None = None

    @property
    def holds_key(self) -> bool:
        return self.slot is not None and self.removed_at is None


@dataclass(frozen=True)
class Nation:
    """A slot a team can be assigned: `slug` (key + slot), display name, engine civ, colour."""

    slug: str
    name: str
    civ: str = ""
    color: str = "#888888"


# ---- pure rules -------------------------------------------------------------------

_NAME_ALLOWED = re.compile(r"^[\w][\w .,'!&+\-]*$", re.UNICODE)
# Names (Mason, Dec 18): anything people really type, emoji too, except a few characters that break markup or code.
_MEMBER_FORBIDDEN = re.compile(r"[<>`\\{}|]")
_EMAIL_LIKE = re.compile(r"\S+@\S+\.\S+")
_SPACES = re.compile(r"\s+")


def clean_text(text: Any) -> str:
    """NFKC (fullwidth and other compatibility forms become plain letters), no control or
    format characters (RTL override, zero-width), single spaces, trimmed."""
    if not isinstance(text, str):
        return ""
    normalized = unicodedata.normalize("NFKC", text)
    without_controls = "".join(character for character in normalized if unicodedata.category(character)[0] != "C")
    return _SPACES.sub(" ", without_controls).strip()


# Greek and Cyrillic letters that look like a Latin letter in either case, after casefold.
# Uniqueness compares these as the Latin letter, so `Νight Owls` (Greek Ν) cannot sit
# beside `Night Owls` on the scoreboard.
LATIN_LOOKALIKES: Mapping[str, str] = {
    # Cyrillic
    "а": "a", "в": "b", "е": "e", "ё": "e", "і": "i", "ї": "i", "ј": "j", "к": "k", "м": "m", "н": "h",
    "о": "o", "р": "p", "с": "c", "т": "t", "у": "y", "х": "x", "ѕ": "s", "һ": "h", "ԁ": "d", "ԛ": "q",
    "ԝ": "w", "ү": "y", "ӏ": "l",
    # Greek
    "α": "a", "β": "b", "ε": "e", "ζ": "z", "η": "h", "ι": "i", "κ": "k", "μ": "m", "ν": "n", "ο": "o",
    "ρ": "p", "τ": "t", "υ": "y", "χ": "x", "ϲ": "c",
}


def fold_team_name(name: str) -> str:
    """The form used for uniqueness: case, spacing, accents, compatibility forms and Greek or
    Cyrillic look-alike letters do not make a new name (`Red Team` == `red  team` == `Rеd Team`)."""
    decomposed = unicodedata.normalize("NFKD", clean_text(name).casefold())
    without_marks = "".join(character for character in decomposed if not unicodedata.combining(character))
    return "".join(LATIN_LOOKALIKES.get(character, character) for character in without_marks)


TEAM_ORDER: tuple[str, ...] = ("rome", "athens", "sparta", "gaul", "carthage", "persia", "maurya", "britain")
ANYWHERE = "anywhere"
PersonJoinOutcome = Literal["joined", "invalid", "unknown_team", "team_full", "name_taken", "all_full"]


@dataclass(frozen=True)
class Person:
    id: int
    name: str
    team: str
    joined_at: str
    moved_at: str | None = None
    removed_at: str | None = None
    tournament_id: str = ""


@dataclass(frozen=True)
class Tournament:
    """A tournament people can join: the tournament maker's plan (tournament_plans), or an older tournament
    from the history tables (`teams` empty, `team_size` None: the registry's settings apply)."""

    id: str
    created_at: str = ""
    teams: tuple[str, ...] = ()
    team_size: int | None = None
    rounds: int | None = None
    started_at: str | None = None
    finished_at: str | None = None

    @property
    def state(self) -> str:
        return "finished" if self.finished_at else "live" if self.started_at else "setup"

    @property
    def is_joinable(self) -> bool:
        return self.finished_at is None


def plan_teams(raw: Any, slot_order: Sequence[str]) -> tuple[str, ...]:
    """Pure: a plan's teams_json as nation slugs in slot order; () when unreadable."""
    try:
        wanted = set(json.loads(raw or "[]"))
    except (TypeError, ValueError):
        return ()
    return tuple(slug for slug in slot_order if slug in wanted)


def current_tournament(plans: Sequence[Tournament], older: Sequence[Tournament] = ()) -> Tournament | None:
    """Pure: the newest plan not finished, else the newest plan, else the newest older tournament, else None."""
    newest_first = sorted(plans, key=lambda t: (t.created_at, t.id), reverse=True)
    open_plans = [t for t in newest_first if t.is_joinable]
    if open_plans:
        return open_plans[0]
    if newest_first:
        return newest_first[0]
    older_first = sorted(older, key=lambda t: (t.created_at, t.id), reverse=True)
    return older_first[0] if older_first else None


def joinable_tournaments(plans: Sequence[Tournament], older: Sequence[Tournament] = ()) -> tuple[Tournament, ...]:
    """Pure: the plans not finished, newest first; with no plans at all, the current older tournament if any
    (a tournament set up before the tournament maker existed keeps working)."""
    open_plans = tuple(sorted((t for t in plans if t.is_joinable), key=lambda t: (t.created_at, t.id), reverse=True))
    if open_plans or plans:
        return open_plans
    current = current_tournament(plans, older)
    return (current,) if current is not None and current.is_joinable else ()


def close_superseded(older: Sequence[Tournament]) -> tuple[Tournament, ...]:
    """Pure: a history tournament with no end recorded counts as finished once a newer one exists (its row can
    stay 'running' when a tournament was never ended); only the newest may still be playing."""
    newest_first = sorted(older, key=lambda t: (t.created_at, t.id), reverse=True)
    closed = [newest_first[0]] if newest_first else []
    for newer, tournament in zip(newest_first, newest_first[1:]):
        closed.append(tournament if tournament.finished_at else replace(tournament, finished_at=newer.created_at or newer.id))
    return tuple(closed)


def in_tournament(people: Iterable["Person"], tournament_id: str) -> tuple["Person", ...]:
    return tuple(p for p in people if p.tournament_id == tournament_id)


@dataclass(frozen=True)
class PersonJoinDecision:
    outcome: PersonJoinOutcome
    name: str = ""
    team: str | None = None
    problems: tuple[str, ...] = ()

    @property
    def is_joined(self) -> bool:
        return self.outcome == "joined"


def playing_teams(team_count: int, order: Sequence[str] = TEAM_ORDER) -> tuple[str, ...]:
    """The first N teams of the fixed order (1..len(order))."""
    return tuple(order[: max(1, min(len(order), int(team_count)))])


def team_number(slug: str, order: Sequence[str] = TEAM_ORDER) -> int | None:
    """The count-off number of a team (Mason, Dec 18): people count off 1 to 8 and number N sits at table N.
    1 Rome, 2 Athens, … 8 Britain, the place in the fixed team order; None for a slug not in it. Pure."""
    wanted = str(slug or "").strip().lower()
    return order.index(wanted) + 1 if wanted in order else None


TEAM_SIZE_LIMIT = 20


def team_size_problem(size: Any, sizes: Mapping[str, int], limit: int = TEAM_SIZE_LIMIT) -> tuple[int | None, str | None]:
    """The new per-team size cap, or why not: a number 1..limit, not below a team's current headcount."""
    try:
        size_max = int(size)
    except (TypeError, ValueError):
        return None, f"team size must be a number 1..{limit}"
    if not 1 <= size_max <= limit:
        return None, f"team size must be 1..{limit}"
    over = sorted(slug for slug, count in sizes.items() if count > size_max)
    if over:
        return None, f"{', '.join(over)} already have more than {size_max} people; move someone first"
    return size_max, None


def team_sizes(people: Iterable[Person], teams: Sequence[str]) -> dict[str, int]:
    sizes = dict.fromkeys(teams, 0)
    for person in people:
        if person.removed_at is None and person.team in sizes:
            sizes[person.team] += 1
    return sizes


def team_with_room(sizes: Mapping[str, int], size_max: int,
                   pick: Callable[[Sequence[str]], str] | None = None) -> str | None:
    """'Put me anywhere' (how /setup places everyone, Mason, Dec 18): one of the teams with the fewest people,
    picked at random so the teams stay balanced and nobody can steer who lands where; None when every team is
    full. Pure given `pick`; without one, random.choice, looked up at call time so a test can replace it."""
    open_teams = [team for team, size in sizes.items() if size < size_max]
    if not open_teams:
        return None
    fewest = min(sizes[team] for team in open_teams)
    return (pick or random.choice)([team for team in open_teams if sizes[team] == fewest])


def parse_person_name(raw: Any, policy: TeamPolicy = DEFAULT_TEAM_POLICY) -> tuple[str, tuple[str, ...]]:
    """A first name or handle: trimmed, 1-24 characters, not blank, control and format characters dropped
    (clean_text), emoji fine; no email, none of < > ` \\ { } |, and at least one letter, digit or emoji."""
    name = clean_text(raw)
    if not name:
        return "", ("your name is required",)
    if _EMAIL_LIKE.search(name):
        return name, ("no email addresses, a first name or handle is enough",)
    if len(name) > policy.max_member_chars:
        return name, (f"names are at most {policy.max_member_chars} characters",)
    if _MEMBER_FORBIDDEN.search(name):
        return name, ("names can't contain < > ` \\ { } or |",)
    if not any(unicodedata.category(character)[0] in "LN" or unicodedata.category(character) == "So" for character in name):
        return name, ("use at least one letter, digit or emoji",)
    return name, ()


def is_person_name_taken(name: str, people: Iterable[Person], except_person_id: int | None = None) -> bool:
    folded = fold_team_name(name)
    return any(fold_team_name(p.name) == folded and p.removed_at is None and p.id != except_person_id for p in people)


NameCheckOutcome = Literal["ok", "invalid", "name_taken"]
INITIAL_LETTERS = "ABCDEFGHJKLMNPRSTW"


@dataclass(frozen=True)
class NameCheck:
    """Step 1 of /join: is this name usable before the person picks a team?"""

    outcome: NameCheckOutcome
    name: str = ""
    team: str | None = None
    problems: tuple[str, ...] = ()
    suggestion: str = ""

    @property
    def is_ok(self) -> bool:
        return self.outcome == "ok"


def initial_suggestion(name: str, people: Iterable[Person], policy: TeamPolicy = DEFAULT_TEAM_POLICY) -> str:
    """Pure: an example of the name with a last initial added ('Ana B.') that nobody has taken and that fits."""
    people = tuple(people)
    for letter in INITIAL_LETTERS:
        candidate = f"{name} {letter}."
        if len(candidate) <= policy.max_member_chars and not is_person_name_taken(candidate, people):
            return candidate
    return ""


def check_person_name(raw_name: Any, people: Sequence[Person], policy: TeamPolicy = DEFAULT_TEAM_POLICY) -> NameCheck:
    """Pure: the same name rules as joining (format, then not already on a team), without choosing a team."""
    name, problems = parse_person_name(raw_name, policy)
    if problems:
        return NameCheck("invalid", name, problems=problems)
    holder = next((p for p in people if p.removed_at is None and fold_team_name(p.name) == fold_team_name(name)), None)
    if holder is not None:
        suggestion = initial_suggestion(name, people, policy)
        hint = f"Add your last initial, like {suggestion}" if suggestion else "Add your last initial"
        return NameCheck("name_taken", name, team=holder.team, suggestion=suggestion,
                         problems=(f"Someone called {holder.name} is already on {holder.team.title()}. {hint}",))
    return NameCheck("ok", name)


def decide_person_join(
    raw_name: Any, raw_team: Any, people: Sequence[Person], teams: Sequence[str], size_max: int,
    policy: TeamPolicy = DEFAULT_TEAM_POLICY,
) -> PersonJoinDecision:
    """Validate the name, refuse a name already on a team, then place the person on the chosen team
    (refused when full) or, for 'anywhere' (or no choice), on the team with the fewest people."""
    name, problems = parse_person_name(raw_name, policy)
    if problems:
        return PersonJoinDecision("invalid", name, problems=problems)
    choice = clean_text(raw_team).lower() or ANYWHERE
    if choice != ANYWHERE and choice not in teams:
        return PersonJoinDecision("unknown_team", name, problems=(f"pick one of: {', '.join(teams)}, or anywhere",))
    if is_person_name_taken(name, people):
        checked = check_person_name(name, people, policy)
        return PersonJoinDecision("name_taken", name, team=checked.team, problems=checked.problems)
    sizes = team_sizes(people, teams)
    if choice == ANYWHERE:
        team = team_with_room(sizes, size_max)
        if team is None:
            return PersonJoinDecision("all_full", name, problems=(f"every team is full ({size_max} people each); ask the organiser",))
        return PersonJoinDecision("joined", name, team=team)
    if sizes[choice] >= size_max:
        return PersonJoinDecision("team_full", name, team=choice, problems=(f"{choice} is full ({size_max} people); pick another team or anywhere",))
    return PersonJoinDecision("joined", name, team=choice)


SLACK_WORKSPACE_URL = os.environ.get("ARENA_SLACK_URL", "https://ccworkshopdec18.slack.com").rstrip("/")
LINEAR_PROJECT_URLS = linear_project_urls()
SLACK_CHANNEL_IDS = slack_channel_ids()


def team_links(slug: str, nation_name: str, linear_format: str,
               slack_url: str = SLACK_WORKSPACE_URL, linear_urls: Mapping[str, str] = LINEAR_PROJECT_URLS,
               channel_ids: Mapping[str, str] = SLACK_CHANNEL_IDS) -> dict[str, str]:
    """Where a team works together: Slack channel `#team-<slug>` and Linear project `<Nation>`, with links.
    Slack's app_redirect opens a channel by name; `slack_channel_url`, <workspace>/archives/<channel id>, opens it
    straight away, in the app or on the web (no workspace id needed). Pure."""
    channel_id = channel_ids.get(slug, "")
    return {"slack_channel": f"#team-{slug}", "slack_url": f"{slack_url}/app_redirect?channel=team-{slug}",
            "slack_channel_url": f"{slack_url}/archives/{channel_id}" if channel_id else f"{slack_url}/app_redirect?channel=team-{slug}",
            "linear_project": linear_format.format(name=nation_name, slug=slug), "linear_url": linear_urls.get(slug, LINEAR_PROJECTS_HOME)}


def person_from_row(row: Mapping[str, Any]) -> Person:
    keys = row.keys() if hasattr(row, "keys") else row
    return Person(id=int(row["id"]), name=str(row["name"]), team=str(row["team_slug"]), joined_at=str(row["joined_at"]),
                  moved_at=row["moved_at"], removed_at=row["removed_at"],
                  tournament_id=str(row["tournament_id"] or "") if "tournament_id" in keys else "")


def person_to_json(person: Person) -> dict[str, Any]:
    return {"id": person.id, "name": person.name, "team": person.team, "joined_at": person.joined_at,
            "moved_at": person.moved_at, "removed": person.removed_at is not None, "tournament_id": person.tournament_id}


def parse_empty_slot_mode(value: Any) -> EmptySlotMode | None:
    text = str(value or "").strip().lower().replace("-", "_")
    return text if text in EMPTY_SLOT_MODES else None  # type: ignore[return-value]


def empty_slot_mode_from_settings(stored: Mapping[str, Any]) -> EmptySlotMode:
    """The stored admin choice, or the default (`starter`: the house bot fills so matches are 8)."""
    return parse_empty_slot_mode(stored.get("empty_slot_mode")) or DEFAULT_EMPTY_SLOT_MODE


def team_from_row(row: Mapping[str, Any]) -> WorkshopTeam:
    try:
        members = json.loads(row["members_json"] or "[]")
    except (TypeError, json.JSONDecodeError):
        members = []
    return WorkshopTeam(
        id=int(row["id"]),
        name=str(row["name"]),
        members=tuple(str(member) for member in members if isinstance(member, str)),
        key_slug=str(row["key_slug"]),
        slot=row["slot"],
        created_at=str(row["created_at"]),
        removed_at=row["removed_at"],
    )


def team_to_public_json(team: WorkshopTeam, nations: Mapping[str, Nation]) -> dict[str, Any]:
    """What anyone may see about a team: name, members, nation. Never its key."""
    nation = nations.get(team.slot or "")
    return {
        "id": team.id,
        "name": team.name,
        "members": list(team.members),
        "slot": team.slot,
        "nation": nation.name if nation else None,
        "civ": nation.civ if nation else None,
        "color": nation.color if nation else None,
        "created_at": team.created_at,
        "removed": team.removed_at is not None,
    }


def join_prompt(rules_text: str, team: str, arena_url: str, name: str = "") -> str:
    """The copy-paste Claude Code prompt from the participant rules, with the team, name and URL filled in."""
    match = re.search(r"## Tell Claude Code:.*?```text\n(.*?)```", rules_text, re.S)
    block = match.group(1) if match else (
        "We are playing the Arena bot game. Our team is {{TEAM}}; I am {{NAME}}.\n"
        "Read the rules: curl -sS {{ARENA_URL}}/bot/AGENTS.md\n"
    )
    filled = {"{{TEAM}}": team, "{{NAME}}": name or "me", "{{ARENA_URL}}": arena_url.rstrip("/"), "PASTE-YOUR-TEAM-KEY": team}
    for placeholder, value in filled.items():
        block = block.replace(placeholder, value)
    return block.strip() + "\n"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---- I/O edge -----------------------------------------------------------------------


class RegistryError(Exception):
    """An admin or team action that cannot be applied (unknown team, slot taken, ...)."""

    def __init__(self, message: str, http_status: int = 400) -> None:
        super().__init__(message)
        self.http_status = http_status


@dataclass
class TeamRegistry:
    """Reads and writes `workshop_teams` in the full database. Short connections, one writer lock.

    `slot_teams()` and `empty_slot_mode()` take no arguments so `web.round_director` can call them
    when it pins a round.
    """

    db_path: Path
    nations: tuple[Nation, ...]
    settings_path: Path | None = None
    default_team_count: int = 8
    team_size_max: int = 5
    policy: TeamPolicy = DEFAULT_TEAM_POLICY
    _lock: threading.RLock = field(default_factory=threading.RLock, repr=False)

    def __post_init__(self) -> None:
        self.db_path = Path(self.db_path)
        if self.settings_path is None:
            self.settings_path = self.db_path.parent / SETTINGS_FILE_NAME

    @property
    def slot_order(self) -> tuple[str, ...]:
        return tuple(nation.slug for nation in self.nations)

    @property
    def nations_by_slug(self) -> dict[str, Nation]:
        return {nation.slug: nation for nation in self.nations}

    # -- connections

    def _read_connection(self) -> sqlite3.Connection | None:
        """Read-only use: no file or no table yet (before migration 005) means no teams."""
        if not self.db_path.is_file():
            return None
        connection = sqlite3.connect(str(self.db_path), timeout=5.0)
        connection.row_factory = sqlite3.Row
        has_table = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'workshop_teams'"
        ).fetchone()
        if not has_table:
            connection.close()
            return None
        return connection

    def _write_connection(self) -> sqlite3.Connection:
        from arena.db import connect, migrate

        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        connection = connect(self.db_path)
        migrate(connection)
        return connection

    # -- reads

    def all_teams(self, include_removed: bool = True) -> tuple[WorkshopTeam, ...]:
        connection = self._read_connection()
        if connection is None:
            return ()
        try:
            rows = connection.execute("SELECT * FROM workshop_teams ORDER BY id").fetchall()
        finally:
            connection.close()
        teams = tuple(team_from_row(row) for row in rows)
        return teams if include_removed else tuple(team for team in teams if team.removed_at is None)

    def team(self, team_id: int) -> WorkshopTeam | None:
        return next((team for team in self.all_teams() if team.id == team_id), None)

    def team_for_slot(self, slot: str) -> WorkshopTeam | None:
        return self.slot_teams().get(slot)

    def slot_teams(self) -> dict[str, WorkshopTeam]:
        """slot -> the team holding its key now."""
        return {team.slot: team for team in self.all_teams() if team.holds_key and team.slot}

    def empty_teams(self) -> tuple[str, ...]:
        """Playing teams nobody is on (the house bot plays them)."""
        return tuple(team for team, size in self.sizes().items() if size == 0)

    # -- tournaments (the tournament maker's plans; older ones from the history tables)

    def _tournament_rows(self) -> tuple[tuple[Tournament, ...], tuple[Tournament, ...]]:
        connection = self._read_connection()
        if connection is None:
            return (), ()
        try:
            tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            plan_rows = connection.execute(
                "SELECT id, created_at, teams_json, team_size, rounds, started_at, finished_at FROM tournament_plans").fetchall() \
                if "tournament_plans" in tables else []
            older_rows = connection.execute("SELECT id, created_at, started_at, ended_at, status FROM tournaments").fetchall() \
                if "tournaments" in tables else []
        finally:
            connection.close()
        plans = tuple(Tournament(str(row["id"]), str(row["created_at"] or ""), plan_teams(row["teams_json"], self.slot_order),
                                 int(row["team_size"]) if row["team_size"] else None, row["rounds"], row["started_at"], row["finished_at"])
                      for row in plan_rows)
        older = tuple(Tournament(str(row["id"]), str(row["created_at"] or ""), started_at=row["started_at"],
                                 finished_at=row["ended_at"] or (row["created_at"] if row["status"] == "ended" else None))
                      for row in older_rows)
        return plans, close_superseded(older)

    def tournaments(self) -> tuple[Tournament, ...]:
        plans, older = self._tournament_rows()
        return plans or older

    def tournament(self, tournament_id: str | None = None) -> Tournament | None:
        plans, older = self._tournament_rows()
        if tournament_id is None:
            return current_tournament(plans, older)
        return next((t for t in (*plans, *older) if t.id == tournament_id), None)

    def joinable_tournaments(self) -> tuple[Tournament, ...]:
        return joinable_tournaments(*self._tournament_rows())

    def current_tournament_id(self) -> str:
        current = self.tournament(None)
        return current.id if current is not None else ""

    def _tournament_id(self, tournament_id: str | None) -> str:
        return self.current_tournament_id() if tournament_id is None else tournament_id

    # -- settings file

    def read_settings(self) -> dict[str, Any]:
        try:
            loaded = json.loads(Path(self.settings_path).read_text())
        except (OSError, json.JSONDecodeError, TypeError):
            return {}
        return loaded if isinstance(loaded, dict) else {}

    def empty_slot_mode(self) -> EmptySlotMode:
        return empty_slot_mode_from_settings(self.read_settings())

    def set_empty_slot_mode(self, value: Any) -> EmptySlotMode:
        mode = parse_empty_slot_mode(value)
        if mode is None:
            raise RegistryError(f"mode must be one of {', '.join(EMPTY_SLOT_MODES)}")
        with self._lock:
            stored = {**self.read_settings(), "empty_slot_mode": mode}
            path = Path(self.settings_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary_path = path.with_name(path.name + ".tmp")
            temporary_path.write_text(json.dumps(stored, indent=2) + "\n")
            temporary_path.replace(path)
        return mode

    # -- people and teams

    def chosen_teams(self) -> tuple[str, ...] | None:
        """The nations the tournament maker picked (any 2..8, in slot order), or None: the first N play."""
        stored = self.read_settings().get("teams")
        if not isinstance(stored, list):
            return None
        chosen = tuple(slug for slug in self.slot_order if slug in set(stored))
        return chosen or None

    def team_count(self) -> int:
        chosen = self.chosen_teams()
        if chosen is not None:
            return len(chosen)
        stored = self.read_settings().get("team_count")
        try:
            return max(1, min(len(self.nations), int(stored if stored is not None else self.default_team_count)))
        except (TypeError, ValueError):
            return self.default_team_count

    def playing_teams(self, tournament_id: str | None = None) -> tuple[str, ...]:
        """The nations that play: the tournament's plan if it has one, else the admin's choice or the first N."""
        plan = self.tournament(tournament_id) if tournament_id is not None else self.tournament(None)
        if plan is not None and plan.teams:
            return plan.teams
        return self.chosen_teams() or playing_teams(self.team_count(), self.slot_order)

    def set_playing_teams(self, slugs: Any) -> tuple[str, ...]:
        """The tournament maker: exactly these nations play. Refused (409) while people are on a team left out."""
        wanted = {str(slug).strip().lower() for slug in (slugs or ())}
        chosen = tuple(slug for slug in self.slot_order if slug in wanted)
        if len(chosen) != len(wanted) or not chosen:
            raise RegistryError("teams must be nations of this arena")
        stranded = [p for p in self.people() if p.team not in chosen]
        if stranded:
            teams = ", ".join(sorted({p.team for p in stranded}))
            raise RegistryError(f"{len(stranded)} people are on {teams}, which would not play; clear the teams or move them first", 409)
        with self._lock:
            stored = {**self.read_settings(), "teams": list(chosen), "team_count": len(chosen)}
            self._write_settings(stored)
        return chosen

    def clear_people(self, tournament_id: str | None = None) -> int:
        """Clear one tournament's teams (default: the current one): its people leave. Clearing the current
        tournament also retires each nation's team row, so the next people on Rome make a new team (their
        stats never mix with this group's). Rows stay."""
        now = utc_now_iso()
        current = self.current_tournament_id()
        wanted = current if tournament_id is None else tournament_id

        def change(connection: sqlite3.Connection, people: tuple[Person, ...]) -> int:
            connection.execute("UPDATE workshop_people SET removed_at = ? WHERE removed_at IS NULL AND tournament_id = ?", (now, wanted))
            if wanted == current:
                connection.execute("UPDATE workshop_teams SET slot = NULL, removed_at = ? WHERE removed_at IS NULL", (now,))
            return len(in_tournament(people, wanted))

        return self._write_people(change)

    def size_max(self, tournament_id: str | None = None) -> int:
        """People per team: the tournament's plan, else the admin's setting, else ARENA_TEAM_SIZE_MAX (``team_size_max``)."""
        plan = self.tournament(tournament_id)
        if plan is not None and plan.team_size:
            return plan.team_size
        stored = self.read_settings().get("team_size_max")
        try:
            return max(1, int(stored)) if stored is not None else self.team_size_max
        except (TypeError, ValueError):
            return self.team_size_max

    def set_team_size_max(self, value: Any) -> int:
        """Admin: raise (or lower) the cap. Lowering below a team's headcount is refused (409)."""
        with self._lock:
            size_max, problem = team_size_problem(value, team_sizes(self.people(), self.playing_teams()))
            if problem is not None or size_max is None:
                raise RegistryError(problem or "bad team size", 409 if problem and "already have" in problem else 400)
            self.write_setting("team_size_max", size_max)
            return size_max

    def people(self, include_removed: bool = False, tournament_id: str | None = None) -> tuple[Person, ...]:
        """The people of one tournament (default: the current one)."""
        wanted = self._tournament_id(tournament_id)
        return in_tournament(self.everyone(include_removed), wanted)

    def members_by_slot(self, tournament_id: str | None = None) -> dict[str, list[str]]:
        """slug -> the names on that team in this tournament (default: the current one), in join order."""
        people = self.people(tournament_id=tournament_id)
        return {slug: [p.name for p in people if p.team == slug] for slug in self.playing_teams(tournament_id)}

    def everyone(self, include_removed: bool = False) -> tuple[Person, ...]:
        connection = self._read_connection()
        if connection is None:
            return ()
        try:
            has_people = connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'workshop_people'").fetchone()
            rows = connection.execute("SELECT * FROM workshop_people ORDER BY id").fetchall() if has_people else []
        finally:
            connection.close()
        if rows and "tournament_id" not in rows[0].keys():
            # A database from before migration 011: migrate once (every person gets the current tournament), then
            # read again, so nobody drops off their team in the meantime.
            self._write_connection().close()
            return self.everyone(include_removed)
        people = tuple(person_from_row(row) for row in rows)
        return people if include_removed else tuple(p for p in people if p.removed_at is None)

    def sizes(self, tournament_id: str | None = None) -> dict[str, int]:
        return team_sizes(self.people(tournament_id=tournament_id), self.playing_teams(tournament_id))

    def write_setting(self, name: str, value: Any) -> None:
        with self._lock:
            self._write_settings({**self.read_settings(), name: value})

    def _write_settings(self, stored: Mapping[str, Any]) -> None:
        with self._lock:
            path = Path(self.settings_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary_path = path.with_name(path.name + ".tmp")
            temporary_path.write_text(json.dumps(stored, indent=2) + "\n")
            temporary_path.replace(path)

    def set_team_count(self, value: Any) -> int:
        try:
            count = int(value)
        except (TypeError, ValueError):
            raise RegistryError(f"team count must be a number 1..{len(self.nations)}") from None
        if not 1 <= count <= len(self.nations):
            raise RegistryError(f"team count must be 1..{len(self.nations)}")
        on_dropped = [p for p in self.people() if p.team not in playing_teams(count, self.slot_order)]
        if on_dropped:
            raise RegistryError(f"{len(on_dropped)} people are on teams beyond the first {count}; move or remove them first", 409)
        self._write_settings({**self.read_settings(), "team_count": count, "teams": None})  # the first N again
        return count

    def sync_team(self, connection: sqlite3.Connection, slug: str, tournament_id: str | None = None) -> None:
        """Mirror the people on `slug` in the current tournament into its workshop_teams row (created at the first
        person). Joins to another tournament (one set up while this one finishes) leave the rows alone."""
        current = self.current_tournament_id()
        if tournament_id is not None and tournament_id != current:
            return
        names = [row[0] for row in connection.execute(
            "SELECT name FROM workshop_people WHERE team_slug = ? AND tournament_id = ? AND removed_at IS NULL ORDER BY id", (slug, current))]
        # Not a retired row: after 'Clear teams' the next group's Rome is a new team with its own stats.
        row = connection.execute("SELECT id FROM workshop_teams WHERE key_slug = ? AND name_folded = ? AND removed_at IS NULL "
                                 "ORDER BY id DESC LIMIT 1",
                                 (slug, fold_team_name(self.nations_by_slug[slug].name))).fetchone()
        if row is None:
            if not names:
                return
            nation = self.nations_by_slug[slug]
            connection.execute(
                "INSERT INTO workshop_teams (name, name_folded, members_json, key_slug, slot, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (nation.name, fold_team_name(nation.name), json.dumps(names), slug, slug, utc_now_iso()))
            return
        connection.execute("UPDATE workshop_teams SET members_json = ?, slot = ?, removed_at = NULL WHERE id = ?",
                           (json.dumps(names), slug if names else None, row[0]))

    def _write_people(self, change: Callable[[sqlite3.Connection, tuple[Person, ...]], Any]) -> Any:
        with self._lock:
            connection = self._write_connection()
            try:
                connection.execute("BEGIN IMMEDIATE")
                people = tuple(person_from_row(row) for row in connection.execute("SELECT * FROM workshop_people WHERE removed_at IS NULL"))
                result = change(connection, people)
                connection.execute("COMMIT")
                return result
            except sqlite3.IntegrityError as conflict:
                connection.execute("ROLLBACK")
                raise RegistryError(f"conflict: {conflict}; try again", 409) from conflict
            except Exception:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
            finally:
                connection.close()

    def join_person(self, raw_name: Any, raw_team: Any, tournament_id: str | None = None) -> tuple[PersonJoinDecision, Person | None]:
        """Decide and insert under one write lock (and BEGIN IMMEDIATE across processes). The name must be free in
        that tournament (default: the current one); the same name may join another tournament."""
        wanted = self._tournament_id(tournament_id)
        teams, size_max = self.playing_teams(wanted), self.size_max(wanted)

        def change(connection: sqlite3.Connection, people: tuple[Person, ...]):
            decision = decide_person_join(raw_name, raw_team, in_tournament(people, wanted), teams, size_max, self.policy)
            if not decision.is_joined or decision.team is None:
                return decision, None
            cursor = connection.execute(
                "INSERT INTO workshop_people (name, name_folded, team_slug, joined_at, tournament_id) VALUES (?, ?, ?, ?, ?)",
                (decision.name, fold_team_name(decision.name), decision.team, utc_now_iso(), wanted))
            self.sync_team(connection, decision.team, wanted)
            row = connection.execute("SELECT * FROM workshop_people WHERE id = ?", (cursor.lastrowid,)).fetchone()
            return decision, person_from_row(row)

        return self._write_people(change)

    def move_person(self, person_id: int, raw_team: Any) -> Person:
        """Admin: move a person to another playing team (allowed past the size limit: the admin decides)."""
        team = clean_text(raw_team).lower()
        if team not in self.playing_teams():
            raise RegistryError(f"team must be one of {', '.join(self.playing_teams())}")

        def change(connection: sqlite3.Connection, people: tuple[Person, ...]) -> Person:
            person = next((p for p in people if p.id == person_id), None)
            if person is None:
                raise RegistryError(f"no person with id {person_id}", 404)
            connection.execute("UPDATE workshop_people SET team_slug = ?, moved_at = ? WHERE id = ?", (team, utc_now_iso(), person_id))
            self.sync_team(connection, person.team, person.tournament_id)
            self.sync_team(connection, team, person.tournament_id)
            return person_from_row(connection.execute("SELECT * FROM workshop_people WHERE id = ?", (person_id,)).fetchone())

        return self._write_people(change)

    def rename_person(self, person_id: int, raw_name: Any) -> Person:
        """Admin: fix a person's name (same rules as joining; free in their tournament). Their team stays."""
        def change(connection: sqlite3.Connection, people: tuple[Person, ...]) -> Person:
            person = next((p for p in people if p.id == person_id), None)
            if person is None:
                raise RegistryError(f"no person with id {person_id}", 404)
            name, problems = parse_person_name(raw_name, self.policy)
            if problems:
                raise RegistryError(problems[0], 400)
            if is_person_name_taken(name, in_tournament(people, person.tournament_id), except_person_id=person_id):
                raise RegistryError(f"someone called {name} is already in this tournament", 409)
            connection.execute("UPDATE workshop_people SET name = ?, name_folded = ? WHERE id = ?", (name, fold_team_name(name), person_id))
            self.sync_team(connection, person.team, person.tournament_id)
            return person_from_row(connection.execute("SELECT * FROM workshop_people WHERE id = ?", (person_id,)).fetchone())

        return self._write_people(change)

    def remove_person(self, person_id: int) -> Person:
        """Admin: take a person off their team. The row stays (removed_at)."""
        def change(connection: sqlite3.Connection, people: tuple[Person, ...]) -> Person:
            person = next((p for p in people if p.id == person_id), None)
            if person is None:
                raise RegistryError(f"no person with id {person_id}", 404)
            connection.execute("UPDATE workshop_people SET removed_at = ? WHERE id = ?", (utc_now_iso(), person_id))
            self.sync_team(connection, person.team, person.tournament_id)
            return person_from_row(connection.execute("SELECT * FROM workshop_people WHERE id = ?", (person_id,)).fetchone())

        return self._write_people(change)
