"""Rare feed events. Movement lives on the map, not as a new line each tick."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

RARE_KINDS = frozenset({"kill", "github", "victory", "reject"})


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


def _kill_mentions_team(raw: Mapping[str, Any], player: int, slug: str, name: str = "") -> bool:
    """Own kills and own losses. Rival-on-rival fights stay in fog."""
    aliases = _aliases(slug, name)
    owner = raw.get("player")
    team = str(raw.get("team") or "")
    if owner == player or team.lower() in aliases:
        return True
    killer = str(raw.get("killer") or "").strip().lower()
    victim = str(raw.get("victim") or "").strip().lower()
    data = raw.get("data") if isinstance(raw.get("data"), Mapping) else {}
    if not victim:
        victim = str((data or {}).get("victim") or "").strip().lower()
    if killer in aliases or victim in aliases:
        return True
    text = str(raw.get("text") or "").lower()
    return any(a in text for a in aliases)


def team_may_see_feed(raw: Mapping[str, Any], player: int, slug: str, name: str = "") -> bool:
    """Own kills/losses, own rejects/PRs, and public victory. Other fights stay fogged."""
    kind = str(raw.get("kind") or "")
    owner = raw.get("player")
    team = raw.get("team")
    own = owner == player or team == slug
    if raw.get("rejected") or raw.get("source") in ("bot", "order"):
        return own
    if kind == "github":
        return own
    if kind == "victory":
        return True
    text = str(raw.get("text") or "").lower()
    if kind in ("kill", "killed") or raw.get("killer") or "killed" in text or text.endswith(" lost"):
        return _kill_mentions_team(raw, player, slug, name)
    if kind == "diplomacy":
        data = raw.get("data") if isinstance(raw.get("data"), Mapping) else {}
        return own or str((data or {}).get("other") or "") == str(player)
    return own


def rare_feed_items(items: list[Mapping[str, Any]] | None) -> list[Mapping[str, Any]]:
    return [raw for raw in (items or []) if is_rare_feed(raw)]
