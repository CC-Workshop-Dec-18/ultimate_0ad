"""Full dress rehearsal on isolated ports, in the Dec 18 format: teams join on /join, one main game at
real time (time limit → highest score wins), the fast practice lane beside it, an upload during the
main game that lands in round 2, then history/data/replay/archive and team roll-ups.

    python tools/rehearse.py                 # engines :6020 (U, main) + :6021 (V, practice), runner :8140/:8240, web :8050
    python tools/rehearse.py --main-min 6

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
BOT_SOURCES = ("_template", "starter_economy", "starter_rush", "starter_turtle")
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


TEAM_NAMES = (
    ("Night Owls", ["Ada", "Ben"]), ("Byte Club", ["Cy", "Dee"]), ("Root Access", ["Eve"]), ("Null Pointers", ["Fay", "Gus", "Hal"]),
    ("Merge Conflict", ["Ida"]), ("Stack Smash", ["Jo", "Kai"]), ("Hot Path", ["Lu"]), ("Cold Start", ["Max", "Nia"]),
)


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


def upload_bot(web: str, key: str, source: bytes) -> tuple[int, Any]:
    boundary = uuid.uuid4().hex
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"bot\"; filename=\"general.py\"\r\n"
        f"Content-Type: text/x-python\r\n\r\n"
    ).encode() + source + f"\r\n--{boundary}--\r\n".encode()
    return http_json("POST", f"{web}/api/submit", key=key, data=body, content_type=f"multipart/form-data; boundary={boundary}")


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
        "ARENA_ROUND_LIMIT_MIN": f"{args.main_min:g}",
        "ARENA_SCRIMMAGE": "1",
        "ARENA_SCRIMMAGE_MATCH": ports.practice_letter,
        "ARENA_SCRIMMAGE_PORT": str(ports.practice),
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
    target = home / ".local" / "share" / "0ad" / "mods" / "user"
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(ROOT / "ops" / "0ad-mod" / "user", target)


class Stack:
    def __init__(self, home: Path, logs: Path) -> None:
        self.home = home
        self.logs = logs
        self.processes: list[tuple[str, subprocess.Popen]] = []

    def start(self, name: str, argv: list[str]) -> subprocess.Popen:
        env = {**os.environ, "HOME": str(self.home)}
        for leaked in [k for k in env if k.startswith("ARENA_") or k.startswith("XDG_")]:
            env.pop(leaked)
        log = open(self.logs / f"{name}.log", "ab")
        process = subprocess.Popen(argv, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        self.processes.append((name, process))
        return process

    def run(self, argv: list[str], timeout_s: float = 120) -> subprocess.CompletedProcess:
        env = {**os.environ, "HOME": str(self.home)}
        for leaked in [k for k in env if k.startswith("ARENA_") or k.startswith("XDG_")]:
            env.pop(leaked)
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dir", default=str(Path.home() / ".cache" / "arena-rehearsal"))
    parser.add_argument("--pyrogenesis", default=str(Path.home() / ".local/opt/0ad-r28/squashfs-root/usr/bin/pyrogenesis"))
    parser.add_argument("--main-min", type=float, default=6.0, help="main game at 1x runs this many wall minutes, then its time limit ends it")
    parser.add_argument("--keep-data", action="store_true", help="do not wipe the previous rehearsal's data")
    args = parser.parse_args(argv)
    ports = Ports()
    report = Report()
    base = Path(args.dir)
    home = base / "home"
    logs = base / "logs"
    if not args.keep_data and base.exists():
        # Only ever our own rehearsal folder. The upload vault is read-only by design: make it writable first.
        subprocess.run(["chmod", "-R", "u+w", str(base)], check=False)
        shutil.rmtree(base)
    logs.mkdir(parents=True, exist_ok=True)
    for port in (ports.engine, ports.practice, ports.publish, ports.admin, ports.web):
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
        # 1. stack via the ops wrappers: main engine, practice engine (nice), runner, web
        main_engine = stack.start("engine", ["bash", "ops/bin/run-game.sh", ports.engine_letter])
        engines_up = wait_for_port(ports.engine, 120)
        practice_engine = stack.start("practice-engine", ["bash", "ops/bin/run-game.sh", ports.practice_letter])
        engines_up = engines_up and wait_for_port(ports.practice, 120)
        runner = stack.start("runner", ["bash", "ops/bin/run-runner.sh", ports.engine_letter])
        stack.start("web", ["bash", "ops/bin/run-web.sh"])
        runner_up = wait_for(f"{admin_api}/status", 90)
        web_up = wait_for(f"{web}/api/health", 90)
        _, runner_status = http_json("GET", f"{admin_api}/status")
        lane_on = bool(((runner_status or {}).get("scrimmage") or {}).get("enabled"))
        keys = json.loads(Path(env["ARENA_KEYS_FILE"]).read_text()) if Path(env["ARENA_KEYS_FILE"]).exists() else {}
        admin_key = keys.get("admin") or ""
        report.timings_s["stack_up"] = time.monotonic() - started
        if not report.record("1 stack up (env.example commands, two engines, practice lane on)", engines_up and runner_up and web_up and lane_on and bool(admin_key),
                             f"engines={engines_up} runner={runner_up} web={web_up} practice_lane={lane_on} in {report.timings_s['stack_up']:.0f}s"):
            return 1

        # 1b. eight teams of people join on /join and are assigned nations
        team_keys: dict[str, str] = {}
        team_ids: dict[str, int] = {}
        join_notes = []
        for name, members in TEAM_NAMES:
            status, joined = http_json("POST", f"{web}/api/join", body={"name": name, "members": members})
            team = (joined or {}).get("team") or {}
            slot, key = team.get("slot") or (joined or {}).get("slot"), (joined or {}).get("key")
            if status == 200 and slot and key:
                team_keys[slot], team_ids[slot] = key, int(team.get("id") or 0)
            join_notes.append(f"{name}->{slot}:{status}")
        taken_status, taken = http_json("POST", f"{web}/api/join", body={"name": "night owls", "members": ["Zed"]})
        full_status, full = http_json("POST", f"{web}/api/join", body={"name": "Ninth Team", "members": ["Zed"]})
        is_full_listed = "Night Owls" in json.dumps(full)
        is_workshop_keys = all(key == f"ccworkshop_{slot}" for slot, key in team_keys.items())
        report.record("1b eight teams join, nations assigned, name taken and arena full refused",
                      len(team_keys) == 8 and is_workshop_keys and taken_status in (409, 422) and full_status in (409, 422) and is_full_listed,
                      f"{' '.join(join_notes)}; taken={taken_status} full={full_status} lists_teams={is_full_listed}")
        if len(team_keys) != 8:
            return 1

        # 2. eight uploads, start round 1: one main game at real time
        upload_results = {}
        for index, (slug, key) in enumerate(sorted(team_keys.items())):
            source = (ROOT / "factions" / BOT_SOURCES[index % len(BOT_SOURCES)] / "general.py").read_bytes()
            status, reply = upload_bot(web, key, source)
            upload_results[slug] = (status, (reply or {}).get("status"), (reply or {}).get("queued_for_round"))
        report.record("2a eight uploads accepted, queued for round 1", all(s == 200 and v == "accepted" and q == 1 for s, v, q in upload_results.values()), json.dumps(upload_results))
        status, start_reply = http_json("POST", f"{web}/api/admin/round/start", key=admin_key)
        match_started = time.monotonic()
        _, round_panel = http_json("GET", f"{web}/api/admin/round", key=admin_key)
        pins = {pin["team"]: pin for pin in (round_panel or {}).get("pins") or []}
        pinned_uploads = sum(1 for pin in pins.values() if pin.get("source") == "bot")
        time.sleep(5)
        _, runner_status = http_json("GET", f"{admin_api}/status")
        main_speed = (runner_status or {}).get("speed")
        report.record("2b round 1 main game started at 1x with uploads pinned", status == 200 and pinned_uploads == 8 and main_speed == 1.0,
                      f"http={status} pinned_uploads={pinned_uploads} speed={main_speed} {start_reply.get('text') if isinstance(start_reply, dict) else start_reply}")
        main_match = (runner_status or {}).get("match")

        # 4. during the main game: orders, an upload that waits for round 2, fog, CPU, practice throughput
        cpu_start = {name: group_cpu_s(process.pid)[0] for name, process in (("main engine", main_engine), ("practice engine", practice_engine), ("runner + bots", runner))}
        busy_start, total_start = machine_busy_s()
        load_samples: list[float] = []
        _, lane = http_json("GET", f"{admin_api}/scrimmage")
        played_start = (lane or {}).get("played", 0)
        time.sleep(20)
        watched = ["carthage", "gaul"]
        fog_ok, fog_samples, most_enemies_seen, fog_notes = True, 0, 0, []
        is_ok, seen, notes = sample_fog(web, team_keys, watched)
        fog_ok, fog_samples, most_enemies_seen, fog_notes = fog_ok and is_ok, 1, max(most_enemies_seen, seen), notes
        _, sparta_view = http_json("GET", f"{web}/api/state", key=team_keys["sparta"])
        own_unit = next((u["id"] for u in sparta_view.get("units") or []), None)
        bad_target_status, _ = http_json("POST", f"{web}/api/orders", key=team_keys["sparta"],
                                         body={"orders": [{"type": "diplomacy", "player": 99, "status": "ally"}]})
        mixed_status, mixed = http_json("POST", f"{web}/api/orders", key=team_keys["sparta"], body={"note": "rehearsal", "orders": [
            {"type": "gather", "entities": [own_unit], "target": 987654321},  # unknown node → runner rejects only this
            {"type": "stop", "entities": [own_unit]},
        ]})
        time.sleep(8)
        _, errors = http_json("GET", f"{web}/api/errors", key=team_keys["sparta"])
        runner_rejected = "987654321" in json.dumps(errors)[:4000]
        report.record("4b bad orders via /api/orders", bad_target_status == 400 and mixed_status == 200 and (mixed or {}).get("accepted") == 2 and runner_rejected,
                      f"bad target http={bad_target_status}; mixed http={mixed_status} accepted={(mixed or {}).get('accepted')}; runner reject in /api/errors={runner_rejected}")
        changed = (ROOT / "factions" / "_template" / "general.py").read_bytes() + b"\n# rehearsal: changed during round 1\n"
        queued_status, queued = upload_bot(web, team_keys["gaul"], changed)
        queued_hash = (queued or {}).get("hash") or ""
        report.record("4c upload during the main game is accepted and queued for round 2",
                      queued_status == 200 and (queued or {}).get("queued_for_round") == 2 and "queued for round 2" in str((queued or {}).get("note")),
                      f"http={queued_status} queued_for_round={(queued or {}).get('queued_for_round')} note={(queued or {}).get('note')!r}")

        # 3. the main game runs until its safety time limit; the highest score wins
        winner, phase, last_print = None, None, 0.0
        deadline = time.monotonic() + args.main_min * 60 + 240
        while time.monotonic() < deadline:
            _, status_reply = http_json("GET", f"{admin_api}/status")
            status_reply = status_reply or {}
            phase, winner = status_reply.get("phase"), status_reply.get("winner") or winner
            if phase == "ended" and status_reply.get("match") == main_match:
                break
            load_samples.append(os.getloadavg()[0])
            if time.monotonic() - last_print > 60:
                last_print = time.monotonic()
                is_ok, seen, notes = sample_fog(web, team_keys, watched)
                fog_ok, fog_samples = fog_ok and is_ok, fog_samples + 1
                most_enemies_seen = max(most_enemies_seen, seen)
                fog_notes = notes if not is_ok or seen else fog_notes
                lane = (status_reply.get("scrimmage") or {})
                print(f"  ... {main_match} game_t={status_reply.get('sim_t')} wall={(time.monotonic() - match_started) / 60:.1f} min; "
                      f"practice played={lane.get('played')} now={lane.get('match')} last={lane.get('last')}", flush=True)
            time.sleep(5)
        window_s = time.monotonic() - match_started
        cpu_used = {name: group_cpu_s(process.pid) for name, process in (("main engine", main_engine), ("practice engine", practice_engine), ("runner + bots", runner))}
        busy_end, total_end = machine_busy_s()
        _, lane = http_json("GET", f"{admin_api}/scrimmage")
        scrimmages = (lane or {}).get("played", 0) - played_start
        report.record("4a fog isolation (carthage, gaul) during the main game", fog_ok and fog_samples >= 2,
                      f"{fog_samples} samples, most enemies in sight at once={most_enemies_seen}; " + "; ".join(fog_notes[-4:]))
        with sqlite3.connect(env["ARENA_DB"]) as history:
            main_row = history.execute("SELECT kind, ended_by, winner_team, speed, measured_speed, status FROM matches WHERE id = ?", (main_match,)).fetchone()
            practice_rows = history.execute("SELECT id, ended_by, measured_speed FROM matches WHERE kind = 'scrimmage' AND status = 'ended' ORDER BY started_at").fetchall()
            reject_rows = history.execute("SELECT text, COUNT(*) FROM events WHERE match = ? AND text LIKE '%order rejected%' GROUP BY text", (main_match,)).fetchall()
        report.timings_s["main_wall"] = window_s
        report.record("3 main game ends at its time limit; highest score wins (ended_by='cap'), real time",
                      bool(main_row) and main_row[0] == "live" and main_row[1] == "cap" and bool(main_row[2]) and main_row[3] == 1.0 and 0.85 <= (main_row[4] or 0) <= 1.1,
                      f"match={main_match} row(kind, ended_by, winner, speed, measured_speed, status)={main_row} wall={window_s / 60:.1f} min")
        cpu_text = ", ".join(f"{name} {used / window_s * 100:.0f}% of one core ({count} procs, {niced} niced)" for name, (used, count, niced) in
                             ((n, (cpu_used[n][0] - cpu_start[n], cpu_used[n][1], cpu_used[n][2])) for n in cpu_used))
        machine_pct = (busy_end - busy_start) / max(1.0, total_end - total_start) * 100
        per_10_min = scrimmages / window_s * 600
        practice_speeds = [row[2] for row in practice_rows if row[2]]
        report.record("3e both lanes on one desktop: CPU and practice throughput",
                      scrimmages >= 1 and cpu_used["practice engine"][2] >= 1,
                      f"{cpu_text}; machine {machine_pct:.0f}% of {os.cpu_count()} cores, load avg max {max(load_samples or [0]):.1f}; "
                      f"{scrimmages} scrimmages in {window_s / 60:.1f} min = {per_10_min:.1f} per 10 min; practice measured speed {practice_speeds[-5:]}")
        report.timings_s["scrimmages_per_10_min"] = per_10_min
        train_rejects = [(text, count) for text, count in reject_rows if "train" in text.lower()]
        report.record("3d no train rejects (foundations)", not train_rejects, f"train rejects={sum(c for _, c in train_rejects)}")

        # 5. history, data, replays (both kinds), team roll-ups, archive, nothing deleted
        data_dir = Path(env["ARENA_DB"]).parent
        before = snapshot_tree(data_dir, Path(env["ARENA_LEAGUE_DIR"]), Path(env["ARENA_REPLAY_ROOT"]))
        rome = team_keys["rome"]
        _, history = http_json("GET", f"{web}/api/history/matches", key=rome)
        rows = history.get("matches", history) if isinstance(history, dict) else history
        history_row = next((row for row in rows or [] if row.get("id") == main_match), None)
        report.record("5a /api/history/matches", bool(history_row) and history_row.get("status") == "ended", json.dumps(history_row)[:200] if history_row else "missing")
        sql_status, sql = http_json("POST", f"{web}/api/data/sql", key=rome, body={"sql": "SELECT kind, COUNT(*) FROM matches_public GROUP BY kind"})
        report.record("5b /api/data/sql has both kinds", sql_status == 200 and "live" in json.dumps(sql) and "scrimmage" in json.dumps(sql), f"http={sql_status} {json.dumps(sql)[:200]}")
        with sqlite3.connect(env["ARENA_DB"]) as history_db:
            rollup = history_db.execute(
                "SELECT w.name, r.kind, COUNT(*), SUM(r.result = 'win'), ROUND(AVG(r.score), 3), COUNT(DISTINCT r.slot) "
                "FROM team_match_results r JOIN workshop_teams w ON w.id = r.workshop_team_id GROUP BY w.id, r.kind ORDER BY w.name, r.kind"
            ).fetchall()
        teams_with_live = {name for name, kind, *_ in rollup if kind == "live"}
        teams_with_practice = {name for name, kind, *_ in rollup if kind == "scrimmage"}
        report.record("5f stats roll up by team of people (live and scrimmage separately)",
                      len(teams_with_live) == 8 and len(teams_with_practice) == 8,
                      f"live teams={len(teams_with_live)} scrimmage teams={len(teams_with_practice)}; {rollup[:4]}")
        names_status, names = http_json("POST", f"{web}/api/data/sql", key=rome, body={"sql": "SELECT * FROM team_records ORDER BY kind, wins DESC"})
        versions_status, versions = http_json("POST", f"{web}/api/data/sql", key=rome, body={"sql": "SELECT * FROM team_version_records"})
        report.record("5g public data shows team names, members and records (live and scrimmage)",
                      names_status == 200 and versions_status == 200 and "Night Owls" in json.dumps(names) and "scrimmage" in json.dumps(names),
                      f"team_records http={names_status} {json.dumps(names)[:240]}; team_version_records http={versions_status}")
        scrimmage_status, scrimmage_reply = http_json("GET", f"{web}/api/scrimmages", key=rome)
        report.record("5h team sees its own scrimmage results (/api/scrimmages)", scrimmage_status == 200 and bool(practice_rows) and practice_rows[0][0] in json.dumps(scrimmage_reply),
                      f"http={scrimmage_status} {json.dumps(scrimmage_reply)[:200]}")
        replay_index = json.loads(Path(env["ARENA_REPLAY_INDEX"]).read_text())
        practice_replays = [m for m in replay_index if m.startswith("S")]
        distinct_dirs = len({v["dir"] for v in replay_index.values()}) == len(replay_index)
        zip_status, zip_bytes = http("GET", f"{web}/api/replays/{main_match}.zip", key=rome, timeout_s=60)
        report.record("5c replays: main zip, scrimmages indexed, one dir per match", zip_status == 200 and zip_bytes[:2] == b"PK" and bool(practice_replays) and distinct_dirs,
                      f"main zip http={zip_status} bytes={len(zip_bytes)}; scrimmage replays={len(practice_replays)}; distinct dirs={distinct_dirs}")
        archive_run = stack.run(["bash", "ops/archive.sh"], timeout_s=300)
        archive_list = stack.run(["bash", "ops/archive.sh", "--list"])
        archive_verify = stack.run(["bash", "ops/archive.sh", "--verify"], timeout_s=300)
        archived = archive_list.stdout
        report.record("5d archive keeps both lanes (--list / --verify)",
                      archive_list.returncode == 0 and str(main_match) in archived and any(m in archived for m in practice_replays) and archive_verify.returncode == 0,
                      f"archive={archive_run.returncode} list={archive_list.returncode} verify={archive_verify.returncode} {archived.strip()[-160:]} {archive_verify.stderr.strip()[-160:]}")

        # 6. round 2 pins the upload made during round 1 (no new upload now)
        open_status, _ = http_json("POST", f"{web}/api/admin/round/open", key=admin_key)
        _, open_panel = http_json("GET", f"{web}/api/admin/round", key=admin_key)
        gaul_status = next((t.get("status") for t in (open_panel or {}).get("teams") or [] if t.get("slug") == "gaul"), None)
        start_status, _ = http_json("POST", f"{web}/api/admin/round/start", key=admin_key)
        _, round_panel = http_json("GET", f"{web}/api/admin/round", key=admin_key)
        gaul_pin = next((pin for pin in (round_panel or {}).get("pins") or [] if pin["team"] == "gaul"), {})
        time.sleep(15)
        _, runner_status = http_json("GET", f"{admin_api}/status")
        report.record("6 round 2 pins the upload made during round 1",
                      open_status == 200 and start_status == 200 and bool(queued_hash) and gaul_pin.get("sha", "-")[:12] == queued_hash[:12] and gaul_status == "passed",
                      f"open={open_status} gaul panel={gaul_status} start={start_status} queued={queued_hash[:12]} pin={gaul_pin.get('sha', '')[:12]} round={(round_panel or {}).get('round')} runner_match={(runner_status or {}).get('match')}")
        http_json("POST", f"{web}/api/admin/action/end", key=admin_key)
        pause_status, paused = http_json("POST", f"{web}/api/admin/scrimmage/pause", key=admin_key)
        time.sleep(3)
        _, lane = http_json("GET", f"{admin_api}/scrimmage")
        resume_status, _ = http_json("POST", f"{web}/api/admin/scrimmage/resume", key=admin_key)
        report.record("6b admin pauses and resumes the practice lane", pause_status == 200 and resume_status == 200 and bool((lane or {}).get("paused")),
                      f"pause={pause_status} paused={(lane or {}).get('paused')} resume={resume_status}")
        time.sleep(5)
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
    print("timings (s):", json.dumps({k: round(v, 1) for k, v in report.timings_s.items()}))
    (base / "report.json").write_text(json.dumps({"steps": report.steps, "timings_s": report.timings_s}, indent=2))
    return 0 if all(is_passed for _, is_passed, _ in report.steps) else 1


if __name__ == "__main__":
    sys.exit(main())
