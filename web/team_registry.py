"""Teams of people: join, nation assignment, members, admin actions, the empty-slot setting.

Mason's rule: stats follow the **team of people**, not the nation. A group joins on `/join`
with a team name and its members; the game assigns it a free nation slot (rome, athens, ...)
at random, and the team holds the key `ccworkshop_<slot>` while it plays that slot.

- Pure rules first (`validate_team_name`, `parse_members`, `decide_join`, `choose_free_slot`,
  `parse_empty_slot_mode`, ...): frozen dataclasses in, frozen dataclasses out, no I/O.
- `TeamRegistry` is the thin I/O edge: it reads and writes `workshop_teams` in the full
  database (`Settings.history_db`, migration 005) and keeps the empty-slot setting in a small
  JSON file next to that database (`<dir of ARENA_DB>/workshop_settings.json`).

The web is the only writer of `workshop_teams`. Free a slot = `slot` NULL (the team keeps its
id and history but no longer holds a key); remove = `removed_at` set and `slot` NULL.
"""

from __future__ import annotations

import json
import random
import re
import sqlite3
import threading
import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

EmptySlotMode = Literal["starter", "sit_out"]
EMPTY_SLOT_MODES: tuple[str, ...] = ("starter", "sit_out")
DEFAULT_EMPTY_SLOT_MODE: EmptySlotMode = "starter"
SETTINGS_FILE_NAME = "workshop_settings.json"

JoinOutcome = Literal["joined", "invalid", "name_taken", "arena_full"]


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


@dataclass(frozen=True)
class JoinDecision:
    """What `decide_join` concluded. `joined` carries the clean name, members and slot."""

    outcome: JoinOutcome
    name: str = ""
    members: tuple[str, ...] = ()
    slot: str | None = None
    problems: tuple[str, ...] = ()

    @property
    def is_joined(self) -> bool:
        return self.outcome == "joined"


@dataclass(frozen=True)
class MembersCheck:
    members: tuple[str, ...]
    problems: tuple[str, ...]

    @property
    def is_ok(self) -> bool:
        return not self.problems


# ---- pure rules -------------------------------------------------------------------

_NAME_ALLOWED = re.compile(r"^[\w][\w .,'!&+\-]*$", re.UNICODE)
_MEMBER_ALLOWED = re.compile(r"^@?[\w][\w .'\-]*$", re.UNICODE)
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


def validate_team_name(name: Any, policy: TeamPolicy = DEFAULT_TEAM_POLICY) -> tuple[str, tuple[str, ...]]:
    """`(clean name, problems)`. Letters, digits, spaces and `. , ' ! & + -`; length capped."""
    clean_name = clean_text(name)
    if not clean_name:
        return "", ("team name is required",)
    problems: list[str] = []
    if len(clean_name) < policy.min_name_chars:
        problems.append(f"team name must be at least {policy.min_name_chars} characters")
    if len(clean_name) > policy.max_name_chars:
        problems.append(f"team name must be at most {policy.max_name_chars} characters")
    if not _NAME_ALLOWED.match(clean_name):
        problems.append("team name may use letters, digits, spaces and . , ' ! & + - only")
    return clean_name, tuple(problems)


def split_members(raw: Any) -> list[str]:
    """A list of names, or one string separated by commas or new lines."""
    if isinstance(raw, str):
        return [part for part in re.split(r"[,\n;]", raw)]
    if isinstance(raw, (list, tuple)):
        return [part if isinstance(part, str) else "" for part in raw]
    return []


