"""Soak test: the real engine, both lanes, eight teams of people and ~30 participants for 45+ minutes.

    python tools/soak.py                         # 50 min, round limit 12 min, ports below
    python tools/soak.py --minutes 6 --round-limit-min 2 --min-rounds 1   # a quick smoke run

Ports (private, never Mason's): web :8320, runner publish :8321 / admin :8322, main engine :6320,
practice engine :6321. Data, logs and the report live under ~/.cache/arena-ops/soak (a private HOME,
so it never reads ~/.config/arena/env or the real data). Stdlib only. Every process it starts is
stopped at the end.

What it does:
  - 30 people join the 8 nation-teams one by one through /join (2 of them 'anywhere'); each one polls /api/state every 2 s,
    POST /api/data/sql every 15 s and GET /api/history/matches every 30 s;
  - each team uploads a changed starter bot every 3-5 minutes;
  - the admin opens and starts the next main round as soon as the last one ends (round limit
    ARENA_ROUND_LIMIT_MIN), with the practice lane running all the time;
  - ops/archive.sh runs every 5 minutes, like the backup timer.

It measures the main game's speed, per-endpoint p50/p95 and errors, CPU, RSS / fd / thread counts
per process, DB / WAL / data / archive growth per hour. At the end it checks that every upload was
pinned in the round it was queued for, every ended match is in history and the public data,
archive --verify passes, and no process died. Exit 0 only if every check passed.
"""

from __future__ import annotations

import argparse
import json
import re
import math
import os
import random
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.rehearse import Stack, install_user_mod, port_is_free, wait_for, wait_for_port  # noqa: E402

BOT_SOURCES = ("_template", "starter_economy", "starter_rush", "starter_turtle")
# People join one by one on /join and pick a nation-team; the last few say "put me anywhere".
PICKED_TEAMS = (
    ("rome", ("Ada", "Ben", "Cal", "Dot")), ("athens", ("Cy", "Dee", "Eli", "Fin")),
    ("sparta", ("Eve", "Gil", "Hux", "Ivy")), ("gaul", ("Fay", "Gus", "Hal", "Ira")),
    ("carthage", ("Ida", "Jem", "Kit", "Lev")), ("persia", ("Jo", "Kai", "Lin", "Mo")),
    ("maurya", ("Lu", "Mae")), ("britain", ("Max", "Nia")),
)
PEOPLE_ANYWHERE = ("Ned", "Oz")
TEAM_SLUGS = tuple(slug for slug, _ in PICKED_TEAMS)


def join_requests() -> tuple[tuple[str, str], ...]:
    """(name, team) for every simulated person, in join order: picked teams first, then 'anywhere'."""
    picked = tuple((person, slug) for slug, people in PICKED_TEAMS for person in people)
    return picked + tuple((person, "anywhere") for person in PEOPLE_ANYWHERE)
SQL_QUERIES = (
    "SELECT kind, COUNT(*) FROM matches_public GROUP BY kind",
    "SELECT * FROM team_records ORDER BY kind, wins DESC",
    "SELECT match_id, winner, ended_by, duration_s FROM matches_public ORDER BY ended_at DESC LIMIT 20",
    "SELECT * FROM team_version_records",
)


@dataclass(frozen=True)
class SoakPolicy:
    web_port: int = 8320
    publish_port: int = 8321
    admin_port: int = 8322
    engine_port_base: int = 6320  # main engine = A = 6320, practice engine = B = 6321
    state_every_s: float = 2.0
    sql_every_s: float = 15.0
    history_every_s: float = 30.0
    upload_every_s: tuple[float, float] = (180.0, 300.0)
    archive_every_s: float = 300.0
    sample_every_s: float = 30.0
    request_timeout_s: float = 10.0

    @property
    def engine_port(self) -> int:
        return self.engine_port_base

    @property
    def practice_port(self) -> int:
        return self.engine_port_base + 1


# ---- pure: statistics and checks ----------------------------------------------------------


