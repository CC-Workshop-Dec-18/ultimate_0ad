"""Key lookup. Compare in constant time. Never log raw keys."""

from __future__ import annotations

import hmac
import logging
import re
from collections.abc import Iterable, Mapping
from typing import Any

from web.config import KeyRecord, Settings

log = logging.getLogger("arena.web")

_PATH_SECRET = re.compile(r"(/(?:t|spectator|admin|history|data)/)[^/\s?\"]+", re.I)
_QUERY_SECRET = re.compile(r"([?&](?:key|data)=)[^&\s\"]+", re.I)
_BEARER = re.compile(r"(\bBearer\s+)\S+", re.I)
_HEADER = re.compile(r"(\bX-Team-Key[\"']?\s*[:=,]\s*[\"']?)[^\s\"',]+", re.I)
MAX_KEY_LEN = 128


def redact(text: str, known: Iterable[str] = ()) -> str:
    """Strip secrets from a log line: key paths, ?key=/?data=, Bearer, X-Team-Key, and known keys."""
    text = _PATH_SECRET.sub(r"\1…", text)
    text = _QUERY_SECRET.sub(r"\1…", text)
    text = _BEARER.sub(r"\1…", text)
    text = _HEADER.sub(r"\1…", text)
    for key in known:
        if key and key in text:
            text = text.replace(key, "…")
    return text


class RedactKeysFilter(logging.Filter):
    """Keep access logs from printing team/spectator/admin secrets.

    Attach it to `uvicorn.access` (HTTP paths with query strings) **and** `uvicorn.error`
    (WebSocket handshakes are logged there with the full `/ws?key=` path).
    """

    def __init__(self, known: Iterable[str] = ()) -> None:
        super().__init__()
        # Longest first so a key that contains another is fully replaced.
        self.known = tuple(sorted({k for k in known if k}, key=len, reverse=True))

    def _clean(self, value: Any) -> Any:
        return redact(value, self.known) if isinstance(value, str) else value

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = self._clean(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(self._clean(a) for a in record.args)
        elif isinstance(record.args, dict):
            record.args = {k: self._clean(v) for k, v in record.args.items()}
        return True


REDACTED_LOGGERS = ("uvicorn.access", "uvicorn.error", "uvicorn", "arena", "arena.web", "arena.admin", "fastapi")


def install_redaction(settings: Settings) -> RedactKeysFilter:
    """Add one filter to every logger that may print a URL, plus root handlers."""
    filt = RedactKeysFilter(settings.keys.keys())
    for name in REDACTED_LOGGERS:
        logger = logging.getLogger(name)
        for old in [f for f in logger.filters if isinstance(f, RedactKeysFilter)]:
            logger.removeFilter(old)
        logger.addFilter(filt)
    for handler in logging.getLogger().handlers:
        for old in [f for f in handler.filters if isinstance(f, RedactKeysFilter)]:
            handler.removeFilter(old)
        handler.addFilter(filt)
    return filt


def bearer(authorization: str | None) -> str:
    if authorization and authorization[:7].lower() == "bearer ":
        return authorization[7:].strip()
    return ""


def key_from(headers: Mapping[str, str], query: Mapping[str, str]) -> str:
    """Header first: `X-Team-Key`, then `Authorization: Bearer`, then `?key=` (page/WS fallback)."""
    header = (headers.get("x-team-key") or "").strip()
    if header:
        return header
    token = bearer(headers.get("authorization"))
    if token:
        return token
    return (query.get("key") or "").strip()


def lookup(settings: Settings, key: str) -> KeyRecord | None:
    """Constant-time scan of every known key; never short-circuits on a match."""
    if not key or len(key) > MAX_KEY_LEN:
        return None
    found: KeyRecord | None = None
    key_b = key.encode()
    for candidate, rec in settings.keys.items():
        cand_b = candidate.encode()
        n = max(len(cand_b), len(key_b), 1)
        if hmac.compare_digest(cand_b.ljust(n, b"\0"), key_b.ljust(n, b"\0")) and len(cand_b) == len(key_b):
            found = rec
    return found


def by_slug(settings: Settings, slug: str) -> KeyRecord | None:
    for rec in settings.keys.values():
        if rec.slug == slug:
            return rec
    return None


def by_role(settings: Settings, role: str) -> KeyRecord | None:
    for rec in settings.keys.values():
        if rec.role == role:
            return rec
    return None


def team_record(settings: Settings, player: int) -> KeyRecord | None:
    for rec in settings.keys.values():
        if rec.role == "team" and rec.player == player:
            return rec
    return None


def spectator_record(settings: Settings) -> KeyRecord | None:
    return by_role(settings, "spectator")


def admin_record(settings: Settings) -> KeyRecord | None:
    return by_role(settings, "admin")


def mask(key: str) -> str:
    if len(key) <= 8:
        return "•••"
    return key[:3] + "…" + key[-3:]
