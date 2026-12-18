"""Feed each team's prompt to its engineer, check the bot it writes, upload it. No AI here.

    python tools/team_watcher.py --once        # one pass (cron / systemd timer, every minute)
    python tools/team_watcher.py --status      # print the state file

A pass takes a lock (a second pass exits at once), then for up to --pass-s (50 s) checks the site
every 10 s: GET /api/admin/prompts gives each team's newest prompt for the upcoming round. A new
one goes to that team's Claude Code session (tools/team_agents.py) with `herdr agent prompt`,
together with the team's current bot and last round's reveal, copied into its folder. When the
session is done, the watcher runs the site's upload check and the offline tester itself (in
bubblewrap, no network) on strategy.py. A pass uploads it with the admin key as that team's bot
(POST /api/submit); a failure goes back to the session once with the errors; a second failure keeps
the team's last good bot and records why. Every step is reported to the site
(POST /api/admin/generations: the admin page's status) and as a one-line note to the orchestrator
pane (ARENA_ORCHESTRATOR_PANE; skipped when unset) and the notes log.

Every look also posts a heartbeat (POST /api/admin/watcher): each team's session status from herdr
(`missing` = no session), the prompt it is on, when that prompt was delivered and when the session
picked it up. The admin's lobby shows it before each round. The answer carries the admin's
'Resend to agent' requests: the team's newest prompt then goes to its session again, from the start.

A prompt that arrives while its team's session is busy waits; the newest one wins. Once a round's
bot is uploaded (or the round failed), the session gets /compact when its context is over
ARENA_AGENT_COMPACT_TOKENS (default 20k, so nearly always): every round's prompt then starts from a
short summary instead of the whole tournament, which keeps each round's cost flat. Each /compact is
logged (the notes log, not the orchestrator pane). A round's cost counts from the end of the round
before, so it includes that compaction. The admin
key lives only here (ARENA_ADMIN_KEY, else the keys file), never in the team folders.

State: ARENA_TEAM_WATCHER_STATE (default ~/.local/share/arena/team-watcher.json).
Cron: * * * * * cd <repo> && python tools/team_watcher.py --once
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import team_agents  # noqa: E402
from web.submissions import validate_bot_py  # noqa: E402

DATA_DIR = Path.home() / ".local" / "share" / "arena"
STATE_FILE = Path(os.environ.get("ARENA_TEAM_WATCHER_STATE") or DATA_DIR / "team-watcher.json")
NOTES_LOG = Path(os.environ.get("ARENA_TEAM_WATCHER_LOG") or DATA_DIR / "team-watcher.log")
GENERATE_TIMEOUT_S = float(os.environ.get("ARENA_GENERATE_TIMEOUT_S") or 150)
COMPACT_TOKENS = int(os.environ.get("ARENA_AGENT_COMPACT_TOKENS") or 20_000)
CHECK_EVERY_S = 10.0
# Claude Sonnet 5.5, $ per million tokens (input, output, cache read, cache write 5 min, cache write 1 h).
DEFAULT_PRICES = {"input": 2.0, "output": 10.0, "cache_read": 0.10, "cache_write_5m": 2.50, "cache_write_1h": 4.00}
MAX_ERRORS_SENT = 15


# ---- pure ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Step:
    """What the pass should do for one team now."""

    action: str  # "start", "queue", "progress", "none"
    prompt: dict[str, Any] | None = None


def next_step(team_state: Mapping[str, Any], newest: Mapping[str, Any] | None) -> Step:
    """Start a new prompt, queue it behind the running one (newest wins), or follow the running one."""
    busy = team_state.get("status") in ("writing", "checking")
    known = {team_state.get("prompt_id"), team_state.get("done_prompt_id"), (team_state.get("pending") or {}).get("id"), *team_state.get("built", [])}
    if newest and newest.get("id") not in known:
        return Step("queue", dict(newest)) if busy else Step("start", dict(newest))
    if busy:
        return Step("progress")
    if team_state.get("pending") and not busy:
        return Step("start", dict(team_state["pending"]))
    return Step("none")


def heartbeat_row(team_state: Mapping[str, Any], agent: str) -> dict[str, Any]:
    """What the admin's lobby needs to know about one team, from the watcher's state. Pure."""
    return {"agent": agent, "prompt_id": team_state.get("prompt_id"), "status": team_state.get("status"),
            "delivered_at": team_state.get("delivered_iso"), "picked_at": team_state.get("picked_iso"),
            "resend_seen": team_state.get("resend_seen")}


def resends_to_do(resends: Mapping[str, Any], state_teams: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """The teams whose resend request is newer than the last one this watcher handled. Pure."""
    return sorted(team for team, asked in (resends or {}).items() if str(asked) > str((state_teams.get(team) or {}).get("resend_seen") or ""))


MAX_BUILT = 200  # prompt ids remembered per team (a workshop sends a few dozen)
STUCK_FLAT_S = 180  # population flat this long is worth a warning
STUCK_UNSPENT = 1500  # resources gathered but never spent


MAP_FACTS = ("Map facts: every player's start is public (the maps are symmetric). In the bot, view.enemy_starts() "
             "lists each enemy's start (x, z), nearest first, from the first tick, fog or not; view.my_start() is ours. "
             "Scout and attack-move there when view.enemies() is empty, and never cap a search radius below that distance.")


def map_facts(round_view: Mapping[str, Any], team: str) -> list[str]:
    """Last round's starts from its reveal (frame 0's civic centres), ours first, in world metres. Pure."""
    frames = ((round_view.get("map") or {}).get("frames") or [])
    first = (frames[0].get("teams") if frames else None) or {}
    starts = {slug: (info.get("centres") or [None])[0] for slug, info in first.items()}
    mine = starts.get(team)
    lines = [f"our start (x, z): {mine[0]:.0f}, {mine[1]:.0f}"] if mine else []
    for slug, point in sorted(starts.items()):
        if slug != team and point:
            far = f", {((point[0] - mine[0]) ** 2 + (point[1] - mine[1]) ** 2) ** 0.5:.0f} m from ours" if mine else ""
            lines.append(f"{slug} start (x, z): {point[0]:.0f}, {point[1]:.0f}{far}")
    return lines


def flat_runs(series: Sequence[Sequence[float]], min_s: float = STUCK_FLAT_S) -> list[tuple[float, float, int]]:
    """(start t, end t, pop) for each stretch of at least `min_s` game seconds with the population unchanged. Pure."""
    runs, start = [], 0
    for index in range(1, len(series) + 1):
        if index == len(series) or series[index][1] != series[start][1]:
            begin, end = series[start][0], series[index - 1][0]
            if end - begin >= min_s and series[start][1] > 0:
                runs.append((begin, end, int(series[start][1])))
            start = index
    return runs


def stuck_warnings(round_view: Mapping[str, Any], team: str) -> list[str]:
    """What looked stuck for `team` last round: a flat population, resources left unspent. Pure."""
    warnings = []
    runs = flat_runs((round_view.get("series") or {}).get(team) or [])
    if runs:
        begin, end, pop = max(runs, key=lambda run: run[1] - run[0])
        warnings.append(f"population stayed at {pop} from game minute {begin / 60:.0f} to {end / 60:.0f} "
                        f"({(end - begin) / 60:.0f} min): build houses before the cap and keep training")
    row = next((row for row in round_view.get("teams") or [] if row.get("slot") == team), {})
    unspent = sum(int(row.get(f"{kind}_gathered") or 0) - int(row.get(f"{kind}_spent") or 0) for kind in ("food", "wood", "stone", "metal"))
    if unspent > STUCK_UNSPENT:
        warnings.append(f"{unspent} resources gathered but never spent: spend the stockpile (more barracks, more training)")
    return warnings


def round_message(prompt: Mapping[str, Any], revealed_round: int, facts: Sequence[str] = (), warnings: Sequence[str] = ()) -> str:
    reveal = f"round/ holds round {revealed_round}'s public reveal (every team's bot, stats, rejects)." if revealed_round else "There is no earlier round to look at yet (round/ is empty)."
    last = (f"Last round's starts: {'; '.join(facts)}. A new match may use another map: read the starts from the view.\n" if facts else "")
    stuck = (f"Your bot looked stuck last round (keep the team's plan, but fix this): {'; '.join(warnings)}.\n" if warnings else "")
    return (
        f"Round {prompt['round']}: your team's prompt (from {prompt.get('name') or 'your team'}) is below and in prompt.md.\n"
        f"---\n{prompt['text'].strip()}\n---\n"
        f"Your previous bot is previous_strategy.py. {reveal}\n{MAP_FACTS}\n{last}{stuck}"
        "Use the arena-bot-writer skill: write strategy.py, run python3 tester.py until it prints PASS, "
        "then reply with one line: DONE <sha8> or FAILED <reason>."
    )


def fix_message(errors: Iterable[str]) -> str:
    listed = "\n".join(f"- {e}" for e in list(errors)[:MAX_ERRORS_SENT])
    return ("The organiser's check of strategy.py failed (the same upload check and tester, run in a sandbox):\n"
            f"{listed}\nFix strategy.py, run python3 tester.py until PASS, then reply DONE <sha8> or FAILED <reason>.")


def reply_of(texts: Iterable[str]) -> tuple[str, str] | None:
    """("DONE", sha8) or ("FAILED", reason) from the session's replies, newest first."""
    for text in texts:
        for line in reversed([line.strip(" *`") for line in text.splitlines() if line.strip()]):
            word, _, rest = line.partition(" ")
            if word in ("DONE", "FAILED"):
                return word, rest.strip()
    return None


