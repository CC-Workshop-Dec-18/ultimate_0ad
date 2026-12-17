"""Pure decision functions pulled out of the FastAPI handlers."""

from __future__ import annotations

from web.app import should_start_fake
from web.config import KeyRecord
from web.routes_admin import AdminAction, apply_runner_control, apply_stub_action, parse_admin_action
from web.routes_bot import newest_accepted, upload_refusal
from web.routes_pages import entry_redirect_path
from web.routes_team import health_payload, logs_payload
from web.store import ControlBus

GAUL = KeyRecord("ccworkshop_gaul", "team", "gaul", "Gaul", "#fff", "gaul", 2)
ADMIN = KeyRecord("a" * 24, "admin", "admin", "Admin", "#fff")


def test_parse_admin_action():
    controls = ("pause", "resume")
    assert parse_admin_action("pause", controls).kind == "control"
    two_x = parse_admin_action("speed-2x", controls)
    assert (two_x.kind, two_x.speed_x, two_x.runner_body, two_x.label) == ("speed", 2.0, {"speed": 2.0}, "speed 2x")
    up = parse_admin_action("speed-up", controls)
    assert (up.speed_step, up.runner_body, up.label) == ("up", {"step": "up"}, "speed up")
    assert parse_admin_action("speed-fast", controls).http_status == 400
    assert parse_admin_action("bench-3", controls) == AdminAction("bench", "bench-3", player=3)
    for bad_seat in ("bench-x", "restore-", "starter-1e9", "bench-99"):
        assert parse_admin_action(bad_seat, controls).http_status == 400
    assert parse_admin_action("bench", controls).http_status == 404
    assert parse_admin_action("explode", controls).http_status == 404


def test_control_bus_updates():
    control = ControlBus()
    apply_runner_control(control, {"paused": True, "speed": "3", "phase": "running"})
    assert (control.paused, control.speed, control.status) == (True, 3.0, "paused")
    apply_runner_control(control, {"phase": "ended"})
    assert control.status == "ended"
    apply_stub_action(control, AdminAction("control", "resume"))
    assert (control.paused, control.status) == (False, "running")
    apply_stub_action(control, AdminAction("speed", "speed-4x", speed_x=4.0))
    assert control.speed == 4.0


def test_upload_refusal():
    assert upload_refusal(None, False, 1).http_status == 403
    assert upload_refusal(ADMIN, False, 1).http_status == 403
    locked = upload_refusal(GAUL, True, 3)
    assert locked.http_status == 423 and "round 3 is live" in locked.payload["errors"][0]
    assert upload_refusal(GAUL, False, 3) is None


def test_newest_accepted_skips_rejected():
    class Row:
        def __init__(self, status):
            self.status = status

    rows = [Row("rejected"), Row("accepted"), Row("accepted")]
    assert newest_accepted(rows) is rows[1]
    assert newest_accepted([Row("rejected")]) is None


def test_entry_redirect_and_payloads():
    assert entry_redirect_path(GAUL) == "/t/ccworkshop_gaul"
    assert entry_redirect_path(ADMIN) == "/admin/" + "a" * 24
    assert health_payload(None, 0)["has_snap"] is False
    assert health_payload({"match": "A", "map": {"name": "Valley", "size": 320}}, 2)["mapSize"] == 320
    logs = logs_payload({"match": "A", "map": {"name": "Valley"}, "rejects": [1]})
    assert logs["map"] == "Valley" and logs["errors"] == [1] and logs["feed"] == []


def test_should_start_fake():
    assert should_start_fake("always", False) and not should_start_fake("always", True)
    assert should_start_fake("auto", False) and not should_start_fake("auto", True)
    assert not should_start_fake("never", False)
