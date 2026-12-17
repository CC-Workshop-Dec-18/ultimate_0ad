"""Resource nodes a team has explored: trees, berries, mines, fish.

Pure helpers over frozen dataclasses. The runner applies fog before the view
is built, so every node here is one this team may know. ``amount`` is the last
value seen (``None`` if explored but never seen) and only updates while
``visible``; ``seen_t`` says when it was last seen.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

# Friendly aliases bots can pass instead of the engine-ish kind names.
KIND_ALIASES: dict[str, frozenset[str]] = {
    "wood": frozenset({"tree"}),
    "tree": frozenset({"tree"}),
    "food": frozenset({"berry", "fish", "game"}),
    "berry": frozenset({"berry"}),
    "fish": frozenset({"fish"}),
    "game": frozenset({"game"}),
    "stone": frozenset({"stone"}),
    "rock": frozenset({"stone"}),
    "metal": frozenset({"metal"}),
}


@dataclass(frozen=True)
class ResourceNode:
    """One explored tree, berry bush, fish shoal, game animal or mine.

    ``amount`` is the last value seen (``None``: explored, never seen); ``seen_t`` is
    the game second it was last seen; ``visible`` says it is in sight right now.
    """

    id: int
    kind: str
    x: float
    z: float
    amount: float | None = None
    seen_t: float | None = None
    visible: bool = False

    @property
    def depleted(self) -> bool:
        """True once you have seen it empty."""
        return self.amount is not None and self.amount <= 0

    @property
    def is_depleted(self) -> bool:
        """Alias of ``depleted``."""
        return self.depleted

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ResourceNode:
        """Build from one wire node; ``k`` is the compact spelling of ``kind``."""
        amount = raw.get("amount")
        seen_seconds = raw.get("seen_t")
        return cls(
            id=int(raw["id"]),
            kind=str(raw.get("k") or raw.get("kind") or ""),
            x=float(raw.get("x") or 0.0),
            z=float(raw.get("z") or 0.0),
            amount=None if amount is None else float(amount),
            seen_t=None if seen_seconds is None else float(seen_seconds),
            visible=bool(raw.get("visible", False)),
        )


def point_xz(point: Any) -> tuple[float, float]:
    """``(x, z)`` from anything with ``.x``/``.z``, a ``{"x", "z"}`` dict, or a pair."""
    if hasattr(point, "x") and hasattr(point, "z"):
        return (float(point.x), float(point.z))
    if isinstance(point, dict):
        return (float(point["x"]), float(point["z"]))
    if isinstance(point, (tuple, list)) and len(point) >= 2:
        return (float(point[0]), float(point[1]))
    raise TypeError(f"expected a point, got {type(point)!r}")


def distance_squared_xz(first: tuple[float, float], second: tuple[float, float]) -> float:
    """Squared ground distance between two ``(x, z)`` pairs."""
    return (first[0] - second[0]) ** 2 + (first[1] - second[1]) ** 2


def of_kind(nodes: Iterable[ResourceNode], kind: str | None) -> list[ResourceNode]:
    """Live nodes of a kind (``None`` = any). Known-depleted nodes are skipped."""
    wanted = None if kind is None else KIND_ALIASES.get(kind, frozenset({kind}))
    return [
        node for node in nodes if not node.depleted and (wanted is None or node.kind in wanted)
    ]


def distance_squared(node: ResourceNode, point: Any) -> float:
    """Squared distance from ``node`` to ``point``. Cheaper than the distance; same order."""
    return distance_squared_xz((node.x, node.z), point_xz(point))


dist2 = distance_squared
"""Alias of ``distance_squared``."""


def nearest(nodes: Iterable[ResourceNode], kind: str | None, point: Any) -> ResourceNode | None:
    """Closest live node of ``kind`` to ``point`` (ties: lowest id), or ``None``."""
    found = of_kind(nodes, kind)
    if not found:
        return None
    return min(found, key=lambda node: (distance_squared(node, point), node.id))


def in_radius(
    nodes: Iterable[ResourceNode], kind: str | None, point: Any, radius: float
) -> list[ResourceNode]:
    """Nodes within ``radius`` of ``point``, nearest first."""
    radius_squared = float(radius) ** 2
    near = [node for node in of_kind(nodes, kind) if distance_squared(node, point) <= radius_squared]
    return sorted(near, key=lambda node: (distance_squared(node, point), node.id))


def richest(
    nodes: Iterable[ResourceNode],
    kind: str | None,
    point: Any | None = None,
    radius: float | None = None,
) -> ResourceNode | None:
    """Most amount left (ties: nearest to ``point``). Unknown amounts rank last."""
    found = of_kind(nodes, kind)
    if point is not None and radius is not None:
        found = in_radius(found, kind, point, radius)
    if not found:
        return None

    def rank(node: ResourceNode) -> tuple[int, float, float, int]:
        is_known = node.amount is not None
        nearness = distance_squared(node, point) if point is not None else 0.0
        return (0 if is_known else 1, -(node.amount or 0.0), nearness, node.id)

    return min(found, key=rank)