def percentile(values: list[float], fraction: float) -> float | None:
    """Nearest-rank percentile; None for no values."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(0, min(len(ordered) - 1, math.ceil(fraction * len(ordered)) - 1))
    return ordered[rank]


@dataclass(frozen=True)
class RequestSample:
    endpoint: str
    wall_s: float  # seconds since the soak started
    latency_s: float
    status: int  # 0 = no answer (refused, reset, timeout)


def summarize_requests(samples: list[RequestSample]) -> dict[str, dict[str, Any]]:
    """Per endpoint: count, p50/p95/max latency (ms), no-answer, 5xx, 429 and other 4xx counts."""
    by_endpoint: dict[str, list[RequestSample]] = {}
    for sample in samples:
        by_endpoint.setdefault(sample.endpoint, []).append(sample)
    summary = {}
    for endpoint, rows in sorted(by_endpoint.items()):
        latencies = [row.latency_s * 1000 for row in rows if row.status]
        summary[endpoint] = {
            "count": len(rows),
            "p50_ms": round(percentile(latencies, 0.50) or 0, 1),
            "p95_ms": round(percentile(latencies, 0.95) or 0, 1),
            "max_ms": round(max(latencies, default=0), 1),
            "no_answer": sum(row.status == 0 for row in rows),
            "http_5xx": sum(row.status >= 500 and row.status != 503 for row in rows),
            "http_503": sum(row.status == 503 for row in rows),  # "no snapshot yet" / "no data yet": between matches, by design
            "http_429": sum(row.status == 429 for row in rows),
            "http_4xx_other": sum(400 <= row.status < 500 and row.status != 429 for row in rows),
        }
    return summary


def latency_by_window(samples: list[RequestSample], window_s: float) -> dict[str, list[tuple[int, float]]]:
    """Per endpoint, (window start minute, p95 ms) for each window: shows latency creeping up."""
    windows: dict[tuple[str, int], list[float]] = {}
    for sample in samples:
        if sample.status:
            windows.setdefault((sample.endpoint, int(sample.wall_s // window_s)), []).append(sample.latency_s * 1000)
    out: dict[str, list[tuple[int, float]]] = {}
    for (endpoint, index), latencies in sorted(windows.items()):
        out.setdefault(endpoint, []).append((int(index * window_s / 60), round(percentile(latencies, 0.95) or 0, 1)))
    return out


def slope_per_hour(points: list[tuple[float, float]]) -> float | None:
    """Least-squares slope of (seconds, value), scaled to value per hour."""
    if len(points) < 3:
        return None
    count = len(points)
    mean_t = sum(t for t, _ in points) / count
    mean_v = sum(v for _, v in points) / count
    spread = sum((t - mean_t) ** 2 for t, _ in points)
    if spread <= 0:
        return None
    return sum((t - mean_t) * (v - mean_v) for t, v in points) / spread * 3600


def settled(points: list[tuple[float, float]], warmup_s: float) -> list[tuple[float, float]]:
    """Drop the warm-up (imports, first match, caches filling) before judging growth."""
    later = [(t, v) for t, v in points if t >= warmup_s]
    return later if len(later) >= 3 else points


@dataclass(frozen=True)
class Upload:
    team: str
    sent_s: float
    answered_s: float
    status: int
    sha: str
    queued_for_round: int | None


@dataclass(frozen=True)
class RoundStart:
    round_no: int
    sent_s: float
    answered_s: float
    pins: dict[str, str]  # team -> pinned sha


def check_upload_rounds(uploads: list[Upload], starts: list[RoundStart]) -> list[str]:
    """Each accepted upload must be queued for the first round started after it, and each round must pin,
    for every team, that team's newest upload answered before the start was sent. Uploads that
    overlap a start request are ambiguous: they may go either way, but only to one of those two."""
    problems: list[str] = []
    ordered = sorted(starts, key=lambda start: start.sent_s)
    for upload in uploads:
        if upload.status != 200:
            problems.append(f"{upload.team} upload at {upload.sent_s:.0f}s answered http {upload.status}")
            continue
        later = [start for start in ordered if start.answered_s >= upload.sent_s]
        clear = [start for start in later if start.sent_s > upload.answered_s]
        allowed = {start.round_no for start in later[:1]} | {start.round_no for start in clear[:1]}
        if not later:
            continue  # no round started after it during the soak
        if upload.queued_for_round not in allowed:
            problems.append(f"{upload.team} upload {upload.sha[:12]} at {upload.sent_s:.0f}s queued for round {upload.queued_for_round}, expected {sorted(allowed)}")
    for start in ordered:
        for team in {upload.team for upload in uploads}:
            before = [u for u in uploads if u.team == team and u.status == 200 and u.answered_s < start.sent_s]
            overlapping = [u for u in uploads if u.team == team and u.status == 200 and u.sent_s <= start.answered_s and u.answered_s >= start.sent_s]
            if not before:
                continue
            expected = {before[-1].sha[:12]} | {u.sha[:12] for u in overlapping}
            pinned = start.pins.get(team, "")[:12]
            if pinned not in expected:
                problems.append(f"round {start.round_no} pinned {team}={pinned or 'nothing'}, expected {sorted(expected)}")
    return problems


def missing_ids(expected: set[str], present: set[str]) -> list[str]:
    return sorted(expected - present)


# ---- edges: process and disk sampling -----------------------------------------------------


def read_process(pid: int) -> dict[str, float] | None:
    """RSS (MiB), threads, open fds and CPU seconds of one process; None once it is gone."""
    try:
        status = Path(f"/proc/{pid}/status").read_text()
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        fd_count = len(os.listdir(f"/proc/{pid}/fd"))
    except OSError:
        return None
    values = dict(line.split(":", 1) for line in status.splitlines() if ":" in line)
    return {
        "rss_mib": int(values.get("VmRSS", "0 kB").split()[0]) / 1024,
        "threads": int(values.get("Threads", "0")),
        "fds": fd_count,
        "cpu_s": (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK"),
    }


def descendants(root_pid: int) -> set[int]:
    children: dict[int, list[int]] = {}
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            parent = int(stat.read_text().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            continue
        children.setdefault(parent, []).append(int(stat.parent.name))
    family, frontier = {root_pid}, [root_pid]
    while frontier:
        for child in children.get(frontier.pop(), []):
            if child not in family:
                family.add(child)
                frontier.append(child)
    return family


def tree_bytes(folder: Path) -> int:
    """Bytes on disk under a folder, hard links counted once (like du)."""
    seen: set[tuple[int, int]] = set()
    total = 0
    for path in folder.rglob("*") if folder.exists() else ():
        try:
            info = path.lstat()
        except OSError:
            continue
        if path.is_file() and (info.st_dev, info.st_ino) not in seen:
            seen.add((info.st_dev, info.st_ino))
            total += info.st_blocks * 512
    return total


def file_bytes(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


# ---- edges: HTTP --------------------------------------------------------------------------


def request(method: str, url: str, *, key: str | None = None, body: Any = None, data: bytes | None = None,
            content_type: str | None = None, client_ip: str | None = None, timeout_s: float = 10.0) -> tuple[int, bytes, float]:
    """(status, body, seconds). Status 0 means no HTTP answer at all."""
    headers = {"X-Team-Key": key} if key else {}
    if client_ip:
        headers["CF-Connecting-IP"] = client_ip  # as cloudflared would send it: per-IP buckets stay per person
    if body is not None:
        data, content_type = json.dumps(body).encode(), "application/json"
    if content_type:
        headers["Content-Type"] = content_type
    started = time.monotonic()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, method=method, headers=headers), timeout=timeout_s) as response:
            return response.status, response.read(), time.monotonic() - started
    except urllib.error.HTTPError as error:
        return error.code, error.read(), time.monotonic() - started
    except (OSError, ValueError):
        return 0, b"", time.monotonic() - started


def as_json(raw: bytes) -> Any:
    try:
        return json.loads(raw or b"null")
    except ValueError:
        return None


def multipart_bot(source: bytes) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"bot\"; filename=\"general.py\"\r\n"
        "Content-Type: text/x-python\r\n\r\n"
    ).encode() + source + f"\r\n--{boundary}--\r\n".encode()
    return body, f"multipart/form-data; boundary={boundary}"


# ---- the soak -----------------------------------------------------------------------------


@dataclass
class Recorder:
    """Shared, lock-protected results of every thread."""

    started: float = field(default_factory=time.monotonic)
    lock: threading.Lock = field(default_factory=threading.Lock)
    requests: list[RequestSample] = field(default_factory=list)
    uploads: list[Upload] = field(default_factory=list)
    starts: list[RoundStart] = field(default_factory=list)
    samples: list[dict[str, Any]] = field(default_factory=list)
    speeds: list[tuple[float, str, float]] = field(default_factory=list)  # (s, match, measured speed)
    notes: list[str] = field(default_factory=list)

    def now_s(self) -> float:
        return time.monotonic() - self.started

    def note(self, text: str) -> None:
        line = f"[{self.now_s() / 60:5.1f} min] {text}"
        print(line, flush=True)
        with self.lock:
            self.notes.append(line)


def timed(recorder: Recorder, endpoint: str, method: str, url: str, **kwargs: Any) -> tuple[int, bytes]:
    sent_s = recorder.now_s()
    status, raw, latency_s = request(method, url, **kwargs)
    with recorder.lock:
        recorder.requests.append(RequestSample(endpoint, sent_s, latency_s, status))
    return status, raw


def participant(recorder: Recorder, stop: threading.Event, web: str, key: str, client_ip: str, policy: SoakPolicy, seed: int) -> None:
    generator = random.Random(seed)
    stop.wait(generator.uniform(0, policy.state_every_s * 2))
    next_sql = recorder.now_s() + generator.uniform(0, policy.sql_every_s)
    next_history = recorder.now_s() + generator.uniform(0, policy.history_every_s)
    while not stop.is_set():
        tick = time.monotonic()
        timed(recorder, "GET /api/state", "GET", f"{web}/api/state", key=key, client_ip=client_ip, timeout_s=policy.request_timeout_s)
        if recorder.now_s() >= next_sql:
            next_sql += policy.sql_every_s
            timed(recorder, "POST /api/data/sql", "POST", f"{web}/api/data/sql", key=key, client_ip=client_ip,
                  body={"sql": generator.choice(SQL_QUERIES)}, timeout_s=policy.request_timeout_s)
        if recorder.now_s() >= next_history:
            next_history += policy.history_every_s
            timed(recorder, "GET /api/history/matches", "GET", f"{web}/api/history/matches", key=key, client_ip=client_ip,
                  timeout_s=policy.request_timeout_s)
        stop.wait(max(0.0, policy.state_every_s - (time.monotonic() - tick)))


def upload_once(recorder: Recorder, web: str, team: str, key: str, client_ip: str, count: int) -> Upload:
    source = (ROOT / "factions" / BOT_SOURCES[count % len(BOT_SOURCES)] / "general.py").read_bytes()
    body, content_type = multipart_bot(source + f"\n# soak {team} upload {count} {uuid.uuid4().hex}\n".encode())
    sent_s = recorder.now_s()
    status, raw = timed(recorder, "POST /api/submit", "POST", f"{web}/api/submit", key=key, client_ip=client_ip,
                        data=body, content_type=content_type, timeout_s=60)
    reply = as_json(raw) or {}
    upload = Upload(team, sent_s, recorder.now_s(), status if reply.get("status") == "accepted" or status != 200 else -1,
                    str(reply.get("hash") or ""), reply.get("queued_for_round"))
    with recorder.lock:
        recorder.uploads.append(upload)
    if upload.status != 200:
        recorder.note(f"upload {team} #{count}: http {status} {str(reply)[:200]}")
    return upload


def uploader(recorder: Recorder, stop: threading.Event, web: str, team: str, key: str, client_ip: str, policy: SoakPolicy, seed: int) -> None:
    generator = random.Random(seed)
    count = 1  # upload 0 was made before round 1
    while not stop.wait(generator.uniform(*policy.upload_every_s)):
        upload_once(recorder, web, team, key, client_ip, count)
        count += 1


def sample_once(recorder: Recorder, roles: dict[str, int], env: dict[str, str], admin_api: str) -> dict[str, Any]:
    row: dict[str, Any] = {"t_s": round(recorder.now_s(), 1), "load_1m": os.getloadavg()[0]}
    for role, pid in roles.items():
        process = read_process(pid)
        row[role] = process
        if role == "runner" and process is not None:
            family = [read_process(child) for child in descendants(pid) - {pid}]
            family = [member for member in family if member]
            row["runner_children"] = {"count": len(family), "rss_mib": sum(m["rss_mib"] for m in family)}
    database = Path(env["ARENA_DB"])
    row["db_bytes"] = file_bytes(database)
    row["wal_bytes"] = file_bytes(database.with_name(database.name + "-wal"))
    row["public_db_bytes"] = file_bytes(database.with_name("arena_public.db"))
    row["data_bytes"] = tree_bytes(database.parent)
    row["replay_bytes"] = tree_bytes(Path(env["ARENA_REPLAY_ROOT"]))
    row["league_bytes"] = tree_bytes(Path(env["ARENA_LEAGUE_DIR"]))
    row["archive_bytes"] = tree_bytes(Path(env["ARENA_ARCHIVE_DIR"]))
    row["home_bytes"] = tree_bytes(Path(env["HOME"]))
    status, raw, _ = request("GET", f"{admin_api}/status", timeout_s=5)
    runner = as_json(raw) or {}
    row["runner_status"] = {k: runner.get(k) for k in ("phase", "match", "round", "sim_t", "measured_speed")} if status == 200 else {"http": status}
    with recorder.lock:
        recorder.samples.append(row)
    return row


def write_env(home: Path, policy: SoakPolicy, args: argparse.Namespace) -> dict[str, str]:
    """ops/env.example plus the soak's private ports, headless engines and round limit."""
    data = home / ".local" / "share" / "arena"
    env_dir = home / ".config" / "arena"
    env_dir.mkdir(parents=True, exist_ok=True)
    overrides = {
        "ARENA_WEB_PORT": str(policy.web_port),
        "ARENA_PUBLISH_PORT": str(policy.publish_port),
        "ARENA_ADMIN_PORT": str(policy.admin_port),
        "ARENA_RUNNER_WS": f"ws://127.0.0.1:{policy.publish_port}",
        "ARENA_RUNNER_ADMIN": f"http://127.0.0.1:{policy.admin_port}",
        "ARENA_ORDERS_URL": f"http://127.0.0.1:{policy.admin_port}",
        "ARENA_RL_PORT_BASE": str(policy.engine_port_base),
        "ARENA_ARCHIVE_DIR": str(data / "archive"),
        "ARENA_BACKUP_DIR": str(data / "backups"),
        "ARENA_ROUND_COUNTDOWN": "3600",  # the soak plays the admin and starts rounds itself
        "ARENA_AUTO_NEXT": "0",
        "ARENA_ENGINE_HEADLESS": "1",
        "PYROGENESIS": args.pyrogenesis,
        "ARENA_GAME_ARGS": "-mod=user -autostart-nonvisual -autostart=scenarios/arcadia",
        "ARENA_ROUND_LIMIT_MIN": f"{args.round_limit_min:g}",
        "ARENA_SCRIMMAGE": "1",
        "ARENA_SCRIMMAGE_MATCH": "B",
        "ARENA_SCRIMMAGE_PORT": str(policy.practice_port),
    }
    text = (ROOT / "ops" / "env.example").read_text()
    text = text.replace('ARENA_WEB_CMD="python ', f'ARENA_WEB_CMD="{sys.executable} ')
    text = text.replace('ARENA_RUNNER_CMD="python ', f'ARENA_RUNNER_CMD="{sys.executable} ')
    text += "\n# --- soak overrides ---\n" + "".join(f'{name}="{value}"\n' for name, value in overrides.items())
    (env_dir / "env").write_text(text)
    os.chmod(env_dir / "env", 0o600)
    sourced = subprocess.run(["bash", "-c", f"set -a; HOME={home}; source {env_dir / 'env'}; env -0"], capture_output=True, check=True).stdout.split(b"\0")
    return dict(line.decode().split("=", 1) for line in sourced if b"=" in line)


