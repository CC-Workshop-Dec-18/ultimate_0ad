"""Shared response cache for the public read APIs: a burst of identical GETs costs one computation.

Every person and agent polls the same few URLs (`/api/rounds`, `/api/public/tournament`, standings,
a revealed round, history). This ASGI middleware keeps the finished response of each such URL for a
short time, so 200 requests in the same second build it once:

- **Key**: method, path, query string, every credential the request presents (header key, bearer,
  `?key=`, so a keyed answer is never served to someone else) and the tournament's state token
  (id, stage, round, rounds revealed): when a match ends or a round is revealed, every entry is stale.
- **Freshness**: `CacheRule.ttl_s` (2 s live; longer once the tournament is finished). Answers that
  carry a countdown (`review_left_s`) stay correct to within that TTL.
- **Single flight**: while one request builds an entry, the others with the same key wait for it.
- **Only 200 answers** with a complete body of at most `max_entry_bytes` are kept; errors (409 before
  a reveal, 503 with no snapshot) pass through uncached.
- **Cache-Control**: a route that sets its own (an immutable finished round under a URL with the
  tournament id) keeps it; otherwise `public, max-age<=5` for the shared view, `private` for a keyed one.
- **gzip**, made once per entry, for clients that accept it; a strong `ETag`, and `304` on `If-None-Match`.
- **Bounded**: at most `max_entries` entries and `max_total_bytes` of bodies (oldest out first).

Fog: `/api/state`, `/api/logs`, `/api/errors`, `/api/rejects`, `/ws` and every admin path are never
matched by a rule (`tests/test_fog_leaks.py`); the live team view has its own per-snapshot cache
(`Store.view_body`). `Cache-Control` is `public` only for a request with no credentials and no
`?team=`; otherwise `private`.
"""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import re
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qsl

Scope = dict[str, Any]
Receive = Callable[[], Any]
Send = Callable[[dict[str, Any]], Any]

GZIP_MIN_BYTES = 1000
# Browsers and Cloudflare may reuse a public answer at most this long, whatever the server keeps: the server's
# entry is dropped at once when the tournament state changes, a browser's copy is not.
CLIENT_MAX_AGE_S = 5
GZIP_LEVEL = 5
CREDENTIAL_HEADERS = (b"authorization", b"x-team-key")
CREDENTIAL_QUERY = ("key",)
VIEWER_QUERY = ("team",)


@dataclass(frozen=True)
class CacheRule:
    """Paths matching `pattern` (a full match) are cached for `ttl_s` (`finished_ttl_s` once the
    tournament is finished or idle: nothing changes until the admin acts, and that changes the token)."""

    pattern: str
    ttl_s: float = 2.0
    finished_ttl_s: float = 30.0


# Public, read-only, the same for everyone who sends the same URL and credentials. Never live per-team data.
DEFAULT_RULES: tuple[CacheRule, ...] = (
    CacheRule(r"/api/rounds"),
    CacheRule(r"/api/rounds/\d+"),
    CacheRule(r"/api/rounds/\d+/bots"),
    CacheRule(r"/api/rounds/\d+/prompts"),
    CacheRule(r"/api/public/tournament"),
    CacheRule(r"/api/public/rounds/\d+"),
    CacheRule(r"/api/tournament"),
    CacheRule(r"/api/tournament/standings"),
    CacheRule(r"/api/tournaments(/.*)?"),
    CacheRule(r"/api/history/(tournament|season|matches|match/[^/]+|team/[^/]+|briefing)"),
    CacheRule(r"/api/live/series", ttl_s=2.0, finished_ttl_s=10.0),
    CacheRule(r"/api/replays"),
    CacheRule(r"/api/data/schema"),
    CacheRule(r"/openapi\.json", ttl_s=60.0, finished_ttl_s=300.0),
    CacheRule(r"/bot/AGENTS\.md", ttl_s=10.0, finished_ttl_s=60.0),
)

# Never cached here, whatever a rule says (the fogged live view, its logs and rejects, admin, writes).
NEVER_CACHED_PREFIXES = ("/api/state", "/api/logs", "/api/errors", "/api/rejects", "/ws", "/api/admin",
                         "/admin", "/api/tournament/admin", "/api/report", "/api/orders", "/api/submit",
                         "/api/join", "/api/whoami")


@dataclass(frozen=True)
class CachedResponse:
    status: int
    headers: tuple[tuple[bytes, bytes], ...]
    body: bytes
    gzip_body: bytes | None
    etag: bytes
    expires_at_s: float
    # The route's own Cache-Control (e.g. `public, max-age=31536000, immutable` on a finished round whose URL
    # carries the tournament id): sent as is instead of the short default.
    route_cache_control: bytes = b""

    @property
    def size_bytes(self) -> int:
        return len(self.body) + len(self.gzip_body or b"")