def usage_since(transcript_rows: Iterable[Mapping[str, Any]], since_iso: str) -> dict[str, int]:
    """Tokens the session used for assistant messages at or after `since_iso` (each message once)."""
    totals = {"input": 0, "output": 0, "cache_read": 0, "cache_write_5m": 0, "cache_write_1h": 0}
    seen: set[str] = set()
    for row in transcript_rows:
        if row.get("type") != "assistant" or str(row.get("timestamp") or "") < since_iso:
            continue
        message = row.get("message") or {}
        key = str(message.get("id") or row.get("uuid"))
        if key in seen:
            continue
        seen.add(key)
        usage = message.get("usage") or {}
        cache = usage.get("cache_creation") or {}
        written = int(usage.get("cache_creation_input_tokens") or 0)
        one_hour = int(cache.get("ephemeral_1h_input_tokens") or 0)
        totals["input"] += int(usage.get("input_tokens") or 0)
        totals["output"] += int(usage.get("output_tokens") or 0)
        totals["cache_read"] += int(usage.get("cache_read_input_tokens") or 0)
        totals["cache_write_1h"] += one_hour
        totals["cache_write_5m"] += max(0, written - one_hour)
    return totals


def cost_usd(tokens: Mapping[str, int], prices: Mapping[str, float] = DEFAULT_PRICES) -> float:
    return round(sum(tokens.get(kind, 0) * prices.get(kind, 0.0) for kind in prices) / 1_000_000, 4)