def parse_members(raw: Any, policy: TeamPolicy = DEFAULT_TEAM_POLICY) -> MembersCheck:
    """First names or handles: cleaned, de-duplicated (case-insensitive), capped. No emails."""
    members: list[str] = []
    seen: set[str] = set()
    problems: list[str] = []
    for part in split_members(raw):
        member = clean_text(part)
        if not member:
            continue
        if _EMAIL_LIKE.search(member):
            problems.append(f"{member!r}: no email addresses, a first name or handle is enough")
            continue
        if len(member) > policy.max_member_chars:
            problems.append(f"{member[:policy.max_member_chars]}…: names are at most {policy.max_member_chars} characters")
            continue
        if not _MEMBER_ALLOWED.match(member):
            problems.append(f"{member!r}: use letters, digits, spaces and . ' - only (a leading @ is fine)")
            continue
        if member.casefold() in seen:
            continue
        seen.add(member.casefold())
        members.append(member)
    if len(members) < policy.min_members and not problems:
        problems.append(f"list at least {policy.min_members} member")
    if len(members) > policy.max_members:
        problems.append(f"at most {policy.max_members} members per team")
    return MembersCheck(tuple(members), tuple(problems))


def free_slots(slot_order: Sequence[str], teams: Iterable[WorkshopTeam]) -> tuple[str, ...]:
    """Slots with no team holding them, in roster order."""
    taken = {team.slot for team in teams if team.holds_key}
    return tuple(slot for slot in slot_order if slot not in taken)


def choose_free_slot(available: Sequence[str], pick: Callable[[Sequence[str]], str]) -> str | None:
    """A random free slot (`pick` is `random.choice` in production, fixed in tests)."""
    return pick(available) if available else None


def is_name_taken(name: str, teams: Iterable[WorkshopTeam], except_team_id: int | None = None) -> bool:
    folded = fold_team_name(name)
    return any(
        fold_team_name(team.name) == folded and team.removed_at is None and team.id != except_team_id
        for team in teams
    )


def decide_join(
    raw_name: Any,
    raw_members: Any,
    teams: Sequence[WorkshopTeam],
    slot_order: Sequence[str],
    pick: Callable[[Sequence[str]], str],
    policy: TeamPolicy = DEFAULT_TEAM_POLICY,
) -> JoinDecision:
    """Validate, then refuse a taken name, then refuse when full, else assign a random free slot."""
    name, name_problems = validate_team_name(raw_name, policy)
    members_check = parse_members(raw_members, policy)
    problems = name_problems + members_check.problems
    if problems:
        return JoinDecision("invalid", name, members_check.members, problems=problems)
    if is_name_taken(name, teams):
        return JoinDecision("name_taken", name, members_check.members, problems=(f"the team name {name!r} is taken; pick another",))
    slot = choose_free_slot(free_slots(slot_order, teams), pick)
    if slot is None:
        return JoinDecision("arena_full", name, members_check.members, problems=("the arena is full: all nations are taken; join an existing team",))
    return JoinDecision("joined", name, members_check.members, slot=slot)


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


