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


ZOOM_MIN = 0.5
ZOOM_MAX = 14.0


@dataclass(frozen=True)
class IsoCam:
    """View camera. Engine (x, z) of entities never changes; only the view does."""

    zoom: float
    focus_x: float
    focus_z: float


def default_cam(map_size: float, zoom: float = 1.0) -> IsoCam:
    half = float(map_size or 0) / 2.0
    return IsoCam(zoom=float(zoom), focus_x=half, focus_z=half)


def clamp_cam(cam: IsoCam, map_size: float, zmin: float = ZOOM_MIN, zmax: float = ZOOM_MAX) -> IsoCam:
    size = float(map_size or 0)
    pad = size * 0.25
    zoom = min(zmax, max(zmin, float(cam.zoom)))
    half = size / 2.0
    if zoom <= zmin + 1e-6:
        return IsoCam(zoom=zoom, focus_x=half, focus_z=half)
    fx = min(size + pad, max(-pad, float(cam.focus_x)))
    fz = min(size + pad, max(-pad, float(cam.focus_z)))
    return IsoCam(zoom=zoom, focus_x=fx, focus_z=fz)


def cam_fit(base: IsoFit, cam: IsoCam, width: float, height: float) -> IsoFit:
    """IsoFit for this camera: map focus sits on the canvas centre."""
    scale = base.scale * float(cam.zoom)
    ix = (cam.focus_x - cam.focus_z) * ISO_X
    iy = -(cam.focus_x + cam.focus_z) * ISO_Y
    return IsoFit(
        scale=scale,
        origin_x=width / 2.0 - ix * scale,
        origin_y=height / 2.0 - iy * scale,
        map_size=base.map_size,
    )


def zoom_at(
    base: IsoFit,
    cam: IsoCam,
    width: float,
    height: float,
    sx: float,
    sy: float,
    factor: float,
    zmin: float = ZOOM_MIN,
    zmax: float = ZOOM_MAX,
) -> IsoCam:
    """Zoom so the engine point under (sx, sy) stays under that pixel."""
    old = cam_fit(base, cam, width, height)
    wx, wz = world_xz(old, sx, sy)
    zoom = min(zmax, max(zmin, cam.zoom * float(factor)))
    mid = cam_fit(base, IsoCam(zoom, cam.focus_x, cam.focus_z), width, height)
    sx2, sy2 = screen_xy(mid, wx, wz)
    panned = IsoFit(mid.scale, mid.origin_x + (sx - sx2), mid.origin_y + (sy - sy2), mid.map_size)
    fx, fz = world_xz(panned, width / 2.0, height / 2.0)
    return clamp_cam(IsoCam(zoom, fx, fz), base.map_size, zmin, zmax)


def pan_cam(
    base: IsoFit,
    cam: IsoCam,
    width: float,
    height: float,
    dx: float,
    dy: float,
) -> IsoCam:
    """Pan in screen pixels. The map follows the pointer (Apple Maps drag)."""
    fit = cam_fit(base, cam, width, height)
    panned = IsoFit(fit.scale, fit.origin_x + dx, fit.origin_y + dy, fit.map_size)
    fx, fz = world_xz(panned, width / 2.0, height / 2.0)
    return clamp_cam(IsoCam(cam.zoom, fx, fz), base.map_size)


def button_zoom_point(
    width: float,
    height: float,
    cursor: tuple[float, float] | None,
    units: list[tuple[float, float]] | tuple[tuple[float, float], ...] | None,
) -> tuple[float, float]:
    """Screen point +/- should pin. Cursor if it is on the map; else visible units."""
    w = float(width)
    h = float(height)
    if cursor is not None:
        sx, sy = float(cursor[0]), float(cursor[1])
        if 0.0 <= sx <= w and 0.0 <= sy <= h:
            return (sx, sy)
    pts = [(float(x), float(y)) for x, y in (units or [])]
    visible = [(x, y) for x, y in pts if -4.0 <= x <= w + 4.0 and -4.0 <= y <= h + 4.0]
    if visible:
        return (sum(p[0] for p in visible) / len(visible), sum(p[1] for p in visible) / len(visible))
    if pts:
        cx, cy = w / 2.0, h / 2.0
        return min(pts, key=lambda p: (p[0] - cx) ** 2 + (p[1] - cy) ** 2)
    return (w / 2.0, h / 2.0)


def clamp_label(
    sx: float,
    sy: float,
    text_w: float,
    font: float,
    width: float,
    height: float,
    pad: float = 8.0,
) -> tuple[float, float]:
    """Keep a centered label fully inside the canvas."""
    w = float(width)
    h = float(height)
    half = max(1.0, float(text_w) / 2.0)
    pad = float(pad)
    x = min(w - pad - half, max(pad + half, float(sx)))
    if w < pad * 2.0 + float(text_w):
        x = w / 2.0
    y = min(h - pad, max(pad + float(font), float(sy)))
    return (x, y)


def zoom_toward(
    base: IsoFit,
    cam: IsoCam,
    width: float,
    height: float,
    sx: float,
    sy: float,
    target_zoom: float,
    t: float,
) -> IsoCam:
    """One smooth zoom step toward target_zoom, pinning the engine point under (sx, sy).

    `t` is 0..1 (0 keeps the camera, 1 lands on the target). The view eases; engine x/z of
    entities never change.
    """
    t = min(1.0, max(0.0, float(t)))
    z0 = float(cam.zoom)
    z1 = z0 + (float(target_zoom) - z0) * t
    if z0 == 0.0:
        return clamp_cam(cam, base.map_size)
    return zoom_at(base, cam, width, height, sx, sy, z1 / z0)