def start_round(recorder: Recorder, web: str, admin_key: str, is_first: bool) -> RoundStart | None:
    sent_s = recorder.now_s()
    if not is_first:
        status, raw, _ = request("POST", f"{web}/api/admin/round/open", key=admin_key, timeout_s=30)
        if status != 200:
            recorder.note(f"round/open http {status} {raw[:200]!r}")
    status, raw, _ = request("POST", f"{web}/api/admin/round/start", key=admin_key, timeout_s=60)
    answered_s = recorder.now_s()
    _, panel_raw, _ = request("GET", f"{web}/api/admin/round", key=admin_key, timeout_s=30)
    panel = as_json(panel_raw) or {}
    if status != 200:
        recorder.note(f"round/start http {status} {raw[:200]!r}")
        return None
    pins = {pin["team"]: str(pin.get("sha") or "") for pin in panel.get("pins") or []}
    start = RoundStart(int(panel.get("round") or 0), sent_s, answered_s, pins)
    with recorder.lock:
        recorder.starts.append(start)
    recorder.note(f"round {start.round_no} started, {len(pins)} pins")
    return start


def run_archive(stack: Stack, recorder: Recorder, *flags: str) -> subprocess.CompletedProcess:
    started = time.monotonic()
    result = stack.run(["bash", "ops/archive.sh", *flags], timeout_s=600)
    if result.returncode != 0:
        recorder.note(f"archive.sh {' '.join(flags)} exit {result.returncode}: {result.stderr.strip()[-300:]}")
    elif not flags:
        recorder.note(f"archive.sh {time.monotonic() - started:.1f}s: {result.stdout.strip().splitlines()[-1:] if result.stdout.strip() else ''}")
    return result


