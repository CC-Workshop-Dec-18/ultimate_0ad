"""Ports, team roster, and high-entropy keys. Keys are not committed."""

from __future__ import annotations

import json
import os
import re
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


KeyMode = Literal["workshop", "random"]
KEY_MODES: tuple[str, ...] = ("workshop", "random")
DEFAULT_KEY_PREFIX = "ccworkshop"
_PREFIX_OK = re.compile(r"^[a-z][a-z0-9]{2,31}$")


def key_mode() -> KeyMode:
    """`ARENA_KEY_MODE`: `workshop` (default, Mason's Dec 18 decision) or `random`."""
    raw = os.environ.get("ARENA_KEY_MODE", "workshop").strip().lower() or "workshop"
    if raw not in KEY_MODES:
        raise ValueError(f"ARENA_KEY_MODE must be one of {', '.join(KEY_MODES)} (got {raw!r})")
    return raw  # type: ignore[return-value]


def key_prefix() -> str:
    """`ARENA_KEY_PREFIX` for workshop team keys (default `ccworkshop`)."""
    raw = os.environ.get("ARENA_KEY_PREFIX", DEFAULT_KEY_PREFIX).strip().lower() or DEFAULT_KEY_PREFIX
    if not _PREFIX_OK.match(raw):
        raise ValueError("ARENA_KEY_PREFIX must be 3-32 lowercase letters/digits, starting with a letter")
    return raw


def workshop_key(slug: str, prefix: str = DEFAULT_KEY_PREFIX) -> str:
    """Fixed, human-readable team key: `ccworkshop_gaul`. Guessable by design."""
    return f"{prefix}_{slug}"


def looks_like_workshop_key(key: str, prefix: str = DEFAULT_KEY_PREFIX) -> bool:
    low = (key or "").lower()
    return any(low.startswith(p + "_") for p in {prefix, DEFAULT_KEY_PREFIX})


def mint_secret() -> str:
    return secrets.token_urlsafe(KEY_BYTES)


def secret_ok(key: str) -> bool:
    """A strong random secret: long, not demo-*, not a slug, not the workshop pattern."""
    if not key or len(key) < MIN_KEY_LEN:
        return False
    if key.lower().startswith("demo-"):
        return False
    if key.lower() in {d.slug for d in TEAM_DEFS} | {"spectator", "admin"}:
        return False
    if looks_like_workshop_key(key):
        return False
    return True


def privileged_ok(key: str, prefix: str = DEFAULT_KEY_PREFIX) -> bool:
    """Spectator/admin keys stay random and strong in every mode."""
    return secret_ok(key) and not looks_like_workshop_key(key, prefix)


def team_key_ok(key: str, slug: str, mode: KeyMode, prefix: str = DEFAULT_KEY_PREFIX) -> bool:
    if mode == "workshop":
        return key == workshop_key(slug, prefix)
    return secret_ok(key)


def _team_key(slug: str, mode: KeyMode, prefix: str) -> str:
    return workshop_key(slug, prefix) if mode == "workshop" else mint_secret()


def _privileged_secret(prefix: str) -> str:
    while True:
        key = mint_secret()
        if privileged_ok(key, prefix):
            return key


def build_records(teams: dict[str, str], spectator: str, admin: str) -> dict[str, KeyRecord]:
    records: list[KeyRecord] = [
        KeyRecord(teams[td.slug], "team", td.slug, td.name, td.color, td.civ, td.player) for td in TEAM_DEFS
    ]
    records.append(KeyRecord(spectator, "spectator", "spectator", "Spectator", "#F5F5F5"))
    records.append(KeyRecord(admin, "admin", "admin", "Admin", "#D9561F"))
    out = {r.key: r for r in records}
    if len(out) != len(records):
        raise ValueError("duplicate key in roster")
    return out


