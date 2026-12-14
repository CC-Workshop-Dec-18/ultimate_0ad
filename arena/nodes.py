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
    id: int
    kind: str
    x: float
    z: float
    amount: float | None = None
    seen_t: float | None = None
    visible: bool = False

    @property
    def depleted(self) -> bool:
        return self.amount is not None and self.amount <= 0

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ResourceNode:
        amount = raw.get("amount")
        seen = raw.get("seen_t")
        return cls(
            id=int(raw["id"]),
            kind=str(raw.get("k") or raw.get("kind") or ""),
            x=float(raw.get("x") or 0.0),
            z=float(raw.get("z") or 0.0),
            amount=None if amount is None else float(amount),
            seen_t=None if seen is None else float(seen),
            visible=bool(raw.get("visible", False)),
        )


def _xy(point: Any) -> tuple[float, float]:
    if hasattr(point, "x") and hasattr(point, "z"):
        return (float(point.x), float(point.z))
    if isinstance(point, dict):
        return (float(point["x"]), float(point["z"]))
    if isinstance(point, (tuple, list)) and len(point) >= 2:
        return (float(point[0]), float(point[1]))
    raise TypeError(f"expected a point, got {type(point)!r}")


def of_kind(nodes: Iterable[ResourceNode], kind: str | None) -> list[ResourceNode]:
    """Live nodes of a kind (``None`` = any). Known-depleted nodes are skipped."""
    wanted = None if kind is None else KIND_ALIASES.get(kind, frozenset({kind}))
    return [n for n in nodes if not n.depleted and (wanted is None or n.kind in wanted)]


def dist2(node: ResourceNode, point: Any) -> float:
    px, pz = _xy(point)
    return (node.x - px) ** 2 + (node.z - pz) ** 2


def nearest(nodes: Iterable[ResourceNode], kind: str | None, point: Any) -> ResourceNode | None:
    found = of_kind(nodes, kind)
    return min(found, key=lambda n: (dist2(n, point), n.id)) if found else None


def in_radius(
    nodes: Iterable[ResourceNode], kind: str | None, point: Any, radius: float
) -> list[ResourceNode]:
    """Nodes within ``radius`` of ``point``, nearest first."""
    r2 = float(radius) ** 2
    near = [n for n in of_kind(nodes, kind) if dist2(n, point) <= r2]
    return sorted(near, key=lambda n: (dist2(n, point), n.id))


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

    def key(n: ResourceNode) -> tuple[int, float, float, int]:
        known = n.amount is not None
        near = dist2(n, point) if point is not None else 0.0
        return (0 if known else 1, -(n.amount or 0.0), near, n.id)

    return min(found, key=key)
