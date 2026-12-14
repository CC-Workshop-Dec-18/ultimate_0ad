"""Key lookup. Compare in constant time. Never log raw keys."""

from __future__ import annotations

import hmac
import logging
import re

from web.config import KeyRecord, Settings, secret_ok

log = logging.getLogger("arena.web")

_PATH_SECRET = re.compile(r"(/(?:t|spectator|admin|history)/)[^/\s?]+", re.I)
_QUERY_SECRET = re.compile(r"([?&]key=)[^&\s]+", re.I)


def redact(text: str) -> str:
    text = _PATH_SECRET.sub(r"\1…", text)
    return _QUERY_SECRET.sub(r"\1…", text)


class RedactKeysFilter(logging.Filter):
    """Keep access logs from printing team/spectator/admin secrets."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(redact(a) if isinstance(a, str) else a for a in record.args)
        return True


def lookup(settings: Settings, key: str) -> KeyRecord | None:
    if not key or not secret_ok(key):
        # Still walk candidates so a short guess isn't a fast 403 vs a long one.
        dummy = "x" * 24
        for candidate in settings.keys:
            n = max(len(candidate), len(dummy), 1)
            hmac.compare_digest(candidate.encode().ljust(n, b"\0"), dummy.encode().ljust(n, b"\0"))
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
