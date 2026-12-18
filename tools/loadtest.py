"""Load test of the web: a workshop room (people's browsers + their Claude agents) and a reveal burst.

    python tools/loadtest.py --base http://127.0.0.1:8075 --clients 200 --duration 60 --reveal-at 30

Never point it at the live site. Each simulated client is one of three personas, polling what the real
pages and agents poll (intervals from web/static/js/*.js):

- **browser** (team page `/team/<slug>`): its pages' polls (/api/rounds, /api/prompts, /api/bot,
  /api/live/series, standings, /api/public/tournament) and, with `--ws`, the live `/ws?team=` stream;
- **viewer** (`/live`): `/ws` (the full map) plus /api/public/tournament and /api/live/series every 5 s;
- **agent** (a Claude Code session): /api/state?team= every 2 s, /api/rounds, standings, history,
  and the round's reveal (round view, bots, prompts) every ~15 s.

At `--reveal-at` seconds every client fetches the newest revealed round at once (its view, bots,
prompts, the public view, the match history; a tenth also the replay zip), as right after a reveal.

Reported: p50/p95/p99 and errors per endpoint group, for the steady phase and the burst; `/api/health`
latency as the event-loop lag probe; WebSocket frames and bytes; the server's CPU and RSS (found by
its port, or `--server-pid`). `--same-ip` sends every request from one Cloudflare client address (a
room behind one NAT: the per-address rate limits apply); otherwise each client has its own.
Results go to stdout and, with `--json`, to a file.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import statistics
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

import httpx

TEAMS = ("rome", "athens", "sparta", "gaul", "carthage", "persia", "maurya", "britain")


@dataclass(frozen=True)
class Poll:
    group: str
    path: str
    every_s: float


@dataclass
class Tally:
    latencies_ms: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))
    statuses: dict[str, dict[int, int]] = field(default_factory=lambda: defaultdict(lambda: defaultdict(int)))
    failures: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    bytes_in: int = 0


def browser_polls(team: str) -> tuple[Poll, ...]:
    return (
        Poll("rounds", "/api/rounds", 5), Poll("prompts", f"/api/prompts?team={team}", 5),
        Poll("bot", f"/api/bot?team={team}", 15), Poll("series", f"/api/live/series?team={team}", 5),
        Poll("standings", "/api/tournament/standings", 20), Poll("public", "/api/public/tournament", 30),
        Poll("team", f"/api/team?team={team}", 30),
    )


def viewer_polls() -> tuple[Poll, ...]:
    return (Poll("public", "/api/public/tournament", 5), Poll("series", "/api/live/series", 5), Poll("health", "/api/health", 5))


def agent_polls(team: str, round_no: int, match_id: str) -> tuple[Poll, ...]:
    return (
        Poll("state", f"/api/state?team={team}", 2), Poll("rounds", "/api/rounds", 10),
        Poll("standings", "/api/tournament/standings", 15), Poll("history", "/api/history/tournament", 30),
        Poll("round", f"/api/rounds/{round_no}", 15), Poll("bots", f"/api/rounds/{round_no}/bots", 30),
        Poll("prompts", f"/api/rounds/{round_no}/prompts", 30), Poll("errors", f"/api/errors?team={team}", 10),
        Poll("match", f"/api/history/match/{match_id}", 60), Poll("health", "/api/health", 5),
    )


def reveal_paths(round_no: int, match_id: str, wants_zip: bool) -> tuple[tuple[str, str], ...]:
    paths = (("round", f"/api/rounds/{round_no}"), ("bots", f"/api/rounds/{round_no}/bots"),
             ("prompts", f"/api/rounds/{round_no}/prompts"), ("public_round", f"/api/public/rounds/{round_no}"),
             ("match", f"/api/history/match/{match_id}"), ("rounds", "/api/rounds"))
    return paths + ((("replay", f"/api/replays/{match_id}.zip"),) if wants_zip else ())


def percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(fraction * (len(ordered) - 1))))]


def summary(tally: Tally, seconds: float) -> dict[str, Any]:
    rows = {}
    for group in sorted(set(tally.latencies_ms) | set(tally.failures)):
        values = tally.latencies_ms.get(group, [])
        statuses = dict(tally.statuses.get(group, {}))
        errors = sum(count for status, count in statuses.items() if status >= 500 or status == 429) + tally.failures.get(group, 0)
        rows[group] = {"n": len(values) + tally.failures.get(group, 0), "p50": round(percentile(values, 0.5), 1),
                       "p95": round(percentile(values, 0.95), 1), "p99": round(percentile(values, 0.99), 1),
                       "max": round(max(values), 1) if values else 0.0, "errors": errors, "statuses": statuses}
    every = [value for values in tally.latencies_ms.values() for value in values]
    total = sum(row["n"] for row in rows.values())
    return {"groups": rows, "all": {"n": total, "rps": round(total / max(seconds, 1e-9), 1),
            "p50": round(percentile(every, 0.5), 1), "p95": round(percentile(every, 0.95), 1),
            "p99": round(percentile(every, 0.99), 1), "errors": sum(row["errors"] for row in rows.values()),
            "mb_in": round(tally.bytes_in / 1e6, 1)}}


async def fetch(client: httpx.AsyncClient, group: str, path: str, tally: Tally, headers: dict[str, str]) -> None:
    started = time.perf_counter()
    try:
        response = await client.get(path, headers=headers)
        body = response.content
    except (httpx.HTTPError, OSError) as error:
        tally.failures[group] += 1
        tally.statuses[group][0] += 0
        _ = error
        return
    tally.latencies_ms[group].append((time.perf_counter() - started) * 1000)
    tally.statuses[group][response.status_code] += 1
    tally.bytes_in += len(body)


@dataclass
class Run:
    base: str
    started_at: float
    reveal_at_s: float
    end_at_s: float
    round_no: int
    match_id: str
    steady: Tally = field(default_factory=Tally)
    burst: Tally = field(default_factory=Tally)
    ws_frames: int = 0
    ws_bytes: int = 0
    ws_failures: int = 0

    def now_s(self) -> float:
        return time.monotonic() - self.started_at


async def client_loop(run: Run, client: httpx.AsyncClient, polls: tuple[Poll, ...], headers: dict[str, str], wants_zip: bool, rng: random.Random) -> None:
    due = {poll: rng.uniform(0, poll.every_s) for poll in polls}
    has_burst = False
    while run.now_s() < run.end_at_s:
        if not has_burst and run.now_s() >= run.reveal_at_s > 0:
            has_burst = True
            await asyncio.gather(*(fetch(client, group, path, run.burst, headers) for group, path in reveal_paths(run.round_no, run.match_id, wants_zip)))
            continue
        poll = min(due, key=due.get)
        wait_s = min(due[poll], run.reveal_at_s if not has_burst and run.reveal_at_s > 0 else run.end_at_s) - run.now_s()
        if wait_s > 0:
            await asyncio.sleep(min(wait_s, 0.5))
            continue
        due[poll] = run.now_s() + poll.every_s * rng.uniform(0.9, 1.1)
        await fetch(client, poll.group, poll.path, run.steady, headers)


async def ws_loop(run: Run, query: str, headers: dict[str, str]) -> None:
    import websockets

    url = run.base.replace("http", "ws", 1) + "/ws" + query
    try:
        async with websockets.connect(url, additional_headers=headers, max_size=None, open_timeout=10) as socket:
            while run.now_s() < run.end_at_s:
                try:
                    message = await asyncio.wait_for(socket.recv(), timeout=max(0.1, run.end_at_s - run.now_s()))
                except TimeoutError:
                    break
                run.ws_frames += 1
                run.ws_bytes += len(message)
    except Exception:  # noqa: BLE001 — a refused or dropped socket is counted, not fatal
        run.ws_failures += 1


def server_process(port: int, pid: int | None) -> Any:
    import psutil

    if pid:
        return psutil.Process(pid)
    for connection in psutil.net_connections(kind="tcp"):
        if connection.status == psutil.CONN_LISTEN and connection.laddr and connection.laddr.port == port and connection.pid:
            return psutil.Process(connection.pid)
    return None


async def sample_server(run: Run, process: Any, samples: list[tuple[float, float, float]]) -> None:
    if process is None:
        return
    process.cpu_percent(None)
    while run.now_s() < run.end_at_s:
        await asyncio.sleep(0.5)
        try:
            samples.append((run.now_s(), process.cpu_percent(None), process.memory_info().rss / 1e6))
        except Exception:  # noqa: BLE001
            return


def latest_round(base: str) -> tuple[int, str]:
    rounds = httpx.get(base + "/api/rounds", timeout=30).json()
    revealed = [row for row in rounds.get("rounds") or [] if row.get("is_revealed") and row.get("match_id")]
    if not revealed:
        return 1, "R1-M1"
    return int(revealed[-1]["round"]), str(revealed[-1]["match_id"])


def merged(tallies: list[Tally]) -> Tally:
    out = Tally()
    for tally in tallies:
        for group, values in tally.latencies_ms.items():
            out.latencies_ms[group].extend(values)
        for group, statuses in tally.statuses.items():
            for status, count in statuses.items():
                out.statuses[group][status] += count
        for group, count in tally.failures.items():
            out.failures[group] += count
        out.bytes_in += tally.bytes_in
    return out


def plain(tally: Tally) -> dict[str, Any]:
    """A tally as plain dicts (to cross a process boundary)."""
    return {"latencies_ms": dict(tally.latencies_ms), "statuses": {group: dict(statuses) for group, statuses in tally.statuses.items()},
            "failures": dict(tally.failures), "bytes_in": tally.bytes_in}


def from_plain(blob: dict[str, Any]) -> Tally:
    tally = Tally()
    for group, values in blob["latencies_ms"].items():
        tally.latencies_ms[group].extend(values)
    for group, statuses in blob["statuses"].items():
        for status, count in statuses.items():
            tally.statuses[group][int(status)] += count
    for group, count in blob["failures"].items():
        tally.failures[group] += count
    tally.bytes_in = blob["bytes_in"]
    return tally


async def clients_async(args: argparse.Namespace, indices: list[int], round_no: int, match_id: str, started_at: float, with_sampler: bool) -> dict[str, Any]:
    """One worker process: the clients whose index is in `indices`."""
    rng = random.Random(args.seed + (indices[0] if indices else 0))
    run = Run(args.base, started_at, args.reveal_at, args.duration, round_no, match_id)
    samples: list[tuple[float, float, float]] = []
    limits = httpx.Limits(max_connections=len(indices) * 2 + 4, max_keepalive_connections=len(indices) * 2 + 4)
    tasks = []
    async with httpx.AsyncClient(base_url=args.base, limits=limits, timeout=httpx.Timeout(30.0),
                                 headers={"accept-encoding": "gzip"}) as client:
        for index in indices:
            team = TEAMS[index % len(TEAMS)]
            address = "203.0.113.7" if args.same_ip else f"198.51.{index // 250}.{index % 250 + 1}"
            headers = {"cf-connecting-ip": address}
            persona = ("browser", "viewer", "agent", "agent", "browser")[index % 5]
            polls = {"browser": browser_polls(team), "viewer": viewer_polls(), "agent": agent_polls(team, round_no, match_id)}[persona]
            tasks.append(client_loop(run, client, polls, headers, index % 10 == 0, random.Random(rng.random())))
            if args.ws and persona == "viewer":
                tasks.append(ws_loop(run, "", headers))
            elif args.ws and persona == "browser":
                tasks.append(ws_loop(run, f"?team={team}", headers))
        if with_sampler:
            process = server_process(int(args.base.rsplit(":", 1)[-1].split("/")[0]), args.server_pid)
            tasks.append(sample_server(run, process, samples))
        await asyncio.gather(*tasks)
    return {"steady": plain(run.steady), "burst": plain(run.burst), "ws": (run.ws_frames, run.ws_bytes, run.ws_failures), "samples": samples}


def worker(job: tuple[argparse.Namespace, list[int], int, str, float, bool]) -> dict[str, Any]:
    args, indices, round_no, match_id, wall_start, with_sampler = job
    started_at = time.monotonic() - (time.time() - wall_start)  # every worker counts from the same instant
    return asyncio.run(clients_async(args, indices, round_no, match_id, started_at, with_sampler))


def run_all(args: argparse.Namespace) -> dict[str, Any]:
    import multiprocessing

    round_no, match_id = latest_round(args.base)
    procs = max(1, args.procs)
    wall_start = time.time() + 1.0
    jobs = [(args, list(range(index, args.clients, procs)), round_no, match_id, wall_start, index == 0) for index in range(procs)]
    with multiprocessing.get_context("spawn").Pool(procs) as pool:
        parts = pool.map(worker, jobs)
    samples = [sample for part in parts for sample in part["samples"]]
    burst_s = max(1.0, args.burst_window)
    cpu = [sample[1] for sample in samples]
    rss = [sample[2] for sample in samples]
    return {
        "config": {"clients": args.clients, "procs": procs, "duration_s": args.duration, "reveal_at_s": args.reveal_at, "ws": args.ws,
                   "same_ip": args.same_ip, "round": round_no, "match": match_id},
        "steady": summary(merged([from_plain(part["steady"]) for part in parts]), args.duration),
        "burst": summary(merged([from_plain(part["burst"]) for part in parts]), burst_s),
        "ws": {"frames": sum(part["ws"][0] for part in parts), "mb": round(sum(part["ws"][1] for part in parts) / 1e6, 1),
               "failures": sum(part["ws"][2] for part in parts)},
        "server": {"cpu_avg_pct": round(statistics.fmean(cpu), 1) if cpu else None, "cpu_max_pct": round(max(cpu), 1) if cpu else None,
                   "rss_start_mb": round(rss[0], 1) if rss else None, "rss_max_mb": round(max(rss), 1) if rss else None,
                   "rss_end_mb": round(rss[-1], 1) if rss else None},
    }


def print_report(report: dict[str, Any]) -> None:
    print(json.dumps(report["config"]))
    for phase in ("steady", "burst"):
        block = report[phase]
        overall = block["all"]
        print(f"\n{phase}: n={overall['n']} rps={overall['rps']} p50={overall['p50']}ms p95={overall['p95']}ms p99={overall['p99']}ms errors={overall['errors']} in={overall['mb_in']}MB")
        print(f"  {'group':<13}{'n':>7}{'p50':>9}{'p95':>9}{'p99':>9}{'max':>9}{'err':>6}  statuses")
        for group, row in block["groups"].items():
            print(f"  {group:<13}{row['n']:>7}{row['p50']:>9}{row['p95']:>9}{row['p99']:>9}{row['max']:>9}{row['errors']:>6}  {row['statuses']}")
    print(f"\nws: {report['ws']}")
    print(f"server: {report['server']}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base", default="http://127.0.0.1:8075")
    parser.add_argument("--clients", type=int, default=200)
    parser.add_argument("--duration", type=float, default=60.0, help="seconds")
    parser.add_argument("--reveal-at", type=float, default=30.0, help="seconds into the run of the reveal burst (0 = none)")
    parser.add_argument("--burst-window", type=float, default=5.0, help="seconds the burst is counted over for its rate")
    parser.add_argument("--ws", action="store_true", help="browsers and viewers also hold the live /ws stream")
    parser.add_argument("--same-ip", action="store_true", help="every client behind one address (a room behind one NAT)")
    parser.add_argument("--server-pid", type=int, default=None)
    parser.add_argument("--seed", type=int, default=18)
    parser.add_argument("--procs", type=int, default=4, help="client processes (one Python process cannot decode a burst fast enough)")
    parser.add_argument("--json", default="", help="also write the report here")
    args = parser.parse_args()
    if "gameplan-science" in args.base:
        raise SystemExit("refusing to load-test the live site")
    report = run_all(args)
    print_report(report)
    if args.json:
        with open(args.json, "w") as handle:
            json.dump(report, handle, indent=2)


if __name__ == "__main__":
    main()
