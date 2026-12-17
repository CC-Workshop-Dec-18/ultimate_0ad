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


def redact(text: str, known_keys: Iterable[str] = ()) -> str:
    """Strip secrets from a log line: key paths, ?key=/?data=, Bearer, X-Team-Key, and known keys."""
    text = _PATH_SECRET.sub(r"\1…", text)
    text = _QUERY_SECRET.sub(r"\1…", text)
    text = _BEARER.sub(r"\1…", text)
    text = _HEADER.sub(r"\1…", text)
    for key in known_keys:
        if key and key in text:
            text = text.replace(key, "…")
    return text


class RedactKeysFilter(logging.Filter):
    """Keep access logs from printing team/spectator/admin secrets.

    Attach it to `uvicorn.access` (HTTP paths with query strings) **and** `uvicorn.error`
    (WebSocket handshakes are logged there with the full `/ws?key=` path).
    """

    def __init__(self, known_keys: Iterable[str] = ()) -> None:
        super().__init__()
        # Longest first so a key that contains another is fully replaced.
        self.known_keys = tuple(sorted({key for key in known_keys if key}, key=len, reverse=True))

    def _clean(self, value: Any) -> Any:
        return redact(value, self.known_keys) if isinstance(value, str) else value

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = self._clean(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(self._clean(argument) for argument in record.args)
        elif isinstance(record.args, dict):
            record.args = {name: self._clean(value) for name, value in record.args.items()}
        return True


REDACTED_LOGGERS = ("uvicorn.access", "uvicorn.error", "uvicorn", "arena", "arena.web", "arena.admin", "fastapi")


def install_redaction(settings: Settings) -> RedactKeysFilter:
    """Add one filter to every logger that may print a URL, plus root handlers."""
    redaction_filter = RedactKeysFilter(settings.keys.keys())
    for logger_name in REDACTED_LOGGERS:
        logger = logging.getLogger(logger_name)
        for stale_filter in [existing for existing in logger.filters if isinstance(existing, RedactKeysFilter)]:
            logger.removeFilter(stale_filter)
        logger.addFilter(redaction_filter)
    for handler in logging.getLogger().handlers:
        for stale_filter in [existing for existing in handler.filters if isinstance(existing, RedactKeysFilter)]:
            handler.removeFilter(stale_filter)
        handler.addFilter(redaction_filter)
    return redaction_filter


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
    key_bytes = key.encode()
    for candidate, key_record in settings.keys.items():
        candidate_bytes = candidate.encode()
        padded_length = max(len(candidate_bytes), len(key_bytes), 1)
        is_same = hmac.compare_digest(candidate_bytes.ljust(padded_length, b"\0"), key_bytes.ljust(padded_length, b"\0"))
        if is_same and len(candidate_bytes) == len(key_bytes):
            found = key_record
    return found


# No team secrets (Mason, Dec 17): every page and read API is public. A real key still acts as
# itself (old /t/<key> links and X-Team-Key keep working); a team slug reads as that team.
PUBLIC_VIEWER = KeyRecord("", "spectator", "spectator", "Spectator", "#F5F5F5")


def team_by_slug(settings: Settings, slug: str) -> KeyRecord | None:
    """The team record for a slug such as `rome` (any case), or None."""
    wanted = (slug or "").strip().lower()
    if not wanted:
        return None
    return next((key_record for key_record in settings.keys.values() if key_record.role == "team" and key_record.slug == wanted), None)


def viewer_of(settings: Settings, key: str = "", team: str = "") -> KeyRecord:
    """Who a request reads as. A real key: its own role. Else `?team=<slug>`, or a slug where a key
    used to go (`X-Team-Key: rome`, `/team/rome`): that team's fogged view. Else the public view,
    which is the full live map (nothing in a match is secret: uploads count from the next match)."""
    found = lookup(settings, key)
    if found is not None:
        return found
    team_record = team_by_slug(settings, team) or team_by_slug(settings, key)
    if team_record is not None:
        return team_record
    return by_role(settings, "spectator") or PUBLIC_VIEWER


def is_admin_key(settings: Settings, key: str) -> bool:
    found = lookup(settings, key)
    return found is not None and found.role == "admin"


def by_slug(settings: Settings, slug: str) -> KeyRecord | None:
    for key_record in settings.keys.values():
        if key_record.slug == slug:
            return key_record
    return None


def by_role(settings: Settings, role: str) -> KeyRecord | None:
    for key_record in settings.keys.values():
        if key_record.role == role:
            return key_record
    return None


def team_record(settings: Settings, player: int) -> KeyRecord | None:
    for key_record in settings.keys.values():
        if key_record.role == "team" and key_record.player == player:
            return key_record
    return None


def spectator_record(settings: Settings) -> KeyRecord | None:
    return by_role(settings, "spectator")


def admin_record(settings: Settings) -> KeyRecord | None:
    return by_role(settings, "admin")


def mask(key: str) -> str:
    if len(key) <= 8:
        return "•••"
    return key[:3] + "…" + key[-3:]
