"""Black-box acceptance test of the participant workflow (WORKFLOW.md, sections 1 to 6).

Starts its own stack on private ports, then plays the participant: only HTTP, only what a
participant sees (pages, /docs, /openapi.json, /bot/AGENTS.md, the team API). The admin flows
use the admin key, as the organiser would from the admin card.

    python tools/acceptance.py                      # web :8330, runner :8331/:8332, engines :6330/:6331
    python tools/acceptance.py --main-min 3 --keep-data

Data lives under ~/.cache/arena-sdk (a private HOME), never the real keys, data or ports.
Every process it starts is stopped at the end. Exit 0 only if every check passed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.rehearse import (  # noqa: E402
    Report,
    Stack,
    http,
    http_json,
    install_user_mod,
    port_is_free,
    upload_bot,
    wait_for,
    wait_for_port,
)

STARTER_PATH = "/bot/starter/general.py"
RULES_PATH = "/bot/AGENTS.md"
KEY_PATTERN = re.compile(r"^ccworkshop_[a-z]+$")
PARTICIPANT_ROUTES = (
    "/api/join", "/api/team", "/api/submit", "/api/bot", "/api/bot/source", "/api/scrimmages",
    "/api/state", "/api/errors", "/api/rejects", "/api/orders", "/api/replays", "/api/data/sql",
)
TEAMS = (
    ("Night Owls", ["Ada", "Ben"]), ("Byte Club", ["Cy", "Dee"]), ("Root Access", ["Eve"]),
    ("Null Pointers", ["Fay", "Gus", "Hal"]), ("Merge Conflict", ["Ida"]), ("Stack Smash", ["Jo", "Kai"]),
    ("Hot Path", ["Lu"]),
)
LATE_TEAM = ("Cold Start", ["Max", "Nia"])


@dataclass(frozen=True)
class Ports:
    """Private ports for this stack. Never the production 8000/8100/8200/6000."""

    web: int = 8330
    publish: int = 8331
    admin: int = 8332
    engine: int = 6330
    practice: int = 6331

    def all(self) -> tuple[int, ...]:
        return (self.web, self.publish, self.admin, self.engine, self.practice)


@dataclass(frozen=True)
class AcceptancePolicy:
    """How long the main and practice games run, in wall minutes."""

    main_game_min: float = 3.0
    practice_game_min: float = 2.0
    practice_wait_s: float = 600.0


@dataclass(frozen=True)
class Upload:
    status: int
    reply: dict[str, Any]

    @property
    def hash(self) -> str:
        return str(self.reply.get("hash") or "")

    @property
    def errors_text(self) -> str:
        return " ".join(str(error) for error in self.reply.get("errors") or [])


# ---- pure checks over replies -----------------------------------------------------------


def is_workshop_key(key: str | None, slot: str | None) -> bool:
    """A team key is ccworkshop_<the nation slug it was given>."""
    return bool(key) and bool(slot) and key == f"ccworkshop_{slot}" and bool(KEY_PATTERN.match(key))


def defines_act(source: str) -> bool:
    """The starter must parse and define act at top level."""
    import ast

    tree = ast.parse(source)
    return any(isinstance(node, ast.FunctionDef) and node.name == "act" for node in tree.body)


def openapi_paths(spec: dict[str, Any]) -> set[str]:
    return set((spec or {}).get("paths") or {})


def missing_participant_routes(paths: set[str]) -> list[str]:
    return [route for route in PARTICIPANT_ROUTES if route not in paths]


def leaked_admin_routes(paths: set[str]) -> list[str]:
    return sorted(path for path in paths if path.startswith("/api/admin"))


# ---- HTTP helpers that a participant would use ------------------------------------------


def raw_upload(web: str, key: str | None, source: bytes, *, key_in_url: bool = False) -> Upload:
    url = f"{web}/api/submit" + (f"?key={key}" if key_in_url and key else "")
    status, reply = http_json("POST", url, key=None if key_in_url else key, data=source, content_type="text/x-python")
    return Upload(status, reply if isinstance(reply, dict) else {"raw": reply})


def form_upload(web: str, key: str, source: bytes) -> Upload:
    status, reply = upload_bot(web, key, source)
    return Upload(status, reply if isinstance(reply, dict) else {"raw": reply})


def form_without_bot_field(web: str, key: str) -> int:
    boundary = uuid.uuid4().hex
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"code\"\r\n\r\nprint(1)\r\n--{boundary}--\r\n").encode()
    status, _ = http("POST", f"{web}/api/submit", key=key, data=body, content_type=f"multipart/form-data; boundary={boundary}")
    return status


def join(web: str, name: str, members: list[str]) -> tuple[int, dict[str, Any]]:
    status, reply = http_json("POST", f"{web}/api/join", body={"name": name, "members": members})
    return status, reply if isinstance(reply, dict) else {}


def admin_call(web: str, admin_key: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
    return http_json("POST", f"{web}{path}", key=admin_key, body=body if body is not None else {})


def wait_until(predicate, timeout_s: float, every_s: float = 5.0):
    """Poll ``predicate`` until it returns something truthy, or ``None`` after ``timeout_s``."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(every_s)
    return None


