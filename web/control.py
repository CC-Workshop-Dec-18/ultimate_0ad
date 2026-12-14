"""Map % from vision of living units and buildings. Runner stats are often 0."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Mapping

from web.labels import labeled_role

GRID = 24


@dataclass(frozen=True)
class MapShare:
    percent: float


def vision_radius(kind: str, cls: list[str] | tuple[str, ...] | None) -> float:
    role = labeled_role(kind, cls or ())
    if role == "civic":
        return 92.0
    if role == "cavalry":
        return 86.0
    if role == "civilian":
        return 34.0
    if role in ("building", "barracks", "farmstead"):
        return 40.0
    return 78.0


def _sources(team: Mapping[str, Any]) -> list[tuple[float, float, float]]:
    out: list[tuple[float, float, float]] = []
    for u in list(team.get("units") or []) + list(team.get("buildings") or []):
        hp = u.get("hp")
        if hp is not None and float(hp) <= 0:
            continue
        r = vision_radius(str(u.get("kind") or ""), list(u.get("cls") or []))
        out.append((float(u.get("x") or 0), float(u.get("z") or 0), r))
    return out


def percent_controlled(team: Mapping[str, Any], map_size: float, grid: int = GRID) -> float:
    """Share of the square map inside this team's vision. 0 if they have no one."""
    size = float(map_size or 0)
    src = _sources(team)
    if size <= 0 or not src or grid <= 0:
        return 0.0
    step = size / grid
    hit = 0
    total = grid * grid
    for i in range(grid):
        cx = (i + 0.5) * step
        for j in range(grid):
            cz = (j + 0.5) * step
            for x, z, r in src:
                if (cx - x) * (cx - x) + (cz - z) * (cz - z) <= r * r:
                    hit += 1
                    break
    return round(100.0 * hit / total, 1)


def overlay_control(teams: list[dict[str, Any]], map_size: float) -> list[dict[str, Any]]:
    """Never shrink runner %; fill in 0 with vision coverage."""
    out: list[dict[str, Any]] = []
    for t in teams:
        row = dict(t)
        stats = dict(t.get("stats") or {})
        given = 0.0
        for key in ("percentMapControlled", "percentMapExplored", "mapControl", "territory", "control"):
            if stats.get(key) in (None, "", 0, 0.0):
                continue
            try:
                given = float(stats[key])
                break
            except (TypeError, ValueError):
                continue
        computed = percent_controlled(t, map_size)
        stats["percentMapControlled"] = max(given, computed)
        row["stats"] = stats
        out.append(row)
    return out
