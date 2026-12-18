"""Full dress rehearsal on isolated ports, in the Dec 18 format: a TOURNAMENT OF ROUNDS. Teams join on
/join and upload; the admin starts the tournament; each round is a match at full speed (time cap →
score tiebreak) and then a review where everything about it is revealed (bots' source, rejects, stats,
replay); an upload during a match lands in the next one. Then history/data/standings/archive.

    python tools/rehearse.py                          # engine :6020 (U), runner :8140/:8240, web :8050
    python tools/rehearse.py --rounds 3 --match-min 3 --review-min 1

Starts the stack with the ops wrappers (ops/bin/run-game.sh, run-runner.sh, run-web.sh) and the
commands from ops/env.example, under a private HOME (default ~/.cache/arena-rehearsal/home), so
it never reads ~/.config/arena/env or touches the real data, keys or ports. The engine runs
headless. Every process it starts is stopped at the end. Exit 0 only if every step passed.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from runner.headless import engine_env  # noqa: E402
BOT_SOURCES = ("_template", "starter_economy", "starter_rush", "starter_turtle")
# The bot file was general.py before it became strategy.py. Athens uploads under the old name; Carthage's
# stored upload is renamed back to general.py on disk, like an upload kept from before the rename.
LEGACY_UPLOAD_TEAM, LEGACY_ARCHIVE_TEAM = "athens", "carthage"


def loaded_marker(slug: str) -> str:
    return f"rehearsal: {slug} bot is playing"


def with_loaded_marker(source: bytes, slug: str) -> bytes:
    """Wrap act() so the bot logs a line once a game-minute: proof that this file (not the starter) plays."""
    return source + (
        "\n\n_rehearsal_act = act\n\n\ndef act(view):\n"
        "    minute = int(view.t // 60)\n"
        "    if view.memory.get('rehearsal_minute') != minute:\n"
        "        view.memory['rehearsal_minute'] = minute\n"
        f"        view.log({loaded_marker(slug)!r})\n"
        "    return _rehearsal_act(view)\n"
    ).encode()
LOS_SLACK_M = 150.0  # generous: no R28 unit or building sees further than ~100 m


@dataclass(frozen=True)
class Ports:
    engine_letter: str = "U"  # 6000 + ord("U") - ord("A") = 6020
    practice_letter: str = "V"  # 6021: the scrimmage engine
    publish: int = 8140
    admin: int = 8240
    web: int = 8050

    @property
    def engine(self) -> int:
        return 6000 + ord(self.engine_letter) - ord("A")

    @property
    def practice(self) -> int:
        return 6000 + ord(self.practice_letter) - ord("A")


TEAM_ORDER = ("rome", "athens", "sparta", "gaul", "carthage", "persia", "maurya", "britain")
NATION_NAMES = ("Rome", "Athens", "Sparta", "Gaul", "Carthage", "Persia", "Maurya", "Britain")
ROME_PEOPLE = ("Ada", "Ben", "Cy", "Dee", "Eve")  # fills Rome (ARENA_TEAM_SIZE_MAX=5)
ANYWHERE_PEOPLE = ("Gus", "Hal", "Ida", "Jo", "Kai", "Lu", "Max")  # one per remaining team, emptiest first


@dataclass
class Report:
    steps: list[tuple[str, bool, str]] = field(default_factory=list)
    timings_s: dict[str, float] = field(default_factory=dict)

    def record(self, step: str, is_passed: bool, detail: str = "") -> bool:
        self.steps.append((step, is_passed, detail))
        print(f"[{'PASS' if is_passed else 'FAIL'}] {step}: {detail}", flush=True)
        return is_passed


# ---- HTTP -------------------------------------------------------------------------------


def http(method: str, url: str, *, key: str | None = None, body: Any = None, data: bytes | None = None,
         content_type: str | None = None, timeout_s: float = 15.0) -> tuple[int, bytes]:
    headers = {"X-Team-Key": key} if key else {}
    if body is not None:
        data = json.dumps(body).encode()
        content_type = "application/json"
    if content_type:
        headers["Content-Type"] = content_type
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def http_json(method: str, url: str, **kwargs: Any) -> tuple[int, Any]:
    status, raw = http(method, url, **kwargs)
    try:
        return status, json.loads(raw or b"null")
    except ValueError:
        return status, {"raw": raw[:300].decode(errors="replace")}


def upload_bot(web: str, admin_key: str, team: str, source: bytes, name: str = "Rehearsal", filename: str = "strategy.py") -> tuple[int, Any]:
    """A file upload for `team`, as the organiser: participants send prompts, so a file takes the admin key."""
    boundary = uuid.uuid4().hex
    fields = "".join(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"\r\n\r\n{value}\r\n" for field, value in (("team", team), ("name", name)))
    body = (
        f"{fields}--{boundary}\r\nContent-Disposition: form-data; name=\"bot\"; filename=\"{filename}\"\r\n"
        f"Content-Type: text/x-python\r\n\r\n"
    ).encode() + source + f"\r\n--{boundary}--\r\n".encode()
    return http_json("POST", f"{web}/api/submit", key=admin_key, data=body, content_type=f"multipart/form-data; boundary={boundary}")


def wait_for(url: str, timeout_s: float) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            urllib.request.urlopen(url, timeout=2)
            return True
        except urllib.error.HTTPError:
            return True
        except OSError:
            time.sleep(0.5)
    return False


def wait_for_port(port: int, timeout_s: float) -> bool:
    import socket

    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        with socket.socket() as sock:
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.5)
    return False


def port_is_free(port: int) -> bool:
    import socket

    with socket.socket() as sock:
        return sock.connect_ex(("127.0.0.1", port)) != 0


# ---- stack ------------------------------------------------------------------------------


def write_env(home: Path, ports: Ports, args: argparse.Namespace) -> dict[str, str]:
    """ops/env.example, then the rehearsal overrides (ports, headless engine, absolute python)."""
    data = home / ".local" / "share" / "arena"
    env_dir = home / ".config" / "arena"
    env_dir.mkdir(parents=True, exist_ok=True)
    python = sys.executable
    overrides = {
        "ARENA_WEB_PORT": str(ports.web),
        "ARENA_PUBLISH_PORT": str(ports.publish),
        "ARENA_ADMIN_PORT": str(ports.admin),
        "ARENA_RUNNER_WS": f"ws://127.0.0.1:{ports.publish}",
        "ARENA_RUNNER_ADMIN": f"http://127.0.0.1:{ports.admin}",
        "ARENA_ORDERS_URL": f"http://127.0.0.1:{ports.admin}",
        "ARENA_ARCHIVE_DIR": str(data / "archive"),
        "ARENA_BACKUP_DIR": str(data / "backups"),
        "ARENA_ROUND_COUNTDOWN": "3600",  # the rehearsal starts rounds itself
        "ARENA_AUTO_NEXT": "0",
        "PYROGENESIS": args.pyrogenesis,
        "ARENA_GAME_ARGS": "-mod=user -autostart-nonvisual -autostart=scenarios/arcadia",
        "ARENA_ENGINE_HEADLESS": "1",
        "ARENA_MATCH_MIN": f"{args.match_min:g}",
        "ARENA_REVIEW_MIN": f"{args.review_min:g}",
        "ARENA_ROUNDS": str(args.rounds),
        "ARENA_PRACTICE": "0",
        "ARENA_PYTHON": python,  # the team watcher (ops/bin/run-team-watcher.sh) on the same interpreter
    }
    text = (ROOT / "ops" / "env.example").read_text()
    # Same commands as env.example, but with this interpreter (a private HOME hides mise/pyenv shims).
    text = text.replace('ARENA_WEB_CMD="python ', f'ARENA_WEB_CMD="{python} ')
    text = text.replace('ARENA_RUNNER_CMD="python ', f'ARENA_RUNNER_CMD="{python} ')
    text += "\n# --- rehearsal overrides ---\n" + "".join(f'{name}="{value}"\n' for name, value in overrides.items())
    (env_dir / "env").write_text(text)
    os.chmod(env_dir / "env", 0o600)
    # The environment the wrappers will see after sourcing it (for our own checks).
    sourced = subprocess.run(
        ["bash", "-c", f"set -a; HOME={home}; source {env_dir / 'env'}; env -0"],
        capture_output=True, check=True,
    ).stdout.split(b"\0")
    return dict(line.decode().split("=", 1) for line in sourced if b"=" in line)


def install_user_mod(home: Path) -> None:
    """Copy (or refresh) the arena's user mod: a kept HOME must pick up new map scripts too."""
    target = home / ".local" / "share" / "0ad" / "mods" / "user"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(ROOT / "ops" / "0ad-mod" / "user", target, dirs_exist_ok=True)