def compiled_rules(rules: tuple[CacheRule, ...]) -> tuple[tuple[re.Pattern[str], CacheRule], ...]:
    return tuple((re.compile(rule.pattern), rule) for rule in rules)


def rule_for(path: str, rules: tuple[tuple[re.Pattern[str], CacheRule], ...]) -> CacheRule | None:
    """The rule that caches `path`, or None. Pure."""
    if path.startswith(NEVER_CACHED_PREFIXES):
        return None
    for pattern, rule in rules:
        if pattern.fullmatch(path):
            return rule
    return None


def ttl_of(rule: CacheRule, stage: str) -> float:
    """Seconds an entry stays fresh in this tournament stage. Pure."""
    return rule.finished_ttl_s if stage in ("finished", "idle") else rule.ttl_s


def header_value(headers: Any, name: bytes) -> bytes:
    for key, value in headers or ():
        if key.lower() == name:
            return value
    return b""


def credentials_of(headers: Any, query_string: bytes) -> tuple[str, ...]:
    """Everything a request presents that could change who it is answered as. Pure."""
    presented = [name.decode() + "=" + header_value(headers, name).decode("latin-1") for name in CREDENTIAL_HEADERS if header_value(headers, name)]
    query = parse_qsl(query_string.decode("latin-1"), keep_blank_values=True)
    presented.extend(f"?{name}={value}" for name, value in query if name in CREDENTIAL_QUERY and value)
    return tuple(presented)


def is_shared_view(headers: Any, query_string: bytes) -> bool:
    """True when the answer is the public one (no key, no `?team=`): it may be cached by Cloudflare. Pure."""
    if credentials_of(headers, query_string):
        return False
    query = parse_qsl(query_string.decode("latin-1"), keep_blank_values=True)
    return not any(name in VIEWER_QUERY and value for name, value in query)


def cache_key(method: str, path: str, query_string: bytes, credentials: tuple[str, ...], state_token: tuple) -> str:
    """One string per distinct answer; credentials are hashed, never stored in clear. Pure."""
    secret = hashlib.sha256("\n".join(credentials).encode()).hexdigest()[:16] if credentials else "-"
    return "|".join((method, path, query_string.decode("latin-1"), secret, repr(state_token)))


def etag_of(body: bytes) -> bytes:
    return b'"' + hashlib.blake2b(body, digest_size=12).hexdigest().encode() + b'"'


def accepts_gzip(headers: Any) -> bool:
    return b"gzip" in header_value(headers, b"accept-encoding").lower()


def matches_etag(if_none_match: bytes, etag: bytes) -> bool:
    """`If-None-Match` names this entity (a list, weak tags, or `*`). Pure."""
    if not if_none_match:
        return False
    tags = [tag.strip().removeprefix(b"W/") for tag in if_none_match.split(b",")]
    return etag in tags or b"*" in tags


def is_compressible(headers: tuple[tuple[bytes, bytes], ...]) -> bool:
    content_type = header_value(headers, b"content-type").lower()
    return not header_value(headers, b"content-encoding") and (
        content_type.startswith((b"application/json", b"text/")) or b"javascript" in content_type)


def cache_control_for(is_shared: bool, ttl_s: float) -> bytes:
    """Browsers and Cloudflare may reuse a public answer for the same short time; a keyed one stays private. Pure."""
    seconds = max(1, int(min(ttl_s, CLIENT_MAX_AGE_S)))
    return f"public, max-age={seconds}".encode() if is_shared else f"private, max-age={seconds}".encode()


def built_entry(status: int, headers: tuple[tuple[bytes, bytes], ...], body: bytes, expires_at_s: float) -> CachedResponse:
    """The stored form of a finished answer: hop-by-hop and length headers dropped, gzip made once. Pure."""
    kept = tuple((name, value) for name, value in headers
                 if name.lower() not in (b"content-length", b"etag", b"cache-control", b"vary", b"transfer-encoding"))
    gzip_body = gzip.compress(body, GZIP_LEVEL, mtime=0) if len(body) >= GZIP_MIN_BYTES and is_compressible(kept) else None
    return CachedResponse(status, kept, body, gzip_body, etag_of(body), expires_at_s, header_value(headers, b"cache-control"))


