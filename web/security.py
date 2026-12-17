"""Public-edge hardening for the web app: key extraction, per-key rate limits,
request size caps and security headers.

The token bucket is pure (frozen state in, frozen state out); `RateLimiter` only
holds the dict of buckets and a lock. Buckets are keyed by the *role and slug*
of a valid key (never the raw key), or by client IP for missing/unknown keys.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs

from fastapi import Request

from web.config import Settings
from web.keys import key_from, lookup

Scope = dict[str, Any]
Receive = Callable[[], Any]
Send = Callable[[dict[str, Any]], Any]

# ---- keys -----------------------------------------------------------------


def request_key(request: Request) -> str:
    """FastAPI dependency: `X-Team-Key`, then `Authorization: Bearer`, then `?key=`."""
    return key_from(request.headers, request.query_params)


def scope_key(scope: Scope) -> str:
    headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers") or ()}
    qs = parse_qs((scope.get("query_string") or b"").decode("latin-1"))
    return key_from(headers, {k: v[0] for k, v in qs.items() if v})


def client_ip(scope: Scope) -> str:
    """Peer address; behind cloudflared (loopback peer) use `CF-Connecting-IP`."""
    peer = (scope.get("client") or ("", 0))[0] or "?"
    if peer in ("127.0.0.1", "::1", "localhost", "testclient"):
        for k, v in scope.get("headers") or ():
            if k.lower() == b"cf-connecting-ip":
                return v.decode("latin-1").strip()[:64] or peer
    return peer


# ---- token bucket (pure) -------------------------------------------------


@dataclass(frozen=True)
class Bucket:
    tokens: float
    at: float


@dataclass(frozen=True)
class Limit:
    """`rate` tokens per second, up to `burst` saved."""

    rate: float
    burst: float


@dataclass(frozen=True)
class Decision:
    allowed: bool
    bucket: Bucket
    retry_after: float


def take(bucket: Bucket | None, now: float, limit: Limit, cost: float = 1.0) -> Decision:
    if bucket is None:
        bucket = Bucket(limit.burst, now)
    tokens = min(limit.burst, bucket.tokens + max(0.0, now - bucket.at) * limit.rate)
    if tokens >= cost:
        return Decision(True, Bucket(tokens - cost, now), 0.0)
    need = cost - tokens
    wait = need / limit.rate if limit.rate > 0 else 60.0
    return Decision(False, Bucket(tokens, now), wait)


# ---- route classes --------------------------------------------------------

# (class, prefix). First match wins; order specific → general.
ROUTE_CLASSES: tuple[tuple[str, str], ...] = (
    ("admin", "/api/admin/"),
    ("admin", "/api/tournament/admin"),
    ("orders", "/api/orders"),
    ("state", "/api/state"),
    ("state", "/api/logs"),
    ("state", "/api/whoami"),
    ("errors", "/api/errors"),
    ("errors", "/api/rejects"),
    ("data", "/api/data/"),
    ("history", "/api/history"),
    ("history", "/api/tournament"),
    ("history", "/api/submissions"),
    ("bot", "/api/bot"),
    ("public", "/bot/"),
    ("qr", "/api/qr"),
    ("ws", "/ws"),
)

# Generous enough for a page plus a 2 Hz sidecar; tight enough to stop a loop gone wrong.
DEFAULT_LIMITS: Mapping[str, Limit] = {
    "state": Limit(rate=5.0, burst=20.0),
    "orders": Limit(rate=5.0, burst=20.0),
    "errors": Limit(rate=2.0, burst=10.0),
    # Above the 30 queries/min SQL limit in web/data.py, which stays authoritative.
    "data": Limit(rate=1.0, burst=40.0),
    "history": Limit(rate=2.0, burst=30.0),
    "ws": Limit(rate=0.5, burst=10.0),
    "admin": Limit(rate=5.0, burst=40.0),
    "qr": Limit(rate=2.0, burst=40.0),
    # GET /api/bot and /api/bot/source: the team page polls every 15 s; agents check after each upload.
    "bot": Limit(rate=1.0, burst=20.0),
    # Public participant files (/bot/AGENTS.md, starter, submit.py), always per client IP. A whole
    # workshop room can share one IP, so the burst covers every team fetching both files at once.
    "public": Limit(rate=5.0, burst=120.0),
    # Missing or wrong key on any limited route, per client IP.
    "anon": Limit(rate=2.0, burst=20.0),
}


def route_class(path: str) -> str | None:
    for name, prefix in ROUTE_CLASSES:
        if prefix.endswith("/"):
            if path.startswith(prefix):
                return name
        elif path == prefix or path.startswith(prefix + "/"):
            return name
    return None


def _limits_from_env() -> dict[str, Limit]:
    out = dict(DEFAULT_LIMITS)
    scale = os.environ.get("ARENA_RATE_SCALE", "").strip()
    if scale:
        f = float(scale)
        out = {k: Limit(v.rate * f, max(1.0, v.burst * f)) for k, v in out.items()}
    return out


@dataclass
class RateLimiter:
    limits: Mapping[str, Limit] = field(default_factory=_limits_from_env)
    enabled: bool = field(default_factory=lambda: os.environ.get("ARENA_RATE_LIMITS", "on").strip().lower() not in ("off", "0", "false", "no"))
    clock: Callable[[], float] = time.monotonic
    buckets: dict[tuple[str, str], Bucket] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)
    max_buckets: int = 10_000

    def check(self, cls: str, who: str) -> Decision:
        if not self.enabled or cls not in self.limits:
            return Decision(True, Bucket(0, 0), 0.0)
        now = self.clock()
        with self.lock:
            if len(self.buckets) > self.max_buckets:
                self.buckets.clear()
            d = take(self.buckets.get((cls, who)), now, self.limits[cls])
            self.buckets[(cls, who)] = d.bucket
        return d

    def reset(self) -> None:
        with self.lock:
            self.buckets.clear()


# ---- body caps -------------------------------------------------------------

DEFAULT_BODY_CAP = 64 * 1024
ORDERS_BODY_CAP = 256 * 1024


def body_cap(path: str, settings: Settings) -> int:
    if path == "/api/submit":
        return settings.submit_policy.max_zip_bytes + 64 * 1024
    if path == "/api/orders":
        return ORDERS_BODY_CAP
    return DEFAULT_BODY_CAP


# ---- headers ---------------------------------------------------------------

CSP = "; ".join(
    (
        "default-src 'self'",
        # Templates still carry a few inline <script>/<style> blocks and handlers.
        "script-src 'self' 'unsafe-inline'",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: blob:",
        "connect-src 'self' ws: wss:",
        "font-src 'self' data:",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    )
)

SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"x-frame-options", b"DENY"),
    (b"content-security-policy", CSP.encode()),
    (b"cross-origin-opener-policy", b"same-origin"),
    (b"cross-origin-resource-policy", b"same-origin"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=(), payment=()"),
)

# Pages and APIs whose responses are per-key: never cache (Cloudflare or browser).
_NO_STORE_PREFIXES = ("/api/", "/t/", "/spectator/", "/admin/", "/history/", "/data/", "/enter", "/ws")


def _json(status: int, payload: dict[str, Any], extra: tuple[tuple[bytes, bytes], ...] = ()) -> tuple[dict, dict]:
    body = json.dumps(payload).encode()
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()), *extra]
    return {"type": "http.response.start", "status": status, "headers": headers}, {"type": "http.response.body", "body": body}


class EdgeGuard:
    """ASGI middleware: rate limits, body caps, security headers, no-store.

    Sits outside the routers, so it sees every route (included routers and the
    WebSocket) without each handler opting in.
    """

    def __init__(self, app: Any, settings: Settings, limiter: RateLimiter) -> None:
        self.app = app
        self.settings = settings
        self.limiter = limiter

    def who(self, scope: Scope) -> str:
        rec = lookup(self.settings, scope_key(scope))
        if rec is None:
            return ""
        return f"{rec.role}:{rec.slug}"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        kind = scope.get("type")
        if kind not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        path = scope.get("path") or ""
        cls = route_class(path)
        if cls == "public":
            decision = self.limiter.check(cls, f"ip:{client_ip(scope)}")
        elif cls is not None:
            who = self.who(scope)
            decision = self.limiter.check(cls if who else "anon", who or f"ip:{client_ip(scope)}")
        if cls is not None:
            if not decision.allowed:
                retry = str(max(1, int(decision.retry_after + 0.999)))
                if kind == "websocket":
                    # Deny the handshake; Starlette turns this into HTTP 403. Browsers back off.
                    await send({"type": "websocket.close", "code": 1013, "reason": "rate limited"})
                    return
                start, body = _json(429, {"error": f"rate limit: try again in {retry}s", "retry_after": int(retry)}, ((b"retry-after", retry.encode()),))
                start["headers"].extend(SECURITY_HEADERS)
                await send(start)
                await send(body)
                return
        if kind == "websocket":
            await self.app(scope, receive, send)
            return

        cap = body_cap(path, self.settings)
        declared = None
        for k, v in scope.get("headers") or ():
            if k.lower() == b"content-length":
                try:
                    declared = int(v)
                except ValueError:
                    declared = None
        # /api/submit records oversize uploads itself (team feed); others are refused here.
        if declared is not None and declared > cap and path != "/api/submit":
            await self._too_large(send, cap)
            return

        no_store = path.startswith(_NO_STORE_PREFIXES)
        started = False
        seen = 0

        async def capped_receive() -> dict[str, Any]:
            nonlocal seen
            msg = await receive()
            if msg.get("type") == "http.request":
                seen += len(msg.get("body") or b"")
                if seen > cap and path != "/api/submit":
                    raise _BodyTooLarge()
            return msg

        async def send_with_headers(msg: dict[str, Any]) -> None:
            nonlocal started
            if msg.get("type") == "http.response.start":
                started = True
                headers = list(msg.get("headers") or [])
                present = {k.lower() for k, _ in headers}
                headers.extend(h for h in SECURITY_HEADERS if h[0] not in present)
                if no_store and b"cache-control" not in present:
                    headers.append((b"cache-control", b"no-store"))
                msg = {**msg, "headers": headers}
            await send(msg)

        try:
            await self.app(scope, capped_receive, send_with_headers)
        except _BodyTooLarge:
            if not started:
                await self._too_large(send, cap)

    async def _too_large(self, send: Send, cap: int) -> None:
        start, body = _json(413, {"error": f"request body too large (cap {cap} bytes)"})
        start["headers"].extend(SECURITY_HEADERS)
        await send(start)
        await send(body)


class _BodyTooLarge(Exception):
    pass
