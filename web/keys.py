"""Key lookup. Compare in constant time. Never log raw keys."""

from __future__ import annotations

import hmac
from web.config import KeyRecord, Settings


def lookup(settings: Settings, key: str) -> KeyRecord | None:
    if not key:
        return None
    found: KeyRecord | None = None
    # Pad to equal length: hmac.compare_digest raises on mismatched sizes.
    key_b = key.encode()
    for candidate, rec in settings.keys.items():
        cand_b = candidate.encode()
        n = max(len(cand_b), len(key_b), 1)
        if hmac.compare_digest(cand_b.ljust(n, b"\0"), key_b.ljust(n, b"\0")) and len(cand_b) == len(key_b):
            found = rec
    return found


def team_record(settings: Settings, player: int) -> KeyRecord | None:
    for rec in settings.keys.values():
        if rec.role == "team" and rec.player == player:
            return rec
    return None


def spectator_record(settings: Settings) -> KeyRecord | None:
    for rec in settings.keys.values():
        if rec.role == "spectator":
            return rec
    return None


def admin_record(settings: Settings) -> KeyRecord | None:
    for rec in settings.keys.values():
        if rec.role == "admin":
            return rec
    return None


def mask(key: str) -> str:
    if len(key) <= 6:
        return "•••"
    return key[:4] + "…" + key[-2:]