def mint_keys(mode: KeyMode | None = None, prefix: str | None = None) -> dict[str, KeyRecord]:
    mode = mode or key_mode()
    prefix = prefix or key_prefix()
    teams = {td.slug: _team_key(td.slug, mode, prefix) for td in TEAM_DEFS}
    return build_records(teams, _privileged_secret(prefix), _privileged_secret(prefix))


def reconcile_keys(data: dict, mode: KeyMode, prefix: str) -> tuple[dict[str, KeyRecord], bool]:
    """Keep every valid key from the file; replace the rest. Returns (records, changed).

    Workshop mode always derives team keys from the prefix. Random mode re-mints any
    team key that is weak or follows the workshop pattern. Spectator/admin are kept only
    if they are strong random secrets that never follow the pattern.
    """
    stored_teams = data.get("teams") if isinstance(data.get("teams"), dict) else {}
    changed = data.get("mode") != mode or (mode == "workshop" and data.get("prefix") != prefix)
    teams: dict[str, str] = {}
    for td in TEAM_DEFS:
        old = str(stored_teams.get(td.slug) or "")
        if team_key_ok(old, td.slug, mode, prefix):
            teams[td.slug] = old
        else:
            teams[td.slug] = _team_key(td.slug, mode, prefix)
            changed = True
    privileged: dict[str, str] = {}
    for role in ("spectator", "admin"):
        old = str(data.get(role) or "")
        if privileged_ok(old, prefix):
            privileged[role] = old
        else:
            privileged[role] = _privileged_secret(prefix)
            changed = True
    return build_records(teams, privileged["spectator"], privileged["admin"]), changed


def dump_keys(keys: dict[str, KeyRecord], mode: KeyMode | None = None, prefix: str | None = None) -> dict:
    teams = {r.slug: r.key for r in keys.values() if r.role == "team"}
    spec = next(r.key for r in keys.values() if r.role == "spectator")
    admin = next(r.key for r in keys.values() if r.role == "admin")
    out: dict = {"mode": mode or key_mode(), "teams": teams, "spectator": spec, "admin": admin}
    if out["mode"] == "workshop":
        out["prefix"] = prefix or key_prefix()
    return out


def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(text)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def load_or_mint_keys(path: Path | None, mode: KeyMode | None = None, prefix: str | None = None) -> dict[str, KeyRecord]:
    """Load secrets from a gitignored file (mode 600), fill or fix what is missing, persist."""
    mode = mode or key_mode()
    prefix = prefix or key_prefix()
    data: dict = {}
    if path and path.exists():
        try:
            loaded = json.loads(path.read_text())
            data = loaded if isinstance(loaded, dict) else {}
        except (OSError, json.JSONDecodeError, TypeError):
            data = {}
    keys, changed = reconcile_keys(data, mode, prefix)
    if path and (changed or not path.exists()):
        _write_private(path, json.dumps(dump_keys(keys, mode, prefix), indent=2) + "\n")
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
    key_mode: str = field(default_factory=key_mode)
    key_prefix: str = field(default_factory=key_prefix)
    match_id: str = os.environ.get("ARENA_MATCH", "A")
    league_dir: Path = field(default_factory=default_league_dir)
    submit_policy: SubmitPolicy = DEFAULT_POLICY
    history_db: str = os.environ.get("ARENA_DB", str(Path(__file__).resolve().parent.parent / "data" / "arena.db"))
    public_db: str = os.environ.get("ARENA_PUBLIC_DB", str(Path(__file__).resolve().parent.parent / "data" / "arena_public.db"))
    runner_admin: str = field(default_factory=lambda: os.environ.get("ARENA_RUNNER_ADMIN", "").strip())
    round_teams: tuple[str, ...] = field(default_factory=lambda: tuple(x.strip() for x in os.environ.get("ARENA_ROUND_TEAMS", "").split(",") if x.strip()))
    round_countdown_s: float = field(default_factory=lambda: float(os.environ.get("ARENA_ROUND_COUNTDOWN", "15")))
    round_auto_next_s: float = field(default_factory=lambda: float(os.environ.get("ARENA_AUTO_NEXT", "10")))
