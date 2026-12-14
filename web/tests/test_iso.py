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


def test_cam_is_frozen():
    from web.iso import IsoCam

    cam = IsoCam(1.0, 10.0, 20.0)
    with pytest.raises(FrozenInstanceError):
        cam.zoom = 2  # type: ignore[misc]


def test_cam_places_focus_at_canvas_centre():
    from web.iso import cam_fit, default_cam

    view = IsoView(320, 800, 600)
    base = fitted_iso(view)
    cam = default_cam(320, 1.0)
    fit = cam_fit(base, cam, 800, 600)
    sx, sy = screen_xy(fit, 160.0, 160.0)
    assert sx == pytest.approx(400.0)
    assert sy == pytest.approx(300.0)
    rx, rz = world_xz(fit, 400.0, 300.0)
    assert rx == pytest.approx(160.0)
    assert rz == pytest.approx(160.0)


def test_zoom_keeps_engine_point_under_cursor():
    from web.iso import cam_fit, default_cam, zoom_at

    view = IsoView(320, 960, 720)
    base = fitted_iso(view)
    cam = default_cam(320, 1.2)
    sx, sy = 500.0, 280.0
    old = cam_fit(base, cam, 960, 720)
    wx, wz = world_xz(old, sx, sy)
    zoomed = zoom_at(base, cam, 960, 720, sx, sy, 2.5)
    nxt = cam_fit(base, zoomed, 960, 720)
    px, py = screen_xy(nxt, wx, wz)
    assert px == pytest.approx(sx, abs=1e-6)
    assert py == pytest.approx(sy, abs=1e-6)
    assert zoomed.zoom == pytest.approx(3.0)
    back = world_xz(nxt, px, py)
    assert back[0] == pytest.approx(wx)
    assert back[1] == pytest.approx(wz)


def test_pan_does_not_change_engine_coords():
    from web.iso import cam_fit, default_cam, pan_cam

    view = IsoView(320, 800, 600)
    base = fitted_iso(view)
    cam = default_cam(320, 2.0)
    fit0 = cam_fit(base, cam, 800, 600)
    moved = pan_cam(base, cam, 800, 600, 40.0, -25.0)
    fit1 = cam_fit(base, moved, 800, 600)
    x, z = 90.0, 140.0
    s0 = screen_xy(fit0, x, z)
    s1 = screen_xy(fit1, x, z)
    assert s1[0] == pytest.approx(s0[0] + 40.0)
    assert s1[1] == pytest.approx(s0[1] - 25.0)
    w0 = world_xz(fit1, s1[0], s1[1])
    assert w0[0] == pytest.approx(x)
    assert w0[1] == pytest.approx(z)


def test_smooth_zoom_steps_keep_engine_point():
    """Apple Maps-style lerp: many small zoom_toward steps still pin the cursor world point."""
    from web.iso import cam_fit, default_cam, zoom_toward

    view = IsoView(320, 960, 720)
    base = fitted_iso(view)
    cam = default_cam(320, 1.15)
    sx, sy = 410.0, 290.0
    old = cam_fit(base, cam, 960, 720)
    wx, wz = world_xz(old, sx, sy)
    target = 4.6
    for _ in range(18):
        cam = zoom_toward(base, cam, 960, 720, sx, sy, target, 0.22)
        nxt = cam_fit(base, cam, 960, 720)
        px, py = screen_xy(nxt, wx, wz)
        assert px == pytest.approx(sx, abs=1e-6)
        assert py == pytest.approx(sy, abs=1e-6)
        back = world_xz(nxt, px, py)
        assert back[0] == pytest.approx(wx)
        assert back[1] == pytest.approx(wz)
    cam = zoom_toward(base, cam, 960, 720, sx, sy, target, 1.0)
    assert cam.zoom == pytest.approx(target)
    landed = cam_fit(base, cam, 960, 720)
    px, py = screen_xy(landed, wx, wz)
    assert px == pytest.approx(sx, abs=1e-6)
    assert py == pytest.approx(sy, abs=1e-6)


def test_zoom_does_not_depend_on_units():
    from web.iso import default_cam, zoom_at

    view = IsoView(512, 1100, 700)
    base = fitted_iso(view)
    cam = default_cam(512, 1.0)
    a = zoom_at(base, cam, 1100, 700, 200, 200, 3.0)
    b = zoom_at(base, cam, 1100, 700, 200, 200, 3.0)
    assert a == b


def test_button_zoom_pins_cursor_or_visible_unit_not_centre():
    from web.iso import button_zoom_point

    assert button_zoom_point(960, 720, (80, 400), [(80, 400)]) == (80.0, 400.0)
    sx, sy = button_zoom_point(960, 720, None, [(40, 360)])
    assert sx == pytest.approx(40.0)
    assert sy == pytest.approx(360.0)
    assert (sx, sy) != (480.0, 360.0)
    cx, cy = button_zoom_point(800, 600, None, [])
    assert cx == pytest.approx(400.0)
    assert cy == pytest.approx(300.0)


def test_clamp_label_stays_inside_mobile_canvas():
    from web.iso import clamp_label

    x, y = clamp_label(8, 12, 120, 13, 390, 280, pad=8)
    assert x - 60 >= 8 - 1e-6
    assert x + 60 <= 390 - 8 + 1e-6
    assert y >= 8 + 13 - 1e-6
    assert y <= 280 - 8 + 1e-6
    x2, y2 = clamp_label(380, 4, 90, 12, 390, 280, pad=8)
    assert x2 + 45 <= 390 - 8 + 1e-6
    assert y2 >= 20 - 1e-6


def test_min_zoom_centres_map():
    from web.iso import IsoCam, ZOOM_MIN, clamp_cam, default_cam

    off = IsoCam(ZOOM_MIN, 40.0, 280.0)
    centred = clamp_cam(off, 320)
    assert centred.zoom == pytest.approx(ZOOM_MIN)
    assert centred.focus_x == pytest.approx(160.0)
    assert centred.focus_z == pytest.approx(160.0)
    mid = default_cam(320, 1.9)
    held = clamp_cam(IsoCam(1.9, 40.0, 280.0), 320)
    assert held.focus_x == pytest.approx(40.0)
    assert held.focus_z == pytest.approx(280.0)
    assert mid.focus_x == pytest.approx(160.0)
    assert ZOOM_MIN == pytest.approx(1.0)


def test_min_zoom_fills_mobile_canvas():
    from web.iso import ZOOM_MIN, cam_fit, clamp_cam, default_cam, fitted_iso, screen_xy

    view = IsoView(800, 390, 280, pad=14, headroom=18)
    base = fitted_iso(view)
    cam = clamp_cam(default_cam(800, ZOOM_MIN), 800)
    fit = cam_fit(base, cam, 390, 280)
    west = screen_xy(fit, 0, 800)
    east = screen_xy(fit, 800, 0)
    assert east[0] - west[0] > 390 * 0.7


def test_vision_ellipse_scales_with_fit():
    small = fitted_iso(IsoView(320, 400, 300))
    big = fitted_iso(IsoView(320, 800, 600))
    r0, _ = vision_ellipse(small, 80)
    r1, _ = vision_ellipse(big, 80)
    assert r1 > r0
    assert IsoFit(1, 0, 0, 1).map_size == 1
