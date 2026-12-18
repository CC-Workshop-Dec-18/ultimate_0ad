"""Rare feed events. Movement lives on the map, not as a new line each tick."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping

RARE_KINDS = frozenset({"kill", "github", "victory", "reject", "diplomacy"})


@dataclass(frozen=True)
class RareFeed:
    """Allow-list for the visible feed. Kills, rejects, PRs, victory — not gather/train."""

    kinds: frozenset[str] = RARE_KINDS


POLICY = RareFeed()


def is_rare_feed(raw: Mapping[str, Any]) -> bool:
    """True for kills, GitHub PRs, victory, and rejected bot/orders."""
    if raw.get("rejected") or raw.get("source") in ("bot", "order"):
        return True
    return str(raw.get("kind") or "") in POLICY.kinds


def _aliases(slug: str, name: str = "") -> set[str]:
    out = {str(slug or "").strip().lower(), str(name or "").strip().lower()}
    out.discard("")
    return out


def _same_player(owner: Any, player: int) -> bool:
    try:
        return owner is not None and int(owner) == int(player)
    except (TypeError, ValueError):
        return owner == player


def _whole_word(text: str, aliases: set[str]) -> bool:
    blob = str(text or "")
    if not blob:
        return False
    for a in aliases:
        if not a:
            continue
        if re.search(rf"(?<![A-Za-z0-9_]){re.escape(a)}(?![A-Za-z0-9_])", blob, re.I):
            return True
    return False


def _kill_mentions_team(raw: Mapping[str, Any], player: int, slug: str, name: str = "") -> bool:
    """Own kills and own losses. Rival-on-rival fights stay in fog.

    Prefer structured killer/victim/team fields. Free text uses whole-word
    aliases so "Han" does not match "Khan".
    """
    aliases = _aliases(slug, name)
    if _same_player(raw.get("player"), player):
        return True
    team = str(raw.get("team") or "").strip().lower()
    if team and team in aliases:
        return True
    data = raw.get("data") if isinstance(raw.get("data"), Mapping) else {}
    killer = str(raw.get("killer") or (data or {}).get("killer") or "").strip().lower()
    victim = str(raw.get("victim") or (data or {}).get("victim") or "").strip().lower()
    if killer or victim:
        return killer in aliases or victim in aliases
    return _whole_word(str(raw.get("text") or ""), aliases)


def team_may_see_feed(
    raw: Mapping[str, Any],
    player: int,
    slug: str,
    name: str = "",
    *,
    match_ended: bool = False,
) -> bool:
    """Own kills/losses, own rejects/PRs. Victory is public only at match end."""
    kind = str(raw.get("kind") or "")
    owner = raw.get("player")
    team = raw.get("team")
    own = _same_player(owner, player) or team == slug
    if raw.get("rejected") or raw.get("source") in ("bot", "order"):
        return own
    if kind == "github":
        return own
    if kind == "victory":
        return bool(match_ended) or _kill_mentions_team(raw, player, slug, name)
    text = str(raw.get("text") or "").lower()
    if kind in ("kill", "killed") or raw.get("killer") or "killed" in text or text.endswith(" lost"):
        return _kill_mentions_team(raw, player, slug, name)
    if kind == "diplomacy":
        # Stances are public in 0 A.D. (the diplomacy panel); a tribute shows only to its two players.
        data = raw.get("data") if isinstance(raw.get("data"), Mapping) else {}
        if "tribute" not in (data or {}):
            return True
        return own or str((data or {}).get("other") or "") == str(player)
    return own


def rare_feed_items(items: list[Mapping[str, Any]] | None) -> list[Mapping[str, Any]]:
    return [raw for raw in (items or []) if is_rare_feed(raw)]
