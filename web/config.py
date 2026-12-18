"""Ports, team roster, and high-entropy keys. Keys are not committed."""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal

from web.submissions import DEFAULT_POLICY, SubmitPolicy
from web.slack_invite import linear_invite_url, slack_invite_url


WEB_HOST = os.environ.get("ARENA_WEB_HOST", "127.0.0.1")
WEB_PORT = int(os.environ.get("ARENA_WEB_PORT", "8000"))
RUNNER_WS = os.environ.get("ARENA_RUNNER_WS", "ws://127.0.0.1:8100")
RUNNER_HOST = os.environ.get("ARENA_RUNNER_HOST", "127.0.0.1")
RUNNER_PORT = int(os.environ.get("ARENA_RUNNER_PORT", "8100"))
FAKE_MODE = os.environ.get("ARENA_FAKE", "auto")

# 18 bytes → 24 url-safe chars (~144 bits). Guessable names like demo-sparta are rejected.
SECRET_BYTES = 18
MIN_SECRET_CHARS = 20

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

# One source for team colours: the roster (match/eight.json). Stored matches keep the colour the runner
# had when it started, so everything the web serves from history is recoloured through this.
TEAM_COLORS: dict[str, str] = {team_def.slug: team_def.color for team_def in TEAM_DEFS}


def roster_color(slug: object, stored: str | None, colors: Mapping[str, str] = TEAM_COLORS) -> str | None:
    """Pure: the roster's colour for a team slug; the stored colour for a team the roster doesn't know."""
    return colors.get(str(slug or "").lower(), stored)


# Back-compat alias for the fake match roster (no secrets on these rows).
DEMO_TEAMS = TEAM_DEFS


KeyMode = Literal["workshop", "random"]
KEY_MODES: tuple[str, ...] = ("workshop", "random")
DEFAULT_KEY_PREFIX = "ccworkshop"
_VALID_PREFIX = re.compile(r"^[a-z][a-z0-9]{2,31}$")


@dataclass(frozen=True)
class KeyPolicy:
    """How team keys are made. Spectator and admin are always strong random secrets."""

    mode: KeyMode = "workshop"
    prefix: str = DEFAULT_KEY_PREFIX


def key_policy_from_env(environ: Mapping[str, str] = os.environ) -> KeyPolicy:
    """`ARENA_KEY_MODE` (`workshop`, the Dec 18 default, or `random`) and `ARENA_KEY_PREFIX`."""
    mode = environ.get("ARENA_KEY_MODE", "workshop").strip().lower() or "workshop"
    if mode not in KEY_MODES:
        raise ValueError(f"ARENA_KEY_MODE must be one of {', '.join(KEY_MODES)} (got {mode!r})")
    prefix = environ.get("ARENA_KEY_PREFIX", DEFAULT_KEY_PREFIX).strip().lower() or DEFAULT_KEY_PREFIX
    if not _VALID_PREFIX.match(prefix):
        raise ValueError("ARENA_KEY_PREFIX must be 3-32 lowercase letters/digits, starting with a letter")
    return KeyPolicy(mode=mode, prefix=prefix)  # type: ignore[arg-type]


# Each team's Linear project, opened straight from /join and the team page. One table; override any of
# them with ARENA_LINEAR_PROJECT_URLS='{"rome": "https://linear.app/..."}' (JSON, merged over this).
LINEAR_PROJECTS_HOME = "https://linear.app/cc-workshop-dec-18/projects"
DEFAULT_LINEAR_PROJECT_URLS: Mapping[str, str] = {
    "rome": "https://linear.app/cc-workshop-dec-18/project/rome-15230f98d108",
    "athens": "https://linear.app/cc-workshop-dec-18/project/athens-60bd91004db1",
    "sparta": "https://linear.app/cc-workshop-dec-18/project/sparta-da31c8aabb22",
    "gaul": "https://linear.app/cc-workshop-dec-18/project/gaul-35f7f4feb5b5",
    "carthage": "https://linear.app/cc-workshop-dec-18/project/carthage-ab2b3de00f89",
    "persia": "https://linear.app/cc-workshop-dec-18/project/persia-cc959f649f65",
    "maurya": "https://linear.app/cc-workshop-dec-18/project/maurya-e32b64c89782",
    "britain": "https://linear.app/cc-workshop-dec-18/project/britain-0acf38e76a99",
}


def linear_project_urls(environ: Mapping[str, str] = os.environ) -> dict[str, str]:
    """The table above, with ARENA_LINEAR_PROJECT_URLS (a JSON object of slug -> URL) on top."""
    raw = environ.get("ARENA_LINEAR_PROJECT_URLS", "").strip()
    overrides = json.loads(raw) if raw else {}
    if not isinstance(overrides, dict) or not all(isinstance(value, str) for value in overrides.values()):
        raise ValueError("ARENA_LINEAR_PROJECT_URLS must be a JSON object of team slug -> URL")
    return {**DEFAULT_LINEAR_PROJECT_URLS, **overrides}


