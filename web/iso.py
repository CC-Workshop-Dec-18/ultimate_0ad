"""Engine x/z → screen. Frozen fit; no unit-following camera (no drift).

0 A.D. ground is (x, z) with +x east, +z north, y up. This projector is 2:1
isometric from the south: (0,0) is the near/south corner, (size,size) far/north.
The fit uses only map size and canvas size — never unit positions.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

ISO_X = 1.0
ISO_Y = 0.5


@dataclass(frozen=True)
class IsoView:
    map_size: float
    width: float
    height: float
    pad: float = 28.0
    headroom: float = 36.0


@dataclass(frozen=True)
class IsoFit:
    scale: float
    origin_x: float
    origin_y: float
    map_size: float


def fitted_iso(view: IsoView) -> IsoFit:
    """Scale and origin from the map rectangle and the canvas only."""
    size = float(view.map_size or 0)
    width = float(view.width or 0)
    height = float(view.height or 0)
    if size <= 0 or width <= 0 or height <= 0:
        return IsoFit(1.0, width / 2.0, height / 2.0, size)
    world_w = 2.0 * size
    world_h = size
    inner_w = max(1.0, width - 2.0 * view.pad)
    inner_h = max(1.0, height - 2.0 * view.pad - view.headroom)
    scale = min(inner_w / world_w, inner_h / world_h)
    return IsoFit(scale=scale, origin_x=width / 2.0, origin_y=height - view.pad, map_size=size)


def screen_xy(fit: IsoFit, x: float, z: float) -> tuple[float, float]:
    """Pixel of a ground point. Foot of a sprite sits here."""
    ix = (x - z) * ISO_X
    iy = -(x + z) * ISO_Y
    return (fit.origin_x + ix * fit.scale, fit.origin_y + iy * fit.scale)


def world_xz(fit: IsoFit, sx: float, sy: float) -> tuple[float, float]:
    """Inverse of screen_xy. Used to prove the projector does not drift."""
    if fit.scale == 0:
        return (0.0, 0.0)
    u = (sx - fit.origin_x) / fit.scale
    v = -2.0 * (sy - fit.origin_y) / fit.scale
    return ((u + v) / 2.0, (v - u) / 2.0)


def draw_order_key(x: float, z: float) -> float:
    """Painter's algorithm: far (north/east) first, near last."""
    return -(x + z)


def vision_ellipse(fit: IsoFit, radius: float) -> tuple[float, float]:
    """World-circle of `radius` as an on-screen ellipse (iso squashes Y)."""
    rx = fit.scale * radius * math.sqrt(2.0)
    ry = ISO_Y * fit.scale * radius * math.sqrt(2.0)
    return (rx, ry)