def context_tokens(transcript_rows: Iterable[Mapping[str, Any]]) -> int:
    """How big the session's context was at its last reply."""
    last = 0
    for row in transcript_rows:
        if row.get("type") == "system" and row.get("subtype") == "compact_boundary":
            last = 0  # compacted: what is left is the summary, measured at the next reply
        elif row.get("type") == "assistant":
            usage = (row.get("message") or {}).get("usage") or {}
            last = int(usage.get("input_tokens") or 0) + int(usage.get("cache_read_input_tokens") or 0) + int(usage.get("cache_creation_input_tokens") or 0)
    return last


def upload_name(sender: str | None) -> str:
    """Who the upload shows as: "<sender>'s prompt" when it fits the site's name rules, else "engineer"."""
    from web.team_registry import parse_person_name  # stdlib only: the watcher and CI run without fastapi

    for candidate in (f"{(sender or '').strip()}'s prompt" if (sender or "").strip() else "", (sender or "").strip(), "engineer"):
        if candidate and not parse_person_name(candidate)[1]:
            return candidate
    return "engineer"


def should_compact(context: int, threshold: int = COMPACT_TOKENS) -> bool:
    """Compact a finished round's session when its context is over the threshold."""
    return context > threshold


def cost_window_start(team_state: Mapping[str, Any]) -> str:
    """Where this round's cost starts: the end of the team's previous round (its /compact included), else this prompt."""
    return str(team_state.get("cost_since") or team_state.get("sent_iso") or "")


