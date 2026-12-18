"""Soak test of the workshop tournament: the real engine, a full tournament of rounds at real timers,
~30 people joining the pre-named nation teams, polling, uploading and watching the projector.

    python tools/soak.py                                   # 6 rounds of match 5 + review 5 min (~60 wall-min)
    python tools/soak.py --rounds 2 --match-min 1.5 --review-min 1    # a quick smoke run

Ports (private, never Mason's): web :8320, runner publish :8321 / admin :8322, engine :6320. Data,
logs and the report live under ~/.cache/arena-ops/soak (a private HOME, so it never reads
~/.config/arena/env or the real data). Stdlib only. Every process it starts is stopped at the end.

What it does:
  - ~30 people join on /join: some pick a team, some "put me anywhere", one tries a team that is full;
  - each person polls /api/state every 2 s, /api/team every 10 s, /api/rounds every 5 s (as the team page), the
    standings and /api/data/sql every 15 s, and probes the reveal of the current and last round;
  - each team uploads a changed starter bot every 3-5 minutes, so during matches and reviews;
  - the projector: the spectator page, its /ws stream, /api/tournament, /api/rounds and standings;
  - ops/archive.sh every 5 minutes, like the backup timer; ops/status.sh and ops/up.sh --dry-run once.

Checks: each upload played in exactly the next match; reveals stay 409 until their match ends (and
open after); the standings add up from the per-match rows; no 5xx; latency; the projector stream
keeps flowing; memory, fd and thread growth; disk and archive growth, archive --verify; nothing
crashed. Exit 0 only if every check passed. The report is <dir>/report.json.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import math
import os
import random
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.rehearse import Stack, install_user_mod, port_is_free, wait_for, wait_for_port  # noqa: E402

BOT_SOURCES = ("_template", "starter_economy", "starter_rush", "starter_turtle")
NATIONS = ("rome", "athens", "sparta", "gaul", "carthage", "persia", "maurya", "britain")
SQL_QUERIES = (
    "SELECT * FROM tournament_standings LIMIT 8",
    "SELECT kind, COUNT(*) FROM matches_public GROUP BY kind",
    "SELECT match_id, winner, ended_by, duration_s FROM matches_public ORDER BY ended_at DESC LIMIT 20",
    "SELECT * FROM team_records",
)


@dataclass(frozen=True)
class SoakPolicy:
    web_port: int = 8320
    publish_port: int = 8321
    admin_port: int = 8322
    engine_port_base: int = 6320  # the engine is instance A = 6320
    people: int = 30
    state_every_s: float = 2.0
    team_every_s: float = 10.0
    rounds_every_s: float = 5.0
    standings_every_s: float = 15.0
    sql_every_s: float = 15.0
    reveal_every_s: float = 30.0
    upload_every_s: tuple[float, float] = (180.0, 300.0)
    archive_every_s: float = 300.0
    sample_every_s: float = 30.0
    request_timeout_s: float = 10.0
    pin_slack_s: float = 2.0  # an upload this close to a round's pin time may land in either match
    reveal_slack_s: float = 2.0  # DB ended_at has 1 s resolution and is written around the reveal


# ---- pure: statistics -----------------------------------------------------------------------


def percentile(values: list[float], fraction: float) -> float | None:
    """Nearest-rank percentile; None for no values."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, min(len(ordered) - 1, math.ceil(fraction * len(ordered)) - 1))]


@dataclass(frozen=True)
class RequestSample:
    endpoint: str
    wall_s: float  # seconds since the soak started
    latency_s: float
    status: int  # 0 = no answer (refused, reset, timeout)


def summarize_requests(samples: list[RequestSample]) -> dict[str, dict[str, Any]]:
    """Per endpoint: count, p50/p95/max latency (ms), no-answer, 5xx, 503, 429, 409 and other 4xx counts."""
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
            "http_503": sum(row.status == 503 for row in rows),  # "no snapshot yet" / "no data yet", by design
            "http_429": sum(row.status == 429 for row in rows),
            "http_409": sum(row.status == 409 for row in rows),  # reveal refused while the match runs, by design
            "http_4xx_other": sum(400 <= row.status < 500 and row.status not in (409, 429) for row in rows),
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


def longest_gap_s(arrivals: list[float], start_s: float, end_s: float) -> float:
    """Longest stretch with no message inside [start_s, end_s] (the edges count as gaps too)."""
    inside = sorted(t for t in arrivals if start_s <= t <= end_s)
    edges = [start_s, *inside, end_s]
    return max((later - earlier for earlier, later in zip(edges, edges[1:])), default=end_s - start_s)


def stage_windows(stages: list[tuple[float, str, int]], end_s: float, stage: str) -> list[tuple[float, float]]:
    """(start, end) of every stretch the tournament spent in `stage`, from its recorded changes."""
    rows = [*stages, (end_s, "end", 0)]
    return [(at, until) for (at, name, _), (until, _, _) in zip(rows, rows[1:]) if name == stage]


# ---- pure: tournament checks ----------------------------------------------------------------


@dataclass(frozen=True)
class Upload:
    team: str
    sent_utc: float
    answered_utc: float
    status: int  # -1: HTTP 200 but not accepted
    sha: str
    queued_for_round: int | None
    stage: str  # tournament stage when it was sent: idle, match, review


@dataclass(frozen=True)
class PlayedRound:
    round_no: int
    pinned_utc: float  # pins.json written: the moment the round's bots were chosen
    played: dict[str, str]  # team -> bot sha in team_match_results


