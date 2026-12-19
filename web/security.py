"""Public-edge hardening for the web app: key extraction, per-key rate limits,
request size caps and security headers.

The token bucket is pure: `next_bucket` takes a frozen `Bucket` and a `BucketLimit`
and returns a frozen `BucketDecision`. `choose_rate_bucket` decides which bucket a
request spends from. `RateLimiter` is the edge: it holds the buckets, a lock and
the clock. Buckets are keyed by the *role and slug* of a valid key (never the raw
key), or by client IP for missing/unknown keys.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urlsplit

from fastapi import Request

from web.config import KeyRecord, Settings
from web.keys import key_from, lookup, viewer_of
from web.prompt_store import MAX_PROMPT_CHARS

Scope = dict[str, Any]
Receive = Callable[[], Any]
Send = Callable[[dict[str, Any]], Any]

# ---- keys -----------------------------------------------------------------


def request_key(request: Request) -> str:
    """FastAPI dependency: `X-Team-Key`, then `Authorization: Bearer`, then `?key=`."""
    return key_from(request.headers, request.query_params)


def request_viewer(request: Request) -> KeyRecord:
    """FastAPI dependency: who a read request is (see `web.keys.viewer_of`); never refuses."""
    settings = request.app.state.settings
    return viewer_of(settings, request_key(request), request.query_params.get("team") or "")


def scope_key(scope: Scope) -> str:
    headers = {name.decode("latin-1").lower(): value.decode("latin-1") for name, value in scope.get("headers") or ()}
    query = parse_qs((scope.get("query_string") or b"").decode("latin-1"))
    return key_from(headers, {name: values[0] for name, values in query.items() if values})


LOOPBACK_PEERS = frozenset({"127.0.0.1", "::1", "localhost", "testclient"})


def client_ip(scope: Scope) -> str:
    """Peer address; behind cloudflared (loopback peer) use `CF-Connecting-IP`."""
    peer_address = (scope.get("client") or ("", 0))[0] or "?"
    if peer_address in LOOPBACK_PEERS:
        for name, value in scope.get("headers") or ():
            if name.lower() == b"cf-connecting-ip":
                return value.decode("latin-1").strip()[:64] or peer_address
    return peer_address


# ---- token bucket (pure) -------------------------------------------------


@dataclass(frozen=True)
class Bucket:
    tokens: float
    updated_at_s: float


@dataclass(frozen=True)
class BucketLimit:
    """Refill `tokens_per_s`, save at most `burst_tokens`."""

    tokens_per_s: float
    burst_tokens: float


@dataclass(frozen=True)
class BucketDecision:
    is_allowed: bool
    bucket: Bucket
    retry_after_s: float


# With a zero refill rate a refused caller is told to come back in a minute.
NO_REFILL_RETRY_S = 60.0


def next_bucket(previous: Bucket | None, now_s: float, limit: BucketLimit, cost_tokens: float = 1.0) -> BucketDecision:
    """Refill since the last request, then spend `cost_tokens` if there are enough."""
    if previous is None:
        previous = Bucket(limit.burst_tokens, now_s)
    elapsed_s = max(0.0, now_s - previous.updated_at_s)
    tokens = min(limit.burst_tokens, previous.tokens + elapsed_s * limit.tokens_per_s)
    if tokens >= cost_tokens:
        return BucketDecision(True, Bucket(tokens - cost_tokens, now_s), 0.0)
    missing_tokens = cost_tokens - tokens
    retry_after_s = missing_tokens / limit.tokens_per_s if limit.tokens_per_s > 0 else NO_REFILL_RETRY_S
    return BucketDecision(False, Bucket(tokens, now_s), retry_after_s)


def retry_after_header_s(retry_after_s: float) -> int:
    """Whole seconds for `Retry-After`, never 0."""
    return max(1, int(retry_after_s + 0.999))


# ---- route classes --------------------------------------------------------

# (class, prefix). First match wins; order specific → general.
ROUTE_CLASSES: tuple[tuple[str, str], ...] = (
    ("admin", "/api/admin/"),
    ("admin", "/api/tournament/admin"),
    ("admin", "/api/report/"),
    ("orders", "/api/orders"),
    ("state", "/api/state"),
    ("state", "/api/logs"),
    ("state", "/api/whoami"),
    ("state", "/api/team"),
    ("history", "/api/scrimmages"),
    ("join", "/api/join"),
    ("spectate", "/api/public/"),
    ("errors", "/api/errors"),
    ("errors", "/api/rejects"),
    ("data", "/api/data/"),
    ("history", "/api/history"),
    ("history", "/api/tournament"),
    ("history", "/api/rounds"),
    ("history", "/api/submissions"),
    ("bot", "/api/bot"),
    ("public", "/bot/"),
    ("public", "/docs"),
    ("public", "/redoc"),
    ("public", "/openapi.json"),
    ("qr", "/api/qr"),
    ("replay", "/api/replays"),
    ("ws", "/ws"),
)

# Route classes whose bucket is always per client IP, whatever key is sent.
PER_IP_CLASSES = frozenset({"public", "join", "spectate", "replay"})
# Bucket for a missing or unknown key on a limited route (per client IP). With no team secrets this
# is every participant's page, and a whole room can share one address.
ANONYMOUS_CLASS = "anon"
# The only secret left is the admin key. A request to an admin path that presents a key no one has
# counts here, per client IP: 10 wrong keys in a minute, then the address is refused for 5 minutes.
# A right key is never slowed by this. Wrong keys elsewhere are just read as the public view.
WRONG_KEY_TRIES = 10
WRONG_KEY_WINDOW_S = 60.0
WRONG_KEY_BACKOFF_S = 300.0
ADMIN_PATH_PREFIXES = ("/admin/", "/api/admin/", "/api/tournament/admin", "/api/qr", "/api/report/")
KEY_PAGE_PREFIXES = ("admin",)

# Generous enough for a page plus a 2 Hz sidecar; tight enough to stop a loop gone wrong.
DEFAULT_LIMITS: Mapping[str, BucketLimit] = {
    "state": BucketLimit(tokens_per_s=5.0, burst_tokens=20.0),
    "orders": BucketLimit(tokens_per_s=5.0, burst_tokens=20.0),
    "errors": BucketLimit(tokens_per_s=2.0, burst_tokens=10.0),
    # Above the 30 queries/min SQL limit in web/data.py, which stays authoritative.
    "data": BucketLimit(tokens_per_s=1.0, burst_tokens=40.0),
    "history": BucketLimit(tokens_per_s=2.0, burst_tokens=30.0),
    "ws": BucketLimit(tokens_per_s=0.5, burst_tokens=10.0),
    "admin": BucketLimit(tokens_per_s=5.0, burst_tokens=40.0),
    "qr": BucketLimit(tokens_per_s=2.0, burst_tokens=40.0),
    # GET /api/bot and /api/bot/source: the team page polls every 15 s; agents check after each upload.
    "bot": BucketLimit(tokens_per_s=1.0, burst_tokens=20.0),
    # Public participant files (/bot/AGENTS.md, starter, submit.py), always per client IP. A whole
    # workshop room can share one IP, so the burst covers every team fetching both files at once.
    "public": BucketLimit(tokens_per_s=5.0, burst_tokens=120.0),
    # /join, per client IP: a room of ~40 people behind one address polls GET /api/join every 5 s
    # while they pick a team (POST /api/join has its own tighter bucket in web/routes_teams.py).
    "join": BucketLimit(tokens_per_s=30.0, burst_tokens=400.0),
    # /api/public/ (the /standings and /spectate pages), per client IP: a room on one address polls every 5 s.
    "spectate": BucketLimit(tokens_per_s=60.0, burst_tokens=800.0),
    # No key (every team page, /live, history, data), per client IP: ~40 people behind one address.
    # Load test (tools/loadtest.py --same-ip, Dec 17): 120 clients on one address make ~110 requests a second
    # and ~700 at once after a reveal; at 20/s with 300 saved, a third were refused. The public reads are now
    # answered from the shared cache (web/response_cache.py), so a whole room costs little.
    ANONYMOUS_CLASS: BucketLimit(tokens_per_s=200.0, burst_tokens=1500.0),
    # Replay zips (up to 64 MB each, built on request), per client IP whatever key is sent.
    # Zips are built once and kept in memory (web/replays.py), so a room may fetch the round's replay at once.
    "replay": BucketLimit(tokens_per_s=0.5, burst_tokens=60.0),
}


def route_class(path: str, route_classes: tuple[tuple[str, str], ...] = ROUTE_CLASSES) -> str | None:
    """The limit class for a path (first matching prefix), or None if unlimited."""
    for class_name, prefix in route_classes:
        if prefix.endswith("/"):
            if path.startswith(prefix):
                return class_name
        elif path == prefix or path.startswith(prefix + "/"):
            return class_name
    return None


def path_key(path: str, prefixes: tuple[str, ...] = KEY_PAGE_PREFIXES) -> str:
    """The key in a page path like /t/<key>/rounds ('' when the path carries none)."""
    parts = [part for part in path.split("/") if part]
    return parts[1] if len(parts) >= 2 and parts[0] in prefixes else ""


def presented_keys(scope: Scope) -> tuple[str, ...]:
    """Every key a request presents: header / bearer / ?key=, and one in the page path."""
    return tuple(key for key in (scope_key(scope), path_key(str(scope.get("path") or ""))) if key)


WRONG_KEY_MESSAGE = ("too many wrong admin keys from your address (10 a minute, then a 5-minute wait): "
                     "try again in {seconds}s")


def is_admin_path(path: str, prefixes: tuple[str, ...] = ADMIN_PATH_PREFIXES) -> bool:
    return any(path.startswith(prefix) for prefix in prefixes)


def choose_rate_bucket(limit_class: str, key_record: KeyRecord | None, client_address: str) -> tuple[str, str]:
    """`(class, bucket id)` to spend from: per role:slug for a valid key, else per client IP."""
    if limit_class in PER_IP_CLASSES:
        return limit_class, f"ip:{client_address}"
    if key_record is None:
        return ANONYMOUS_CLASS, f"ip:{client_address}"
    return limit_class, f"{key_record.role}:{key_record.slug}"


@dataclass(frozen=True)
class RatePolicy:
    limits: Mapping[str, BucketLimit] = field(default_factory=lambda: dict(DEFAULT_LIMITS))
    is_enabled: bool = True
    # Above this many live buckets, forget them all (bounds memory under a key-guessing flood).
    max_buckets: int = 10_000


RATE_LIMITS_OFF_VALUES = frozenset({"off", "0", "false", "no"})


def rate_policy_from_env(environ: Mapping[str, str]) -> RatePolicy:
    """`ARENA_RATE_LIMITS=off` disables; `ARENA_RATE_SCALE=<factor>` scales every limit."""
    limits = dict(DEFAULT_LIMITS)
    scale_text = environ.get("ARENA_RATE_SCALE", "").strip()
    if scale_text:
        scale = float(scale_text)
        limits = {
            name: BucketLimit(limit.tokens_per_s * scale, max(1.0, limit.burst_tokens * scale))
            for name, limit in limits.items()
        }
    is_enabled = environ.get("ARENA_RATE_LIMITS", "on").strip().lower() not in RATE_LIMITS_OFF_VALUES
    return RatePolicy(limits=limits, is_enabled=is_enabled)


ALWAYS_ALLOWED = BucketDecision(True, Bucket(0.0, 0.0), 0.0)


@dataclass(frozen=True)
class WrongKeyRecord:
    """One address's wrong keys: when it tried (within the window) and until when it is refused."""

    tries: tuple[float, ...] = ()
    blocked_until_s: float = 0.0


