"""Diplomacy words shared by the runner, the web feed and bots. Pure.

0 A.D. stances are one-way: my stance toward you and yours toward me are set separately.
"""

from __future__ import annotations

from typing import Any, Mapping

STANCES = ("ally", "neutral", "enemy")
RESOURCES = ("food", "wood", "stone", "metal")


def stance_text(actor: str, other: str, before: str, after: str) -> str:
    """'Rome allied with Persia', 'Rome broke its alliance with Persia', 'Rome declared war on Persia', …"""
    if after == "ally":
        return f"{actor} allied with {other}"
    if before == "ally":
        return f"{actor} broke its alliance with {other}" + (" and declared war" if after == "enemy" else "")
    if after == "enemy":
        return f"{actor} declared war on {other}"
    return f"{actor} made peace with {other} (neutral)"


def tribute_text(sender: str, receiver: str, amounts: Mapping[str, Any]) -> str:
    """'Persia sent Rome 100 food and 50 wood'."""
    parts = [f"{int(amounts[k])} {k}" for k in RESOURCES if int(amounts.get(k) or 0) > 0]
    listed = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
    return f"{sender} sent {receiver} {listed}"
