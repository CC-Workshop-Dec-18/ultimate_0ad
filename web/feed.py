"""Rare feed events. Movement lives on the map, not as a new line each tick."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

RARE_KINDS = frozenset({"kill", "github", "victory", "train", "gather", "diplomacy", "reject"})


@dataclass(frozen=True)
class RareFeed:
    """Allow-list for the human feed. Kills, rejects, PRs, victory."""

    kinds: frozenset[str] = RARE_KINDS


POLICY = RareFeed()


def is_rare_feed(raw: Mapping[str, Any]) -> bool:
    """True for kills, GitHub PRs, victory, and rejected bot/orders."""
    if raw.get("rejected") or raw.get("source") in ("bot", "order"):
        return True
    return str(raw.get("kind") or "") in POLICY.kinds


def team_may_see_feed(raw: Mapping[str, Any], player: int, slug: str) -> bool:
    """Kills and victory are public. PR and rejects stay with the owning team."""
    kind = str(raw.get("kind") or "")
    owner = raw.get("player")
    team = raw.get("team")
    own = owner == player or team == slug
    if raw.get("rejected") or raw.get("source") in ("bot", "order"):
        return own
    if kind == "github":
        return own
    if kind in ("kill", "victory"):
        return True
    if kind == "diplomacy":
        data = raw.get("data") if isinstance(raw.get("data"), Mapping) else {}
        return own or str((data or {}).get("other") or "") == str(player)
    return own


def rare_feed_items(items: list[Mapping[str, Any]] | None) -> list[Mapping[str, Any]]:
    return [raw for raw in (items or []) if is_rare_feed(raw)]