def round_for_upload(upload: Upload, rounds: list[PlayedRound], slack_s: float) -> set[int]:
    """The rounds this upload may be pinned in: the first round pinned after it was answered, and also
    any pinned while it was in flight (an upload racing a pin can go either way)."""
    ordered = sorted(rounds, key=lambda played: played.pinned_utc)
    after = [played.round_no for played in ordered if played.pinned_utc > upload.answered_utc + slack_s][:1]
    racing = [played.round_no for played in ordered if upload.sent_utc - slack_s <= played.pinned_utc <= upload.answered_utc + slack_s]
    return set(after) | set(racing)


def check_next_match(uploads: list[Upload], rounds: list[PlayedRound], slack_s: float) -> list[str]:
    """Each accepted upload is queued for, and plays in, exactly the next match, unless the team uploads
    again before that match is pinned; then the newer one plays. Never in an earlier match."""
    problems = [f"{u.team} upload at {u.sent_utc:.0f} ({u.stage}) answered http {u.status}" for u in uploads if u.status != 200]
    accepted = sorted((u for u in uploads if u.status == 200), key=lambda u: u.answered_utc)
    for upload in accepted:
        allowed = round_for_upload(upload, rounds, slack_s)
        if not allowed:
            continue  # no match after it during the soak
        if upload.queued_for_round not in allowed:
            problems.append(f"{upload.team} {upload.sha[:12]} ({upload.stage}) queued for round {upload.queued_for_round}, next match is {sorted(allowed)}")
        early = [played.round_no for played in rounds if played.round_no < min(allowed) and played.played.get(upload.team, "")[:12] == upload.sha[:12]]
        if early:
            problems.append(f"{upload.team} {upload.sha[:12]} played in round {early} before it was uploaded")
    for played in sorted(rounds, key=lambda r: r.round_no):
        for team in sorted({u.team for u in accepted}):
            settled_before = [u for u in accepted if u.team == team and u.answered_utc + slack_s < played.pinned_utc]
            racing = [u for u in accepted if u.team == team and u.sent_utc - slack_s <= played.pinned_utc <= u.answered_utc + slack_s]
            if not settled_before and not racing:
                continue
            expected = {u.sha[:12] for u in settled_before[-1:] + racing}
            got = played.played.get(team, "")[:12]
            if got not in expected:
                problems.append(f"round {played.round_no}: {team} played {got or 'nothing'}, expected {sorted(expected)}")
    return problems


@dataclass(frozen=True)
class RevealProbe:
    round_no: int
    path: str  # "bots" or "view"
    answered_utc: float
    status: int


def check_reveals(probes: list[RevealProbe], ended_utc: dict[int, float], slack_s: float) -> list[str]:
    """Before round R's match ended: 409 only. Once it has ended: 200 (the round view may answer 404 for
    a moment while its history row lands). Anything else, or a 200 too early, is a problem."""
    problems: list[str] = []
    for probe in probes:
        ended = ended_utc.get(probe.round_no)
        if ended is None or probe.answered_utc < ended - slack_s:
            if probe.status != 409:
                when = f"{ended - probe.answered_utc:.0f}s before its end" if ended else "(never ended)"
                problems.append(f"round {probe.round_no} {probe.path} answered {probe.status} {when}")
        elif probe.answered_utc > ended + slack_s:
            allowed = (200,) if probe.path == "bots" else (200, 404)
            if probe.status not in allowed:
                problems.append(f"round {probe.round_no} {probe.path} answered {probe.status} {probe.answered_utc - ended:.0f}s after its end")
    return problems


def check_standings(standings: list[dict[str, Any]], rows: list[dict[str, Any]]) -> list[str]:
    """Each team's totals equal the sum of its per-match rows (team_match_results), round by round."""
    problems: list[str] = []
    by_team: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        if row.get("workshop_team_id") is not None:
            by_team.setdefault(int(row["workshop_team_id"]), []).append(row)
    listed = {int(standing["team_id"]) for standing in standings}
    problems += [f"team {team_id} played {len(by_team[team_id])} matches but is not in the standings" for team_id in sorted(set(by_team) - listed)]
    for standing in standings:
        team_rows = by_team.get(int(standing["team_id"]), [])
        name = standing.get("name")
        wins = sum(row["result"] == "win" for row in team_rows)
        round_points = sum(int(r.get("points") or 0) for r in standing.get("rounds") or [])
        stored_points = [row.get("points") for row in team_rows]
        if standing.get("matches") != len(team_rows):
            problems.append(f"{name}: matches {standing.get('matches')} != {len(team_rows)} rows")
        if standing.get("wins") != wins:
            problems.append(f"{name}: wins {standing.get('wins')} != {wins}")
        if standing.get("points") != round_points:
            problems.append(f"{name}: points {standing.get('points')} != sum of its rounds {round_points}")
        if stored_points and all(value is not None for value in stored_points) and standing.get("points") != sum(stored_points):
            problems.append(f"{name}: points {standing.get('points')} != stored per-match points {sum(stored_points)}")
        for column in ("units_killed", "units_lost", "units_trained", "food_gathered", "wood_gathered"):
            measured = [row[column] for row in team_rows if row.get(column) is not None]
            if measured and standing.get(column) != sum(measured):
                problems.append(f"{name}: {column} {standing.get(column)} != {sum(measured)}")
        shown = sorted((r.get("round"), r.get("match_id"), r.get("placement")) for r in standing.get("rounds") or [])
        stored_rounds = sorted((row["round"], row["match_id"], row["placement"]) for row in team_rows)
        if shown != stored_rounds:
            problems.append(f"{name}: rounds {shown} != rows {stored_rounds}")
    ranks = [standing.get("rank") for standing in standings]
    if ranks != list(range(1, len(standings) + 1)):
        problems.append(f"ranks {ranks} are not 1..{len(standings)}")
    return problems