# ---- stack ------------------------------------------------------------------------------


def write_env(home: Path, ports: Ports, policy: AcceptancePolicy, pyrogenesis: str) -> dict[str, str]:
    """ops/env.example with this stack's ports and a private HOME; returns the sourced env."""
    data = home / ".local" / "share" / "arena"
    env_dir = home / ".config" / "arena"
    env_dir.mkdir(parents=True, exist_ok=True)
    overrides = {
        "ARENA_WEB_PORT": str(ports.web),
        "ARENA_PUBLISH_PORT": str(ports.publish),
        "ARENA_ADMIN_PORT": str(ports.admin),
        "ARENA_RUNNER_WS": f"ws://127.0.0.1:{ports.publish}",
        "ARENA_RUNNER_ADMIN": f"http://127.0.0.1:{ports.admin}",
        "ARENA_ORDERS_URL": f"http://127.0.0.1:{ports.admin}",
        "ARENA_ARCHIVE_DIR": str(data / "archive"),
        "ARENA_BACKUP_DIR": str(data / "backups"),
        "ARENA_ROUND_COUNTDOWN": "3600",
        "ARENA_AUTO_NEXT": "0",
        "PYROGENESIS": pyrogenesis,
        "ARENA_ROUND_LIMIT_MIN": f"{policy.main_game_min:g}",
        "ARENA_SCRIMMAGE": "1",
        "ARENA_SCRIMMAGE_PORT": str(ports.practice),
        "ARENA_SCRIMMAGE_LIMIT_MIN": f"{policy.practice_game_min:g}",
        # Explicit engine port: the ops wrappers derive 6000 + letter, which cannot reach 6330.
        "ARENA_RUNNER_CMD": f"{sys.executable} -m runner.service --config match/eight.json --game-port {ports.engine}",
    }
    text = (ROOT / "ops" / "env.example").read_text()
    text = text.replace('ARENA_WEB_CMD="python ', f'ARENA_WEB_CMD="{sys.executable} ')
    text += "\n# --- acceptance overrides ---\n" + "".join(f'{name}="{value}"\n' for name, value in overrides.items())
    (env_dir / "env").write_text(text)
    os.chmod(env_dir / "env", 0o600)
    sourced = subprocess.run(
        ["bash", "-c", f"set -a; HOME={home}; source {env_dir / 'env'}; env -0"], capture_output=True, check=True
    ).stdout.split(b"\0")
    return dict(line.decode().split("=", 1) for line in sourced if b"=" in line)


def engine_argv(pyrogenesis: str, port: int, is_practice: bool) -> list[str]:
    argv = [pyrogenesis, f"-rl-interface=127.0.0.1:{port}", "-mod=public", "-mod=user", "-autostart-nonvisual", "-autostart=scenarios/arcadia"]
    return ["nice", "-n", "10", *argv] if is_practice else argv