def next_wrong_key(record: WrongKeyRecord | None, now_s: float, tries_allowed: int = WRONG_KEY_TRIES,
                   window_s: float = WRONG_KEY_WINDOW_S, backoff_s: float = WRONG_KEY_BACKOFF_S) -> tuple[WrongKeyRecord, BucketDecision]:
    """Count one wrong key. `tries_allowed` in `window_s` are answered (403); the next one starts a
    `backoff_s` block in which every wrong key is refused (429) without extending it. Pure."""
    record = record or WrongKeyRecord()
    if now_s < record.blocked_until_s:
        return record, BucketDecision(False, Bucket(0.0, now_s), record.blocked_until_s - now_s)
    tries = tuple(t for t in record.tries if now_s - t < window_s) + (now_s,)
    if len(tries) > tries_allowed:
        return WrongKeyRecord((), now_s + backoff_s), BucketDecision(False, Bucket(0.0, now_s), backoff_s)
    return WrongKeyRecord(tries, 0.0), BucketDecision(True, Bucket(float(tries_allowed - len(tries)), now_s), 0.0)


@dataclass
class RateLimiter:
    """Edge state for `next_bucket`: the buckets, a lock and an injectable clock."""

    policy: RatePolicy = field(default_factory=lambda: rate_policy_from_env(os.environ))
    clock: Callable[[], float] = time.monotonic
    buckets: dict[tuple[str, str], Bucket] = field(default_factory=dict)
    wrong_keys: dict[str, WrongKeyRecord] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def check_wrong_key(self, address: str) -> BucketDecision:
        """One wrong key from `address` (see `next_wrong_key`)."""
        if not self.policy.is_enabled:
            return ALWAYS_ALLOWED
        now_s = self.clock()
        with self.lock:
            if len(self.wrong_keys) > self.policy.max_buckets:
                self.wrong_keys.clear()
            record, decision = next_wrong_key(self.wrong_keys.get(address), now_s)
            self.wrong_keys[address] = record
        return decision

    def check(self, limit_class: str, bucket_id: str) -> BucketDecision:
        limit = self.policy.limits.get(limit_class)
        if not self.policy.is_enabled or limit is None:
            return ALWAYS_ALLOWED
        now_s = self.clock()
        with self.lock:
            if len(self.buckets) > self.policy.max_buckets:
                self.buckets.clear()
            decision = next_bucket(self.buckets.get((limit_class, bucket_id)), now_s, limit)
            self.buckets[(limit_class, bucket_id)] = decision.bucket
        return decision

    def reset(self) -> None:
        with self.lock:
            self.buckets.clear()
            self.wrong_keys.clear()