def note(team: str, round_no: Any, text: str) -> str:
    return f"{team} R{round_no} {text}"


# ---- impure: site --------------------------------------------------------------------------


class Site:
    def __init__(self, base: str, admin_key: str) -> None:
        self.base = base.rstrip("/")
        self.admin_key = admin_key

    def call(self, method: str, path: str, *, body: Any = None, data: bytes | None = None, content_type: str | None = None, timeout_s: float = 20) -> tuple[int, bytes]:
        headers = {"X-Team-Key": self.admin_key}
        if body is not None:
            data, content_type = json.dumps(body).encode(), "application/json"
        if content_type:
            headers["Content-Type"] = content_type
        request = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout_s) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.read()

    def json(self, method: str, path: str, **kwargs: Any) -> tuple[int, Any]:
        status, raw = self.call(method, path, **kwargs)
        try:
            return status, json.loads(raw or b"null")
        except ValueError:
            return status, {"raw": raw[:300].decode(errors="replace")}

    def upload(self, team: str, name: str, source: bytes) -> tuple[int, Any]:
        boundary = uuid.uuid4().hex
        parts = []
        for field, value in (("team", team), ("name", name)):
            parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"\r\n\r\n{value}\r\n".encode())
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"bot\"; filename=\"strategy.py\"\r\nContent-Type: text/x-python\r\n\r\n".encode() + source + b"\r\n")
        body = b"".join(parts) + f"--{boundary}--\r\n".encode()
        return self.json("POST", "/api/submit", data=body, content_type=f"multipart/form-data; boundary={boundary}")

    def report(self, team: str, state: Mapping[str, Any], status: str, **extra: Any) -> None:
        row = {"prompt_id": state.get("prompt_id"), "team": team, "round": state.get("round") or 0, "status": status,
               "attempts": state.get("attempt") or 0, **extra}
        if row["prompt_id"]:
            self.json("POST", "/api/admin/generations", body=row)


def admin_key_from_env() -> str:
    key = os.environ.get("ARENA_ADMIN_KEY", "").strip()
    keys_file = Path(os.environ.get("ARENA_KEYS_FILE") or DATA_DIR / "keys.json")
    if not key and keys_file.exists():
        key = str(json.loads(keys_file.read_text()).get("admin") or "")
    return key


# ---- impure: the team's folder and session ---------------------------------------------------


