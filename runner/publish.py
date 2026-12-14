"""Publish snapshots locally for the web worker (SPEC §3).

Default: HTTP JSON on `127.0.0.1:8100` (`GET /snap`) plus a minimal
WebSocket that pushes `{"type":"snap", ...}` text frames. WS5 owns the
public site; this socket stays on localhost.
"""

from __future__ import annotations

import hashlib
import json
import threading
from base64 import b64encode
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable


GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class SnapshotHub:
    def __init__(self) -> None:
        self.latest: dict[str, Any] | None = None
        # Late joiners need full resource nodes, not the last delta.
        self.full_provider: Callable[[], dict[str, Any] | None] | None = None
        self._lock = threading.Lock()
        self._ws_clients: list[Any] = []

    def publish(self, snap: dict[str, Any]) -> None:
        with self._lock:
            self.latest = snap
            clients = list(self._ws_clients)
        dead = []
        payload = json.dumps({"type": "snap", **snap}, separators=(",", ":"))
        for sock in clients:
            try:
                _ws_send(sock, payload)
            except OSError:
                dead.append(sock)
        if dead:
            with self._lock:
                self._ws_clients = [s for s in self._ws_clients if s not in dead]
                for sock in dead:
                    try:
                        sock.close()
                    except OSError:
                        pass

    def connect_snapshot(self) -> dict[str, Any] | None:
        provider = self.full_provider
        if provider is not None:
            full = provider()
            if full is not None:
                return full
        return self.latest

    def add_ws(self, sock: Any) -> None:
        snap = self.connect_snapshot()
        with self._lock:
            self._ws_clients.append(sock)
        if snap is not None:
            try:
                _ws_send(sock, json.dumps({"type": "snap", **snap}))
            except OSError:
                pass


def _ws_accept(key: str) -> str:
    digest = hashlib.sha1((key + GUID).encode("ascii")).digest()
    return b64encode(digest).decode("ascii")


def _ws_send(sock: Any, text: str) -> None:
    data = text.encode("utf-8")
    n = len(data)
    if n < 126:
        header = bytes([0x81, n])
    elif n < 65536:
        header = bytes([0x81, 126]) + n.to_bytes(2, "big")
    else:
        header = bytes([0x81, 127]) + n.to_bytes(8, "big")
    sock.sendall(header + data)


class _Handler(BaseHTTPRequestHandler):
    hub: SnapshotHub

    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def do_GET(self) -> None:  # noqa: N802
        if self.path.split("?")[0] in {"/snap", "/snapshot", "/"}:
            body = json.dumps(self.hub.connect_snapshot() or {}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.split("?")[0] == "/health":
            body = b'{"ok":true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_error(404)

    def do_GET_upgrade(self) -> None:
        return

    def handle_one_request(self) -> None:
        try:
            self.raw_requestline = self.rfile.readline(65537)
            if not self.raw_requestline:
                self.close_connection = True
                return
            if not self.parse_request():
                return
            upgrade = (self.headers.get("Upgrade") or "").lower()
            if upgrade == "websocket":
                key = self.headers.get("Sec-WebSocket-Key")
                if not key:
                    self.send_error(400)
                    return
                accept = _ws_accept(key)
                self.send_response(101, "Switching Protocols")
                self.send_header("Upgrade", "websocket")
                self.send_header("Connection", "Upgrade")
                self.send_header("Sec-WebSocket-Accept", accept)
                self.end_headers()
                self.hub.add_ws(self.connection)
                self.close_connection = True
                return
            method = "do_" + self.command
            if not hasattr(self, method):
                self.send_error(501)
                return
            getattr(self, method)()
        except TimeoutError:
            self.close_connection = True


def start_publisher(host: str, port: int, hub: SnapshotHub | None = None) -> tuple[SnapshotHub, ThreadingHTTPServer, threading.Thread]:
    hub = hub or SnapshotHub()

    class Bound(_Handler):
        pass

    Bound.hub = hub
    server = ThreadingHTTPServer((host, port), Bound)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return hub, server, thread