def log_tracebacks(logs: Path) -> dict[str, int]:
    return {path.name: path.read_text(errors="replace").count("Traceback") for path in sorted(logs.glob("*.log"))}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dir", default=str(Path.home() / ".cache" / "arena-ops" / "soak"))
    parser.add_argument("--pyrogenesis", default=str(Path.home() / ".local/opt/0ad-r28/squashfs-root/usr/bin/pyrogenesis"))
    parser.add_argument("--minutes", type=float, default=50.0, help="wall minutes of load (at least)")
    parser.add_argument("--round-limit-min", type=float, default=12.0, help="ARENA_ROUND_LIMIT_MIN: main rounds turn over this often")
    parser.add_argument("--min-rounds", type=int, default=2, help="keep going until this many main rounds have ended")
    parser.add_argument("--seed", type=int, default=18)
    args = parser.parse_args(argv)
    policy = SoakPolicy()
    base = Path(args.dir)
    home, logs = base / "home", base / "logs"
    if base.exists():
        subprocess.run(["chmod", "-R", "u+w", str(base)], check=False)  # the upload vault and archive are read-only
        shutil.rmtree(base)
    logs.mkdir(parents=True)
    ports = (policy.engine_port, policy.practice_port, policy.publish_port, policy.admin_port, policy.web_port)
    busy = [port for port in ports if not port_is_free(port)]
    if busy:
        print(f"ports busy: {busy}; stop whatever uses them first", file=sys.stderr)
        return 2
    env = write_env(home, policy, args)
    install_user_mod(home)
    web, admin_api = f"http://127.0.0.1:{policy.web_port}", f"http://127.0.0.1:{policy.admin_port}"
    recorder = Recorder()
    stack = Stack(home, logs)
    stop = threading.Event()
    threads: list[threading.Thread] = []
    checks: list[tuple[str, bool, str]] = []
    roles: dict[str, int] = {}

    def check(name: str, is_passed: bool, detail: str) -> None:
        checks.append((name, is_passed, detail))
        print(f"[{'PASS' if is_passed else 'FAIL'}] {name}: {detail}", flush=True)

    processes: dict[str, subprocess.Popen] = {}
    try:
        processes["main_engine"] = stack.start("engine", ["bash", "ops/bin/run-game.sh", "A"])
        is_up = wait_for_port(policy.engine_port, 120)
        processes["practice_engine"] = stack.start("practice-engine", ["bash", "ops/bin/run-game.sh", "B"])
        is_up = wait_for_port(policy.practice_port, 120) and is_up
        processes["runner"] = stack.start("runner", ["bash", "ops/bin/run-runner.sh", "A"])
        processes["web"] = stack.start("web", ["bash", "ops/bin/run-web.sh"])
        is_up = wait_for(f"{admin_api}/status", 90) and wait_for(f"{web}/api/health", 90) and is_up
        roles = {role: process.pid for role, process in processes.items()}
        keys = json.loads(Path(env["ARENA_KEYS_FILE"]).read_text()) if Path(env["ARENA_KEYS_FILE"]).exists() else {}
        admin_key = keys.get("admin") or ""
        lane = (as_json(request("GET", f"{admin_api}/scrimmage")[1]) or {})
        check("stack up (two real engines, practice lane on)", is_up and bool(admin_key) and bool(lane.get("enabled")),
              f"up={is_up} admin_key={bool(admin_key)} lane={lane}")
        if not checks[-1][1]:
            return 1

        team_keys: dict[str, str] = {}
        team_people: dict[str, int] = {}
        for index, (person, team) in enumerate(join_requests()):
            status, raw, _ = request("POST", f"{web}/api/join", body={"name": person, "team": team}, client_ip=f"10.18.{index % 8}.1")
            reply = as_json(raw) or {}
            slug = (reply.get("team") or {}).get("slug")
            if status == 200 and slug and reply.get("key"):
                team_keys[slug] = reply["key"]
                team_people[slug] = team_people.get(slug, 0) + 1
            else:
                recorder.note(f"join {person} ({team}): http {status} {raw[:200]!r}")
        check("30 people join 8 teams through /join", sorted(team_keys) == sorted(TEAM_SLUGS) and sum(team_people.values()) == len(join_requests())
              and all(re.fullmatch(rf"ccworkshop_{s}_\d{{4}}", k) for s, k in team_keys.items()), f"{team_people}")
        if len(team_keys) != 8:
            return 1
        team_ips = {slot: f"10.18.{index}" for index, slot in enumerate(sorted(team_keys))}
        for slot, key in sorted(team_keys.items()):
            upload_once(recorder, web, slot, key, f"{team_ips[slot]}.1", 0)
        start_round(recorder, web, admin_key, is_first=True)

        participants = 0
        for index, (slot, key) in enumerate(sorted(team_keys.items())):
            for member in range(team_people[slot]):
                participants += 1
                threads.append(threading.Thread(target=participant, name=f"p-{slot}-{member}", daemon=True,
                                                args=(recorder, stop, web, key, f"{team_ips[slot]}.{member + 1}", policy, args.seed * 1000 + participants)))
            threads.append(threading.Thread(target=uploader, name=f"u-{slot}", daemon=True,
                                            args=(recorder, stop, web, slot, key, f"{team_ips[slot]}.1", policy, args.seed * 7 + index)))
        for thread in threads:
            thread.start()
        recorder.note(f"{participants} participants and 8 uploaders running")

        deadline_s, hard_stop_s = args.minutes * 60, args.minutes * 60 + args.round_limit_min * 60 * 2 + 600
        ended_rounds, current_match, next_archive_s, next_sample_s, last_print_s = 0, None, policy.archive_every_s, 0.0, 0.0
        cpu_start = {role: (read_process(pid) or {}).get("cpu_s", 0.0) for role, pid in roles.items()}
        while recorder.now_s() < hard_stop_s:
            if recorder.now_s() >= deadline_s and ended_rounds >= args.min_rounds:
                break
            status, raw, _ = request("GET", f"{admin_api}/status", timeout_s=5)
            runner = as_json(raw) or {}
            if status == 200 and runner.get("phase") == "running" and not runner.get("paused") and runner.get("measured_speed") is not None:
                with recorder.lock:
                    recorder.speeds.append((recorder.now_s(), str(runner.get("match")), float(runner["measured_speed"])))
            if status == 200 and runner.get("phase") == "running":
                current_match = runner.get("match")
            if status == 200 and runner.get("phase") == "ended" and current_match is not None and runner.get("match") == current_match:
                ended_rounds += 1
                recorder.note(f"main match {current_match} ended (winner {runner.get('winner')}); {ended_rounds} main rounds done")
                current_match = None
                if recorder.now_s() < deadline_s or ended_rounds < args.min_rounds:
                    time.sleep(10)  # Mason glances at the result, then opens and starts the next round
                    start_round(recorder, web, admin_key, is_first=False)
            dead = [role for role, process in processes.items() if process.poll() is not None]
            if dead:
                recorder.note(f"process died: {dead}")
                break
            if recorder.now_s() >= next_sample_s:
                next_sample_s += policy.sample_every_s
                row = sample_once(recorder, roles, env, admin_api)
                if recorder.now_s() - last_print_s >= 300:
                    last_print_s = recorder.now_s()
                    with recorder.lock:
                        recent = [r for r in recorder.requests if r.wall_s >= recorder.now_s() - 300]
                    worst = summarize_requests(recent)
                    recorder.note("load {:.1f}; web {:.0f} MiB; runner {:.0f} MiB + {} children; db {:.1f} MiB wal {:.1f} MiB; archive {:.0f} MiB; "
                                  "state p95 {} ms; 5xx {}; runner {}".format(
                                      row["load_1m"], (row.get("web") or {}).get("rss_mib", 0), (row.get("runner") or {}).get("rss_mib", 0),
                                      (row.get("runner_children") or {}).get("count"), row["db_bytes"] / 2**20, row["wal_bytes"] / 2**20,
                                      row["archive_bytes"] / 2**20, (worst.get("GET /api/state") or {}).get("p95_ms"),
                                      sum(v["http_5xx"] for v in worst.values()), row["runner_status"]))
            if recorder.now_s() >= next_archive_s:
                next_archive_s += policy.archive_every_s
                run_archive(stack, recorder)
            time.sleep(5)
        stop.set()
        for thread in threads:
            thread.join(timeout=30)
        window_s = recorder.now_s()
        cpu_end = {role: (read_process(pid) or {}).get("cpu_s", 0.0) for role, pid in roles.items()}
        final_sample = sample_once(recorder, roles, env, admin_api)
        alive = {role: process.poll() is None for role, process in processes.items()}
        recorder.note(f"load stopped after {window_s / 60:.1f} min; {ended_rounds} main rounds ended")

        # ---- results ----
        summary = summarize_requests(recorder.requests)
        total_5xx = sum(v["http_5xx"] for v in summary.values())
        total_no_answer = sum(v["no_answer"] for v in summary.values())
        total_429 = sum(v["http_429"] for v in summary.values())
        total_503 = sum(v["http_503"] for v in summary.values())
        total_4xx = sum(v["http_4xx_other"] for v in summary.values())
        check("no 5xx (besides 'not ready' 503), no 4xx, no unanswered requests", total_5xx == 0 and total_no_answer == 0 and total_4xx == 0,
              f"{sum(v['count'] for v in summary.values())} requests; 5xx={total_5xx} 503={total_503} 4xx={total_4xx} 429={total_429} no_answer={total_no_answer}")
        check("state p95 under 500 ms", (summary.get("GET /api/state") or {}).get("p95_ms", 1e9) < 500, json.dumps(summary.get("GET /api/state")))

        speeds = [speed for _, _, speed in recorder.speeds]
        with sqlite3.connect(f"file:{env['ARENA_DB']}?mode=ro", uri=True) as database:
            ended = database.execute("SELECT id, kind, measured_speed, ended_by, winner_team FROM matches WHERE status = 'ended' ORDER BY started_at").fetchall()
        live_speeds = [row[2] for row in ended if row[1] == "live"]
        check("main game measured speed about 1.0", bool(live_speeds) and all(s is not None and 0.9 <= s <= 1.1 for s in live_speeds),
              f"per-match measured_speed={live_speeds}; runner samples p5/p50/min={percentile(speeds, 0.05)}/{percentile(speeds, 0.5)}/{min(speeds, default=None)} n={len(speeds)}")
        check(f"at least {args.min_rounds} main rounds ended with the practice lane running",
              ended_rounds >= args.min_rounds and sum(row[1] == "scrimmage" for row in ended) >= 1,
              f"main rounds ended={ended_rounds}; ended matches: live={sum(r[1] == 'live' for r in ended)} scrimmage={sum(r[1] == 'scrimmage' for r in ended)}")

        upload_problems = check_upload_rounds(recorder.uploads, recorder.starts)
        check("every upload accepted and pinned in the round it was queued for", not upload_problems,
              f"{len(recorder.uploads)} uploads, {len(recorder.starts)} round starts; " + "; ".join(upload_problems[:5]))

        some_key = next(iter(team_keys.values()))
        _, raw, _ = request("GET", f"{web}/api/history/matches", key=some_key, timeout_s=60)
        history_ids = {row.get("id") for row in (as_json(raw) or {}).get("matches") or []}
        _, raw, _ = request("POST", f"{web}/api/data/sql", key=some_key, body={"sql": "SELECT match_id FROM matches_public"}, timeout_s=60)
        public = as_json(raw) or {}
        public_ids = {str(row[0] if isinstance(row, list) else next(iter(row.values()))) for row in public.get("rows") or []}
        ended_live = {row[0] for row in ended if row[1] == "live"}
        ended_all = {row[0] for row in ended}
        check("every ended main match in /api/history/matches", not missing_ids(ended_live, history_ids),
              f"{len(ended_live)} live ended; missing={missing_ids(ended_live, history_ids)[:5]}; history lists {len(history_ids)}")
        check("every ended match (both lanes) in the public data", not missing_ids(ended_all, public_ids),
              f"{len(ended_all)} ended; missing={missing_ids(ended_all, public_ids)[:5]}; public rows={len(public_ids)}")

        run_archive(stack, recorder)
        listing = run_archive(stack, recorder, "--list")
        verify = run_archive(stack, recorder, "--verify")
        unarchived = [match_id for match_id in ended_all if match_id not in listing.stdout]
        check("archive has every ended match and --verify passes", verify.returncode == 0 and not unarchived,
              f"verify exit {verify.returncode} ({verify.stdout.strip().splitlines()[-1:] if verify.stdout.strip() else verify.stderr.strip()[-200:]}); not archived={unarchived[:5]}")

        tracebacks = log_tracebacks(logs)
        check("nothing crashed", all(alive.values()) and not any(tracebacks.values()), f"alive={alive}; tracebacks in logs={tracebacks}")

        hours = window_s / 3600
        growth: dict[str, Any] = {}
        warmup_s = min(600.0, window_s / 4)
        for role in roles:
            for metric in ("rss_mib", "fds", "threads"):
                points = [(row["t_s"], row[role][metric]) for row in recorder.samples if row.get(role)]
                growth[f"{role}.{metric}"] = {"first": points[0][1] if points else None, "last": points[-1][1] if points else None,
                                              "per_hour_after_warmup": None if not points else round(slope_per_hour(settled(points, warmup_s)) or 0, 2)}
        children = [(row["t_s"], row["runner_children"]["count"]) for row in recorder.samples if row.get("runner_children")]
        growth["runner_children.count"] = {"first": children[0][1] if children else None, "last": children[-1][1] if children else None,
                                           "per_hour_after_warmup": round(slope_per_hour(settled(children, warmup_s)) or 0, 2) if children else None}
        for metric in ("db_bytes", "wal_bytes", "public_db_bytes", "data_bytes", "replay_bytes", "league_bytes", "archive_bytes", "home_bytes"):
            points = [(row["t_s"], row[metric]) for row in recorder.samples]
            growth[metric] = {"last_mib": round(final_sample[metric] / 2**20, 1), "mib_per_hour": round((slope_per_hour(points) or 0) / 2**20, 1)}
        cpu = {role: f"{(cpu_end[role] - cpu_start[role]) / window_s * 100:.0f}% of one core" for role in roles}
        leaks = {name: value for name, value in growth.items() if name.endswith((".fds", ".threads", "children.count"))
                 and (value.get("per_hour_after_warmup") or 0) > 20}
        rss_leaks = {name: value for name, value in growth.items() if name.endswith(".rss_mib") and (value.get("per_hour_after_warmup") or 0) > 200}
        check("no fd / thread / child-process / RSS leak (slope after warm-up)", not leaks and not rss_leaks,
              f"suspect={sorted(leaks) + sorted(rss_leaks)}; " + "; ".join(f"{k} {v['first']}->{v['last']} ({v['per_hour_after_warmup']}/h)"
                                                                         for k, v in growth.items() if "per_hour_after_warmup" in v))
        report = {
            "window_min": round(window_s / 60, 1), "main_rounds_ended": ended_rounds, "participants": participants,
            "checks": checks, "requests": summary, "p95_by_10_min": latency_by_window(recorder.requests, 600), "cpu": cpu,
            "growth": growth, "main_speed_samples": {"n": len(speeds), "p5": percentile(speeds, 0.05), "p50": percentile(speeds, 0.5), "min": min(speeds, default=None)},
            "ended_matches": ended, "uploads": [u.__dict__ for u in recorder.uploads], "round_starts": [s.__dict__ for s in recorder.starts],
            "samples": recorder.samples, "notes": recorder.notes,
        }
        (base / "report.json").write_text(json.dumps(report, indent=1, default=str))
        print("\n=== soak ===")
        print(f"{window_s / 60:.1f} min, {ended_rounds} main rounds, {participants} participants; CPU {cpu}")
        print("requests:", json.dumps(summary, indent=1))
        print("growth:", json.dumps(growth, indent=1))
        for name, is_passed, _ in checks:
            print(f"{'PASS' if is_passed else 'FAIL'}  {name}")
        print(f"report: {base / 'report.json'}")
        return 0 if all(is_passed for _, is_passed, _ in checks) else 1
    finally:
        stop.set()
        stack.stop()


if __name__ == "__main__":
    sys.exit(main())
