#!/usr/bin/env python3
"""Private per-team repos: roster, create plan, pull pins, retro copies.

Frozen dataclasses and pure functions. GitHub and git I/O live in setup.py.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

EXPECTED_ATTENDEE_TEAMS = 7
META_SLUG = "mason"
DEFAULT_PREFIX = "arena-team-"
DEFAULT_TEMPLATE = "arena-team-template"
DEFAULT_OWNER = "mjveilleux"
PERMISSION_PUSH = "push"


@dataclass(frozen=True)
class Team:
    slug: str
    members: tuple[str, ...]
    is_meta: bool = False


@dataclass(frozen=True)
class Roster:
    owner: str
    template_repo: str
    prefix: str
    meta_slug: str
    teams: tuple[Team, ...]

    def team(self, slug: str) -> Team | None:
        wanted = slug.strip().lower()
        for team in self.teams:
            if team.slug.lower() == wanted:
                return team
        return None

    def repo_name(self, slug: str) -> str:
        return f"{self.prefix}{slug}"

    def repo_full(self, slug: str) -> str:
        return f"{self.owner}/{self.repo_name(slug)}"

    def attendee_teams(self) -> tuple[Team, ...]:
        return tuple(t for t in self.teams if not t.is_meta)


@dataclass(frozen=True)
class Action:
    kind: str
    repo: str
    username: str | None = None
    path: str | None = None


@dataclass(frozen=True)
class ExistingState:
    repos: frozenset[str]
    collaborators: dict[str, frozenset[str]]  # repo name -> logins (accepted + pending)

    @staticmethod
    def empty() -> ExistingState:
        return ExistingState(repos=frozenset(), collaborators={})


@dataclass(frozen=True)
class TeamPin:
    slug: str
    repo: str
    sha: str
    ref: str = "main"


@dataclass(frozen=True)
class RetroCopy:
    slug: str
    sha: str
    source: str
    destination: str


@dataclass
class _YamlParse:
    owner: str = DEFAULT_OWNER
    template_repo: str = DEFAULT_TEMPLATE
    prefix: str = DEFAULT_PREFIX
    meta_slug: str = META_SLUG
    teams: dict[str, list[str]] = field(default_factory=dict)


def _strip_comment(line: str) -> str:
    in_single = False
    in_double = False
    for index, character in enumerate(line):
        if character == "'" and not in_double:
            in_single = not in_single
        elif character == '"' and not in_single:
            in_double = not in_double
        elif character == "#" and not in_single and not in_double:
            return line[:index].rstrip()
    return line.rstrip()


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
        return value[1:-1]
    return value


def _parse_member_list(raw: str) -> list[str]:
    text = raw.strip()
    if not text or text == "[]":
        return []
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        if not inner:
            return []
        return [_unquote(item.strip()).lower() for item in inner.split(",") if item.strip()]
    raise ValueError(f"members must be a YAML list, got {raw!r}")


def load_roster_yaml(text: str) -> Roster:
    """Restricted YAML: owner/template/prefix/meta_slug plus teams: slug -> list."""
    parsed = _YamlParse()
    section: str | None = None
    current_slug: str | None = None
    for raw in text.splitlines():
        line = _strip_comment(raw)
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        stripped = line.strip()
        if indent == 0:
            current_slug = None
            if stripped in {"teams:"}:
                section = "teams"
                continue
            if ":" not in stripped:
                raise ValueError(f"unsupported roster line: {stripped!r}")
            key, value = stripped.split(":", 1)
            key = key.strip()
            value = _unquote(value)
            if key == "owner":
                parsed.owner = value or DEFAULT_OWNER
            elif key == "template_repo":
                parsed.template_repo = value or DEFAULT_TEMPLATE
            elif key == "repo_prefix":
                parsed.prefix = value or DEFAULT_PREFIX
            elif key == "meta_slug":
                parsed.meta_slug = (value or META_SLUG).lower()
            elif key == "teams":
                section = "teams"
            else:
                raise ValueError(f"unsupported roster key: {key!r}")
            continue
        if section != "teams":
            raise ValueError(f"unexpected indented line: {stripped!r}")
        if indent == 2 and stripped.endswith(":") and not stripped.startswith("- "):
            current_slug = _unquote(stripped[:-1].strip()).lower()
            if not current_slug:
                raise ValueError("empty team slug")
            parsed.teams.setdefault(current_slug, [])
            continue
        if indent == 2 and ":" in stripped and not stripped.startswith("- "):
            slug, rest = stripped.split(":", 1)
            current_slug = _unquote(slug).lower()
            parsed.teams[current_slug] = _parse_member_list(rest)
            continue
        if stripped.startswith("- "):
            if current_slug is None:
                raise ValueError(f"list item without a team: {stripped!r}")
            login = _unquote(stripped[2:].strip()).lower()
            if not login:
                raise ValueError("empty GitHub login")
            parsed.teams.setdefault(current_slug, []).append(login)
            continue
        raise ValueError(f"unexpected teams line: {stripped!r}")

    return roster_from_parsed(parsed)


def roster_from_parsed(
    parsed: _YamlParse,
    expected_attendee_teams: int = EXPECTED_ATTENDEE_TEAMS,
) -> Roster:
    if len(parsed.teams) != expected_attendee_teams + 1:
        raise ValueError(
            f"roster must list {expected_attendee_teams} attendee teams plus "
            f"{parsed.meta_slug!r}, got {len(parsed.teams)}"
        )
    if parsed.meta_slug not in parsed.teams:
        raise ValueError(f"roster missing meta team {parsed.meta_slug!r}")
    seen_logins: dict[str, str] = {}
    teams: list[Team] = []
    for slug, members in parsed.teams.items():
        unique: list[str] = []
        for login in members:
            if login in unique:
                continue
            if login in seen_logins and seen_logins[login] != slug:
                raise ValueError(
                    f"{login} is on both {seen_logins[login]} and {slug}; "
                    "one team per login"
                )
            seen_logins[login] = slug
            unique.append(login)
        teams.append(
            Team(
                slug=slug,
                members=tuple(unique),
                is_meta=(slug == parsed.meta_slug),
            )
        )
    attendees = [t for t in teams if not t.is_meta]
    if len(attendees) != expected_attendee_teams:
        raise ValueError(
            f"need {expected_attendee_teams} attendee teams, got {len(attendees)}"
        )
    if not parsed.prefix:
        raise ValueError("repo_prefix is empty")
    return Roster(
        owner=parsed.owner.lstrip("@"),
        template_repo=parsed.template_repo,
        prefix=parsed.prefix,
        meta_slug=parsed.meta_slug,
        teams=tuple(teams),
    )


def load_roster_file(path: Path) -> Roster:
    return load_roster_yaml(path.read_text(encoding="utf-8"))


def github_dev_url(owner: str, repo: str) -> str:
    return f"https://github.dev/{owner}/{repo}"


def repo_https_url(owner: str, repo: str) -> str:
    return f"https://github.com/{owner}/{repo}"


def clone_url(owner: str, repo: str) -> str:
    return f"https://github.com/{owner}/{repo}.git"


def plan_create(
    roster: Roster,
    existing: ExistingState,
    template_paths: tuple[str, ...],
) -> tuple[Action, ...]:
    """Idempotent create plan. Invite members as push on their repo only."""
    actions: list[Action] = []
    template = roster.template_repo
    if template not in existing.repos:
        actions.append(Action("create_template", template))
    else:
        actions.append(Action("patch_template", template))
    for relative_path in template_paths:
        actions.append(Action("sync_file", template, path=relative_path))
    owner_login = roster.owner.lower()
    for team in roster.teams:
        name = roster.repo_name(team.slug)
        if name not in existing.repos:
            actions.append(Action("generate_repo", name))
        actions.append(Action("patch_repo", name))
        present = {login.lower() for login in existing.collaborators.get(name, frozenset())}
        for login in team.members:
            if login == owner_login:
                continue
            if login not in present:
                actions.append(Action("invite", name, username=login))
    return tuple(actions)


def active_dest(active_dir: Path, slug: str) -> Path:
    """Same layout the keyed zip upload uses: league/active/<team>/."""
    return active_dir / slug


def snapshots_payload(pins: tuple[TeamPin, ...], pulled_at: str) -> dict:
    return {
        "pulled_at": pulled_at,
        "teams": {
            pin.slug: {"repo": pin.repo, "sha": pin.sha, "ref": pin.ref} for pin in pins
        },
    }


def pins_from_snapshots(payload: dict) -> tuple[TeamPin, ...]:
    teams = payload.get("teams") or {}
    pins: list[TeamPin] = []
    for slug, row in teams.items():
        pins.append(
            TeamPin(
                slug=str(slug),
                repo=str(row["repo"]),
                sha=str(row["sha"]),
                ref=str(row.get("ref") or "main"),
            )
        )
    return tuple(pins)


def retro_copies(
    pins: tuple[TeamPin, ...],
    active_dir: Path,
    factions_dir: Path,
) -> tuple[RetroCopy, ...]:
    copies: list[RetroCopy] = []
    for pin in pins:
        copies.append(
            RetroCopy(
                slug=pin.slug,
                sha=pin.sha,
                source=str(active_dest(active_dir, pin.slug)),
                destination=str(factions_dir / pin.slug),
            )
        )
    return tuple(copies)


def handout_lines(roster: Roster) -> tuple[str, ...]:
    lines = [
        "Team handouts (send after invites; members must accept before the workshop):",
        "",
    ]
    for team in roster.teams:
        repo = roster.repo_name(team.slug)
        kind = "meta" if team.is_meta else "attendee"
        members = ", ".join(team.members) if team.members else "(none yet — fill roster)"
        lines += [
            f"{team.slug} ({kind})",
            f"  repo:        {repo_https_url(roster.owner, repo)}",
            f"  github.dev:  {github_dev_url(roster.owner, repo)}",
            f"  members:     {members}",
            f"  edit:        open the repo, press . , commit strategy.py to main",
            "",
        ]
    return tuple(lines)
