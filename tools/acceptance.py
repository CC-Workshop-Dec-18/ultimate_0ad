"""Black-box acceptance test of the participant workflow (WORKFLOW.md, sections 1 to 6).

Starts its own stack on private ports, then plays the participant: only HTTP, only what a
participant sees (pages, /docs, /openapi.json, /bot/AGENTS.md, the team API). There are no team
keys: a team is its slug (``?team=rome``, or the slug where a key used to go). Participants send
prompts; a bot *file* upload takes the admin key, so the upload checks act as the organiser.
The admin flows use the admin key, as the organiser would from the admin card.

    python tools/acceptance.py                      # web :8330, runner :8331/:8332, engine :6330
    python tools/acceptance.py --match-min 2 --keep-data

Data lives under ~/.cache/arena-sdk (a private HOME), never the real keys, data or ports.
Every process it starts is stopped at the end. Exit 0 only if every check passed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.parse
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

STARTER_PATH = "/bot/starter/strategy.py"
RULES_PATH = "/bot/AGENTS.md"
PARTICIPANT_ROUTES = (
    "/api/join", "/api/team", "/api/submit", "/api/bot", "/api/bot/source", "/api/state", "/api/errors",
    "/api/rejects", "/api/orders", "/api/replays", "/api/data/sql", "/api/rounds", "/api/rounds/{round_no}",
    "/api/rounds/{round_no}/bots", "/api/tournament/standings",
)
NATION_ORDER = ("rome", "athens", "sparta", "gaul", "carthage", "persia", "maurya", "britain")


@dataclass(frozen=True)
class Ports:
    """Private ports for this stack. Never the production 8000/8100/8200/6000."""

    web: int = 8330
    publish: int = 8331
    admin: int = 8332
    engine: int = 6330

    def all(self) -> tuple[int, ...]:
        return (self.web, self.publish, self.admin, self.engine)


@dataclass(frozen=True)
class AcceptancePolicy:
    """Tournament timing and team sizes for a short run (wall minutes, people)."""

    rounds: int = 2
    match_min: float = 2.0
    review_min: float = 1.5
    team_size_max: int = 2
    match_wait_s: float = 420.0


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


def raw_upload(web: str, key: str | None, team: str, source: bytes, *, key_in_url: bool = False) -> Upload:
    """A raw-body upload for `team`. Only the admin key may upload a file (participants send prompts)."""
    query = urllib.parse.urlencode({"team": team, "name": "Acceptance", **({"key": key} if key_in_url and key else {})})
    status, reply = http_json("POST", f"{web}/api/submit?{query}", key=None if key_in_url else key, data=source, content_type="text/x-python")
    return Upload(status, reply if isinstance(reply, dict) else {"raw": reply})


def form_upload(web: str, admin_key: str, team: str, source: bytes) -> Upload:
    status, reply = upload_bot(web, admin_key, team, source, name="Ada")
    return Upload(status, reply if isinstance(reply, dict) else {"raw": reply})


def form_without_bot_field(web: str, admin_key: str, team: str) -> int:
    boundary = uuid.uuid4().hex
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"code\"\r\n\r\nprint(1)\r\n--{boundary}--\r\n").encode()
    status, _ = http("POST", f"{web}/api/submit?team={team}", key=admin_key, data=body, content_type=f"multipart/form-data; boundary={boundary}")
    return status


def join(web: str, name: str, team: str) -> tuple[int, dict[str, Any]]:
    """One person joins a pre-named team by slug, or "anywhere"."""
    status, reply = http_json("POST", f"{web}/api/join", body={"name": name, "team": team})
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
        "PYROGENESIS": pyrogenesis,
        "ARENA_ROUNDS": str(policy.rounds),
        "ARENA_MATCH_MIN": f"{policy.match_min:g}",
        "ARENA_REVIEW_MIN": f"{policy.review_min:g}",
        "ARENA_TEAM_COUNT": "8",
        "ARENA_TEAM_SIZE_MAX": str(policy.team_size_max),
        "ARENA_PRACTICE": "0",
        "ARENA_SCRIMMAGE": "0",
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


def engine_argv(pyrogenesis: str, port: int) -> list[str]:
    return [pyrogenesis, f"-rl-interface=127.0.0.1:{port}", "-mod=public", "-mod=user", "-autostart-nonvisual", "-autostart=scenarios/arcadia"]


def start_stack(stack: Stack, env: dict[str, str], ports: Ports, pyrogenesis: str) -> bool:
    data_root = Path(env["HOME"]) / ".local" / "share" / "0ad"
    for folder in ("replays/0.28.0", "saves", "logs"):
        (data_root / folder).mkdir(parents=True, exist_ok=True)
    stack.start("engine", engine_argv(pyrogenesis, ports.engine))
    engines_up = wait_for_port(ports.engine, 120)
    runner_cmd = env["ARENA_RUNNER_CMD"].split()
    stack.start("runner", ["bash", "-c", f"set -a; source {Path(env['HOME']) / '.config/arena/env'}; exec {' '.join(runner_cmd)}"])
    stack.start("web", ["bash", "ops/bin/run-web.sh"])
    return engines_up and wait_for(f"http://127.0.0.1:{ports.admin}/status", 90) and wait_for(f"http://127.0.0.1:{ports.web}/api/health", 90)


# ---- the walk-through ---------------------------------------------------------------------


def tournament_stage(web: str, key: str) -> dict[str, Any]:
    _, rounds = http_json("GET", f"{web}/api/rounds", key=key)
    return (rounds or {}).get("tournament") or {}


def run(web: str, runner_admin: str, admin_key: str, policy: AcceptancePolicy, report: Report) -> None:
    check = report.record

    # 1. pages, docs, files a participant reads before joining
    join_page_status, join_page = http("GET", f"{web}/join")
    check("1.0 /join page loads", join_page_status == 200 and b"anywhere" in join_page.lower(), f"http={join_page_status}")
    status, rules = http("GET", f"{web}{RULES_PATH}")
    rules_text = rules.decode(errors="replace")
    check("1.0 /bot/AGENTS.md served with this server's URL filled in",
          status == 200 and "{{ARENA_URL}}" not in rules_text and web in rules_text, f"http={status}")
    status, starter = http("GET", f"{web}{STARTER_PATH}")
    check("1.0 starter bot parses and defines act", status == 200 and defines_act(starter.decode()), f"http={status} bytes={len(starter)}")
    status, submit_tool = http("GET", f"{web}/bot/submit.py")
    check("1.0 /bot/submit.py served (an organiser tool: the admin key, a team and a name)",
          status == 200 and b"ARENA_ADMIN_KEY" in submit_tool and b"X-Team-Key" not in submit_tool, f"http={status}")
    docs_status, _ = http("GET", f"{web}/docs")
    spec_status, spec = http_json("GET", f"{web}/openapi.json")
    paths = openapi_paths(spec)
    missing, leaked = missing_participant_routes(paths), leaked_admin_routes(paths)
    check("1.0 /docs lists every participant route and hides admin", docs_status == 200 and spec_status == 200 and not missing and not leaked,
          f"docs={docs_status} missing={missing} admin_leaked={leaked[:3]}")

    # 1. join: pre-named teams, pick one with room or "anywhere", full team, all full
    status, before = http_json("GET", f"{web}/api/join")
    slugs = [team["slug"] for team in (before or {}).get("teams") or []]
    check("1.1 /api/join lists the 8 pre-named teams with room, no keys",
          status == 200 and tuple(slugs) == NATION_ORDER and before.get("size_max") == policy.team_size_max and "ccworkshop_" not in json.dumps(before),
          f"http={status} teams={slugs} size_max={before.get('size_max')}")
    count_status, _ = admin_call(web, admin_key, "/api/admin/team-count", {"count": 2})
    _, two = http_json("GET", f"{web}/api/join")
    check("A.0 admin opens 2 teams before the tournament", count_status == 200 and len(two.get("teams") or []) == 2, f"http={count_status} teams={len(two.get('teams') or [])}")
    blank_status, blank = join(web, "  ", "rome")
    unknown_status, unknown = join(web, "Ada", "atlantis")
    check("1.2 blank name and unknown team refused (400)", blank_status == 400 and unknown_status == 400,
          f"blank={blank_status} {blank.get('code')} unknown={unknown_status} {unknown.get('code')}")
    people: dict[str, dict[str, Any]] = {}
    for name, team in (("Ada", "rome"), ("Ben", "rome")):
        status, reply = join(web, name, team)
        people[name] = reply
    ada = people["Ada"]
    prompt = str(ada.get("prompt") or "")
    check("1.3 pick a team: no key, the public team page /team/rome, prompt, Slack and Linear shown",
          "key" not in ada and "ccworkshop_" not in json.dumps(ada) and ada.get("team_page") == "/team/rome" and bool(prompt) and "{{" not in prompt
          and ada.get("slack_channel") == "#team-rome" and bool(ada.get("linear_project")),
          f"keys={'key' in ada} page={ada.get('team_page')} slack={ada.get('slack_channel')} linear={ada.get('linear_project')}")
    full_status, full = join(web, "Cy", "rome")
    taken_status, taken = join(web, "ada", "athens")
    check("1.4 full team (409 team_full, lists teams) and name taken in any case (409)",
          full_status == 409 and full.get("code") == "team_full" and bool(full.get("teams")) and taken_status == 409 and taken.get("code") == "name_taken",
          f"full={full_status} {full.get('code')} taken={taken_status} {taken.get('code')}")
    anywhere_status, anywhere = join(web, "Cy", "anywhere")
    join(web, "Dee", "anywhere")
    check("1.5 put me anywhere: the open team with the fewest people", anywhere_status == 200 and (anywhere.get("team") or {}).get("slug") == "athens",
          f"http={anywhere_status} team={(anywhere.get('team') or {}).get('slug')}")
    all_full_status, all_full = join(web, "Eve", "anywhere")
    raise_status, _ = admin_call(web, admin_key, "/api/admin/team-size", {"size": 3})
    after_raise_status, after_raise = join(web, "Eve", "anywhere")
    check("1.6 every open team full (409 all_full); admin raises the size; then the join works",
          all_full_status == 409 and all_full.get("code") == "all_full" and raise_status == 200 and after_raise_status == 200,
          f"all_full={all_full_status} {all_full.get('code')} raise={raise_status} rejoin={after_raise_status} error={all_full.get('error')!r}")
    reopen_status, _ = admin_call(web, admin_key, "/api/admin/team-count", {"count": 8})
    _, eight = http_json("GET", f"{web}/api/join")
    check("A.0 admin opens all 8 teams again", reopen_status == 200 and len(eight.get("teams") or []) == 8, f"http={reopen_status}")
    teams_status, admin_teams = http_json("GET", f"{web}/api/admin/teams", key=admin_key)
    show_key_status, _ = admin_call(web, admin_key, "/api/admin/teams/rome/show-key")
    check("A.1 admin team list has no keys or PINs, and show-key is gone",
          teams_status == 200 and "ccworkshop_" not in json.dumps(admin_teams) and show_key_status in (404, 405),
          f"http={teams_status} show_key={show_key_status}")
    # No team secrets: a team is its slug, on the page path and where a key used to go.
    keys_by_slot = {slug: slug for slug in NATION_ORDER}
    key = keys_by_slot["rome"]

    page_status, _ = http("GET", f"{web}/team/rome")
    bad_page_status, _ = http("GET", f"{web}/team/atlantis")
    old_page_status, _ = http("GET", f"{web}/t/ccworkshop_nope")
    team_status, team = http_json("GET", f"{web}/api/team?team=rome")
    which_status, _ = http_json("GET", f"{web}/api/team")
    check("1.7 public team page /team/rome opens; unknown team 404; /api/team?team=rome shows its people; no team: 400",
          page_status == 200 and bad_page_status == 404 and old_page_status == 404 and team_status == 200 and "Ada" in json.dumps(team) and which_status == 400,
          f"page={page_status} unknown={bad_page_status} old_key_page={old_page_status} api={team_status} no_team={which_status}")

    # 3. submit loop
    good = starter
    uploader = "athens"
    accepted = raw_upload(web, admin_key, uploader, good)
    check("3.1 valid upload (raw body) accepted for the next match (round 1)",
          accepted.status == 200 and accepted.reply.get("status") == "accepted" and accepted.reply.get("queued_for_round") == 1,
          f"http={accepted.status} {json.dumps(accepted.reply)[:200]}")
    syntax = raw_upload(web, admin_key, uploader, b"import arena\n\ndef act(view)\n    return []\n")
    check("3.2 syntax error: 422 naming the line (strategy.py:3: ...)", syntax.status == 422 and "strategy.py:3:" in syntax.errors_text, f"http={syntax.status} {syntax.errors_text[:160]}")
    no_act = raw_upload(web, admin_key, uploader, b"import arena\n\ndef decide(view):\n    return []\n")
    check("3.3 no act function: 422", no_act.status == 422 and "act" in no_act.errors_text, f"http={no_act.status} {no_act.errors_text[:160]}")
    forbidden = raw_upload(web, admin_key, uploader, b"import socket\n\ndef act(view):\n    return []\n")
    check("3.4 forbidden import: 422", forbidden.status == 422 and "socket" in forbidden.errors_text, f"http={forbidden.status} {forbidden.errors_text[:160]}")
    status, live = http_json("GET", f"{web}/api/bot", key=uploader)
    check("3.5 a rejected upload leaves the accepted bot live", status == 200 and (live.get("current") or {}).get("hash") == accepted.hash,
          f"live={(live.get('current') or {}).get('hash', '')[:12]} accepted={accepted.hash[:12]}")

    sizer = "sparta"
    too_big = raw_upload(web, admin_key, sizer, b"# pad\n" * (2 * 1024 * 1024 // 6 + 10))
    big_py = raw_upload(web, admin_key, sizer, b"def act(view):\n    return []\n" + b"#" * (1024 * 1024 + 10) + b"\n")
    check("3.6 too big: 413 over 2 MB, and 413 for a strategy.py over 1 MB",
          too_big.status == 413 and big_py.status == 413, f"over 2 MB http={too_big.status}; 1 MB+ strategy.py http={big_py.status}")
    team_slug = raw_upload(web, sizer, sizer, good)
    no_key = raw_upload(web, None, sizer, good)
    url_key = raw_upload(web, admin_key, sizer, good, key_in_url=True)
    check("3.7 a file upload with no key, a team slug, or the admin key only in the URL: 403 'send a prompt instead'",
          team_slug.status == no_key.status == url_key.status == 403 and "send a prompt instead" in no_key.errors_text,
          f"slug={team_slug.status} none={no_key.status} url={url_key.status} {no_key.errors_text[:120]}")
    missing_field = form_without_bot_field(web, admin_key, sizer)
    form = form_upload(web, admin_key, sizer, good)
    check("3.8 multipart: field 'bot' accepted with who sent it and the plain round note; other field 400",
          form.status == 200 and missing_field == 400 and form.reply.get("uploaded_by") == "Ada"
          and "unless someone on your team submits again before it starts" in str(form.reply.get("note")),
          f"bot={form.status} other={missing_field} by={form.reply.get('uploaded_by')} note={form.reply.get('note')!r}")
    rate_team = "gaul"
    rate_statuses = [raw_upload(web, admin_key, rate_team, good + f"\n# {index}\n".encode()) for index in range(7)]
    check("3.9 seventh upload in a minute: 429 (6 per minute per team)",
          [upload.status for upload in rate_statuses[:6]] == [200] * 6 and rate_statuses[-1].status == 429, f"{[upload.status for upload in rate_statuses]}")
    rome_source = good + b"\n# rome round 1\n"
    rome_upload = raw_upload(web, admin_key, "rome", rome_source)

    # 4. the tournament: match 1, an upload during it goes to match 2
    status, started = admin_call(web, admin_key, "/api/admin/tournament/start")
    stage = wait_until(lambda: (lambda t: t if t.get("stage") == "match" else None)(tournament_stage(web, key)), 60, 3) or {}
    check("4.1 admin starts the tournament: round 1 match", status == 200 and stage.get("round") == 1, f"http={status} stage={stage.get('stage')} round={stage.get('round')}")
    hidden_status, _ = http_json("GET", f"{web}/api/rounds/1/bots", key=key)
    hidden_view_status, _ = http_json("GET", f"{web}/api/rounds/1", key=key)
    check("4.2 during the match the reveal is closed (409)", hidden_status == 409 and hidden_view_status == 409, f"bots={hidden_status} view={hidden_view_status}")
    time.sleep(10)
    queued = raw_upload(web, admin_key, "athens", good + b"\n# changed during match 1\n")
    status, bot_reply = http_json("GET", f"{web}/api/bot", key=keys_by_slot["athens"])
    check("4.3 upload during the match: 200, queued for round 2; /api/bot agrees",
          queued.status == 200 and queued.reply.get("queued_for_round") == 2 and bot_reply.get("queued_for_round") == 2
          and (bot_reply.get("current") or {}).get("hash") == queued.hash,
          f"http={queued.status} queued_for_round={queued.reply.get('queued_for_round')} api_bot={bot_reply.get('queued_for_round')} note={queued.reply.get('note')!r}")
    state_status, state = http_json("GET", f"{web}/api/state?team=rome")
    own_unit = next((unit["id"] for unit in (state or {}).get("units") or []), None)
    public_status, public = http_json("GET", f"{web}/api/state")
    check("4.4 /api/state?team=rome is that team's fogged view; with no team, the public map",
          state_status == 200 and (state.get("me") or {}).get("team") == "rome" and own_unit is not None
          and public_status == 200 and (public or {}).get("role") == "spectator",
          f"http={state_status} me={(state.get('me') or {}).get('team')} public={public_status} {(public or {}).get('role')}")
    orders_status, orders = http_json("POST", f"{web}/api/orders", key=key, body={"orders": [{"type": "stop", "entities": [own_unit]}]})
    rejects_status, _ = http_json("GET", f"{web}/api/rejects?team=rome")
    errors_status, _ = http_json("GET", f"{web}/api/errors?team=rome")
    check("4.5 live orders are off (410: bots play only by upload); rejects and errors read by ?team=",
          orders_status == 410 and (orders or {}).get("accepted") == 0 and rejects_status == errors_status == 200,
          f"orders={orders_status} {(orders or {}).get('error')!r} rejects={rejects_status} errors={errors_status}")

    # 5. review: everything about match 1 is revealed
    review = wait_until(lambda: (lambda t: t if t.get("stage") == "review" else None)(tournament_stage(web, key)), policy.match_wait_s, 5) or {}
    check("5.0 match 1 ends (conquest or time cap) and the review opens", review.get("stage") == "review" and review.get("revealed_through") == 1,
          f"stage={review.get('stage')} revealed_through={review.get('revealed_through')} review_left_s={review.get('review_left_s')}")
    bots_status, bots = http_json("GET", f"{web}/api/rounds/1/bots", key=keys_by_slot["sparta"])
    bots_by_slot = {bot.get("slot"): bot for bot in (bots or {}).get("bots") or []}
    rome_bot = bots_by_slot.get("rome") or {}
    check("5.1 review: every pinned bot's source is shown to every team (sparta reads rome's), with who submitted it",
          bots_status == 200 and len(bots_by_slot) == 8 and rome_bot.get("sha") == rome_upload.hash and "rome round 1" in str(rome_bot.get("strategy_py"))
          and "Ada" in json.dumps(rome_bot.get("team")) and rome_bot.get("uploaded_by") == "Acceptance",
          f"http={bots_status} slots={sorted(bots_by_slot)} rome_sha={str(rome_bot.get('sha'))[:12]} upload={rome_upload.hash[:12]}")
    view_status, view = http_json("GET", f"{web}/api/rounds/1", key=keys_by_slot["sparta"])
    rejects_text = json.dumps((view or {}).get("rejects"))
    check("5.2 review: full stats, timeline, every team's rejects and the replay link",
          view_status == 200 and len((view or {}).get("teams") or []) == 8 and isinstance((view or {}).get("rejects"), (dict, list)) and bool((view or {}).get("replay")),
          f"http={view_status} teams={len((view or {}).get('teams') or [])} rejects={rejects_text[:80]} replay={(view or {}).get('replay')}")
    zip_status, zip_bytes = http("GET", f"{web}{(view or {}).get('replay') or '/api/replays/none.zip'}", key=keys_by_slot["sparta"], timeout_s=60)
    check("5.3 replay zip downloads", zip_status == 200 and zip_bytes[:2] == b"PK", f"http={zip_status} bytes={len(zip_bytes)}")
    page_status, _ = http("GET", f"{web}/rounds/1")
    standings_page, _ = http("GET", f"{web}/standings")
    spectate_page, _ = http("GET", f"{web}/spectate")
    live_page, _ = http("GET", f"{web}/live")
    check("5.4 public review page /rounds/1, /standings, /spectate and /live open",
          page_status == standings_page == spectate_page == live_page == 200,
          f"review={page_status} standings={standings_page} spectate={spectate_page} live={live_page}")
    standings_status, standings = http_json("GET", f"{web}/api/tournament/standings", key=key)
    rows = (standings or {}).get("standings") or []
    check("5.5 standings per team of people (Rome and Athens), points and members",
          standings_status == 200 and {row.get("name") for row in rows} >= {"Rome", "Athens"} and "Ada" in json.dumps(rows)
          and all("points" in row for row in rows),
          f"http={standings_status} rows={len(rows)} {json.dumps(rows[:1])[:200]}")
    sql_status, sql = http_json("POST", f"{web}/api/data/sql", key=key, body={"sql": "SELECT name, kind, games FROM team_records ORDER BY name"})
    write_status, _ = http_json("POST", f"{web}/api/data/sql", key=key, body={"sql": "DELETE FROM team_records"})
    check("5.6 SQL: stats by team; writes refused", sql_status == 200 and "Rome" in json.dumps(sql) and write_status in (400, 403),
          f"http={sql_status} write={write_status} {json.dumps(sql)[:160]}")

    # admin controls in review: pause, +2 min, next now
    pause_status, _ = admin_call(web, admin_key, "/api/admin/tournament/pause")
    paused = tournament_stage(web, key)
    time.sleep(3)
    still = tournament_stage(web, key)
    resume_status, _ = admin_call(web, admin_key, "/api/admin/tournament/resume")
    before_extend = float(tournament_stage(web, key).get("review_left_s") or 0)
    extend_status, _ = admin_call(web, admin_key, "/api/admin/tournament/extend")
    after_extend = float(tournament_stage(web, key).get("review_left_s") or 0)
    check("A.2 pause freezes the review clock, resume, +2 min",
          pause_status == 200 and paused.get("is_paused") and paused.get("review_left_s") == still.get("review_left_s") and resume_status == 200
          and extend_status == 200 and after_extend >= before_extend + 100,
          f"pause={pause_status} frozen={paused.get('review_left_s')}=={still.get('review_left_s')} resume={resume_status} extend={extend_status} {before_extend:.0f}->{after_extend:.0f}")
    next_status, _ = admin_call(web, admin_key, "/api/admin/tournament/next")
    second = wait_until(lambda: (lambda t: t if t.get("stage") == "match" and t.get("round") == 2 else None)(tournament_stage(web, key)), 60, 3) or {}
    check("A.3 next now: round 2 match starts", next_status == 200 and second.get("round") == 2, f"http={next_status} stage={second.get('stage')} round={second.get('round')}")

    # 6. round 2 pinned the upload made during match 1; the last round ends the tournament
    review_two = wait_until(lambda: (lambda t: t if t.get("revealed_through") == 2 else None)(tournament_stage(web, key)), policy.match_wait_s, 5) or {}
    _, bots_two = http_json("GET", f"{web}/api/rounds/2/bots", key=key)
    athens_pin = next((bot for bot in (bots_two or {}).get("bots") or [] if bot.get("slot") == "athens"), {})
    check("6.1 round 2 played the upload queued during match 1", athens_pin.get("sha") == queued.hash,
          f"pin={str(athens_pin.get('sha'))[:12]} queued={queued.hash[:12]} stage={review_two.get('stage')}")
    before_end = tournament_stage(web, key).get("stage")
    end_status, ended = admin_call(web, admin_key, "/api/admin/tournament/end")
    final = tournament_stage(web, key)
    late = raw_upload(web, admin_key, "rome", good + b"\n# after the end\n")
    end_ok = end_status == 200 or (before_end == "finished" and end_status == 409)
    check("A.4 end (or the last round ends it): finished; uploads still accepted", end_ok and final.get("stage") == "finished" and late.status == 200,
          f"before={before_end} http={end_status} {(ended or {}).get('error')!r} stage={final.get('stage')} late_upload={late.status}")

    # admin: people and empty teams
    ben_id = int(((people.get("Ben") or {}).get("person") or {}).get("id") or 0)
    move_status, moved = admin_call(web, admin_key, f"/api/admin/people/{ben_id}/move", {"team": "gaul"})
    remove_status, _ = admin_call(web, admin_key, f"/api/admin/people/{ben_id}/remove")
    _, after_people = http_json("GET", f"{web}/api/join")
    check("A.5 move a person, then remove them", move_status == 200 and remove_status == 200 and "Ben" not in json.dumps(after_people),
          f"move={move_status} {(moved or {}).get('text')!r} remove={remove_status}")
    sit_status, _ = admin_call(web, admin_key, "/api/admin/empty-slot-mode", {"mode": "sit_out"})
    starter_status, starter_mode = admin_call(web, admin_key, "/api/admin/empty-slot-mode", {"mode": "starter"})
    check("A.6 empty team: house starter bot or sit out", sit_status == 200 and starter_status == 200 and starter_mode.get("empty_slot_mode") == "starter",
          f"sit_out={sit_status} starter={starter_status}")
    team_admin_status, _ = http_json("GET", f"{web}/api/admin/teams", key="athens")
    check("A.7 a team slug in the key header cannot use admin routes", team_admin_status == 403, f"http={team_admin_status}")

    # 1. join rate limit last: it locks this address out for a while
    statuses = [join(web, f"Spam {index}", "anywhere")[0] for index in range(40)]
    _, limited_join = join(web, "One More", "anywhere")
    check("1.8 join flood: 429 with retry_after", 429 in statuses and int(limited_join.get("retry_after") or 0) > 0,
          f"statuses={sorted(set(statuses))} retry_after={limited_join.get('retry_after')}")


def stop_on_signal(signum: int, _frame: Any) -> None:
    """SIGTERM (kill, a timeout) unwinds through main's finally, so the stack is stopped too."""
    raise SystemExit(128 + signum)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dir", default=str(Path.home() / ".cache" / "arena-sdk"))
    parser.add_argument("--pyrogenesis", default=str(Path.home() / ".local/opt/0ad-r28/squashfs-root/usr/bin/pyrogenesis"))
    parser.add_argument("--match-min", type=float, default=AcceptancePolicy.match_min)
    parser.add_argument("--keep-data", action="store_true")
    args = parser.parse_args(argv)
    ports = Ports()
    policy = AcceptancePolicy(match_min=args.match_min)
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
    signal.signal(signal.SIGTERM, stop_on_signal)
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