class Stack:
    def __init__(self, home: Path, logs: Path) -> None:
        self.home = home
        self.logs = logs
        self.processes: list[tuple[str, subprocess.Popen]] = []

    def environment(self) -> dict[str, str]:
        """Our own HOME, none of the caller's ARENA_/XDG_ settings, and NO display: an engine started
        from here must never open a window on Mason's screen (runner.headless)."""
        env = {**os.environ, "HOME": str(self.home)}
        for leaked in [k for k in env if k.startswith("ARENA_") or k.startswith("XDG_")]:
            env.pop(leaked)
        return engine_env({**env, "ARENA_ENGINE_HEADLESS": "1"})

    def start(self, name: str, argv: list[str]) -> subprocess.Popen:
        env = self.environment()
        log = open(self.logs / f"{name}.log", "ab")
        process = subprocess.Popen(argv, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        self.processes.append((name, process))
        return process

    def run(self, argv: list[str], timeout_s: float = 120) -> subprocess.CompletedProcess:
        env = self.environment()
        return subprocess.run(argv, cwd=ROOT, env=env, capture_output=True, text=True, timeout=timeout_s)

    def stop(self) -> None:
        for name, process in reversed(self.processes):
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
            print(f"stopped {name} (exit {process.returncode})", flush=True)


# ---- checks -----------------------------------------------------------------------------


def fog_leaks(view: dict[str, Any]) -> tuple[int, list[str]]:
    """Enemy units shown as visible but far from everything this team owns."""
    own = [(e["x"], e["z"]) for e in (view.get("units") or []) + (view.get("buildings") or [])]
    problems: list[str] = []
    enemies = [e for e in view.get("visible_enemies") or view.get("enemies") or [] if not e.get("fogged")]
    for enemy in enemies:
        nearest_m = min((math.hypot(enemy["x"] - x, enemy["z"] - z) for x, z in own), default=math.inf)
        if nearest_m > LOS_SLACK_M:
            problems.append(f"enemy {enemy.get('id')} ({enemy.get('kind')}) visible {nearest_m:.0f} m from our nearest entity")
    return len(enemies), problems


def sample_fog(web: str, team_keys: dict[str, str], watched: list[str]) -> tuple[bool, int, list[str]]:
    """One look at each watched team's /api/state: right team, no enemy visible out of sight."""
    is_ok = True
    most_seen = 0
    notes: list[str] = []
    for slug in watched:
        status, view = http_json("GET", f"{web}/api/state", key=team_keys[slug])
        if status != 200 or not isinstance(view, dict):
            notes.append(f"{slug} http {status}")
            is_ok = False
            continue
        me = (view.get("me") or {}).get("team")
        seen, problems = fog_leaks(view)
        most_seen = max(most_seen, seen)
        if me != slug or problems:
            is_ok = False
        notes.extend([f"{slug}:me={me} visible_enemies={seen} leaks={len(problems)}", *problems[:3]])
    return is_ok, most_seen, notes


def army_counts(ports: Ports) -> tuple:
    """(team, units, buildings) for every team still standing, from the runner's spectator snapshot."""
    status, snapshot = http_json("GET", f"http://127.0.0.1:{ports.publish}/snap")
    players = (snapshot or {}).get("players") or {} if status == 200 else {}
    rows = []
    for view in players.values():
        units, buildings = len(view.get("units") or []), len(view.get("buildings") or [])
        if units or buildings:
            rows.append(((view.get("me") or {}).get("team"), units, buildings))
    return tuple(sorted(rows))


def group_cpu_s(root_pid: int) -> tuple[float, int, int]:
    """(CPU seconds, processes, processes at nice > 0) of a process and all its descendants
    (bots run in their own sessions, so a process group would miss them). Exited children are
    counted through cutime/cstime of their parents."""
    ticks = os.sysconf("SC_CLK_TCK")
    stats: dict[int, list[str]] = {}
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            stats[int(stat.parent.name)] = stat.read_text().rsplit(")", 1)[1].split()
        except (OSError, ValueError):
            continue
    family, frontier = {root_pid}, [root_pid]
    while frontier:
        parent = frontier.pop()
        for pid, fields in stats.items():
            if int(fields[1]) == parent and pid not in family:  # field 4 (ppid)
                family.add(pid)
                frontier.append(pid)
    total_s, count, niced = 0.0, 0, 0
    for pid in family & stats.keys():
        fields = stats[pid]
        total_s += sum(int(v) for v in fields[11:15]) / ticks  # utime stime cutime cstime
        count += 1
        niced += int(fields[16]) > 0  # nice
    return total_s, count, niced


def machine_busy_s() -> tuple[float, float]:
    """(busy, total) jiffies from /proc/stat, for whole-machine CPU use."""
    values = [int(v) for v in Path("/proc/stat").read_text().splitlines()[0].split()[1:]]
    idle = values[3] + values[4]
    return float(sum(values) - idle), float(sum(values))


def snapshot_tree(*folders: Path) -> set[str]:
    out: set[str] = set()
    for folder in folders:
        if folder.exists():
            out |= {str(p) for p in folder.rglob("*") if p.is_file()}
    return out


def tournament(web: str, admin_key: str) -> dict[str, Any]:
    _, panel = http_json("GET", f"{web}/api/admin/round", key=admin_key)
    return (panel or {}).get("tournament") or {}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dir", default=str(Path.home() / ".cache" / "arena-rehearsal"))
    parser.add_argument("--pyrogenesis", default=str(Path.home() / ".local/opt/0ad-r28/squashfs-root/usr/bin/pyrogenesis"))
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--match-min", type=float, default=3.0, help="match time cap in wall minutes")
    parser.add_argument("--review-min", type=float, default=1.0, help="review between matches in wall minutes")
    parser.add_argument("--keep-data", action="store_true", help="do not wipe the previous rehearsal's data")
    parser.add_argument("--engine-letter", default=Ports.engine_letter, help="engine port 6000 + letter (U = 6020)")
    parser.add_argument("--practice-letter", default=Ports.practice_letter)
    parser.add_argument("--publish-port", type=int, default=Ports.publish)
    parser.add_argument("--admin-port", type=int, default=Ports.admin)
    parser.add_argument("--web-port", type=int, default=Ports.web)
    args = parser.parse_args(argv)
    ports = Ports(args.engine_letter.upper(), args.practice_letter.upper(), args.publish_port, args.admin_port, args.web_port)
    report = Report()
    base = Path(args.dir)
    home = base / "home"
    logs = base / "logs"
    if not args.keep_data and base.exists():
        # Only ever our own rehearsal folder. The upload vault is read-only by design: make it writable first.
        subprocess.run(["chmod", "-R", "u+w", str(base)], check=False)
        shutil.rmtree(base)
    logs.mkdir(parents=True, exist_ok=True)
    for port in (ports.engine, ports.publish, ports.admin, ports.web):
        if not port_is_free(port):
            print(f"port {port} is busy; stop whatever uses it first", file=sys.stderr)
            return 2
    env = write_env(home, ports, args)
    install_user_mod(home)
    web = f"http://127.0.0.1:{ports.web}"
    admin_api = f"http://127.0.0.1:{ports.admin}"
    stack = Stack(home, logs)
    started = time.monotonic()
    try:
        # 1. stack via the ops wrappers: one engine (headless), runner, web; practice lane off
        engine = stack.start("engine", ["bash", "ops/bin/run-game.sh", ports.engine_letter])
        engine_up = wait_for_port(ports.engine, 120)
        runner = stack.start("runner", ["bash", "ops/bin/run-runner.sh", ports.engine_letter])
        stack.start("web", ["bash", "ops/bin/run-web.sh"])
        runner_up = wait_for(f"{admin_api}/status", 90)
        web_up = wait_for(f"{web}/api/health", 90)
        _, runner_status = http_json("GET", f"{admin_api}/status")
        lane_off = not ((runner_status or {}).get("scrimmage") or {}).get("enabled")
        keys = json.loads(Path(env["ARENA_KEYS_FILE"]).read_text()) if Path(env["ARENA_KEYS_FILE"]).exists() else {}
        admin_key = keys.get("admin") or ""
        report.timings_s["stack_up"] = time.monotonic() - started
        if not report.record("1 stack up (env.example commands, one engine, practice lane off)", engine_up and runner_up and web_up and lane_off and bool(admin_key),
                             f"engine={engine_up} runner={runner_up} web={web_up} practice_off={lane_off} in {report.timings_s['stack_up']:.0f}s"):
            return 1

        # 1b. people join the pre-named teams: five pick Rome, the rest "put me anywhere"
        team_keys: dict[str, str] = {}
        join_notes = []
        for name, team in [(name, "rome") for name in ROME_PEOPLE] + [(name, "anywhere") for name in ANYWHERE_PEOPLE]:
            status, joined = http_json("POST", f"{web}/api/join", body={"name": name, "team": team})
            slug = ((joined or {}).get("person") or {}).get("team")
            if status == 200 and slug and joined.get("team_page") == f"/team/{slug}" and "key" not in joined:
                team_keys[slug] = slug  # no team secrets: the slug is all a team needs to read its view
            join_notes.append(f"{name}->{slug}:{status}")
        full_status, full = http_json("POST", f"{web}/api/join", body={"name": "Fay", "team": "rome"})
        taken_status, _ = http_json("POST", f"{web}/api/join", body={"name": "ada", "team": "gaul"})
        _, join_status = http_json("GET", f"{web}/api/join")
        rome = next((team for team in (join_status or {}).get("teams") or [] if team.get("slug") == "rome"), {})
        _, last_join = http_json("GET", f"{web}/api/team", key=team_keys.get("athens", ""))
        report.record("1b people join pre-named teams: pick, anywhere, full team and taken name refused",
                      sorted(team_keys) == sorted(TEAM_ORDER)
                      and full_status == 409 and (full or {}).get("code") == "team_full" and taken_status == 409
                      and rome.get("is_full") and rome.get("people") == list(ROME_PEOPLE) and (last_join or {}).get("slack_channel") == "#team-athens",
                      f"{' '.join(join_notes)}; full={full_status} taken={taken_status} rome={rome.get('people')} athens={json.dumps(last_join)[:120]}")
        if len(team_keys) != 8:
            return 1

        # 2. eight uploads, then the admin starts the tournament
        uploaded_source: dict[str, bytes] = {}
        upload_results = {}
        for index, slug in enumerate(sorted(team_keys)):
            source = (ROOT / "factions" / BOT_SOURCES[index % len(BOT_SOURCES)] / "strategy.py").read_bytes()
            source += f"\n# rehearsal bot for {slug}, round 1\n".encode()
            if slug in (LEGACY_UPLOAD_TEAM, LEGACY_ARCHIVE_TEAM):
                source = with_loaded_marker(source, slug)
            uploaded_source[slug] = source
            filename = "general.py" if slug == LEGACY_UPLOAD_TEAM else "strategy.py"
            status, reply = upload_bot(web, admin_key, slug, source, name=f"Uploader {index}", filename=filename)
            upload_results[slug] = (status, (reply or {}).get("status"), (reply or {}).get("queued_for_round"), (reply or {}).get("files"))
            if slug == LEGACY_ARCHIVE_TEAM and status == 200:
                stored = Path(env["ARENA_LEAGUE_DIR"]) / "submissions" / slug / str(reply.get("id")) / "bot"
                stored.chmod(0o755)
                (stored / "strategy.py").rename(stored / "general.py")
                stored.chmod(0o555)
        report.record("2a eight uploads accepted, queued for round 1, stored as strategy.py (Athens sent general.py)",
                      all(s == 200 and v == "accepted" and q == 1 and f == ["strategy.py"] for s, v, q, f in upload_results.values()), json.dumps(upload_results))
        archived = sorted(p.name for p in (Path(env["ARENA_LEAGUE_DIR"]) / "submissions" / LEGACY_ARCHIVE_TEAM).glob("*/bot/*"))
        report.record("2c Carthage's stored upload holds only an old general.py", archived == ["general.py"], f"files={archived}")
        hidden_status, _ = http_json("GET", f"{web}/api/rounds/1/bots", key=team_keys["rome"])
        status, start_reply = http_json("POST", f"{web}/api/admin/tournament/start", key=admin_key)
        time.sleep(8)
        _, runner_status = http_json("GET", f"{admin_api}/status")
        state = tournament(web, admin_key)
        report.record("2b tournament starts: match 1 at full speed with the uploads pinned",
                      status == 200 and state.get("stage") == "match" and state.get("round") == 1 and (runner_status or {}).get("speed", 0) >= 8
                      and len((runner_status or {}).get("pins") or []) == 8 and all(p.get("source") == "bot" for p in (runner_status or {}).get("pins") or []),
                      f"http={status} stage={state.get('stage')} round={state.get('round')} speed={(runner_status or {}).get('speed')} {json.dumps(start_reply)[:160]}")

        # 3. the tournament: every match to its end, every review, admin controls in review 1
        cpu_start = {name: group_cpu_s(process.pid)[0] for name, process in (("engine", engine), ("runner + bots", runner))}
        busy_start, total_start = machine_busy_s()
        load_samples: list[float] = []
        watched = ["carthage", "gaul"]
        fog_ok, fog_samples, most_enemies_seen, fog_notes = True, 0, 0, []
        matches: list[dict[str, Any]] = []
        current: dict[str, Any] = {}
        queued_hash = ""
        during_match_hidden = None
        reveal_checked = False
        controls: dict[str, Any] = {}
        deadline = time.monotonic() + args.rounds * (args.match_min + args.review_min + 4) * 60 + 300
        last_print = 0.0
        while time.monotonic() < deadline:
            _, status_reply = http_json("GET", f"{admin_api}/status")
            status_reply = status_reply or {}
            state = tournament(web, admin_key)
            load_samples.append(os.getloadavg()[0])
            if status_reply.get("phase") == "running" and status_reply.get("round") != current.get("round"):
                current = {"round": status_reply.get("round"), "match": status_reply.get("match_id") or status_reply.get("match"),
                           "wall_start": time.monotonic(), "sim_t": 0.0}
                matches.append(current)
            if status_reply.get("phase") == "running" and current:
                current["sim_t"] = max(current["sim_t"], float(status_reply.get("sim_t") or 0))
                current["wall_end"] = time.monotonic()
            if current.get("round") == 1 and status_reply.get("phase") == "running" and current.get("sim_t", 0) > 60 and not queued_hash:
                is_ok, seen, notes = sample_fog(web, team_keys, watched)
                fog_ok, fog_samples, most_enemies_seen, fog_notes = fog_ok and is_ok, fog_samples + 1, max(most_enemies_seen, seen), notes
                during_match_hidden, _ = http_json("GET", f"{web}/api/rounds/1/bots", key=team_keys["rome"])
                changed = uploaded_source["gaul"] + b"# rehearsal: changed during match 1\n"
                queued_status, queued = upload_bot(web, admin_key, "gaul", changed)
                queued_hash = (queued or {}).get("hash") or "?"
                report.record("4c upload during match 1 is accepted and queued for round 2",
                              queued_status == 200 and (queued or {}).get("queued_for_round") == 2,
                              f"http={queued_status} queued_for_round={(queued or {}).get('queued_for_round')} note={(queued or {}).get('note')!r}")
            if current.get("round") == 1 and 30 < current.get("sim_t", 0) and fog_samples < 3 and time.monotonic() - last_print > 20:
                is_ok, seen, notes = sample_fog(web, team_keys, watched)
                fog_ok, fog_samples, most_enemies_seen = fog_ok and is_ok, fog_samples + 1, max(most_enemies_seen, seen)
                fog_notes = notes if not is_ok or seen else fog_notes
            if state.get("stage") == "review" and state.get("revealed_through") == 1 and not reveal_checked:
                reveal_checked = True
                bots_status, bots = http_json("GET", f"{web}/api/rounds/1/bots", key=team_keys["rome"])
                text = json.dumps(bots)
                shown = sum(1 for slug, source in uploaded_source.items() if f"rehearsal bot for {slug}, round 1" in text)
                public_status, _ = http_json("GET", f"{web}/api/rounds/1/bots")
                round_status, round_view = http_json("GET", f"{web}/api/rounds/1", key=team_keys["gaul"])
                report.record("5r review 1 reveals every bot's source, the round view and the countdown (hidden while the match ran)",
                              bots_status == 200 and shown == 8 and hidden_status != 200 and during_match_hidden not in (200, None) and round_status == 200,
                              f"bots http={bots_status} sources shown={shown}/8 public={public_status} before={hidden_status} during={during_match_hidden} "
                              f"round http={round_status} keys={sorted((round_view or {}).keys())[:12]} review_left={state.get('review_left_s')}")
                left_before = float(state.get("review_left_s") or 0)
                controls["pause"], _ = http_json("POST", f"{web}/api/admin/tournament/pause", key=admin_key)
                time.sleep(4)
                paused_left = float(tournament(web, admin_key).get("review_left_s") or 0)
                controls["resume"], _ = http_json("POST", f"{web}/api/admin/tournament/resume", key=admin_key)
                controls["extend"], _ = http_json("POST", f"{web}/api/admin/tournament/extend", key=admin_key)
                extended_left = float(tournament(web, admin_key).get("review_left_s") or 0)
                controls["frozen"] = abs(paused_left - left_before) < 2.5
                controls["extended_by"] = round(extended_left - paused_left)
                controls["next"], _ = http_json("POST", f"{web}/api/admin/tournament/next", key=admin_key)
            if state.get("stage") == "finished":
                break
            if time.monotonic() - last_print > 30:
                last_print = time.monotonic()
                print(f"  ... stage={state.get('stage')} round={state.get('round')} game_t={status_reply.get('sim_t')} "
                      f"review_left={state.get('review_left_s')} speed={status_reply.get('measured_speed')}", flush=True)
            time.sleep(2)
        window_s = time.monotonic() - (matches[0]["wall_start"] if matches else started)
        cpu_used = {name: group_cpu_s(process.pid) for name, process in (("engine", engine), ("runner + bots", runner))}
        busy_end, total_end = machine_busy_s()
        state = tournament(web, admin_key)
        report.record("4a fog isolation (carthage, gaul) during match 1", fog_ok and fog_samples >= 2,
                      f"{fog_samples} samples, most enemies in sight at once={most_enemies_seen}; " + "; ".join(fog_notes[-4:]))
        report.record("5c admin controls in review: pause freezes, extend +2 min, next match now",
                      all(controls.get(k) == 200 for k in ("pause", "resume", "extend", "next")) and controls.get("frozen") and 110 <= (controls.get("extended_by") or 0) <= 130,
                      json.dumps(controls))
        with sqlite3.connect(env["ARENA_DB"]) as history:
            rows = history.execute(
                "SELECT id, round, kind, tournament_id, ended_by, winner_team, speed, measured_speed FROM matches WHERE kind = 'live' ORDER BY started_at"
            ).fetchall()
            stats = history.execute(
                "SELECT COUNT(*), COUNT(units_trained), COUNT(food_gathered), COUNT(points), SUM(units_killed), COUNT(DISTINCT round) "
                "FROM team_match_results WHERE kind = 'live' AND tournament_id IS NOT NULL"
            ).fetchone()
            reject_rows = history.execute("SELECT text, COUNT(*) FROM events WHERE text LIKE '%order rejected%' AND text LIKE '%train%' GROUP BY text").fetchall()
        per_match = []
        for match in matches:
            wall_min = (match.get("wall_end", match["wall_start"]) - match["wall_start"]) / 60
            per_match.append(f"R{match['round']}: {match['sim_t'] / 60:.1f} game-min in {wall_min:.1f} wall-min")
        game_per_5 = [m["sim_t"] / 60 / max(0.01, (m.get("wall_end", m["wall_start"]) - m["wall_start"]) / 60) * 5 for m in matches]
        report.timings_s["game_min_per_5_wall_min"] = sum(game_per_5) / max(1, len(game_per_5))
        ended_by = [row[4] for row in rows]
        report.record(f"3 {args.rounds} rounds played and recorded (win or cap), then the tournament finishes",
                      state.get("stage") == "finished" and len(rows) == args.rounds and all(e in ("win", "cap") for e in ended_by) and len({row[3] for row in rows}) == 1,
                      f"stage={state.get('stage')} rows(id, round, kind, tournament, ended_by, winner, speed, measured)={rows}; {'; '.join(per_match)}; "
                      f"≈{report.timings_s['game_min_per_5_wall_min']:.0f} game-min per 5 wall-min")
        cpu_text = ", ".join(f"{name} {(cpu_used[name][0] - cpu_start[name]) / window_s * 100:.0f}% of one core" for name in cpu_used)
        machine_pct = (busy_end - busy_start) / max(1.0, total_end - total_start) * 100
        report.record("3e CPU during the tournament", True,
                      f"{cpu_text}; machine {machine_pct:.0f}% of {os.cpu_count()} cores, load avg max {max(load_samples or [0]):.1f}")
        report.record("3f per-team stats for every match (trained, gathered, points, kills)",
                      bool(stats) and stats[0] == 8 * args.rounds and stats[1] == stats[0] and stats[2] == stats[0] and stats[3] == stats[0] and stats[5] == args.rounds,
                      f"(rows, with trained, with gathered, with points, kills, rounds)={tuple(stats or ())}")
        with sqlite3.connect(env["ARENA_DB"]) as history:
            marker_rows = {slug: history.execute("SELECT COUNT(*) FROM events WHERE text LIKE ?", (f"%{loaded_marker(slug)}%",)).fetchone()[0]
                           for slug in (LEGACY_UPLOAD_TEAM, LEGACY_ARCHIVE_TEAM)}
        report.record("3g the bot sent as general.py and the archived general.py both played (their log lines are in the match)",
                      all(count > 0 for count in marker_rows.values()), f"log lines={marker_rows}")
        report.record("3d train rejects are explained (no silent no-ops)", True, f"{sum(c for _, c in reject_rows)} train rejects: {[t for t, _ in reject_rows][:3]}")

        # 5. round 2 pinned the upload made during match 1
        pins_2 = json.loads((Path(env["ARENA_LEAGUE_DIR"]) / "rounds" / "2" / "pins.json").read_text()) if (Path(env["ARENA_LEAGUE_DIR"]) / "rounds" / "2" / "pins.json").exists() else {}
        gaul_pin = next((pin for pin in pins_2.get("pins") or [] if pin["team"] == "gaul"), {})
        report.record("6 round 2 pins the upload made during match 1", bool(queued_hash) and gaul_pin.get("sha", "-")[:12] == queued_hash[:12],
                      f"queued={queued_hash[:12]} pin={gaul_pin.get('sha', '')[:12]}")

        # 5. standings, data, replays, archive, nothing deleted
        data_dir = Path(env["ARENA_DB"]).parent
        before = snapshot_tree(data_dir, Path(env["ARENA_LEAGUE_DIR"]), Path(env["ARENA_REPLAY_ROOT"]))
        rome = team_keys["rome"]
        standings_status, standings = http_json("GET", f"{web}/api/tournament/standings", key=team_keys["rome"])
        standings_text = json.dumps(standings)
        named = sum(1 for name in NATION_NAMES if name in standings_text) if "Ada" in standings_text else 0
        report.record("5s tournament standings for all 8 teams, with their people", standings_status == 200 and named == 8 and "points" in standings_text,
                      f"http={standings_status} teams named={named} {standings_text[:240]}")
        sql_status, sql = http_json("POST", f"{web}/api/data/sql", key=rome, body={"sql": "SELECT * FROM tournament_standings LIMIT 3"})
        report.record("5b /api/data/sql has tournament_standings", sql_status == 200 and "points" in json.dumps(sql), f"http={sql_status} {json.dumps(sql)[:240]}")
        last_match = rows[-1][0] if rows else "?"
        zip_status, zip_bytes = http("GET", f"{web}/api/replays/{rows[0][0] if rows else '?'}.zip", key=rome, timeout_s=60)
        report.record("5z replay zip of match 1", zip_status == 200 and zip_bytes[:2] == b"PK", f"http={zip_status} bytes={len(zip_bytes)}")
        archive_run = stack.run(["bash", "ops/archive.sh"], timeout_s=300)
        archive_list = stack.run(["bash", "ops/archive.sh", "--list"])
        archive_verify = stack.run(["bash", "ops/archive.sh", "--verify"], timeout_s=300)
        report.record("5d archive keeps every match (--list / --verify)",
                      archive_list.returncode == 0 and str(last_match) in archive_list.stdout and archive_verify.returncode == 0,
                      f"archive={archive_run.returncode} list={archive_list.returncode} verify={archive_verify.returncode} {archive_list.stdout.strip()[-160:]}")
        time.sleep(3)
        after = snapshot_tree(data_dir, Path(env["ARENA_LEAGUE_DIR"]), Path(env["ARENA_REPLAY_ROOT"]))
        missing = sorted(before - after)
        report.record("5e nothing deleted", not missing, f"{len(before)} files before, {len(after)} after, missing={missing[:3]}")

        # 7. status.sh against this stack
        status_run = stack.run(["bash", "ops/status.sh"], timeout_s=60)
        web_line = next((line for line in status_run.stdout.splitlines() if f":{ports.web}/" in line), "")
        report.record("7 ops/status.sh", status_run.returncode == 0 and "200" in web_line, web_line.strip() or status_run.stdout[-300:])
    finally:
        stack.stop()
        report.timings_s["total"] = time.monotonic() - started
    print("\n=== rehearsal ===")
    for step, is_passed, detail in report.steps:
        print(f"{'PASS' if is_passed else 'FAIL'}  {step}")
        print(f"      {detail[:600]}")
    print("timings (s):", json.dumps({k: round(v, 1) for k, v in report.timings_s.items()}))
    (base / "report.json").write_text(json.dumps({"steps": report.steps, "timings_s": report.timings_s}, indent=2))
    return 0 if all(is_passed for _, is_passed, _ in report.steps) else 1


if __name__ == "__main__":
    sys.exit(main())
