"""Admin controls: pause, resume, speed, restart, end, bench, swap-to-starter.

HTTP is optional (`127.0.0.1:8200`). The web admin page (WS5) can POST here.
Functions on `MatchManager` / `MatchRunner` are the source of truth.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

AdminFn = Callable[..., Any]


class AdminAPI:
    """Route table the HTTP server and tests both use."""

    def __init__(self, manager: Any):
        self.manager = manager

    def dispatch(self, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        body = body or {}
        parts = [p for p in path.split("?")[0].split("/") if p]
        if method == "GET" and parts == ["health"]:
            return 200, {"ok": True}
        if method == "GET" and (not parts or parts == ["matches"]):
            return 200, {"matches": self.manager.status()}
        if len(parts) >= 2 and parts[0] == "matches":
            match_id = parts[1]
            runner = self.manager.get(match_id)
            if runner is None:
                return 404, {"error": f"unknown match {match_id}"}
            action = parts[2] if len(parts) > 2 else ""
            if method == "GET" and not action:
                return 200, runner.status()
            if method != "POST":
                return 405, {"error": "POST required"}
            return self._act(runner, action, body)
        return 404, {"error": "not found"}

    def _act(self, runner: Any, action: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        team = body.get("team") or body.get("slug")
        if action == "pause":
            runner.pause()
        elif action == "resume":
            runner.resume()
        elif action in {"speed", "set-speed"}:
            runner.set_speed(float(body["speed"]))
        elif action == "restart":
            runner.restart()
        elif action == "end":
            runner.end_match()
        elif action == "bench":
            if not team:
                return 400, {"error": "team required"}
            runner.bench(str(team), seconds=body.get("seconds"))
        elif action == "unbench":
            if not team:
                return 400, {"error": "team required"}
            runner.unbench(str(team))
        elif action in {"swap-starter", "swap_starter", "starter"}:
            if not team:
                return 400, {"error": "team required"}
            runner.swap_starter(str(team))
        elif action == "reload":
            if not team:
                return 400, {"error": "team required"}
            runner.request_reload(str(team), sha=body.get("sha"))
        else:
            return 404, {"error": f"unknown action {action}"}
        return 200, runner.status()


def start_admin(
    manager: Any, host: str = "127.0.0.1", port: int = 8200
) -> tuple[AdminAPI, ThreadingHTTPServer, threading.Thread]:
    api = AdminAPI(manager)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _read_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                parsed = urlparse(self.path)
                query = parse_qs(parsed.query)
                return {k: v[0] for k, v in query.items() if v}
            raw = self.rfile.read(length)
            if not raw:
                return {}
            try:
                return json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError:
                return {}

        def _send(self, code: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            code, payload = api.dispatch("GET", urlparse(self.path).path, {})
            self._send(code, payload)

        def do_POST(self) -> None:  # noqa: N802
            code, payload = api.dispatch("POST", urlparse(self.path).path, self._read_body())
            self._send(code, payload)

    server = ThreadingHTTPServer((host, port), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return api, server, thread
