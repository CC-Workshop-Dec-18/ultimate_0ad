"""Thread-safe holder for `match_ctl.Control` plus the loopback admin HTTP on :8200.

The rules live in `match_ctl`. This file only holds the lock, hands reset requests to
the game thread, and speaks HTTP. Loopback only: the web admin page (admin key) and
`live/ctl.py` are the callers.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

import match_ctl as mc

log = logging.getLogger("arena.live")

ACTIONS = {"start", "next", "restart", "end", "pause", "resume", "speed", "config"}
ALIASES = {"set-speed": "speed", "reset": "restart", "new": "restart"}
PICKUP_WAIT_S = 5.0

EventHook = Callable[[str, str], None]


class LiveController:
    def __init__(self, clock: Callable[[], float] = time.monotonic, on_event: EventHook | None = None):
        self._lock = threading.Lock()
        self._clock = clock
        self._ctl = mc.Control()
        self._pending: int | None = None
        self._picked = threading.Condition(self._lock)
        self._samples: tuple[tuple[float, float], ...] = ()
        self._sim_t: float | None = None
        self._loop_beat = 0.0
        self.on_event = on_event or (lambda kind, text: None)

    def snapshot(self) -> mc.Control:
        with self._lock:
            return self._ctl

    def beat(self) -> None:
        with self._lock:
            self._loop_beat = self._clock()

    def submit(self, cmd: mc.Command, wait_s: float = PICKUP_WAIT_S) -> tuple[mc.Outcome, bool]:
        """Apply an admin command. For a reset, wait until the game thread has taken it.

        Returns (outcome, reached_game). A reset the game thread never picks up is a
        failure the caller must show, not a silent success."""
        with self._lock:
            now = self._clock()
            out = mc.apply_command(self._ctl, cmd, now)
            self._ctl = out.control
            gen = out.control.generation
            if out.effect == "reset":
                self._pending = gen
            if out.effect == "reset" or cmd.kind in ("speed", "pause", "resume"):
                self._samples = ()
            log.info("admin %s %s -> ok=%s %s", cmd.kind, dict(cmd.args), out.ok, out.message)
            if not out.ok:
                return out, False
            if out.effect != "reset":
                return out, True
            if wait_s <= 0:
                return out, True
            deadline = self._clock() + wait_s
            while self._pending == gen:
                left = deadline - self._clock()
                if left <= 0:
                    break
                self._picked.wait(timeout=min(left, 0.2))
            reached = self._pending != gen
        self.on_event("admin", f"{cmd.kind}: {out.message}")
        if not reached:
            msg = "game thread did not pick up the reset (engine loop stuck or not running)"
            with self._lock:
                self._ctl = mc.note_failed(self._ctl, gen, msg, self._clock())
                self._pending = None
            log.error("admin %s failed: %s", cmd.kind, msg)
            self.on_event("engine", msg)
            return mc.Outcome(self._ctl, None, False, msg), False
        return out, True

    def take_reset(self) -> mc.Control | None:
        """Game thread: the control to reset into, or None."""
        with self._lock:
            if self._pending is None:
                return None
            ctl = self._ctl
            if self._pending != ctl.generation:
                self._pending = None
                self._picked.notify_all()
                return None
            self._pending = None
            self._picked.notify_all()
            return ctl

    def has_pending_reset(self) -> bool:
        with self._lock:
            return self._pending is not None

    def tick(self) -> None:
        """Game thread: auto-next after a win."""
        with self._lock:
            out = mc.tick(self._ctl, self._clock())
            if out.effect != "reset":
                return
            self._ctl = out.control
            self._pending = out.control.generation
            self._samples = ()
        log.info("%s", out.message)
        self.on_event("admin", out.message)

    def started(self, generation: int) -> None:
        with self._lock:
            self._ctl = mc.note_started(self._ctl, generation)

    def failed(self, generation: int, error: str) -> None:
        with self._lock:
            self._ctl = mc.note_failed(self._ctl, generation, error, self._clock())
        log.error("match start failed: %s", error)
        self.on_event("engine", f"match start failed: {error}")

    def won(self, winner: str | None) -> None:
        with self._lock:
            self._ctl = mc.note_win(self._ctl, winner, self._clock())

    def progress(self, sim_t: float) -> None:
        with self._lock:
            self._sim_t = sim_t
            self._samples = mc.push_sample(self._samples, self._clock(), sim_t)

    def rate(self) -> float | None:
        with self._lock:
            return mc.measured_rate(self._samples)

    def status(self) -> dict[str, Any]:
        with self._lock:
            now = self._clock()
            out = mc.status_json(self._ctl, now, sim_t=self._sim_t, rate=mc.measured_rate(self._samples))
            out["loop_alive"] = self._ctl.phase == "starting" or (self._loop_beat > 0 and now - self._loop_beat < 5.0)
            return out


def normalize_path(path: str) -> list[str]:
    parts = [p for p in path.split("?")[0].split("/") if p]
    if len(parts) >= 2 and parts[0] == "matches":
        parts = parts[2:]
    return parts


def dispatch(
    ctl: LiveController, method: str, path: str, body: dict[str, Any] | None = None, wait_s: float = PICKUP_WAIT_S
) -> tuple[int, dict[str, Any]]:
    body = body or {}
    parts = normalize_path(path)
    if method == "GET" and parts in ([], ["status"], ["health"]):
        return 200, {"ok": True, **ctl.status()}
    if method != "POST":
        return 405, {"ok": False, "error": "POST required"}
    if len(parts) != 1:
        return 404, {"ok": False, "error": "not found"}
    action = ALIASES.get(parts[0], parts[0])
    if action not in ACTIONS:
        return 404, {"ok": False, "error": f"unknown action {parts[0]}"}
    out, reached = ctl.submit(mc.Command(action, body), wait_s)
    payload = {"ok": out.ok, "action": action, "message": out.message, **ctl.status()}
    if not out.ok:
        payload["error"] = out.message
        return (504 if not reached and action in {"start", "next", "restart"} else 409), payload
    return 200, payload


def start_admin(
    ctl: LiveController,
    host: str = "127.0.0.1",
    port: int = 8200,
    *,
    extra: Callable[[str, list[str], dict[str, Any]], tuple[int, dict[str, Any]] | None] | None = None,
    status_extra: Callable[[], dict[str, Any]] | None = None,
) -> ThreadingHTTPServer:
    """Loopback admin. `extra` may claim routes first (runner.service: /orders, /replays);
    `status_extra` adds fields to GET /status."""

    def route(method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        parts = normalize_path(path)
        if extra is not None:
            hit = extra(method, parts, body or {})
            if hit is not None:
                return hit
        code, payload = dispatch(ctl, method, path, body)
        if status_extra is not None and method == "GET" and parts in ([], ["status"], ["health"]):
            payload = {**payload, **status_extra()}
        return code, payload

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                qs = parse_qs(urlparse(self.path).query)
                return {k: v[0] for k, v in qs.items() if v}
            try:
                data = json.loads(self.rfile.read(length).decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError):
                return {}
            return data if isinstance(data, dict) else {}

        def _send(self, code: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            self._send(*route("GET", urlparse(self.path).path))

        def do_POST(self) -> None:  # noqa: N802
            self._send(*route("POST", urlparse(self.path).path, self._body()))

    server = ThreadingHTTPServer((host, port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True, name="live-admin").start()
    log.info("live admin on http://%s:%s", host, port)
    return server