# ---- body caps -------------------------------------------------------------

DEFAULT_MAX_BODY_BYTES = 64 * 1024
ORDERS_MAX_BODY_BYTES = 256 * 1024
# Multipart framing around the zip itself.
SUBMIT_FORM_OVERHEAD_BYTES = 64 * 1024
# /api/submit records oversize uploads itself (team feed), so the edge never cuts it off.
SELF_CAPPED_PATHS = frozenset({"/api/submit"})
# POST /api/report: a 3 MB screenshot plus the text fields (web/bug_reports.py ReportPolicy).
REPORT_MAX_BODY_BYTES = 3 * 1024 * 1024 + 64 * 1024
# POST /api/prompt: a prompt at the cap (web/prompt_store.py MAX_PROMPT_CHARS, up to 4 UTF-8 bytes a character,
# 6 if escaped as \uXXXX in JSON) plus the name and team fields.
PROMPT_MAX_BODY_BYTES = MAX_PROMPT_CHARS * 6 + 16 * 1024


def max_body_bytes(path: str, max_zip_bytes: int) -> int:
    if path == "/api/submit":
        return max_zip_bytes + SUBMIT_FORM_OVERHEAD_BYTES
    if path == "/api/orders":
        return ORDERS_MAX_BODY_BYTES
    if path == "/api/report":
        return REPORT_MAX_BODY_BYTES
    if path == "/api/prompt":
        return PROMPT_MAX_BODY_BYTES
    return DEFAULT_MAX_BODY_BYTES


