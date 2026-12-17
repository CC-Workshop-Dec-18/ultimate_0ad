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
        self.send_lock = threading.Lock()

    def publish(self, snap: dict[str, Any]) -> None:
        with self._lock:
            self.latest = snap
            clients = list(self._ws_clients)
        dead = []
        payload = json.dumps({"type": "snap", **snap}, separators=(",", ":"))
        for sock in clients:
            try:
                with self.send_lock:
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

    def drop_ws(self, sock: Any) -> None:
        with self._lock:
            self._ws_clients = [s for s in self._ws_clients if s is not sock]

    def add_ws(self, sock: Any) -> None:
        snap = self.connect_snapshot()
        with self._lock:
            self._ws_clients.append(sock)
        if snap is not None:
            try:
                with self.send_lock:
                    _ws_send(sock, json.dumps({"type": "snap", **snap}))
            except OSError:
                pass


def _ws_accept(key: str) -> str:
    digest = hashlib.sha1((key + GUID).encode("ascii")).digest()
    return b64encode(digest).decode("ascii")


def _recv_exact(sock: Any, size: int) -> bytes:
    buffer = b""
    while len(buffer) < size:
        chunk = sock.recv(size - len(buffer))
        if not chunk:
            raise ConnectionError("closed")
        buffer += chunk
    return buffer


def _ws_serve(sock: Any, hub: "SnapshotHub") -> None:
    """Hold the upgraded socket open: answer pings, stop on close frame or EOF.

    Returning from the handler closes the socket, so this must block for the life of the client.
    """
    sock.settimeout(None)
    try:
        while True:
            b0, b1 = _recv_exact(sock, 2)
            opcode, payload_length = b0 & 0x0F, b1 & 0x7F
            if payload_length == 126:
                payload_length = int.from_bytes(_recv_exact(sock, 2), "big")
            elif payload_length == 127:
                payload_length = int.from_bytes(_recv_exact(sock, 8), "big")
            mask = _recv_exact(sock, 4) if b1 & 0x80 else b""
            data = _recv_exact(sock, payload_length) if payload_length else b""
            if mask:
                data = bytes(c ^ mask[i % 4] for i, c in enumerate(data))
            if opcode == 0x8:
                with hub.send_lock:
                    sock.sendall(bytes([0x88, len(data[:125])]) + data[:125])
                return
            if opcode == 0x9:
                with hub.send_lock:
                    sock.sendall(bytes([0x8A, len(data[:125])]) + data[:125])
    except (OSError, ConnectionError, ValueError):
        return


def _ws_send(sock: Any, text: str) -> None:
    data = text.encode("utf-8")
    payload_length = len(data)
    if payload_length < 126:
        header = bytes([0x81, payload_length])
    elif payload_length < 65536:
        header = bytes([0x81, 126]) + payload_length.to_bytes(2, "big")
    else:
        header = bytes([0x81, 127]) + payload_length.to_bytes(8, "big")
    sock.sendall(header + data)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"  # websockets>=14 rejects an HTTP/1.0 101 upgrade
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
                try:
                    _ws_serve(self.connection, self.hub)
                finally:
                    self.hub.drop_ws(self.connection)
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