# The teams' Slack channels (#team-<slug>) by id, for /setup's "Say hi in your team's channel" button:
# https://<workspace>.slack.com/archives/<id> opens the channel in the app or on the web. Not secret;
# ARENA_SLACK_CHANNEL_IDS (a JSON object of slug -> id) on top.
DEFAULT_SLACK_CHANNEL_IDS: Mapping[str, str] = {
    "rome": "C0CUGQUCDEU", "athens": "C0CTS521GN8", "sparta": "C0CT72LBHEK", "gaul": "C0CTG7A5S67",
    "carthage": "C0CTG7A7KMZ", "persia": "C0CTG7AB67M", "maurya": "C0CTG7AEPU3", "britain": "C0CT72LT823",
}


def slack_channel_ids(environ: Mapping[str, str] = os.environ) -> dict[str, str]:
    """The table above, with ARENA_SLACK_CHANNEL_IDS on top."""
    raw = environ.get("ARENA_SLACK_CHANNEL_IDS", "").strip()
    overrides = json.loads(raw) if raw else {}
    if not isinstance(overrides, dict) or not all(isinstance(value, str) for value in overrides.values()):
        raise ValueError("ARENA_SLACK_CHANNEL_IDS must be a JSON object of team slug -> channel id")
    return {**DEFAULT_SLACK_CHANNEL_IDS, **overrides}


PIN_DIGITS = 4


def mint_pin() -> str:
    """A random 4-digit PIN (0000-9999)."""
    return f"{secrets.randbelow(10 ** PIN_DIGITS):0{PIN_DIGITS}d}"


def workshop_key(slug: str, pin: str, prefix: str = DEFAULT_KEY_PREFIX) -> str:
    """Readable team key with a random PIN suffix: `ccworkshop_gaul_4821`. The PIN stops outsiders
    guessing a team's key (Mason, Dec 17); wrong keys are rate-limited per IP (web.security)."""
    return f"{prefix}_{slug}_{pin}"


def is_workshop_team_key(key: str, slug: str, prefix: str = DEFAULT_KEY_PREFIX) -> bool:
    return re.fullmatch(rf"{re.escape(prefix)}_{re.escape(slug)}_\d{{{PIN_DIGITS}}}", key or "") is not None


def pin_of(key: str) -> str:
    """The PIN part of a workshop team key ('' if it has none)."""
    tail = (key or "").rsplit("_", 1)[-1]
    return tail if len(tail) == PIN_DIGITS and tail.isdigit() else ""


def follows_workshop_pattern(key: str, prefix: str = DEFAULT_KEY_PREFIX) -> bool:
    lowered = (key or "").lower()
    return any(lowered.startswith(known_prefix + "_") for known_prefix in {prefix, DEFAULT_KEY_PREFIX})


def mint_secret() -> str:
    return secrets.token_urlsafe(SECRET_BYTES)


def is_strong_secret(key: str) -> bool:
    """A strong random secret: long, not demo-*, not a slug, not the workshop pattern."""
    if not key or len(key) < MIN_SECRET_CHARS:
        return False
    if key.lower().startswith("demo-"):
        return False
    if key.lower() in {team_def.slug for team_def in TEAM_DEFS} | {"spectator", "admin"}:
        return False
    if follows_workshop_pattern(key):
        return False
    return True


def is_valid_privileged_key(key: str, prefix: str = DEFAULT_KEY_PREFIX) -> bool:
    """Spectator/admin keys stay random and strong in every mode."""
    return is_strong_secret(key) and not follows_workshop_pattern(key, prefix)


def is_valid_team_key(key: str, slug: str, policy: KeyPolicy) -> bool:
    if policy.mode == "workshop":
        return is_workshop_team_key(key, slug, policy.prefix)  # bare `ccworkshop_<slug>` (no PIN) is re-minted
    return is_strong_secret(key)


def _new_team_key(slug: str, policy: KeyPolicy) -> str:
    return workshop_key(slug, mint_pin(), policy.prefix) if policy.mode == "workshop" else mint_secret()


def _new_privileged_key(prefix: str) -> str:
    while True:
        key = mint_secret()
        if is_valid_privileged_key(key, prefix):
            return key