def declared_body_bytes(headers: Any) -> int | None:
    for name, value in headers or ():
        if name.lower() == b"content-length":
            try:
                return int(value)
            except ValueError:
                return None
    return None


# ---- headers ---------------------------------------------------------------

# Cloudflare Web Analytics injects its beacon on the public site: allow its script and where it reports.
ANALYTICS_SCRIPT_ORIGIN = "https://static.cloudflareinsights.com"
ANALYTICS_REPORT_ORIGIN = "https://cloudflareinsights.com"

CSP = "; ".join(
    (
        "default-src 'self'",
        # Templates still carry a few inline <script>/<style> blocks and handlers.
        f"script-src 'self' 'unsafe-inline' {ANALYTICS_SCRIPT_ORIGIN}",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: blob:",
        f"connect-src 'self' ws: wss: {ANALYTICS_REPORT_ORIGIN}",
        "font-src 'self' data:",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        # Our own pages may frame each other (/spectate shows /rounds/<n>); no other site may.
        "frame-ancestors 'self'",
    )
)

SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"x-frame-options", b"SAMEORIGIN"),
    (b"content-security-policy", CSP.encode()),
    (b"cross-origin-opener-policy", b"same-origin"),
    (b"cross-origin-resource-policy", b"same-origin"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=(), payment=()"),
)