def join_plan(people: int, team_size_max: int, generator: random.Random) -> list[tuple[str, str]]:
    """(name, requested team): fill Rome to the brim, one more asks for Rome (refused: full, then
    retries anywhere), a third of the rest say "anywhere", the others pick a nation that may be full."""
    names = [f"P{index:02d}" for index in range(people)]
    plan = [(name, "rome") for name in names[:team_size_max + 1]]
    for index, name in enumerate(names[team_size_max + 1:]):
        plan.append((name, "anywhere" if index % 3 == 0 else generator.choice(NATIONS[1:])))
    return plan


# ---- edges: process and disk sampling -------------------------------------------------------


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


def utc_of(text: str | None) -> float | None:
    if not text:
        return None
    return dt.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


# ---- edges: HTTP and the projector's WebSocket ----------------------------------------------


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
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"bot\"; filename=\"strategy.py\"\r\n"
        "Content-Type: text/x-python\r\n\r\n"
    ).encode() + source + f"\r\n--{boundary}--\r\n".encode()
    return body, f"multipart/form-data; boundary={boundary}"


def read_exact(connection: socket.socket, count: int) -> bytes:
    chunks = b""
    while len(chunks) < count:
        chunk = connection.recv(count - len(chunks))
        if not chunk:
            raise ConnectionError("closed")
        chunks += chunk
    return chunks


def send_frame(connection: socket.socket, opcode: int, payload: bytes) -> None:
    """One masked client frame (RFC 6455), payloads under 126 bytes (pong, close)."""
    mask = os.urandom(4)
    connection.sendall(bytes([0x80 | opcode, 0x80 | len(payload)]) + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))