def build_key_records(team_keys: Mapping[str, str], spectator_key: str, admin_key: str) -> dict[str, KeyRecord]:
    key_records: list[KeyRecord] = [
        KeyRecord(team_keys[team_def.slug], "team", team_def.slug, team_def.name, team_def.color, team_def.civ, team_def.player)
        for team_def in TEAM_DEFS
    ]
    key_records.append(KeyRecord(spectator_key, "spectator", "spectator", "Spectator", "#F5F5F5"))
    key_records.append(KeyRecord(admin_key, "admin", "admin", "Admin", "#D9561F"))
    records_by_key = {key_record.key: key_record for key_record in key_records}
    if len(records_by_key) != len(key_records):
        raise ValueError("duplicate key in roster")
    return records_by_key


def mint_keys(policy: KeyPolicy | None = None) -> dict[str, KeyRecord]:
    policy = policy or key_policy_from_env()
    team_keys = {team_def.slug: _new_team_key(team_def.slug, policy) for team_def in TEAM_DEFS}
    return build_key_records(team_keys, _new_privileged_key(policy.prefix), _new_privileged_key(policy.prefix))


def reconcile_keys(stored: Mapping[str, Any], policy: KeyPolicy) -> tuple[dict[str, KeyRecord], bool]:
    """Keep every valid key from the file; replace the rest. Returns (records, is_changed).

    Workshop mode always derives team keys from the prefix. Random mode re-mints any
    team key that is weak or follows the workshop pattern. Spectator/admin are kept only
    if they are strong random secrets that never follow the pattern.
    """
    stored_teams = stored.get("teams") if isinstance(stored.get("teams"), dict) else {}
    is_changed = stored.get("mode") != policy.mode or (policy.mode == "workshop" and stored.get("prefix") != policy.prefix)
    team_keys: dict[str, str] = {}
    for team_def in TEAM_DEFS:
        stored_key = str(stored_teams.get(team_def.slug) or "")
        if is_valid_team_key(stored_key, team_def.slug, policy):
            team_keys[team_def.slug] = stored_key
        else:
            team_keys[team_def.slug] = _new_team_key(team_def.slug, policy)
            is_changed = True
    if stale_team_slugs(stored):
        is_changed = True  # rewrite the file without teams that left the roster
    privileged_keys: dict[str, str] = {}
    for role in ("spectator", "admin"):
        stored_key = str(stored.get(role) or "")
        if is_valid_privileged_key(stored_key, policy.prefix):
            privileged_keys[role] = stored_key
        else:
            privileged_keys[role] = _new_privileged_key(policy.prefix)
            is_changed = True
    key_records = build_key_records(team_keys, privileged_keys["spectator"], privileged_keys["admin"])
    return key_records, is_changed


def stale_team_slugs(stored: Mapping[str, Any]) -> tuple[str, ...]:
    """Team slugs in a keys file that are no longer on the roster (e.g. `britons` after the place-name rename)."""
    stored_teams = stored.get("teams") if isinstance(stored.get("teams"), dict) else {}
    roster_slugs = {team_def.slug for team_def in TEAM_DEFS}
    return tuple(sorted(slug for slug in stored_teams if slug not in roster_slugs))


def keys_file_payload(keys: Mapping[str, KeyRecord], policy: KeyPolicy | None = None) -> dict[str, Any]:
    """The JSON written to the keys file (the runner and tools/qr_cards.py read it)."""
    policy = policy or key_policy_from_env()
    team_keys = {key_record.slug: key_record.key for key_record in keys.values() if key_record.role == "team"}
    spectator_key = next(key_record.key for key_record in keys.values() if key_record.role == "spectator")
    admin_key = next(key_record.key for key_record in keys.values() if key_record.role == "admin")
    payload: dict[str, Any] = {"mode": policy.mode, "teams": team_keys, "spectator": spectator_key, "admin": admin_key}
    if policy.mode == "workshop":
        payload["prefix"] = policy.prefix
    return payload