# Pages and APIs whose responses are per-key: never cache (Cloudflare or browser).
# Live pages and APIs: never cache (Cloudflare or browser), or a team page shows a stale match.
_NO_STORE_PREFIXES = ("/api/", "/t/", "/team/", "/live", "/spectator/", "/admin/", "/history/", "/data/", "/enter", "/ws")


def _json(status: int, payload: dict[str, Any], extra: tuple[tuple[bytes, bytes], ...] = ()) -> tuple[dict, dict]:
    body = json.dumps(payload).encode()
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()), *extra]
    return {"type": "http.response.start", "status": status, "headers": headers}, {"type": "http.response.body", "body": body}


# ---- cross-site writes (CSRF) ------------------------------------------------------

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
CROSS_SITE_ERROR = "cross-site request refused: send it from this site's own pages, or from a script without an Origin header"


def cross_site_write_refusal(method: str, headers: Mapping[str, str]) -> str | None:
    """Why a state-changing request must be refused as cross-site, or None to let it through.

    Browsers mark a request from another site's page with `Sec-Fetch-Site: cross-site` and an
    `Origin` that differs from `Host`; a form or `text/plain` fetch from such a page can POST
    to /api/join (keyless) or to any route with `?key=`. Scripts and agents (curl, Python) send
    neither header, so they are unaffected. `headers` keys are lower-case.
    """
    if method.upper() in SAFE_METHODS:
        return None
    if headers.get("sec-fetch-site", "").lower() == "cross-site":
        return CROSS_SITE_ERROR
    origin = headers.get("origin")
    if origin is None:
        return None
    origin_host = urlsplit(origin).netloc.lower() if origin.lower() != "null" else ""
    # The tunnel keeps the public Host; X-Forwarded-Host covers a proxy that rewrites it.
    own_hosts = {headers.get("host", "").lower(), headers.get("x-forwarded-host", "").split(",")[0].strip().lower()} - {""}
    if origin_host not in own_hosts:
        return CROSS_SITE_ERROR
    return None


def is_html(headers: list[tuple[bytes, bytes]]) -> bool:
    """Pure: the answer is an HTML page (assets keep their own ?v= caching)."""
    return any(name.lower() == b"content-type" and value.lower().startswith(b"text/html") for name, value in headers)