def watch_websocket(recorder: Recorder, stop: threading.Event, port: int, key: str) -> None:
    """The projector's /ws stream: records the arrival of every data frame, reconnects like the page does."""
    while not stop.is_set():
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=10) as connection:
                nonce = base64.b64encode(os.urandom(16)).decode()
                connection.sendall((f"GET /ws?key={urllib.parse.quote(key)} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\n"
                                    f"Connection: Upgrade\r\nSec-WebSocket-Key: {nonce}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
                reply = b""
                while b"\r\n\r\n" not in reply:
                    reply += read_exact(connection, 1)
                if b" 101 " not in reply.split(b"\r\n", 1)[0]:
                    raise ConnectionError(reply[:80].decode(errors="replace"))
                recorder.ws_event("connected")
                while not stop.is_set():
                    connection.settimeout(1.0)
                    try:
                        head = read_exact(connection, 2)
                    except socket.timeout:
                        continue
                    connection.settimeout(10)
                    opcode, length = head[0] & 0x0F, head[1] & 0x7F
                    if length == 126:
                        length = int.from_bytes(read_exact(connection, 2), "big")
                    elif length == 127:
                        length = int.from_bytes(read_exact(connection, 8), "big")
                    payload = read_exact(connection, length)
                    if opcode == 0x9:
                        send_frame(connection, 0xA, payload[:125])
                    elif opcode == 0x8:
                        raise ConnectionError("server closed")
                    elif opcode in (0x0, 0x1, 0x2):
                        recorder.ws_frame()
        except (OSError, ConnectionError) as error:
            if not stop.is_set():
                recorder.ws_event(f"dropped: {error}")
            stop.wait(2.0)  # the page retries after a moment


# ---- the soak -------------------------------------------------------------------------------


@dataclass
class Recorder:
    """Shared, lock-protected results of every thread."""

    started: float = field(default_factory=time.monotonic)
    lock: threading.Lock = field(default_factory=threading.Lock)
    requests: list[RequestSample] = field(default_factory=list)
    uploads: list[Upload] = field(default_factory=list)
    probes: list[RevealProbe] = field(default_factory=list)
    samples: list[dict[str, Any]] = field(default_factory=list)
    ws_frames: list[float] = field(default_factory=list)
    ws_events: list[tuple[float, str]] = field(default_factory=list)
    stages: list[tuple[float, str, int]] = field(default_factory=list)  # (s, stage, round) at each change
    notes: list[str] = field(default_factory=list)
    stage: str = "idle"  # the tournament stage right now, for the stage at upload time

    def now_s(self) -> float:
        return time.monotonic() - self.started

    def note(self, text: str) -> None:
        line = f"[{self.now_s() / 60:5.1f} min] {text}"
        print(line, flush=True)
        with self.lock:
            self.notes.append(line)

    def ws_frame(self) -> None:
        with self.lock:
            self.ws_frames.append(self.now_s())

    def ws_event(self, text: str) -> None:
        with self.lock:
            self.ws_events.append((self.now_s(), text))


def timed(recorder: Recorder, endpoint: str, method: str, url: str, **kwargs: Any) -> tuple[int, bytes]:
    sent_s = recorder.now_s()
    status, raw, latency_s = request(method, url, **kwargs)
    with recorder.lock:
        recorder.requests.append(RequestSample(endpoint, sent_s, latency_s, status))
    return status, raw


def participant(recorder: Recorder, stop: threading.Event, web: str, key: str, client_ip: str, policy: SoakPolicy, seed: int) -> None:
    generator = random.Random(seed)
    stop.wait(generator.uniform(0, policy.state_every_s * 2))
    every = {"team": policy.team_every_s, "tournament": policy.rounds_every_s, "standings": policy.standings_every_s,
             "sql": policy.sql_every_s, "reveal": policy.reveal_every_s}
    due = {name: recorder.now_s() + generator.uniform(0, interval) for name, interval in every.items()}
    common = {"key": key, "client_ip": client_ip, "timeout_s": policy.request_timeout_s}
    current_round = 0
    while not stop.is_set():
        tick = time.monotonic()
        timed(recorder, "GET /api/state", "GET", f"{web}/api/state", **common)
        for name in [name for name, at in due.items() if recorder.now_s() >= at]:
            due[name] += every[name]
            if name == "team":
                timed(recorder, "GET /api/team", "GET", f"{web}/api/team", **common)
            elif name == "tournament":
                _, raw = timed(recorder, "GET /api/rounds", "GET", f"{web}/api/rounds", **common)
                reply = as_json(raw)
                state = (reply.get("tournament") or reply) if isinstance(reply, dict) else {}
                current_round = int(state.get("round") or 0) if isinstance(state, dict) else 0
            elif name == "standings":
                timed(recorder, "GET /api/tournament/standings", "GET", f"{web}/api/tournament/standings", **common)
            elif name == "sql":
                timed(recorder, "POST /api/data/sql", "POST", f"{web}/api/data/sql", body={"sql": generator.choice(SQL_QUERIES)}, **common)
            elif name == "reveal" and current_round:
                # a curious person: peeks at the match being played, and reads the one just reviewed
                for round_no in sorted({current_round, max(1, current_round - 1)}):
                    path = generator.choice(("bots", "view"))
                    suffix = "/bots" if path == "bots" else ""
                    status, _ = timed(recorder, f"GET /api/rounds/N{suffix}", "GET", f"{web}/api/rounds/{round_no}{suffix}", **common)
                    with recorder.lock:
                        recorder.probes.append(RevealProbe(round_no, path, time.time(), status))
        stop.wait(max(0.0, policy.state_every_s - (time.monotonic() - tick)))


def projector(recorder: Recorder, stop: threading.Event, web: str, key: str, policy: SoakPolicy) -> None:
    """What the spectator page polls besides its /ws stream (tourney.js: /api/rounds 5 s, standings 15 s)."""
    common = {"key": key, "timeout_s": policy.request_timeout_s}
    next_page = next_standings = 0.0
    while not stop.wait(5.0):
        timed(recorder, "projector GET /api/rounds", "GET", f"{web}/api/rounds", **common)
        if recorder.now_s() >= next_standings:
            next_standings = recorder.now_s() + 15
            timed(recorder, "projector GET /api/tournament/standings", "GET", f"{web}/api/tournament/standings", **common)
        if recorder.now_s() >= next_page:
            next_page = recorder.now_s() + 60  # a reload now and then (as after a tunnel blip)
            timed(recorder, "projector GET /spectator/<key>", "GET", f"{web}/spectator/{key}", timeout_s=policy.request_timeout_s)


def upload_once(recorder: Recorder, web: str, team: str, key: str, client_ip: str, count: int) -> Upload:
    source = (ROOT / "factions" / BOT_SOURCES[count % len(BOT_SOURCES)] / "strategy.py").read_bytes()
    body, content_type = multipart_bot(source + f"\n# soak {team} upload {count} {uuid.uuid4().hex}\n".encode())
    with recorder.lock:
        stage = recorder.stage
    sent_utc = time.time()
    status, raw = timed(recorder, "POST /api/submit", "POST", f"{web}/api/submit", key=key, client_ip=client_ip,
                        data=body, content_type=content_type, timeout_s=60)
    reply = as_json(raw) or {}
    upload = Upload(team, sent_utc, time.time(), status if reply.get("status") == "accepted" or status != 200 else -1,
                    str(reply.get("hash") or ""), reply.get("queued_for_round"), stage)
    with recorder.lock:
        recorder.uploads.append(upload)
    if upload.status != 200:
        recorder.note(f"upload {team} #{count}: http {status} {str(reply)[:200]}")
    return upload


def uploader(recorder: Recorder, stop: threading.Event, web: str, team: str, key: str, client_ip: str, policy: SoakPolicy, seed: int) -> None:
    generator = random.Random(seed)
    count = 1  # upload 0 was made before the tournament started
    while not stop.wait(generator.uniform(*policy.upload_every_s)):
        upload_once(recorder, web, team, key, client_ip, count)
        count += 1


def sample_once(recorder: Recorder, roles: dict[str, int], env: dict[str, str], admin_api: str) -> dict[str, Any]:
    row: dict[str, Any] = {"t_s": round(recorder.now_s(), 1), "load_1m": os.getloadavg()[0]}
    for role, pid in roles.items():
        process = read_process(pid)
        row[role] = process
        if role == "runner" and process is not None:
            family = [member for member in (read_process(child) for child in descendants(pid) - {pid}) if member]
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
    row["runner_status"] = {k: runner.get(k) for k in ("phase", "match", "round", "sim_t", "measured_speed", "speed")} if status == 200 else {"http": status}
    with recorder.lock:
        recorder.samples.append(row)
    return row


def write_env(home: Path, policy: SoakPolicy, args: argparse.Namespace) -> dict[str, str]:
    """ops/env.example (the workshop's tournament settings) plus the soak's private ports and timers."""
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
        "ARENA_ENGINE_HEADLESS": "1",  # never a window on the desktop (ops/bin/run-game.sh drops DISPLAY / WAYLAND_DISPLAY)
        "PYROGENESIS": args.pyrogenesis,
        "ARENA_GAME_ARGS": "-mod=user -autostart-nonvisual -autostart=scenarios/arcadia",
        "ARENA_MATCH_MIN": f"{args.match_min:g}",
        "ARENA_REVIEW_MIN": f"{args.review_min:g}",
        "ARENA_ROUNDS": str(args.rounds),
        "ARENA_PRACTICE": "0",
    }
    text = (ROOT / "ops" / "env.example").read_text()
    text = text.replace('ARENA_WEB_CMD="python ', f'ARENA_WEB_CMD="{sys.executable} ')
    text = text.replace('ARENA_RUNNER_CMD="python ', f'ARENA_RUNNER_CMD="{sys.executable} ')
    text += "\n# --- soak overrides ---\n" + "".join(f'{name}="{value}"\n' for name, value in overrides.items())
    (env_dir / "env").write_text(text)
    os.chmod(env_dir / "env", 0o600)
    sourced = subprocess.run(["bash", "-c", f"set -a; HOME={home}; source {env_dir / 'env'}; env -0"], capture_output=True, check=True).stdout.split(b"\0")
    return dict(line.decode().split("=", 1) for line in sourced if b"=" in line)


def display_of(pid: int) -> dict[str, str]:
    """The display variables a running process was given (empty for a headless engine)."""
    try:
        pairs = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
    except OSError:
        return {}
    found = dict(pair.decode(errors="replace").split("=", 1) for pair in pairs if b"=" in pair)
    return {name: found[name] for name in ("DISPLAY", "WAYLAND_DISPLAY") if name in found}


def admin_tournament(web: str, admin_key: str) -> dict[str, Any]:
    _, raw, _ = request("GET", f"{web}/api/admin/round", key=admin_key, timeout_s=30)
    return ((as_json(raw) or {}).get("tournament")) or {}


def join_people(web: str, plan: list[tuple[str, str]]) -> tuple[dict[str, str], dict[str, list[str]], list[str]]:
    """Joins everyone; a person refused at a full team tries again with 'anywhere'."""
    team_keys: dict[str, str] = {}
    people: dict[str, list[str]] = {}
    notes: list[str] = []
    for index, (name, team) in enumerate(plan):
        ip = f"10.18.{index // 250}.{index % 250 + 1}"
        status, raw, _ = request("POST", f"{web}/api/join", body={"name": name, "team": team}, client_ip=ip)
        reply = as_json(raw) or {}
        if status == 409 and reply.get("code") == "team_full":
            notes.append(f"{name}->{team}: full")
            status, raw, _ = request("POST", f"{web}/api/join", body={"name": name, "team": "anywhere"}, client_ip=ip)
            reply = as_json(raw) or {}
        slug = (reply.get("person") or {}).get("team") or (reply.get("team") or {}).get("slug")
        if status == 200 and slug and reply.get("key"):
            team_keys[slug] = reply["key"]
            people.setdefault(slug, []).append(name)
        else:
            notes.append(f"{name}->{team}: http {status} {str(reply)[:120]}")
    return team_keys, people, notes


def run_archive(stack: Stack, recorder: Recorder, *flags: str) -> subprocess.CompletedProcess:
    result = stack.run(["bash", "ops/archive.sh", *flags], timeout_s=600)
    if result.returncode != 0:
        recorder.note(f"archive.sh {' '.join(flags)} exit {result.returncode}: {result.stderr.strip()[-300:]}")
    return result


def log_tracebacks(logs: Path) -> dict[str, int]:
    return {path.name: path.read_text(errors="replace").count("Traceback") for path in sorted(logs.glob("*.log"))}


def read_played_rounds(env: dict[str, str], tournament_id: str | None) -> tuple[list[PlayedRound], dict[int, float], list[dict[str, Any]], list[tuple]]:
    """From disk: each round's pin time and the shas that played it, when each round's match ended,
    every per-match result row, and the match rows."""
    with sqlite3.connect(f"file:{env['ARENA_DB']}?mode=ro", uri=True) as database:
        database.row_factory = sqlite3.Row
        matches = [tuple(row) for row in database.execute(
            "SELECT id, round, started_at, ended_at, ended_by, winner_team, speed, measured_speed FROM matches "
            "WHERE kind = 'live' AND tournament_id IS ? ORDER BY started_at", (tournament_id,))]
        rows = [dict(row) for row in database.execute(
            "SELECT * FROM team_match_results WHERE kind = 'live' AND tournament_id IS ?", (tournament_id,))]
    league = Path(env["ARENA_LEAGUE_DIR"])
    played_rounds = []
    for _, round_no, *_ in matches:
        pins_file = league / "rounds" / str(round_no) / "pins.json"
        if pins_file.exists():
            played = {row["slot"]: str(row.get("bot_sha256") or "") for row in rows if row["round"] == round_no}
            played_rounds.append(PlayedRound(int(round_no), pins_file.stat().st_mtime, played))
    ended = {int(row[1]): utc_of(row[3]) for row in matches if row[3]}
    return played_rounds, ended, rows, matches


def growth_of(samples: list[dict[str, Any]], roles: dict[str, int], final: dict[str, Any], warmup_s: float) -> dict[str, Any]:
    growth: dict[str, Any] = {}
    series = {f"{role}.{metric}": [(row["t_s"], row[role][metric]) for row in samples if row.get(role)]
              for role in roles for metric in ("rss_mib", "fds", "threads")}
    series["runner_children.count"] = [(row["t_s"], row["runner_children"]["count"]) for row in samples if row.get("runner_children")]
    for name, points in series.items():
        growth[name] = {"first": points[0][1] if points else None, "last": points[-1][1] if points else None,
                        "max": max((v for _, v in points), default=None),
                        "per_hour_after_warmup": round(slope_per_hour(settled(points, warmup_s)) or 0, 2) if points else None}
    for metric in ("db_bytes", "wal_bytes", "public_db_bytes", "data_bytes", "replay_bytes", "league_bytes", "archive_bytes", "home_bytes"):
        points = [(row["t_s"], row[metric]) for row in samples]
        growth[metric] = {"last_mib": round(final[metric] / 2**20, 1), "mib_per_hour": round((slope_per_hour(points) or 0) / 2**20, 1)}
    return growth


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dir", default=str(Path.home() / ".cache" / "arena-ops" / "soak"))
    parser.add_argument("--pyrogenesis", default=str(Path.home() / ".local/opt/0ad-r28/squashfs-root/usr/bin/pyrogenesis"))
    parser.add_argument("--rounds", type=int, default=6)
    parser.add_argument("--match-min", type=float, default=5.0)
    parser.add_argument("--review-min", type=float, default=5.0)
    parser.add_argument("--people", type=int, default=30)
    parser.add_argument("--seed", type=int, default=18)
    args = parser.parse_args(argv)
    policy = SoakPolicy(people=args.people)
    base = Path(args.dir)
    home, logs = base / "home", base / "logs"
    if base.exists():
        subprocess.run(["chmod", "-R", "u+w", str(base)], check=False)  # the upload vault and archive are read-only
        shutil.rmtree(base)
    logs.mkdir(parents=True)
    busy = [port for port in (policy.engine_port_base, policy.publish_port, policy.admin_port, policy.web_port) if not port_is_free(port)]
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
    generator = random.Random(args.seed)

    def check(name: str, is_passed: bool, detail: str) -> None:
        checks.append((name, is_passed, detail))
        print(f"[{'PASS' if is_passed else 'FAIL'}] {name}: {detail}", flush=True)

    processes: dict[str, subprocess.Popen] = {}
    try:
        processes["engine"] = stack.start("engine", ["bash", "ops/bin/run-game.sh", "A"])
        is_up = wait_for_port(policy.engine_port_base, 120)
        engine_display = display_of(processes["engine"].pid)
        check("engine is headless (no DISPLAY / WAYLAND_DISPLAY)", not engine_display, f"pid {processes['engine'].pid} display={engine_display}")
        if engine_display:
            return 1
        processes["runner"] = stack.start("runner", ["bash", "ops/bin/run-runner.sh", "A"])
        processes["web"] = stack.start("web", ["bash", "ops/bin/run-web.sh"])
        is_up = wait_for(f"{admin_api}/status", 90) and wait_for(f"{web}/api/health", 90) and is_up
        roles = {role: process.pid for role, process in processes.items()}
        keys = json.loads(Path(env["ARENA_KEYS_FILE"]).read_text()) if Path(env["ARENA_KEYS_FILE"]).exists() else {}
        admin_key, spectator_key = keys.get("admin") or "", keys.get("spectator") or ""
        lane = (as_json(request("GET", f"{admin_api}/status")[1]) or {}).get("scrimmage") or {}
        check("stack up (real engine, practice lane off)", is_up and bool(admin_key) and bool(spectator_key) and not lane.get("enabled"),
              f"up={is_up} admin_key={bool(admin_key)} spectator_key={bool(spectator_key)} practice={lane.get('enabled')}")
        if not checks[-1][1]:
            return 1

        status_run = stack.run(["bash", "ops/status.sh"], timeout_s=60)
        up_run = stack.run(["bash", "ops/up.sh", "--dry-run"], timeout_s=60)
        web_line = next((line for line in status_run.stdout.splitlines() if f":{policy.web_port}/" in line), "")
        check("ops/status.sh and ops/up.sh --dry-run with the tournament env",
              status_run.returncode == 0 and "200" in web_line and up_run.returncode == 0 and "practice lane" not in up_run.stdout
              and "arena-game@A" in up_run.stdout,
              f"status exit {status_run.returncode} web line {web_line.strip()!r}; up exit {up_run.returncode}: "
              f"{' | '.join(line.strip() for line in up_run.stdout.splitlines() if 'arena' in line)[:400]}")

        size_max = int(env.get("ARENA_TEAM_SIZE_MAX") or 5)
        team_keys, people, join_notes = join_people(web, join_plan(policy.people, size_max, generator))
        _, raw, _ = request("GET", f"{web}/api/join")
        rome = next((team for team in (as_json(raw) or {}).get("teams") or [] if team.get("slug") == "rome"), {})
        joined = sum(len(names) for names in people.values())
        check(f"{policy.people} people join through /join (pick, anywhere, full team refused)",
              joined == policy.people and sorted(team_keys) == sorted(NATIONS) and all(re.fullmatch(rf"ccworkshop_{s}_\d{{4}}", k) for s, k in team_keys.items())
              and bool(rome.get("is_full")) and any(note.endswith(": full") for note in join_notes)
              and max(map(len, people.values()), default=0) <= size_max,
              f"joined={joined} teams={ {s: len(n) for s, n in sorted(people.items())} } notes={join_notes[:4]}")
        if len(team_keys) != len(NATIONS):
            return 1

        for slug, key in sorted(team_keys.items()):
            upload_once(recorder, web, slug, key, f"10.19.{NATIONS.index(slug)}.1", 0)
        status, raw, _ = request("POST", f"{web}/api/admin/tournament/start", key=admin_key, timeout_s=60)
        recorder.note(f"tournament start: http {status} {raw[:160]!r}")

        participants = 0
        for slug, names in sorted(people.items()):
            for index, _ in enumerate(names):
                participants += 1
                threads.append(threading.Thread(target=participant, daemon=True, args=(
                    recorder, stop, web, team_keys[slug], f"10.18.{NATIONS.index(slug)}.{index + 1}", policy, args.seed * 1000 + participants)))
            threads.append(threading.Thread(target=uploader, daemon=True, args=(
                recorder, stop, web, slug, team_keys[slug], f"10.19.{NATIONS.index(slug)}.1", policy, args.seed * 7 + NATIONS.index(slug))))
        threads.append(threading.Thread(target=projector, daemon=True, args=(recorder, stop, web, spectator_key, policy)))
        threads.append(threading.Thread(target=watch_websocket, daemon=True, args=(recorder, stop, policy.web_port, spectator_key)))
        for thread in threads:
            thread.start()
        recorder.note(f"{participants} participants, 8 uploaders and the projector running")

        hard_stop_s = args.rounds * (args.match_min + args.review_min + 3) * 60 + 600
        next_archive_s, next_sample_s, last_print_s = policy.archive_every_s, 0.0, 0.0
        cpu_start = {role: (read_process(pid) or {}).get("cpu_s", 0.0) for role, pid in roles.items()}
        tournament: dict[str, Any] = {}
        while recorder.now_s() < hard_stop_s:
            tournament = admin_tournament(web, admin_key) or tournament
            stage_now = (str(tournament.get("stage") or "idle"), int(tournament.get("round") or 0))
            with recorder.lock:
                recorder.stage = stage_now[0]
                is_new = not recorder.stages or recorder.stages[-1][1:] != stage_now
                if is_new:
                    recorder.stages.append((recorder.now_s(), *stage_now))
            if is_new:
                recorder.note(f"stage {stage_now[0]} round {stage_now[1]} (revealed through {tournament.get('revealed_through')})")
            if stage_now[0] == "finished":
                break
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
                        recent = summarize_requests([r for r in recorder.requests if r.wall_s >= recorder.now_s() - 300])
                        frames = len([t for t in recorder.ws_frames if t >= recorder.now_s() - 300])
                    recorder.note("load {:.1f}; web {:.0f} MiB; runner {:.0f} MiB + {} children; engine {:.0f} MiB; db {:.1f} MiB; archive {:.0f} MiB; "
                                  "state p95 {} ms; 5xx {}; ws frames/5 min {}; runner {}".format(
                                      row["load_1m"], (row.get("web") or {}).get("rss_mib", 0), (row.get("runner") or {}).get("rss_mib", 0),
                                      (row.get("runner_children") or {}).get("count"), (row.get("engine") or {}).get("rss_mib", 0),
                                      row["db_bytes"] / 2**20, row["archive_bytes"] / 2**20, (recent.get("GET /api/state") or {}).get("p95_ms"),
                                      sum(v["http_5xx"] for v in recent.values()), frames, row["runner_status"]))
            if recorder.now_s() >= next_archive_s:
                next_archive_s += policy.archive_every_s
                run_archive(stack, recorder)
            time.sleep(2)
        time.sleep(20)  # people and the projector keep looking at the finished tournament for a moment
        stop.set()
        for thread in threads:
            thread.join(timeout=30)
        window_s = recorder.now_s()
        cpu_end = {role: (read_process(pid) or {}).get("cpu_s", 0.0) for role, pid in roles.items()}
        final_sample = sample_once(recorder, roles, env, admin_api)
        alive = {role: process.poll() is None for role, process in processes.items()}
        recorder.note(f"load stopped after {window_s / 60:.1f} min")

        # ---- results ----
        tournament_id = tournament.get("id") or tournament.get("tournament_id")
        played_rounds, ended_utc, result_rows, matches = read_played_rounds(env, tournament_id)
        check(f"{args.rounds} rounds played, every match recorded, tournament finished",
              tournament.get("stage") == "finished" and len(matches) == args.rounds and all(m[4] in ("win", "cap") for m in matches)
              and len(result_rows) == len(NATIONS) * args.rounds,
              f"stage={tournament.get('stage')} tournament={tournament_id} matches(id, round, start, end, ended_by, winner, speed, measured)={matches}; "
              f"result rows={len(result_rows)}")

        summary = summarize_requests(recorder.requests)
        totals = {name: sum(v[name] for v in summary.values()) for name in ("count", "http_5xx", "http_503", "http_429", "http_409", "http_4xx_other", "no_answer")}
        check("no 5xx (besides 'not ready' 503), no unexpected 4xx, no unanswered requests",
              totals["http_5xx"] == 0 and totals["no_answer"] == 0 and totals["http_4xx_other"] == 0, json.dumps(totals))
        slowest = {endpoint: value["p95_ms"] for endpoint, value in summary.items() if value["p95_ms"] >= 500}
        check("every endpoint p95 under 500 ms", not slowest, f"slow={slowest}; state={json.dumps(summary.get('GET /api/state'))}")

        upload_problems = check_next_match(recorder.uploads, played_rounds, policy.pin_slack_s)
        by_stage = {stage: sum(u.stage == stage for u in recorder.uploads) for stage in ("idle", "match", "review")}
        check("each upload played in exactly the next match (uploads during matches and reviews)",
              not upload_problems and by_stage["match"] > 0 and by_stage["review"] > 0 and len(played_rounds) == len(matches),
              f"{len(recorder.uploads)} uploads by stage {by_stage}; {len(played_rounds)} rounds with pins; " + "; ".join(upload_problems[:6]))

        reveal_problems = check_reveals(recorder.probes, ended_utc, policy.reveal_slack_s)
        early = sum(1 for p in recorder.probes if p.round_no not in ended_utc or p.answered_utc < ended_utc[p.round_no] - policy.reveal_slack_s)
        check("reveals stay 409 until their match ends, then open",
              not reveal_problems and early > 0 and len(recorder.probes) > early,
              f"{len(recorder.probes)} probes, {early} before their match ended; " + "; ".join(reveal_problems[:6]))

        _, raw, _ = request("GET", f"{web}/api/tournament/standings", key=team_keys["rome"], timeout_s=60)
        standings = (as_json(raw) or {}).get("standings") or []
        standing_problems = check_standings(standings, result_rows)
        check("standings add up from the per-match rows", bool(standings) and not standing_problems,
              f"{len(standings)} teams; top={[(s.get('rank'), s.get('name'), s.get('points')) for s in standings[:3]]}; " + "; ".join(standing_problems[:6]))

        gaps = [longest_gap_s(recorder.ws_frames, start + 15, end - 2) for start, end in stage_windows(recorder.stages, window_s, "match") if end - start > 20]
        drops = [event for event in recorder.ws_events if event[1] != "connected"]
        projector_summary = {endpoint: value for endpoint, value in summary.items() if endpoint.startswith("projector")}
        projector_slow = {e: v["p95_ms"] for e, v in projector_summary.items() if v["p95_ms"] >= 500 or v["http_5xx"] or v["no_answer"]}
        check("the projector stays responsive (/ws streams through every match, its polls are fast)",
              bool(gaps) and max(gaps) < 5.0 and not drops and not projector_slow,
              f"ws frames={len(recorder.ws_frames)} longest gap per match={[round(g, 1) for g in gaps]} s; drops={drops[:3]}; "
              + "; ".join(f"{e[10:]} p95 {v['p95_ms']} ms" for e, v in projector_summary.items()))

        run_archive(stack, recorder)
        listing = run_archive(stack, recorder, "--list")
        verify = run_archive(stack, recorder, "--verify")
        unarchived = [match[0] for match in matches if match[0] not in listing.stdout]
        check("archive has every match and --verify passes", verify.returncode == 0 and not unarchived,
              f"verify exit {verify.returncode} ({(verify.stdout.strip().splitlines() or [verify.stderr.strip()[-200:]])[-1]}); not archived={unarchived[:5]}")

        tracebacks = log_tracebacks(logs)
        check("nothing crashed", all(alive.values()) and not any(tracebacks.values()), f"alive={alive}; tracebacks in logs={tracebacks}")

        growth = growth_of(recorder.samples, roles, final_sample, min(600.0, window_s / 4))
        cpu = {role: f"{(cpu_end[role] - cpu_start[role]) / window_s * 100:.0f}% of one core" for role in roles}
        leaks = sorted(name for name, value in growth.items() if name.endswith((".fds", ".threads", "children.count")) and (value.get("per_hour_after_warmup") or 0) > 20)
        leaks += sorted(name for name, value in growth.items() if name.endswith(".rss_mib") and (value.get("per_hour_after_warmup") or 0) > 300)
        check("no fd / thread / child-process / RSS leak (slope after warm-up)", not leaks,
              f"suspect={leaks}; " + "; ".join(f"{k} {v['first']:.0f}->{v['last']:.0f} max {v['max']:.0f} ({v['per_hour_after_warmup']}/h)"
                                                for k, v in growth.items() if "per_hour_after_warmup" in v and v["first"] is not None))
        report = {
            "window_min": round(window_s / 60, 1), "participants": participants, "checks": checks, "requests": summary,
            "p95_by_10_min": latency_by_window(recorder.requests, 600), "cpu": cpu, "growth": growth, "matches": matches,
            "stages": recorder.stages, "uploads": [u.__dict__ for u in recorder.uploads],
            "played_rounds": [r.__dict__ for r in played_rounds], "reveal_probes": len(recorder.probes),
            "ws": {"frames": len(recorder.ws_frames), "events": recorder.ws_events, "longest_gap_per_match_s": gaps},
            "samples": recorder.samples, "notes": recorder.notes,
        }
        (base / "report.json").write_text(json.dumps(report, indent=1, default=str))
        print("\n=== soak ===")
        print(f"{window_s / 60:.1f} min, {participants} participants; CPU {cpu}")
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