def response_messages(entry: CachedResponse, request_headers: Any, cache_control: bytes, is_head: bool) -> tuple[dict[str, Any], dict[str, Any]]:
    """The ASGI start and body messages for one client of a cached entry. Pure."""
    headers = list(entry.headers) + [(b"etag", entry.etag), (b"cache-control", entry.route_cache_control or cache_control)]
    if entry.gzip_body is not None:
        headers.append((b"vary", b"Accept-Encoding"))
    if matches_etag(header_value(request_headers, b"if-none-match"), entry.etag):
        return {"type": "http.response.start", "status": 304, "headers": headers}, {"type": "http.response.body", "body": b""}
    body = entry.body
    if entry.gzip_body is not None and accepts_gzip(request_headers):
        body = entry.gzip_body
        headers.append((b"content-encoding", b"gzip"))
    headers.append((b"content-length", str(len(body)).encode()))
    return ({"type": "http.response.start", "status": entry.status, "headers": headers},
            {"type": "http.response.body", "body": b"" if is_head else body})


class ResponseCache:
    """ASGI middleware (edge): the entries, the in-flight builds and the clock. See the module doc."""

    def __init__(self, app: Any, state_token: Callable[[], tuple] = lambda: (), rules: tuple[CacheRule, ...] = DEFAULT_RULES,
                 max_entries: int = 512, max_total_bytes: int = 96 * 1024 * 1024, max_entry_bytes: int = 8 * 1024 * 1024,
                 clock: Callable[[], float] = time.monotonic, is_enabled: bool = True) -> None:
        self.app = app
        self.state_token = state_token
        self.rules = compiled_rules(rules)
        self.max_entries = max_entries
        self.max_total_bytes = max_total_bytes
        self.max_entry_bytes = max_entry_bytes
        self.clock = clock
        self.is_enabled = is_enabled
        self.entries: OrderedDict[str, CachedResponse] = OrderedDict()
        self.total_bytes = 0
        self.building: dict[str, asyncio.Future[CachedResponse | None]] = {}
        self.hits = 0
        self.misses = 0

    def stats(self) -> Mapping[str, int]:
        return {"entries": len(self.entries), "bytes": self.total_bytes, "hits": self.hits, "misses": self.misses}

    def clear(self) -> None:
        self.entries.clear()
        self.total_bytes = 0

    def _store(self, key: str, entry: CachedResponse) -> None:
        old = self.entries.pop(key, None)
        if old is not None:
            self.total_bytes -= old.size_bytes
        self.entries[key] = entry
        self.total_bytes += entry.size_bytes
        while self.entries and (len(self.entries) > self.max_entries or self.total_bytes > self.max_total_bytes):
            _, dropped = self.entries.popitem(last=False)
            self.total_bytes -= dropped.size_bytes

    def _fresh(self, key: str, now_s: float) -> CachedResponse | None:
        entry = self.entries.get(key)
        if entry is None:
            return None
        if entry.expires_at_s <= now_s:
            self.entries.pop(key, None)
            self.total_bytes -= entry.size_bytes
            return None
        self.entries.move_to_end(key)
        return entry

    def _token(self) -> tuple:
        try:
            return tuple(self.state_token())
        except Exception:  # noqa: BLE001 — no token means: cache per TTL only
            return ()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        method = scope.get("method") or ""
        rule = rule_for(scope.get("path") or "", self.rules) if scope.get("type") == "http" and method in ("GET", "HEAD") else None
        if rule is None or not self.is_enabled:
            await self.app(scope, receive, send)
            return
        headers = scope.get("headers") or ()
        query_string = scope.get("query_string") or b""
        token = self._token()
        stage = str(token[1]) if len(token) > 1 else ""
        ttl_s = ttl_of(rule, stage)
        is_shared = is_shared_view(headers, query_string)
        key = cache_key("GET", scope["path"], query_string, credentials_of(headers, query_string), token)
        entry = self._fresh(key, self.clock())
        if entry is None and method == "HEAD":
            await self.app(scope, receive, send)  # a HEAD answer has no body to keep
            return
        if entry is None:
            pending = self.building.get(key)
            if pending is not None:
                entry = await asyncio.shield(pending)
            else:
                entry = await self._build(key, scope, receive, send, ttl_s)
                if entry is None:
                    return  # answered directly (not cacheable)
                self.misses += 1
                await self._answer(entry, headers, is_shared, ttl_s, method == "HEAD", send)
                return
            if entry is None:  # the build was not cacheable: compute this one ourselves
                await self.app(scope, receive, send)
                return
        self.hits += 1
        await self._answer(entry, headers, is_shared, ttl_s, method == "HEAD", send)

    async def _answer(self, entry: CachedResponse, headers: Any, is_shared: bool, ttl_s: float, is_head: bool, send: Send) -> None:
        start, body = response_messages(entry, headers, cache_control_for(is_shared, ttl_s), is_head)
        await send(start)
        await send(body)

    async def _build(self, key: str, scope: Scope, receive: Receive, send: Send, ttl_s: float) -> CachedResponse | None:
        """Run the app once for `key`. A cacheable answer is stored and returned (the caller sends it);
        anything else is forwarded to this client as it was produced and None is returned."""
        future: asyncio.Future[CachedResponse | None] = asyncio.get_running_loop().create_future()
        self.building[key] = future
        start: dict[str, Any] | None = None
        chunks: list[bytes] = []
        size = 0
        is_passing_through = False
        result: CachedResponse | None = None

        async def capture(message: dict[str, Any]) -> None:
            nonlocal start, size, is_passing_through
            if is_passing_through:
                await send(message)
                return
            if message["type"] == "http.response.start":
                start = message
                if message.get("status") != 200:
                    is_passing_through = True
                    await send(message)
                return
            if message["type"] == "http.response.body":
                chunks.append(message.get("body") or b"")
                size += len(chunks[-1])
                if size > self.max_entry_bytes or (start is not None and header_value(start.get("headers"), b"content-encoding")):
                    is_passing_through = True
                    await send(start or {"type": "http.response.start", "status": 200, "headers": []})
                    await send({"type": "http.response.body", "body": b"".join(chunks), "more_body": message.get("more_body", False)})
                    chunks.clear()

        try:
            await self.app(scope, receive, capture)
            if not is_passing_through and start is not None:
                result = built_entry(200, tuple(start.get("headers") or ()), b"".join(chunks), self.clock() + ttl_s)
                self._store(key, result)
            elif not is_passing_through:
                await send({"type": "http.response.start", "status": 500, "headers": []})
                await send({"type": "http.response.body", "body": b""})
        finally:
            self.building.pop(key, None)
            if not future.done():
                future.set_result(result)
        return result