class EdgeGuard:
    """ASGI middleware: rate limits, body caps, security headers, no-store.

    Sits outside the routers, so it sees every route (included routers and the
    WebSocket) without each handler opting in.
    """

    def __init__(self, app: Any, settings: Settings, limiter: RateLimiter) -> None:
        self.app = app
        self.settings = settings
        self.limiter = limiter

    def wrong_key_decision(self, scope: Scope) -> BucketDecision:
        """Spend from the per-IP wrong-key bucket when an admin path is sent a key no one has."""
        if not is_admin_path(str(scope.get("path") or "")):
            return ALWAYS_ALLOWED
        if not any(lookup(self.settings, key) is None for key in presented_keys(scope)):
            return ALWAYS_ALLOWED
        return self.limiter.check_wrong_key(client_ip(scope))

    def rate_decision(self, scope: Scope, path: str) -> BucketDecision:
        limit_class = route_class(path)
        if limit_class is None:
            return ALWAYS_ALLOWED
        key_record = None if limit_class in PER_IP_CLASSES else lookup(self.settings, scope_key(scope))
        bucket_class, bucket_id = choose_rate_bucket(limit_class, key_record, client_ip(scope))
        return self.limiter.check(bucket_class, bucket_id)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        scope_type = scope.get("type")
        if scope_type not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        path = scope.get("path") or ""
        wrong_key = self.wrong_key_decision(scope)
        decision = wrong_key if not wrong_key.is_allowed else self.rate_decision(scope, path)
        if not decision.is_allowed:
            retry_after_s = retry_after_header_s(decision.retry_after_s)
            if scope_type == "websocket":
                # Deny the handshake; Starlette turns this into HTTP 403. Browsers back off.
                await send({"type": "websocket.close", "code": 1013, "reason": "rate limited"})
                return
            start, body = _json(
                429,
                {"error": WRONG_KEY_MESSAGE.format(seconds=retry_after_s) if decision is wrong_key else f"rate limit: try again in {retry_after_s}s",
                 "retry_after": retry_after_s},
                ((b"retry-after", str(retry_after_s).encode()),),
            )
            start["headers"].extend(SECURITY_HEADERS)
            await send(start)
            await send(body)
            return
        if scope_type == "websocket":
            await self.app(scope, receive, send)
            return
        request_headers = {name.decode("latin-1").lower(): value.decode("latin-1") for name, value in scope.get("headers") or ()}
        refusal = cross_site_write_refusal(str(scope.get("method") or "GET"), request_headers)
        if refusal is not None:
            start, body = _json(403, {"error": refusal})
            start["headers"].extend(SECURITY_HEADERS)
            await send(start)
            await send(body)
            return

        body_limit_bytes = max_body_bytes(path, self.settings.submit_policy.max_zip_bytes)
        is_capped_here = path not in SELF_CAPPED_PATHS
        declared_bytes = declared_body_bytes(scope.get("headers"))
        if is_capped_here and declared_bytes is not None and declared_bytes > body_limit_bytes:
            await self._too_large(send, body_limit_bytes)
            return

        is_no_store = path.startswith(_NO_STORE_PREFIXES)
        has_started_response = False
        received_bytes = 0

        async def capped_receive() -> dict[str, Any]:
            nonlocal received_bytes
            message = await receive()
            if message.get("type") == "http.request":
                received_bytes += len(message.get("body") or b"")
                if is_capped_here and received_bytes > body_limit_bytes:
                    raise _BodyTooLarge()
            return message

        async def send_with_headers(message: dict[str, Any]) -> None:
            nonlocal has_started_response
            if message.get("type") == "http.response.start":
                has_started_response = True
                headers = list(message.get("headers") or [])
                present = {name.lower() for name, _ in headers}
                headers.extend(header for header in SECURITY_HEADERS if header[0] not in present)
                if is_no_store and b"cache-control" not in present:
                    headers.append((b"cache-control", b"no-store"))
                elif b"cache-control" not in present and is_html(headers):
                    headers.append((b"cache-control", b"no-cache"))  # pages revalidate: a deploy shows at once
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, capped_receive, send_with_headers)
        except _BodyTooLarge:
            if not has_started_response:
                await self._too_large(send, body_limit_bytes)

    async def _too_large(self, send: Send, body_limit_bytes: int) -> None:
        start, body = _json(413, {"error": f"request body too large (cap {body_limit_bytes} bytes)"})
        start["headers"].extend(SECURITY_HEADERS)
        await send(start)
        await send(body)


class _BodyTooLarge(Exception):
    pass