def write_file(path: Path, data: bytes | str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.chmod(0o644)
    path.write_bytes(data.encode() if isinstance(data, str) else data)


def copy_reveal(site: Site, folder: Path, round_no: int) -> dict[str, Any]:
    """Last round's public reveal into round/: the round view, the prompts and every team's bot. Returns the round view."""
    target = folder / "round"
    if target.exists():
        team_agents.make_writable(target)
        shutil.rmtree(target)
    target.mkdir()
    round_view: dict[str, Any] = {}
    if round_no < 1:
        return round_view
    for name, path in (("round.json", f"/api/rounds/{round_no}"), ("prompts.json", f"/api/rounds/{round_no}/prompts"), ("bots.json", f"/api/rounds/{round_no}/bots")):
        status, payload = site.json("GET", path)
        if status == 200:
            write_file(target / name, json.dumps(payload, indent=1))
            if name == "round.json" and isinstance(payload, dict):
                round_view = payload
            if name == "bots.json":
                for bot in (payload or {}).get("bots") or []:
                    source = bot.get("strategy_py") or bot.get("general_py")  # an older server sends general_py
                    if bot.get("slot") and isinstance(source, str):
                        write_file(target / "bots" / f"{bot['slot']}.py", source)
    return round_view


def transcript_rows(folder: team_agents.TeamFolder) -> list[dict[str, Any]]:
    projects = folder.home / ".claude" / "projects"
    files = sorted(projects.glob("*/*.jsonl"), key=lambda p: p.stat().st_mtime) if projects.exists() else []
    if not files:
        return []
    rows = []
    for line in files[-1].read_text(errors="replace").splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def assistant_texts_since(rows: list[dict[str, Any]], since_iso: str) -> list[str]:
    texts = []
    for row in reversed(rows):
        if row.get("type") == "assistant" and str(row.get("timestamp") or "") >= since_iso:
            for block in (row.get("message") or {}).get("content") or []:
                if isinstance(block, dict) and block.get("type") == "text":
                    texts.append(block.get("text") or "")
    return texts


def herdr(*args: str, timeout_s: float = 60) -> tuple[int, Any]:
    done = subprocess.run(["herdr", *args], capture_output=True, text=True, timeout=timeout_s)
    try:
        return done.returncode, json.loads(done.stdout or done.stderr or "{}")
    except ValueError:
        return done.returncode, {"raw": (done.stdout or done.stderr)[:300]}


def agent_status(slug: str) -> str:
    code, payload = herdr("agent", "get", slug)
    if code != 0:
        return "missing"
    agent = (payload.get("result") or payload).get("agent") or (payload.get("result") or payload)
    return str(agent.get("agent_status") or agent.get("status") or "unknown")


def send(slug: str, text: str) -> bool:
    code, _ = herdr("agent", "prompt", slug, text)
    return code == 0


def log_line(line: str) -> None:
    NOTES_LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(NOTES_LOG, "a") as log:
        log.write(time.strftime("%H:%M:%S ") + line + "\n")
    print(line, flush=True)


def notify(line: str) -> None:
    NOTES_LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(NOTES_LOG, "a") as log:
        log.write(time.strftime("%H:%M:%S ") + line + "\n")
    pane = os.environ.get("ARENA_ORCHESTRATOR_PANE", "").strip()
    if pane:
        herdr("agent", "prompt", pane, line)
    print(line, flush=True)


def iso_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + f".{int(time.time() * 1000) % 1000:03d}Z"


# ---- the check: upload rules + the tester in bubblewrap ----------------------------------------


def sandbox_argv(check_dir: Path, python: str) -> list[str]:
    from runner.sandbox.launcher import _python_prefixes  # the runner's own list of what python needs

    argv = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--clearenv",
            "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
            "--setenv", "PATH", "/usr/bin:/bin", "--setenv", "HOME", "/tmp", "--setenv", "PYTHONDONTWRITEBYTECODE", "1"]
    for source in ("/usr", "/bin", "/lib", "/lib64", "/sbin", "/etc", *_python_prefixes(python)):
        if os.path.exists(source):
            argv += ["--ro-bind", source, source]
    argv += ["--ro-bind", str(check_dir), "/check", "--chdir", "/check", python, "-I", "tester.py"]
    return argv