def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_name(path.name + ".tmp")
    descriptor = os.open(temporary_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        handle.write(text)
    os.chmod(temporary_path, 0o600)
    os.replace(temporary_path, path)


def _read_keys_file(path: Path) -> dict[str, Any]:
    try:
        loaded = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError, TypeError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def with_new_team_key(keys: Mapping[str, KeyRecord], slug: str, policy: KeyPolicy | None = None) -> dict[str, KeyRecord]:
    """Admin 'regenerate PIN': the same records with a fresh key for one team (the old key stops working)."""
    policy = policy or key_policy_from_env()
    old = next((record for record in keys.values() if record.role == "team" and record.slug == slug), None)
    if old is None:
        raise KeyError(slug)
    while True:
        new_key = _new_team_key(slug, policy)
        if new_key != old.key and new_key not in keys:
            break
    return {(new_key if key == old.key else key): (replace(record, key=new_key) if key == old.key else record) for key, record in keys.items()}


def save_keys(path: Path | None, keys: Mapping[str, KeyRecord], policy: KeyPolicy | None = None) -> None:
    if path:
        _write_private(path, json.dumps(keys_file_payload(keys, policy or key_policy_from_env()), indent=2) + "\n")


def load_or_mint_keys(path: Path | None, policy: KeyPolicy | None = None) -> dict[str, KeyRecord]:
    """Load secrets from a gitignored file (mode 600), fill or fix what is missing, persist."""
    policy = policy or key_policy_from_env()
    stored = _read_keys_file(path) if path and path.exists() else {}
    stale_slugs = stale_team_slugs(stored)
    if stale_slugs:
        logging.getLogger("arena.web").warning(
            "keys file %s: dropping teams no longer on the roster: %s (their keys stop working; "
            "new roster teams get fresh keys)", path, ", ".join(stale_slugs)
        )
    keys, is_changed = reconcile_keys(stored, policy)
    if path and (is_changed or not path.exists()):
        _write_private(path, json.dumps(keys_file_payload(keys, policy), indent=2) + "\n")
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
    keys_path: Path | None = None  # the keys file (set by web/__main__.py); 'regenerate PIN' rewrites it
    key_policy: KeyPolicy = field(default_factory=key_policy_from_env)
    match_id: str = os.environ.get("ARENA_MATCH", "A")
    league_dir: Path = field(default_factory=default_league_dir)
    submit_policy: SubmitPolicy = DEFAULT_POLICY
    history_db: str = os.environ.get("ARENA_DB", str(Path(__file__).resolve().parent.parent / "data" / "arena.db"))
    public_db: str = os.environ.get("ARENA_PUBLIC_DB", str(Path(__file__).resolve().parent.parent / "data" / "arena_public.db"))
    runner_admin: str = field(default_factory=lambda: os.environ.get("ARENA_RUNNER_ADMIN", "").strip())
    round_teams: tuple[str, ...] = field(default_factory=lambda: tuple(x.strip() for x in os.environ.get("ARENA_ROUND_TEAMS", "").split(",") if x.strip()))
    round_countdown_s: float = field(default_factory=lambda: float(os.environ.get("ARENA_ROUND_COUNTDOWN", "15")))
    round_auto_next_s: float = field(default_factory=lambda: float(os.environ.get("ARENA_AUTO_NEXT", "10")))
    # Tournament of rounds (Mason, Dec 18): ARENA_ROUNDS matches of ~ARENA_MATCH_MIN wall minutes, each
    # followed by ARENA_REVIEW_MIN minutes of review where everything about it is revealed. 0 rounds = off.
    # Pre-named teams (Mason, Dec 17): the first ARENA_TEAM_COUNT of rome athens sparta gaul carthage persia
    # maurya britain play; people join one by one, at most ARENA_TEAM_SIZE_MAX per team.
    team_count: int = field(default_factory=lambda: int(os.environ.get("ARENA_TEAM_COUNT", "8")))
    team_size_max: int = field(default_factory=lambda: int(os.environ.get("ARENA_TEAM_SIZE_MAX", "5")))
    # A Slack invite link (Mason, Dec 17): a "Join our Slack" button on /join and each team view; empty = none.
    slack_invite_url: str = field(default_factory=lambda: slack_invite_url(os.environ))
    # A Linear invite link (Mason, Dec 18): the /setup step, a "Join our Linear" button on each team view, the table cards.
    linear_invite_url: str = field(default_factory=lambda: linear_invite_url(os.environ))
    linear_project_format: str = field(default_factory=lambda: os.environ.get("ARENA_LINEAR_PROJECT", "{name}"))
    # Workshop defaults (Mason, Dec 18): 3 rounds of 10-min matches at Max, 5-min reviews, the admin starts each round.
    # Dev and stage runs keep theirs short with the ARENA_* env.
    tournament_rounds: int = field(default_factory=lambda: int(os.environ.get("ARENA_ROUNDS", "3")))
    review_s: float = field(default_factory=lambda: 60.0 * float(os.environ.get("ARENA_REVIEW_MIN", "5")))
    match_min: float = field(default_factory=lambda: float(os.environ.get("ARENA_MATCH_MIN", "10")))
    next_round: str = field(default_factory=lambda: os.environ.get("ARENA_NEXT_ROUND", "manual").strip().lower())
    match_speed: float = field(default_factory=lambda: float(os.environ.get("ARENA_MATCH_SPEED", "16")))
    # /ws: at most this many snapshots a second per client, newest wins (web/store.py). The engine
    # publishes in bursts of up to ~16 a second at 16x; every one sent to every browser costs CPU and wifi.
    ws_max_hz: float = field(default_factory=lambda: float(os.environ.get("ARENA_WS_MAX_HZ", "4")))
