"""Full dress rehearsal on isolated ports: upload → round → real win → history/data/replay/archive → round 2.

    python tools/rehearse.py                 # engine :6020 (match letter U), runner :8140/:8240, web :8050
    python tools/rehearse.py --max-match-min 60 --speed 16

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
    publish: int = 8140
    admin: int = 8240
    web: int = 8050

    @property
    def engine(self) -> int:
        return 6000 + ord(self.engine_letter) - ord("A")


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
    parser.add_argument("--speed", type=float, default=16.0, help="sim speed for round 1 (ladder: 0.5..16)")
    parser.add_argument("--max-match-min", type=float, default=60.0, help="wall-clock cap waiting for a win")
    parser.add_argument("--stalemate-min", type=float, default=8.0, help="end the match if no team's unit/building count changes for this long")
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
        # 1. stack via the ops wrappers
        stack.start("engine", ["bash", "ops/bin/run-game.sh", ports.engine_letter])
        engine_up = wait_for_port(ports.engine, 120)
        stack.start("runner", ["bash", "ops/bin/run-runner.sh", ports.engine_letter])
        stack.start("web", ["bash", "ops/bin/run-web.sh"])
        runner_up = wait_for(f"{admin_api}/status", 90)
        web_up = wait_for(f"{web}/api/health", 90)
        keys = json.loads(Path(env["ARENA_KEYS_FILE"]).read_text()) if Path(env["ARENA_KEYS_FILE"]).exists() else {}
        team_keys: dict[str, str] = keys.get("teams") or {}
        admin_key = keys.get("admin") or ""
        is_workshop = keys.get("mode") == "workshop" and all(k == f"ccworkshop_{s}" for s, k in team_keys.items())
        report.timings_s["stack_up"] = time.monotonic() - started
        if not report.record("1 stack up (env.example commands, workshop keys)", engine_up and runner_up and web_up and is_workshop and len(team_keys) == 8,
                             f"engine={engine_up} runner={runner_up} web={web_up} keys={len(team_keys)} workshop={is_workshop} in {report.timings_s['stack_up']:.0f}s"):
            return 1

        # 2. eight uploads, open, start
        upload_results = {}
        for index, (slug, key) in enumerate(sorted(team_keys.items())):
            source = (ROOT / "factions" / BOT_SOURCES[index % len(BOT_SOURCES)] / "general.py").read_bytes()
            status, reply = upload_bot(web, key, source)
            upload_results[slug] = (status, (reply or {}).get("status"))
        uploads_ok = all(status == 200 and verdict == "accepted" for status, verdict in upload_results.values())
        report.record("2a eight uploads accepted", uploads_ok, json.dumps(upload_results))
        _, round_panel = http_json("GET", f"{web}/api/admin/round", key=admin_key)
        status, start_reply = http_json("POST", f"{web}/api/admin/round/start", key=admin_key)
        match_started = time.monotonic()
        _, round_panel = http_json("GET", f"{web}/api/admin/round", key=admin_key)
        pins = {pin["team"]: pin for pin in (round_panel or {}).get("pins") or []}
        pinned_uploads = sum(1 for pin in pins.values() if pin.get("source") == "bot")
        report.record("2b round 1 started with uploads pinned", status == 200 and pinned_uploads == 8,
                      f"http={status} pinned_uploads={pinned_uploads} {start_reply.get('text') if isinstance(start_reply, dict) else start_reply}")
        speed_status, _ = http_json("POST", f"{web}/api/admin/action/speed-{args.speed:g}x", key=admin_key)
        report.record("2c speed set", speed_status == 200, f"{args.speed:g}x http={speed_status}")

        # 4. mid-match checks (after the ceasefire so armies move)
        time.sleep(20)
        watched = ["carthage", "gaul"]  # carthage runs the rush bot, so it meets enemies
        fog_ok, fog_samples, most_enemies_seen, fog_notes = True, 0, 0, []
        is_ok, seen, notes = sample_fog(web, team_keys, watched)
        fog_ok, fog_samples, most_enemies_seen, fog_notes = fog_ok and is_ok, 1, max(most_enemies_seen, seen), notes

        _, sparta_view = http_json("GET", f"{web}/api/state", key=team_keys["sparta"])
        own_unit = next((u["id"] for u in sparta_view.get("units") or []), None)
        bad_target_status, bad_target = http_json("POST", f"{web}/api/orders", key=team_keys["sparta"],
                                                  body={"orders": [{"type": "diplomacy", "player": 99, "status": "ally"}]})
        mixed_status, mixed = http_json("POST", f"{web}/api/orders", key=team_keys["sparta"], body={"note": "rehearsal", "orders": [
            {"type": "gather", "entities": [own_unit], "target": 987654321},  # unknown node → runner rejects only this
            {"type": "stop", "entities": [own_unit]},
        ]})
        time.sleep(8)
        _, errors = http_json("GET", f"{web}/api/errors", key=team_keys["sparta"])
        error_text = json.dumps(errors)[:4000]
        runner_rejected = "987654321" in error_text
        report.record("4b bad orders via /api/orders", bad_target_status == 400 and mixed_status == 200 and (mixed or {}).get("accepted") == 2 and runner_rejected,
                      f"bad target http={bad_target_status}; mixed http={mixed_status} accepted={(mixed or {}).get('accepted')}; runner reject in /api/errors={runner_rejected}")
        locked_status, locked = upload_bot(web, team_keys["gaul"], b"def act(view):\n    return []\n")
        report.record("4c submit locked mid-match", locked_status == 423, f"http={locked_status} {locked}")

        # 3. run to a real win
        match_id = None
        winner = None
        last_print = 0.0
        last_counts: tuple = ()
        last_change = time.monotonic()
        is_stalemate = False
        deadline = time.monotonic() + args.max_match_min * 60
        while time.monotonic() < deadline:
            _, status_reply = http_json("GET", f"{admin_api}/status")
            status_reply = status_reply or {}
            match_id = status_reply.get("match") or match_id
            winner = status_reply.get("winner") or winner
            phase = status_reply.get("phase")
            if winner or phase == "ended":
                break
            counts = army_counts(ports)
            if counts != last_counts:
                last_counts, last_change = counts, time.monotonic()
            elif time.monotonic() - last_change > args.stalemate_min * 60:
                is_stalemate = True
                print(f"  stalemate: nothing changed for {args.stalemate_min:g} wall min: {counts}", flush=True)
                break
            if time.monotonic() - last_print > 60:
                last_print = time.monotonic()
                if any(team_keys):  # fog stays checked all war long, not only before first contact
                    is_ok, seen, notes = sample_fog(web, team_keys, watched)
                    fog_ok, fog_samples = fog_ok and is_ok, fog_samples + 1
                    most_enemies_seen = max(most_enemies_seen, seen)
                    fog_notes = notes if not is_ok or seen else fog_notes
                print(f"  ... {match_id} phase={phase} game_t={status_reply.get('sim_t')} wall={(time.monotonic() - match_started) / 60:.1f} min", flush=True)
            time.sleep(5)
        # Non-vacuous: at least one sample must have had enemies in sight, or the check proved nothing.
        report.record("4a fog isolation (carthage, gaul), sampled all match", fog_ok and fog_samples >= 2 and most_enemies_seen > 0,
                      f"{fog_samples} samples, most enemies in sight at once={most_enemies_seen}; " + "; ".join(fog_notes[-4:]))
        match_wall_s = time.monotonic() - match_started
        _, final_status = http_json("GET", f"{admin_api}/status")
        game_s = float((final_status or {}).get("sim_t") or 0)
        report.timings_s["match_wall"] = match_wall_s
        report.timings_s["match_game"] = game_s
        report.record("3 real win under conquest_units", bool(winner),
                      f"match={match_id} winner={winner} stalemate={is_stalemate} wall={match_wall_s / 60:.1f} min game={game_s / 60:.1f} min "
                      f"at {args.speed:g}x requested (measured {game_s / max(match_wall_s, 1):.1f}x); survivors={last_counts}")
        if not winner:
            http_json("POST", f"{web}/api/admin/action/end", key=admin_key)
        time.sleep(8)

        # 3b-3d: auto-next stays off, speed recorded, no train rejects at foundations
        if winner:
            time.sleep(30)
            _, after_win = http_json("GET", f"{admin_api}/status")
            after_win = after_win or {}
            report.record("3b stays ended after the win (ARENA_AUTO_NEXT=0)",
                          after_win.get("match") == match_id and after_win.get("phase") == "ended",
                          f"30 s later: match={after_win.get('match')} phase={after_win.get('phase')} auto_next_in={after_win.get('auto_next_in')}")
        with sqlite3.connect(env["ARENA_DB"]) as history:
            speed_row = history.execute("SELECT speed, measured_speed FROM matches WHERE id = ?", (match_id,)).fetchone()
            reject_rows = history.execute(
                "SELECT text, COUNT(*) FROM events WHERE match = ? AND text LIKE '%order rejected%' GROUP BY text ORDER BY 2 DESC",
                (match_id,),
            ).fetchall()
        report.record("3c match row records speed and measured_speed",
                      bool(speed_row) and speed_row[0] == args.speed and (speed_row[1] or 0) > 0,
                      f"speed={speed_row and speed_row[0]} measured_speed={speed_row and speed_row[1]}")
        train_rejects = [(text, count) for text, count in reject_rows if "train" in text.lower()]
        report.record("3d no train rejects (foundations)", not train_rejects,
                      f"train rejects={sum(c for _, c in train_rejects)} {train_rejects[:3]}; all rejects={sum(c for _, c in reject_rows)} {reject_rows[:3]}")

        # 5. history, data, replay, archive, nothing deleted
        data_dir = Path(env["ARENA_DB"]).parent
        before = snapshot_tree(data_dir, Path(env["ARENA_LEAGUE_DIR"]), Path(env["ARENA_REPLAY_ROOT"]))
        _, history = http_json("GET", f"{web}/api/history/matches", key=team_keys["rome"])
        rows = history.get("matches", history) if isinstance(history, dict) else history
        history_row = next((row for row in rows or [] if row.get("id") == match_id), None)
        report.record("5a /api/history/matches", bool(history_row) and history_row.get("status") == "ended",
                      json.dumps(history_row)[:200] if history_row else "missing")
        sql_status, sql = http_json("POST", f"{web}/api/data/sql", key=team_keys["rome"],
                                    body={"sql": f"SELECT * FROM matches_public WHERE match_id = '{match_id}'"})
        report.record("5b /api/data/sql", sql_status == 200 and match_id in json.dumps(sql), f"http={sql_status} {json.dumps(sql)[:200]}")
        zip_status, zip_bytes = http("GET", f"{web}/api/replays/{match_id}.zip", key=team_keys["rome"], timeout_s=60)
        report.record("5c replay zip", zip_status == 200 and zip_bytes[:2] == b"PK", f"http={zip_status} bytes={len(zip_bytes)}")
        archive_run = stack.run(["bash", "ops/archive.sh"])
        archive_list = stack.run(["bash", "ops/archive.sh", "--list"])
        archive_verify = stack.run(["bash", "ops/archive.sh", "--verify"])
        report.record("5d archive --list / --verify", archive_list.returncode == 0 and str(match_id) in archive_list.stdout and archive_verify.returncode == 0,
                      f"archive={archive_run.returncode} list={archive_list.returncode} verify={archive_verify.returncode} {archive_list.stdout.strip()[-200:]} {archive_verify.stderr.strip()[-200:]}")

        # 6. round 2 with one changed bot
        open_status, _ = http_json("POST", f"{web}/api/admin/round/open", key=admin_key)
        changed = (ROOT / "factions" / "_template" / "general.py").read_bytes() + b"\n# rehearsal round 2 change\n"
        upload_status, upload_reply = upload_bot(web, team_keys["gaul"], changed)
        new_hash = (upload_reply or {}).get("hash") or ""
        start_status, _ = http_json("POST", f"{web}/api/admin/round/start", key=admin_key)
        _, round_panel = http_json("GET", f"{web}/api/admin/round", key=admin_key)
        gaul_pin = next((pin for pin in (round_panel or {}).get("pins") or [] if pin["team"] == "gaul"), {})
        time.sleep(15)
        _, runner_status = http_json("GET", f"{admin_api}/status")
        report.record("6 round 2 pins the changed bot", open_status == 200 and upload_status == 200 and start_status == 200 and bool(new_hash) and new_hash.startswith(gaul_pin.get("sha", "-")[:8]),
                      f"open={open_status} upload={upload_status} start={start_status} hash={new_hash[:12]} pin={gaul_pin.get('sha', '')[:12]} round={(round_panel or {}).get('round')} runner_match={(runner_status or {}).get('match')}")
        http_json("POST", f"{web}/api/admin/action/end", key=admin_key)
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
