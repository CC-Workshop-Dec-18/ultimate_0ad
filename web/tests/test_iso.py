from dataclasses import FrozenInstanceError

import pytest

from web.iso import IsoFit, IsoView, draw_order_key, fitted_iso, screen_xy, vision_ellipse, world_xz


def test_iso_fit_is_frozen():
    fit = fitted_iso(IsoView(320, 800, 600))
    with pytest.raises(FrozenInstanceError):
        fit.scale = 2  # type: ignore[misc]


def test_fit_ignores_units_same_canvas_same_pixels():
    """No unit-following camera: two 'matches' with different armies share a projector."""
    view = IsoView(map_size=320, width=960, height=720)
    a = fitted_iso(view)
    b = fitted_iso(view)
    assert a == b
    p1 = screen_xy(a, 40.0, 90.0)
    p2 = screen_xy(b, 40.0, 90.0)
    assert p1 == p2


def test_roundtrip_engine_coords():
    fit = fitted_iso(IsoView(256, 640, 480))
    for x, z in ((0, 0), (128, 64), (256, 256), (10.5, 200.25)):
        sx, sy = screen_xy(fit, x, z)
        rx, rz = world_xz(fit, sx, sy)
        assert rx == pytest.approx(x, abs=1e-6)
        assert rz == pytest.approx(z, abs=1e-6)


def test_south_corner_is_nearer_than_north():
    fit = fitted_iso(IsoView(320, 800, 600))
    south = screen_xy(fit, 0, 0)
    north = screen_xy(fit, 320, 320)
    east = screen_xy(fit, 320, 0)
    west = screen_xy(fit, 0, 320)
    assert south[1] > north[1]
    assert east[0] > west[0]
    assert abs(south[0] - north[0]) < 1e-6


def test_draw_order_paints_north_first():
    assert draw_order_key(300, 300) < draw_order_key(0, 0)


def test_fit_uses_only_map_and_canvas():
    """Changing army positions must not change the projector (the old centroid pan)."""
    view = IsoView(map_size=320, width=1100, height=700)
    fit = fitted_iso(view)
    civic = screen_xy(fit, 160.0, 40.0)
    other = screen_xy(fit, 280.0, 280.0)
    again = screen_xy(fitted_iso(view), 160.0, 40.0)
    assert civic == again
    assert civic != other


def test_vision_ellipse_scales_with_fit():
    small = fitted_iso(IsoView(320, 400, 300))
    big = fitted_iso(IsoView(320, 800, 600))
    r0, _ = vision_ellipse(small, 80)
    r1, _ = vision_ellipse(big, 80)
    assert r1 > r0
    assert IsoFit(1, 0, 0, 1).map_size == 1