# ---- static files ----------------------------------------------------------------

STATIC_PREFIX = "/static/"
VERSIONED_STATIC_CACHE = b"public, max-age=31536000, immutable"
UNVERSIONED_STATIC_CACHE = b"public, max-age=300"


def static_cache_control(path: str, query_string: bytes) -> bytes | None:
    """Templates load every static file as `?v=<version>` (bumped when the file changes), so such a URL
    never changes: a year, immutable, and Cloudflare keeps it. Without `?v=`, five minutes. Pure."""
    if not path.startswith(STATIC_PREFIX) and path != "/favicon.ico":
        return None
    query = parse_qsl(query_string.decode("latin-1"), keep_blank_values=True)
    return VERSIONED_STATIC_CACHE if any(name == "v" and value for name, value in query) else UNVERSIONED_STATIC_CACHE


HTML_CACHE_CONTROL = b"no-cache"  # pages revalidate on every load, so a deploy shows at once; assets keep ?v= caching


def with_html_cache_control(headers: Sequence[tuple[bytes, bytes]]) -> list[tuple[bytes, bytes]]:
    """Pure: an HTML answer without its own `Cache-Control` gets `no-cache`; anything else is left as is."""
    headers = list(headers or ())
    is_html = any(name.lower() == b"content-type" and value.lower().startswith(b"text/html") for name, value in headers)
    has_cache_control = any(name.lower() == b"cache-control" for name, _ in headers)
    return headers + [(b"cache-control", HTML_CACHE_CONTROL)] if is_html and not has_cache_control else headers


class StaticCacheHeaders:
    """ASGI middleware: `Cache-Control` on 200 answers for /static/ (see `static_cache_control`), and `no-cache`
    on HTML pages that set none (browsers otherwise reuse an old page after a deploy)."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        cache_control = static_cache_control(scope.get("path") or "", scope.get("query_string") or b"")
        if cache_control is None:
            async def with_page_cache_control(message: dict[str, Any]) -> None:
                if message["type"] == "http.response.start":
                    message = {**message, "headers": with_html_cache_control(message.get("headers") or ())}
                await send(message)

            await self.app(scope, receive, with_page_cache_control)
            return

        async def with_cache_control(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start" and message.get("status") == 200:
                headers = [(name, value) for name, value in message.get("headers") or () if name.lower() != b"cache-control"]
                message = {**message, "headers": headers + [(b"cache-control", cache_control)]}
            await send(message)

        await self.app(scope, receive, with_cache_control)