def check_bot(folder: team_agents.TeamFolder, source: bytes) -> list[str]:
    """Problems with this strategy.py, or [] when it may be uploaded."""
    verdict = validate_bot_py(source)
    if verdict.errors:
        return [f"upload check: {e}" for e in verdict.errors]
    check_dir = folder.home.parent / ".check" / folder.slug
    if check_dir.exists():
        team_agents.make_writable(check_dir)
        shutil.rmtree(check_dir)
    check_dir.mkdir(parents=True)
    for name in ("arena", "states"):
        shutil.copytree(folder.path / name, check_dir / name, ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("tester.py", "upload_check.py"):
        shutil.copyfile(folder.path / name, check_dir / name)
    (check_dir / "strategy.py").write_bytes(source)
    argv = sandbox_argv(check_dir, sys.executable) if shutil.which("bwrap") else [sys.executable, "-I", "tester.py"]
    try:
        done = subprocess.run(argv, cwd=check_dir, capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        return ["the tester took more than 120 s"]
    if done.returncode == 0 and "PASS" in done.stdout:
        return []
    problems = [line[3:] for line in done.stdout.splitlines() if line.startswith(" - ")]
    return problems or [(done.stdout + done.stderr).strip()[-400:] or f"tester exit {done.returncode}"]


# ---- one team -------------------------------------------------------------------------------------


def start(site: Site, team: str, team_state: dict[str, Any], prompt: Mapping[str, Any], revealed: int, root: Path) -> None:
    folder = team_agents.team_folder(team, root)
    if not folder.path.exists():
        team_state.update(status="failed", reason="no team folder: run tools/team_agents.py up")
        return
    status, source = site.call("GET", f"/api/admin/bot/source?team={urllib.parse.quote(team)}")
    if status == 200:
        write_file(folder.path / "previous_strategy.py", source)
    write_file(folder.path / "prompt.md", str(prompt.get("text") or ""))
    round_view = copy_reveal(site, folder.path, revealed)
    facts, warnings = map_facts(round_view, team), stuck_warnings(round_view, team)
    write_file(folder.path / "map_facts.txt", "\n".join([MAP_FACTS, *facts, *(f"stuck last round: {w}" for w in warnings)]) + "\n")
    team_state.pop("first_iso", None)  # an older watcher's cost start (it was never reset: costs added up)
    team_state.update(status="writing", prompt_id=prompt["id"], round=prompt["round"], by=prompt.get("name"), attempt=1,
                      started=time.time(), sent=time.time(), sent_iso=iso_now(), pending=None, reason=None,
                      delivered_iso=None, picked_iso=None)
    if not send(team, round_message(prompt, revealed, facts, warnings)):
        team_state.update(status="failed", reason="could not reach the team's session (herdr agent prompt failed)")
        site.report(team, team_state, "failed", reason=team_state["reason"])
        notify(note(team, prompt["round"], "FAILED: " + team_state["reason"]))
        return
    team_state["delivered_iso"] = iso_now()
    site.report(team, team_state, "writing")


def finish(site: Site, team: str, team_state: dict[str, Any], status: str, root: Path, **extra: Any) -> None:
    folder = team_agents.team_folder(team, root)
    rows = transcript_rows(folder)
    tokens = usage_since(rows, cost_window_start(team_state))
    seconds = round(time.time() - float(team_state.get("started") or time.time()), 1)
    site.report(team, team_state, status, seconds=seconds, tokens=tokens, usd=cost_usd(tokens), **extra)
    built = [*team_state.get("built", []), team_state.get("prompt_id")]
    team_state["built"] = [prompt_id for prompt_id in built if prompt_id][-MAX_BUILT:]  # each prompt is built once, ever
    team_state.update(status=status, done_prompt_id=team_state.get("prompt_id"), seconds=seconds, usd=cost_usd(tokens),
                      cost_since=iso_now(), **extra)
    compact(team, team_state, context_tokens(rows))


def compact(team: str, team_state: dict[str, Any], context: int) -> None:
    """/compact the session now that its round is done (it is idle), and log it."""
    if not should_compact(context):
        log_line(note(team, team_state.get("round"), f"no /compact (context {context // 1000}k <= {COMPACT_TOKENS // 1000}k)"))
        return
    code, _ = herdr("agent", "prompt", team, "/compact")
    team_state["compacting_since"] = time.time() if code == 0 else None
    log_line(note(team, team_state.get("round"), f"/compact sent (context {context // 1000}k)" if code == 0 else "/compact could not be sent (herdr)"))


def progress(site: Site, team: str, team_state: dict[str, Any], root: Path) -> None:
    folder = team_agents.team_folder(team, root)
    elapsed_s = time.time() - float(team_state.get("sent") or 0)
    state = agent_status(team)
    if state == "working" and not team_state.get("picked_iso"):
        team_state["picked_iso"] = iso_now()  # the session took the prompt
    if state in ("working", "unknown") and elapsed_s < GENERATE_TIMEOUT_S:
        return
    if state == "working":  # out of time: stop it and judge what is there
        herdr("agent", "send-keys", team, "esc")
    if state == "blocked":
        herdr("agent", "send-keys", team, "esc")
    reply = reply_of(assistant_texts_since(transcript_rows(folder), team_state.get("sent_iso") or ""))
    if reply is not None and not team_state.get("picked_iso"):
        team_state["picked_iso"] = iso_now()  # done before a look saw it working
    if reply is None and elapsed_s < GENERATE_TIMEOUT_S and state not in ("missing",):
        return  # idle without a reply yet: the transcript may lag a moment
    source = (folder.path / "strategy.py").read_bytes()
    problems = check_bot(folder, source)
    if reply and reply[0] == "FAILED" and problems == []:
        problems = []  # the session gave up, but the file passes: use it
    if not problems:
        team_state["status"] = "checking"
        name = upload_name(team_state.get("by"))
        status, payload = site.upload(team, name, source)
        if status == 200 and (payload or {}).get("status") == "accepted":
            sha = str(payload.get("hash") or hashlib.sha256(source).hexdigest())  # the upload's own hash: one hash per bot everywhere
            finish(site, team, team_state, "ready", root, upload_id=payload.get("id"), sha=sha, reason=None)
            notify(note(team, team_state["round"], f"ready ({sha[:8]}, passed tests, {team_state['seconds']:.0f}s, ${team_state['usd']:.2f})"))
            return
        problems = [f"upload refused (HTTP {status}): {'; '.join((payload or {}).get('errors') or [str(payload)[:200]])}"]
    if int(team_state.get("attempt") or 1) < 2 and state != "missing":
        team_state.update(attempt=2, sent=time.time(), sent_iso=iso_now(), reason="; ".join(problems)[:300])
        site.report(team, team_state, "writing", reason=team_state["reason"])
        send(team, fix_message(problems))
        return
    reason = ("timed out; " if elapsed_s >= GENERATE_TIMEOUT_S else "") + "; ".join(problems)[:300]
    finish(site, team, team_state, "failed", root, reason=reason)
    notify(note(team, team_state["round"], f"FAILED: {reason[:160]} (kept the last good bot)"))


# ---- the pass -----------------------------------------------------------------------------------


def still_compacting(team: str, team_state: dict[str, Any], root: Path) -> bool:
    """True while the session's /compact runs (at most 3 minutes); then the next prompt may go in."""
    since = team_state.get("compacting_since")
    if not since:
        return False
    if time.time() - float(since) < 180 and agent_status(team) == "working":
        return True
    rows = transcript_rows(team_agents.team_folder(team, root))
    log_line(note(team, team_state.get("round"), f"/compact done in {time.time() - float(since):.0f}s" + (" (compacted)" if any(r.get("subtype") == "compact_boundary" for r in rows[-40:]) else " (no compact boundary seen)")))
    team_state["compacting_since"] = None
    return False


def load_state() -> dict[str, Any]:
    try:
        return json.loads(STATE_FILE.read_text())
    except (OSError, ValueError):
        return {"teams": {}}


def save_state(state: dict[str, Any]) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = STATE_FILE.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, indent=1) + "\n")
    temporary.replace(STATE_FILE)