def start_stack(stack: Stack, env: dict[str, str], ports: Ports, pyrogenesis: str) -> bool:
    data_root = Path(env["HOME"]) / ".local" / "share" / "0ad"
    for folder in ("replays/0.28.0", "saves", "logs"):
        (data_root / folder).mkdir(parents=True, exist_ok=True)
    stack.start("engine", engine_argv(pyrogenesis, ports.engine, False))
    stack.start("practice-engine", engine_argv(pyrogenesis, ports.practice, True))
    engines_up = wait_for_port(ports.engine, 120) and wait_for_port(ports.practice, 120)
    runner_cmd = env["ARENA_RUNNER_CMD"].split()
    stack.start("runner", ["bash", "-c", f"set -a; source {Path(env['HOME']) / '.config/arena/env'}; exec {' '.join(runner_cmd)}"])
    stack.start("web", ["bash", "ops/bin/run-web.sh"])
    return engines_up and wait_for(f"http://127.0.0.1:{ports.admin}/status", 90) and wait_for(f"http://127.0.0.1:{ports.web}/api/health", 90)


# ---- the walk-through ---------------------------------------------------------------------


def run(web: str, runner_admin: str, admin_key: str, policy: AcceptancePolicy, report: Report) -> None:
    check = report.record

    # 1. pages, docs, files a participant reads before joining
    join_page_status, join_page = http("GET", f"{web}/join")
    check("1.0 /join page loads", join_page_status == 200 and b"<form" in join_page.lower(), f"http={join_page_status}")
    status, rules = http("GET", f"{web}{RULES_PATH}")
    rules_text = rules.decode(errors="replace")
    check("1.0 /bot/AGENTS.md served with this server's URL filled in",
          status == 200 and "{{ARENA_URL}}" not in rules_text and web in rules_text, f"http={status}")
    status, starter = http("GET", f"{web}{STARTER_PATH}")
    check("1.0 starter bot parses and defines act", status == 200 and defines_act(starter.decode()), f"http={status} bytes={len(starter)}")
    status, submit_tool = http("GET", f"{web}/bot/submit.py")
    check("1.0 /bot/submit.py served", status == 200 and b"X-Team-Key" in submit_tool, f"http={status}")
    docs_status, _ = http("GET", f"{web}/docs")
    spec_status, spec = http_json("GET", f"{web}/openapi.json")
    paths = openapi_paths(spec)
    missing, leaked = missing_participant_routes(paths), leaked_admin_routes(paths)
    check("1.0 /docs lists every participant route and hides admin", docs_status == 200 and spec_status == 200 and not missing and not leaked,
          f"docs={docs_status} missing={missing} admin_leaked={leaked[:3]}")

    # 1. join: blank, success, name taken, full, join an existing team
    status, before = http_json("GET", f"{web}/api/join")
    check("1.1 /api/join shows 8 free nations", status == 200 and before.get("slots_free") == 8, f"http={status} {json.dumps(before)[:120]}")
    blank_status, blank = join(web, "  ", ["Ada"])
    check("1.2 blank team name refused", blank_status == 400 and not blank.get("ok"), f"http={blank_status} {blank.get('error')}")
    keys_by_slot: dict[str, str] = {}
    ids_by_slot: dict[str, int] = {}
    names_by_slot: dict[str, str] = {}
    first_reply: dict[str, Any] = {}
    for name, members in TEAMS:
        status, reply = join(web, name, members)
        slot = (reply.get("team") or {}).get("slot")
        if status == 200 and slot:
            keys_by_slot[slot], ids_by_slot[slot], names_by_slot[slot] = reply["key"], int(reply["team"]["id"]), name
            first_reply = first_reply or reply
    all_keys_ok = all(is_workshop_key(key, slot) for slot, key in keys_by_slot.items())
    prompt = str(first_reply.get("prompt") or "")
    first_key = str(first_reply.get("key") or "")
    check("1.3 seven teams join; nation, key ccworkshop_<nation>, team page and prompt shown",
          len(keys_by_slot) == 7 and all_keys_ok and first_reply.get("team_page") == f"/t/{first_key}" and first_key in prompt and "X-Team-Key" in prompt,
          f"slots={sorted(keys_by_slot)} keys_ok={all_keys_ok} prompt_has_key={first_key in prompt}")
    taken_status, taken = join(web, "night OWLS", ["Zed"])
    check("1.4 name taken (any case) refused with 409", taken_status == 409 and taken.get("code") == "name_taken", f"http={taken_status} {taken.get('error')}")
    late_status, late = join(web, *LATE_TEAM)
    late_slot = (late.get("team") or {}).get("slot")
    if late_status == 200 and late_slot:
        keys_by_slot[late_slot], ids_by_slot[late_slot], names_by_slot[late_slot] = late["key"], int(late["team"]["id"]), LATE_TEAM[0]
    full_status, full = join(web, "Ninth Team", ["Zed"])
    lists_teams = "Night Owls" in json.dumps(full.get("teams"))
    says_join_existing = "existing" in str(full.get("error")).lower() or "existing" in json.dumps(full.get("problems")).lower()
    check("1.5 arena full: 409, says join an existing team, lists teams (no keys)",
          full_status == 409 and full.get("code") == "arena_full" and lists_teams and says_join_existing and "ccworkshop_" not in json.dumps(full),
          f"http={full_status} code={full.get('code')} lists={lists_teams} says_existing={says_join_existing} error={full.get('error')!r}")
    if len(keys_by_slot) != 8:
        return
    rome_like = sorted(keys_by_slot)[0]
    key = keys_by_slot[rome_like]

    # 1. the team page and own team record
    page_status, page = http("GET", f"{web}/t/{key}")
    bad_page_status, _ = http("GET", f"{web}/t/ccworkshop_nope")
    team_status, team = http_json("GET", f"{web}/api/team", key=key)
    wrong_status, _ = http_json("GET", f"{web}/api/team", key="ccworkshop_nope")
    check("1.6 team page opens with the key; bad key 403; /api/team shows name, members, nation",
          page_status == 200 and bad_page_status == 403 and team_status == 200 and (team.get("team") or {}).get("name") == names_by_slot[rome_like]
          and team.get("slot") == rome_like and wrong_status == 403,
          f"page={page_status} bad={bad_page_status} api={team_status} wrong={wrong_status} name={(team.get('team') or {}).get('name')}")

    # 3. submit loop: every status in the flowchart
    good = starter
    uploader = keys_by_slot[sorted(keys_by_slot)[1]]
    accepted = raw_upload(web, uploader, good)
    check("3.1 valid upload (raw body) accepted, queued for round 1",
          accepted.status == 200 and accepted.reply.get("status") == "accepted" and accepted.reply.get("queued_for_round") == 1,
          f"http={accepted.status} {json.dumps(accepted.reply)[:200]}")
    syntax = raw_upload(web, uploader, b"import arena\n\ndef act(view)\n    return []\n")
    check("3.2 syntax error: 422 naming the line (general.py:3: ...)", syntax.status == 422 and "general.py:3:" in syntax.errors_text, f"http={syntax.status} {syntax.errors_text[:160]}")
    no_act = raw_upload(web, uploader, b"import arena\n\ndef decide(view):\n    return []\n")
    check("3.3 no act function: 422", no_act.status == 422 and "act" in no_act.errors_text, f"http={no_act.status} {no_act.errors_text[:160]}")
    forbidden = raw_upload(web, uploader, b"import socket\n\ndef act(view):\n    return []\n")
    check("3.4 forbidden import: 422", forbidden.status == 422 and "socket" in forbidden.errors_text, f"http={forbidden.status} {forbidden.errors_text[:160]}")
    status, live = http_json("GET", f"{web}/api/bot", key=uploader)
    check("3.5 a rejected upload leaves the accepted bot live", status == 200 and (live.get("current") or {}).get("hash") == accepted.hash,
          f"live={(live.get('current') or {}).get('hash', '')[:12]} accepted={accepted.hash[:12]}")

    sizer = keys_by_slot[sorted(keys_by_slot)[2]]
    big_zip_body = b"# pad\n" * (2 * 1024 * 1024 // 6 + 10)
    too_big = raw_upload(web, sizer, big_zip_body)
    big_py = raw_upload(web, sizer, b"def act(view):\n    return []\n" + b"#" * (1024 * 1024 + 10) + b"\n")
    check("3.6 too big: 413 over 2 MB, and 413 for a general.py over 1 MB (as AGENTS.md says)",
          too_big.status == 413 and big_py.status == 413, f"over 2 MB http={too_big.status}; 1 MB+ general.py http={big_py.status} {big_py.errors_text[:100]}")
    wrong_key = raw_upload(web, "ccworkshop_nope", good)
    no_key = raw_upload(web, None, good)
    url_key = raw_upload(web, sizer, good, key_in_url=True)
    check("3.7 wrong key / no key / key only in the URL: 403", wrong_key.status == no_key.status == url_key.status == 403,
          f"wrong={wrong_key.status} none={no_key.status} url={url_key.status}")
    missing_field = form_without_bot_field(web, sizer)
    form = form_upload(web, sizer, good)
    check("3.8 multipart: field 'bot' accepted, other field 400", form.status == 200 and missing_field == 400, f"bot={form.status} other={missing_field}")

    rate_team = keys_by_slot[sorted(keys_by_slot)[3]]
    rate_statuses = [raw_upload(web, rate_team, good + f"\n# {index}\n".encode()) for index in range(7)]
    limited = rate_statuses[-1]
    check("3.9 seventh upload in a minute: 429 (6 per minute per team)",
          [upload.status for upload in rate_statuses[:6]] == [200] * 6 and limited.status == 429, f"{[upload.status for upload in rate_statuses]}")

    # everyone else uploads once so the round has eight passing bots
    newest_by_slot: dict[str, str] = {}
    for slot, team_key in keys_by_slot.items():
        if team_key in (rate_team,):
            newest_by_slot[slot] = rate_statuses[5].hash
            continue
        upload = raw_upload(web, team_key, good + f"\n# {slot}\n".encode())
        newest_by_slot[slot] = upload.hash

    # 3b. the practice lane plays the newest upload
    practice_team = sorted(keys_by_slot)[4]

    def practice_game() -> dict[str, Any] | None:
        """The newest practice game that played this team's newest upload (a game already
        running when the upload landed fairly plays the previous bot)."""
        status, reply = http_json("GET", f"{web}/api/scrimmages", key=keys_by_slot[practice_team])
        games = (reply or {}).get("scrimmages") or [] if status == 200 else []
        return next((game for game in games if game.get("bot_hash") == newest_by_slot[practice_team]), None)

    # 4. main round: start, upload during it, orders, feeds
    status, started = admin_call(web, admin_key, "/api/admin/round/start")
    check("4.1 admin Start now: round 1 live", status == 200, f"http={status} {json.dumps(started)[:160]}")
    time.sleep(20)
    queued_team = sorted(keys_by_slot)[5]
    queued = raw_upload(web, keys_by_slot[queued_team], good + b"\n# changed during round 1\n")
    status, bot_reply = http_json("GET", f"{web}/api/bot", key=keys_by_slot[queued_team])
    check("4.2 upload during the main game: 200, queued for round 2, /api/bot says round 2",
          queued.status == 200 and queued.reply.get("queued_for_round") == 2 and "round 2" in str(queued.reply.get("note"))
          and bot_reply.get("queued_for_round") == 2 and (bot_reply.get("current") or {}).get("hash") == queued.hash,
          f"http={queued.status} queued_for_round={queued.reply.get('queued_for_round')} api_bot={bot_reply.get('queued_for_round')}")
    newest_by_slot[queued_team] = queued.hash
    state_status, state = http_json("GET", f"{web}/api/state", key=key)
    own_unit = next((unit["id"] for unit in (state or {}).get("units") or []), None)
    check("4.3 /api/state is this team's fogged view", state_status == 200 and (state.get("me") or {}).get("team") == rome_like and own_unit is not None,
          f"http={state_status} me={(state.get('me') or {}).get('team')}")
    mixed_status, mixed = http_json("POST", f"{web}/api/orders", key=key, body={"orders": [
        {"type": "gather", "entities": [own_unit], "target": 987654321},
        {"type": "stop", "entities": [own_unit]},
    ]})

    def reject_seen() -> bool:
        _, rejects = http_json("GET", f"{web}/api/rejects", key=key)
        _, errors = http_json("GET", f"{web}/api/errors", key=key)
        return "987654321" in json.dumps(rejects) or "987654321" in json.dumps(errors)

    seen = wait_until(reject_seen, 30, 3)
    check("4.4 a bad order is rejected alone and shows on the rejects/errors feed",
          mixed_status == 200 and (mixed or {}).get("accepted") == 2 and bool(seen), f"http={mixed_status} accepted={(mixed or {}).get('accepted')} in_feed={bool(seen)}")
    other_status, _ = http_json("GET", f"{web}/api/rejects?key={key}")
    check("4.5 /api/rejects and /api/errors also accept ?key= for reading", other_status == 200, f"http={other_status}")

    game = wait_until(practice_game, policy.practice_wait_s, 10)
    _, all_games = http_json("GET", f"{web}/api/scrimmages", key=keys_by_slot[practice_team])
    starter_versions = [g.get("version_no") for g in (all_games or {}).get("scrimmages") or [] if g.get("bot_hash") is None]
    check("3b practice result appears for the newest upload (bot_hash), starter games are version 0",
          bool(game) and game.get("version_no", 0) >= 1 and all(version == 0 for version in starter_versions),
          f"game={json.dumps(game)[:200]} newest={newest_by_slot[practice_team][:12]} starter_versions={starter_versions}")

    def main_ended() -> bool:
        _, status_reply = http_json("GET", f"{runner_admin}/status")
        return (status_reply or {}).get("phase") == "ended"

    wait_until(main_ended, policy.main_game_min * 60 + 240, 10)
    _, status_reply = http_json("GET", f"{runner_admin}/status")
    main_match = (status_reply or {}).get("match")
    check("4.6 main round ends at its time limit", (status_reply or {}).get("phase") == "ended", f"match={main_match} phase={(status_reply or {}).get('phase')}")

    # 5. next round pins the queued upload
    open_status, _ = admin_call(web, admin_key, "/api/admin/round/open")
    start_status, _ = admin_call(web, admin_key, "/api/admin/round/start")
    _, panel = http_json("GET", f"{web}/api/admin/round", key=admin_key)
    pin = next((pin for pin in (panel or {}).get("pins") or [] if pin.get("team") == queued_team), {})
    check("5.1 round 2 pins the upload queued during round 1",
          open_status == 200 and start_status == 200 and pin.get("sha", "-")[:12] == queued.hash[:12],
          f"open={open_status} start={start_status} pin={pin.get('sha', '')[:12]} queued={queued.hash[:12]}")
    admin_call(web, admin_key, "/api/admin/action/end")

    # 5. history, replays, SQL, stats by team name
    status, replays = http_json("GET", f"{web}/api/replays", key=key)
    zip_status, zip_bytes = http("GET", f"{web}/api/replays/{main_match}.zip", key=key, timeout_s=60)
    check("5.2 replay list and zip download", status == 200 and main_match in json.dumps(replays) and zip_status == 200 and zip_bytes[:2] == b"PK",
          f"list={status} zip={zip_status} bytes={len(zip_bytes)}")
    sql_status, sql = http_json("POST", f"{web}/api/data/sql", key=key, body={"sql": "SELECT name, kind, games FROM team_records ORDER BY name"})
    write_status, _ = http_json("POST", f"{web}/api/data/sql", key=key, body={"sql": "DELETE FROM team_records"})
    check("5.3 SQL: stats by team name; writes refused", sql_status == 200 and "Night Owls" in json.dumps(sql) and write_status in (400, 403),
          f"http={sql_status} write={write_status} {json.dumps(sql)[:160]}")
    status, history = http_json("GET", f"{web}/api/history/matches", key=key)
    check("5.4 /api/history/matches lists the main game", status == 200 and str(main_match) in json.dumps(history), f"http={status}")

    # admin flows
    team_id = ids_by_slot[rome_like]
    show_status, shown = admin_call(web, admin_key, f"/api/admin/teams/{team_id}/show-key")
    check("A.1 show key", show_status == 200 and shown.get("key") == key, f"http={show_status} key_ok={shown.get('key') == key}")
    rename_taken_status, _ = admin_call(web, admin_key, f"/api/admin/teams/{team_id}/rename", {"name": "Byte Club"})
    rename_status, renamed = admin_call(web, admin_key, f"/api/admin/teams/{team_id}/rename", {"name": "Owls Renamed"})
    check("A.2 rename (409 when taken)", rename_taken_status == 409 and rename_status == 200, f"taken={rename_taken_status} ok={rename_status}")
    free_status, _ = admin_call(web, admin_key, f"/api/admin/teams/{team_id}/free")
    _, after_free = http_json("GET", f"{web}/api/join")
    old_key_status, _ = http_json("GET", f"{web}/api/team", key=key)
    rejoin_status, rejoined = join(web, "Fresh Team", ["Oz"])
    check("A.3 free a slot: /join offers it again and a new team gets that nation",
          free_status == 200 and after_free.get("slots_free") == 1 and rejoin_status == 200 and (rejoined.get("team") or {}).get("slot") == rome_like,
          f"free={free_status} slots_free={after_free.get('slots_free')} rejoin={rejoin_status} slot={(rejoined.get('team') or {}).get('slot')} old_key_api_team={old_key_status}")
    sit_status, _ = admin_call(web, admin_key, "/api/admin/empty-slot-mode", {"mode": "sit_out"})
    starter_status, starter_mode = admin_call(web, admin_key, "/api/admin/empty-slot-mode", {"mode": "starter"})
    bad_mode_status, _ = admin_call(web, admin_key, "/api/admin/empty-slot-mode", {"mode": "chaos"})
    check("A.4 empty-slot mode: starter fill / sit out", sit_status == 200 and starter_status == 200 and starter_mode.get("empty_slot_mode") == "starter" and bad_mode_status == 400,
          f"sit_out={sit_status} starter={starter_status} bad={bad_mode_status}")
    pause_status, _ = admin_call(web, admin_key, "/api/admin/scrimmage/pause")
    _, lane = http_json("GET", f"{runner_admin}/scrimmage")
    resume_status, _ = admin_call(web, admin_key, "/api/admin/scrimmage/resume")
    check("A.5 pause and resume the practice lane", pause_status == 200 and bool((lane or {}).get("paused")) and resume_status == 200,
          f"pause={pause_status} paused={(lane or {}).get('paused')} resume={resume_status}")
    team_admin_status, _ = http_json("GET", f"{web}/api/admin/teams", key=keys_by_slot[sorted(keys_by_slot)[1]])
    check("A.6 a team key cannot use admin routes", team_admin_status == 403, f"http={team_admin_status}")

    # 1. join rate limit last: it locks this address out for a while
    statuses = [join(web, f"Spam {index}", ["X"])[0] for index in range(40)]
    _, limited_join = join(web, "One More", ["X"])
    check("1.7 join flood: 429 with retry_after", 429 in statuses and int(limited_join.get("retry_after") or 0) > 0,
          f"statuses={sorted(set(statuses))} retry_after={limited_join.get('retry_after')}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dir", default=str(Path.home() / ".cache" / "arena-sdk"))
    parser.add_argument("--pyrogenesis", default=str(Path.home() / ".local/opt/0ad-r28/squashfs-root/usr/bin/pyrogenesis"))
    parser.add_argument("--main-min", type=float, default=AcceptancePolicy.main_game_min)
    parser.add_argument("--keep-data", action="store_true")
    args = parser.parse_args(argv)
    ports = Ports()
    policy = AcceptancePolicy(main_game_min=args.main_min)
    base = Path(args.dir)
    if not args.keep_data and base.exists():
        subprocess.run(["chmod", "-R", "u+w", str(base)], check=False)
        shutil.rmtree(base)
    home, logs = base / "home", base / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    busy = [port for port in ports.all() if not port_is_free(port)]
    if busy:
        print(f"ports busy: {busy}", file=sys.stderr)
        return 2
    env = write_env(home, ports, policy, args.pyrogenesis)
    install_user_mod(home)
    report = Report()
    stack = Stack(home, logs)
    try:
        is_up = start_stack(stack, env, ports, args.pyrogenesis)
        keys = json.loads(Path(env["ARENA_KEYS_FILE"]).read_text()) if Path(env["ARENA_KEYS_FILE"]).exists() else {}
        if report.record("0 stack up on private ports", is_up and bool(keys.get("admin")), f"ports={ports.all()}"):
            run(f"http://127.0.0.1:{ports.web}", f"http://127.0.0.1:{ports.admin}", keys["admin"], policy, report)
    finally:
        stack.stop()
    print("\n=== acceptance ===")
    for step, is_passed, detail in report.steps:
        print(f"{'PASS' if is_passed else 'FAIL'}  {step}  {'' if is_passed else detail}")
    (base / "report.json").write_text(json.dumps({"steps": report.steps}, indent=2))
    return 0 if all(is_passed for _, is_passed, _ in report.steps) else 1


if __name__ == "__main__":
    sys.exit(main())
