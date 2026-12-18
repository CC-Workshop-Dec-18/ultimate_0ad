"""Pure decision functions pulled out of the FastAPI handlers."""

from __future__ import annotations

from web.app import should_start_fake
from web.config import KeyRecord
from web.routes_admin import AdminAction, apply_runner_control, apply_stub_action, parse_admin_action
from types import SimpleNamespace

from web.routes_bot import may_upload_files, newest_accepted, queue_note, queued_for_round, upload_team, uploader_name
from web.submissions import Submission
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


def test_a_file_upload_names_its_team_and_needs_the_admin_key():
    settings = SimpleNamespace(keys={GAUL.key: GAUL, ADMIN.key: ADMIN})
    assert upload_team(settings, "gaul") is GAUL and upload_team(settings, "GAUL") is GAUL
    assert upload_team(settings, "atlantis") is None and upload_team(settings, "") is None
    assert may_upload_files(settings, ADMIN.key)
    assert not any(may_upload_files(settings, key) for key in (GAUL.key, "gaul", "", "nope"))


def test_uploader_name_is_optional_but_must_be_a_name():
    assert uploader_name("") == ("", None)
    assert uploader_name("  Ada ") == ("Ada", None)
    assert uploader_name("ada@example.com")[1] is not None
    assert uploader_name("<b>Ada</b>")[1] is not None


def test_the_upload_reply_says_it_plays_unless_someone_submits_again():
    row = Submission("u1", "gaul", "2026-12-18T17:41:05Z", "ab", 3, ("strategy.py",), "accepted", uploaded_by="Ada")
    note = queue_note(row, 4)
    assert note.startswith("Submitted by Ada at ") and note.endswith(
        "This is your team's bot for round 4 unless someone on your team submits again before it starts.")
    assert "someone" in queue_note(Submission("u2", "gaul", "2026-12-18T17:41:05Z", "ab", 3, (), "accepted"), 4)
    assert queue_note(Submission("u3", "gaul", "2026-12-18T17:41:05Z", "", 3, (), "rejected"), 4).startswith("not queued")


def test_upload_during_a_live_round_waits_for_the_next_round():
    assert queued_for_round(is_locked=True, round_number=3) == 4
    assert queued_for_round(is_locked=False, round_number=3) == 3


def test_newest_accepted_skips_rejected():
    class Row:
        def __init__(self, status):
            self.status = status

    rows = [Row("rejected"), Row("accepted"), Row("accepted")]
    assert newest_accepted(rows) is rows[1]
    assert newest_accepted([Row("rejected")]) is None


def test_entry_redirect_and_payloads():
    assert entry_redirect_path(GAUL) == "/team/gaul"
    assert entry_redirect_path(ADMIN) == "/admin/" + "a" * 24
    assert health_payload(None, 0)["has_snap"] is False
    assert health_payload({"match": "A", "map": {"name": "Valley", "size": 320}}, 2)["mapSize"] == 320
    logs = logs_payload({"match": "A", "map": {"name": "Valley"}, "rejects": [1]})
    assert logs["map"] == "Valley" and logs["errors"] == [1] and logs["feed"] == []


def test_should_start_fake():
    assert should_start_fake("always", False) and not should_start_fake("always", True)
    assert should_start_fake("auto", False) and not should_start_fake("auto", True)
    assert not should_start_fake("never", False)


def test_the_round_of_a_bot_comes_from_the_pins_that_happened_not_the_clock():
    from web.routes_bot import bot_round

    pinned = {1: frozenset({"a"}), 2: frozenset({"b"})}
    assert bot_round("b", pinned, is_live=True) == (2, "playing")  # uploaded 5 s before round 2 started: it plays it
    assert bot_round("b", pinned, is_live=False) == (2, "played")
    assert bot_round("c", pinned, is_live=True) == (3, "queued")  # uploaded during round 2: the next one
    assert bot_round("c", pinned, is_live=False) == (3, "queued")  # uploaded in the review after round 2
    assert bot_round("a", {}, is_live=False) == (1, "queued")
    assert "playing round 2 now" in queue_note(Submission("b", "gaul", "2026-12-18T17:41:05Z", "ab", 3, (), "accepted"), 2, "playing")


def test_pins_from_an_earlier_tournament_do_not_count(tmp_path):
    import json

    from web.routes_bot import read_pinned

    for number, tournament_id, upload in ((1, "t-new", "u1"), (2, "t-old", "u9"), (3, "t-old", "u8")):
        (tmp_path / "rounds" / str(number)).mkdir(parents=True)
        body = {"round": number, "tournament_id": tournament_id, "pins": [{"team": "rome", "sha": "x", "path": "p", "source": "bot", "upload_id": upload}]}
        (tmp_path / "rounds" / str(number) / "pins.json").write_text(json.dumps(body))
    assert read_pinned(tmp_path, "t-new") == {1: frozenset({"u1"})}
    assert set(read_pinned(tmp_path, None)) == {1, 2, 3}