def one_look(site: Site, state: dict[str, Any], root: Path) -> None:
    status, info = site.json("GET", "/api/admin/prompts")
    if status != 200 or not isinstance(info, dict):
        print(f"site: HTTP {status} {str(info)[:200]}", file=sys.stderr)
        return
    state["tournament_id"] = info.get("tournament_id")
    revealed = int(info.get("revealed_through") or 0)
    prompts = info.get("prompts") or {}
    for team in info.get("teams") or []:
        team_state = state["teams"].setdefault(team, {})
        step = next_step(team_state, prompts.get(team))
        if step.action == "queue":
            team_state["pending"] = step.prompt
            site.report(team, {"prompt_id": step.prompt["id"], "round": step.prompt["round"]}, "queued")
        elif step.action == "start" and still_compacting(team, team_state, root):
            team_state["pending"] = step.prompt  # the next pass sends it, once /compact is done
        elif step.action == "start":
            start(site, team, team_state, step.prompt, revealed, root)
        elif step.action == "progress":
            progress(site, team, team_state, root)
        elif team_state.get("compacting_since"):
            still_compacting(team, team_state, root)  # logs when it is done
        save_state(state)
    beat(site, state, info, revealed, root)


def beat(site: Site, state: dict[str, Any], info: Mapping[str, Any], revealed: int, root: Path) -> None:
    """Post the heartbeat; resend each prompt the admin asked for (from the start, newest prompt)."""
    teams = list(info.get("teams") or [])
    rows = {team: heartbeat_row(state["teams"].get(team, {}), agent_status(team)) for team in teams}
    status, answer = site.json("POST", "/api/admin/watcher", body={"teams": rows})
    if status != 200 or not isinstance(answer, dict):
        return  # an older site without the heartbeat: nothing to do
    prompts = info.get("prompts") or {}
    for team in resends_to_do(answer.get("resends") or {}, state["teams"]):
        team_state = state["teams"].setdefault(team, {})
        team_state["resend_seen"] = str(answer["resends"][team])
        prompt = prompts.get(team)
        if not prompt:
            continue
        if team_state.get("status") in ("writing", "checking"):
            herdr("agent", "send-keys", team, "esc")  # stop the stuck attempt first
        team_state["compacting_since"] = None
        log_line(note(team, prompt.get("round"), "resend asked by the admin"))
        start(site, team, team_state, prompt, revealed, root)
        save_state(state)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--once", action="store_true", help="one pass, then exit (what cron runs)")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--site", default=os.environ.get("ARENA_URL") or f"http://127.0.0.1:{os.environ.get('ARENA_WEB_PORT') or 8000}")
    parser.add_argument("--pass-s", type=float, default=50.0, help="how long one pass keeps looking")
    parser.add_argument("--root", default=str(team_agents.TEAMS_DIR))
    args = parser.parse_args(argv)
    if args.status:
        print(json.dumps(load_state(), indent=1))
        return 0
    if not args.once:
        parser.error("run with --once (from cron or the systemd timer)")
    key = admin_key_from_env()
    if not key:
        print("no admin key: set ARENA_ADMIN_KEY or ARENA_KEYS_FILE", file=sys.stderr)
        return 2
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(STATE_FILE.with_suffix(".lock"), "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0  # the previous pass is still running
        site = Site(args.site, key)
        state = load_state()
        state.setdefault("teams", {})
        deadline = time.monotonic() + args.pass_s
        while True:
            one_look(site, state, Path(args.root))
            save_state(state)
            if time.monotonic() + CHECK_EVERY_S > deadline:
                break
            time.sleep(CHECK_EVERY_S)
    return 0


if __name__ == "__main__":
    sys.exit(main())