def join_prompt(rules_text: str, key: str, arena_url: str) -> str:
    """The copy-paste Claude Code prompt from the participant rules, with the key filled in."""
    match = re.search(r"## Tell Claude Code:.*?```text\n(.*?)```", rules_text, re.S)
    block = match.group(1) if match else (
        "We are playing the Arena bot game. Our team key is PASTE-YOUR-TEAM-KEY.\n"
        "Read the rules: curl -sS {{ARENA_URL}}/bot/AGENTS.md\n"
    )
    return block.replace("PASTE-YOUR-TEAM-KEY", key).replace("{{ARENA_URL}}", arena_url.rstrip("/")).strip() + "\n"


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
    pick: Callable[[Sequence[str]], str] = random.choice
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

    def free_slots(self) -> tuple[str, ...]:
        return free_slots(self.slot_order, self.all_teams())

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

    # -- writes

    def join(self, raw_name: Any, raw_members: Any) -> tuple[JoinDecision, WorkshopTeam | None]:
        """Decide and insert under one write lock (and BEGIN IMMEDIATE across processes)."""
        with self._lock:
            connection = self._write_connection()
            try:
                connection.execute("BEGIN IMMEDIATE")
                teams = tuple(team_from_row(row) for row in connection.execute("SELECT * FROM workshop_teams"))
                decision = decide_join(raw_name, raw_members, teams, self.slot_order, self.pick, self.policy)
                if not decision.is_joined:
                    connection.execute("ROLLBACK")
                    return decision, None
                cursor = connection.execute(
                    "INSERT INTO workshop_teams (name, name_folded, members_json, key_slug, slot, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (decision.name, fold_team_name(decision.name), json.dumps(list(decision.members)),
                     decision.slot, decision.slot, utc_now_iso()),
                )
                connection.execute("COMMIT")
                row = connection.execute("SELECT * FROM workshop_teams WHERE id = ?", (cursor.lastrowid,)).fetchone()
                return decision, team_from_row(row)
            except sqlite3.IntegrityError:
                connection.execute("ROLLBACK")
                return JoinDecision("name_taken", clean_text(raw_name), problems=("that team name or nation was just taken; try again",)), None
            finally:
                connection.close()

    def _update(self, team_id: int, check: Callable[[WorkshopTeam, tuple[WorkshopTeam, ...]], dict[str, Any]]) -> WorkshopTeam:
        with self._lock:
            connection = self._write_connection()
            try:
                connection.execute("BEGIN IMMEDIATE")
                teams = tuple(team_from_row(row) for row in connection.execute("SELECT * FROM workshop_teams"))
                current = next((team for team in teams if team.id == team_id), None)
                if current is None:
                    raise RegistryError(f"no team with id {team_id}", 404)
                changes = check(current, teams)
                if changes:
                    assignments = ", ".join(f"{column} = ?" for column in changes)
                    connection.execute(f"UPDATE workshop_teams SET {assignments} WHERE id = ?", (*changes.values(), team_id))
                connection.execute("COMMIT")
                row = connection.execute("SELECT * FROM workshop_teams WHERE id = ?", (team_id,)).fetchone()
                return team_from_row(row)
            except sqlite3.IntegrityError as conflict:
                connection.execute("ROLLBACK")
                raise RegistryError(f"conflict: {conflict}", 409) from conflict
            except RegistryError:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
            finally:
                connection.close()

    def update_members(self, team_id: int, raw_members: Any) -> WorkshopTeam:
        members_check = parse_members(raw_members, self.policy)
        if not members_check.is_ok:
            raise RegistryError("; ".join(members_check.problems))

        def check(team: WorkshopTeam, _teams: tuple[WorkshopTeam, ...]) -> dict[str, Any]:
            if team.removed_at is not None:
                raise RegistryError("this team was removed", 409)
            return {"members_json": json.dumps(list(members_check.members))}

        return self._update(team_id, check)

    def rename(self, team_id: int, raw_name: Any) -> WorkshopTeam:
        name, problems = validate_team_name(raw_name, self.policy)
        if problems:
            raise RegistryError("; ".join(problems))

        def check(team: WorkshopTeam, teams: tuple[WorkshopTeam, ...]) -> dict[str, Any]:
            if is_name_taken(name, teams, except_team_id=team.id):
                raise RegistryError(f"the team name {name!r} is taken", 409)
            return {"name": name, "name_folded": fold_team_name(name)}

        return self._update(team_id, check)

    def free_slot(self, team_id: int) -> WorkshopTeam:
        """The team keeps its id, name and history but no longer holds a nation or key."""
        return self._update(team_id, lambda _team, _teams: {"slot": None})

    def remove(self, team_id: int) -> WorkshopTeam:
        """Hide the team from joining lists and free its slot. Its match history stays."""
        return self._update(team_id, lambda team, _teams: {"slot": None, "removed_at": team.removed_at or utc_now_iso()})

    def assign(self, team_id: int, slot: str) -> WorkshopTeam:
        """Admin: put a freed team into a free slot; it then holds `ccworkshop_<slot>`."""
        if slot not in self.slot_order:
            raise RegistryError(f"unknown slot {slot!r}")

        def check(team: WorkshopTeam, teams: tuple[WorkshopTeam, ...]) -> dict[str, Any]:
            if team.removed_at is not None:
                raise RegistryError("this team was removed", 409)
            holder = next((other for other in teams if other.slot == slot and other.holds_key), None)
            if holder is not None and holder.id != team.id:
                raise RegistryError(f"{slot} is held by {holder.name}; free it first", 409)
            return {"slot": slot, "key_slug": slot}

        return self._update(team_id, check)
