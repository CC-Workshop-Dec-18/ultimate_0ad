"""Ports, team roster, and high-entropy keys. Keys are not committed."""

from __future__ import annotations

import json
import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from web.submissions import DEFAULT_POLICY, SubmitPolicy


WEB_HOST = os.environ.get("ARENA_WEB_HOST", "127.0.0.1")
WEB_PORT = int(os.environ.get("ARENA_WEB_PORT", "8000"))
RUNNER_WS = os.environ.get("ARENA_RUNNER_WS", "ws://127.0.0.1:8100")
RUNNER_HOST = os.environ.get("ARENA_RUNNER_HOST", "127.0.0.1")
RUNNER_PORT = int(os.environ.get("ARENA_RUNNER_PORT", "8100"))
FAKE_MODE = os.environ.get("ARENA_FAKE", "auto")

# 18 bytes → 24 url-safe chars (~144 bits). Guessable names like demo-sparta are rejected.
KEY_BYTES = 18
MIN_KEY_LEN = 20

Role = Literal["team", "spectator", "admin"]


@dataclass(frozen=True)
class TeamDef:
    slug: str
    name: str
    color: str
    civ: str
    player: int


@dataclass(frozen=True)
class KeyRecord:
    key: str
    role: Role
    slug: str
    name: str
    color: str
    civ: str = ""
    player: int | None = None


def roster_path() -> Path:
    """ONE source of truth for slug -> player id: the roster match JSON the runner also loads.

    `ARENA_ROSTER` overrides; default `match/eight.json`. Every other match file must agree
    (tests/test_roster.py) and the web refuses team state if a runner snapshot disagrees.
    """
    env = os.environ.get("ARENA_ROSTER", "").strip()
    return Path(env) if env else Path(__file__).resolve().parent.parent / "match" / "eight.json"


def load_roster(path: Path | None = None) -> tuple[TeamDef, ...]:
    data = json.loads((path or roster_path()).read_text())
    rows = sorted(data["teams"], key=lambda t: int(t["player_id"]))
    defs = tuple(TeamDef(str(t["slug"]), str(t["name"]), str(t.get("color") or "#888888"), str(t["civ"]), int(t["player_id"])) for t in rows)
    if len({d.slug for d in defs}) != len(defs) or len({d.player for d in defs}) != len(defs):
        raise ValueError(f"roster {path or roster_path()}: duplicate slug or player id")
    return defs


TEAM_DEFS: tuple[TeamDef, ...] = load_roster()

# Back-compat alias for the fake match roster (no secrets on these rows).
DEMO_TEAMS = TEAM_DEFS


def mint_secret() -> str:
    return secrets.token_urlsafe(KEY_BYTES)


def secret_ok(key: str) -> bool:
    if not key or len(key) < MIN_KEY_LEN:
        return False
    if key.lower().startswith("demo-"):
        return False
    if key.lower() in {d.slug for d in TEAM_DEFS} | {"spectator", "admin"}:
        return False
    return True


def mint_keys() -> dict[str, KeyRecord]:
    records: list[KeyRecord] = []
    for td in TEAM_DEFS:
        records.append(KeyRecord(mint_secret(), "team", td.slug, td.name, td.color, td.civ, td.player))
    records.append(KeyRecord(mint_secret(), "spectator", "spectator", "Spectator", "#F5F5F5"))
    records.append(KeyRecord(mint_secret(), "admin", "admin", "Admin", "#D9561F"))
    return {r.key: r for r in records}


def _records_from_file(data: dict) -> dict[str, KeyRecord] | None:
    teams = data.get("teams") or {}
    spec = data.get("spectator") or ""
    admin = data.get("admin") or ""
    if not secret_ok(spec) or not secret_ok(admin):
        return None
    records: list[KeyRecord] = []
    for td in TEAM_DEFS:
        key = teams.get(td.slug) or ""
        if not secret_ok(key):
            return None
        records.append(KeyRecord(key, "team", td.slug, td.name, td.color, td.civ, td.player))
    records.append(KeyRecord(spec, "spectator", "spectator", "Spectator", "#F5F5F5"))
    records.append(KeyRecord(admin, "admin", "admin", "Admin", "#D9561F"))
    return {r.key: r for r in records}


def dump_keys(keys: dict[str, KeyRecord]) -> dict:
    teams = {r.slug: r.key for r in keys.values() if r.role == "team"}
    spec = next(r.key for r in keys.values() if r.role == "spectator")
    admin = next(r.key for r in keys.values() if r.role == "admin")
    return {"teams": teams, "spectator": spec, "admin": admin}


def load_or_mint_keys(path: Path | None) -> dict[str, KeyRecord]:
    """Load secrets from a gitignored file, or mint and persist them."""
    if path and path.exists():
        try:
            loaded = _records_from_file(json.loads(path.read_text()))
        except (OSError, json.JSONDecodeError, TypeError):
            loaded = None
        if loaded:
            return loaded
    keys = mint_keys()
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dump_keys(keys), indent=2) + "\n")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    return keys


def default_keys_file() -> Path:
    env = os.environ.get("ARENA_KEYS_FILE", "").strip()
    if env:
        return Path(env)
    return Path(__file__).resolve().parent / ".local-keys.json"


def default_league_dir() -> Path:
    env = os.environ.get("ARENA_LEAGUE_DIR", "").strip()
    if env:
        return Path(env)
    return Path(__file__).resolve().parent.parent / "league"


def default_deaths_file() -> Path:
    env = os.environ.get("ARENA_DEATHS_FILE", "").strip()
    if env:
        return Path(env)
    return Path(__file__).resolve().parent / ".local-deaths.json"


@dataclass
class Settings:
    web_host: str = WEB_HOST
    web_port: int = WEB_PORT
    runner_ws: str = RUNNER_WS
    runner_host: str = RUNNER_HOST
    runner_port: int = RUNNER_PORT
    fake_mode: str = FAKE_MODE
    keys: dict[str, KeyRecord] = field(default_factory=mint_keys)
    match_id: str = os.environ.get("ARENA_MATCH", "A")
    league_dir: Path = field(default_factory=default_league_dir)
    submit_policy: SubmitPolicy = DEFAULT_POLICY
    history_db: str = os.environ.get("ARENA_DB", str(Path(__file__).resolve().parent.parent / "data" / "arena.db"))
    public_db: str = os.environ.get("ARENA_PUBLIC_DB", str(Path(__file__).resolve().parent.parent / "data" / "arena_public.db"))
    runner_admin: str = field(default_factory=lambda: os.environ.get("ARENA_RUNNER_ADMIN", "").strip())
    round_teams: tuple[str, ...] = field(default_factory=lambda: tuple(x.strip() for x in os.environ.get("ARENA_ROUND_TEAMS", "").split(",") if x.strip()))
    round_countdown_s: float = field(default_factory=lambda: float(os.environ.get("ARENA_ROUND_COUNTDOWN", "15")))
    round_auto_next_s: float = field(default_factory=lambda: float(os.environ.get("ARENA_AUTO_NEXT", "10")))
