from __future__ import annotations

from dataclasses import FrozenInstanceError, replace

import pytest

from web import rounds as rd
from web.submissions import Submission

TEAMS = [("sparta", "Sparta"), ("gaul", "Gaul")]


def row(team: str, stamp: str, status: str = "accepted", digest: str | None = None) -> Submission:
    h = digest or f"{team}{stamp}".ljust(12, "0")
    return Submission(
        id=f"{stamp}-{h}", team=team, time=f"2026-12-14T10:00:{stamp}.000+00:00", hash=h, size=10,
        files=("strategy.py",), status=status, errors=() if status == "accepted" else ("syntax error",),
    )


def panel(rows, opened_at=None, building=()):
    return rd.round_panel(rows, TEAMS, opened_at=opened_at, building=building)


def statuses(p):
    return {t.slug: t.status for t in p}


def test_status_none_failed_passed_building_older():
    assert statuses(panel([])) == {"sparta": "none", "gaul": "none"}
    rows = [row("sparta", "01"), row("gaul", "02", "rejected")]
    p = panel(rows)
    assert statuses(p) == {"sparta": "passed", "gaul": "failed"}
    assert p[1].errors == ("syntax error",)
    assert p[0].updated == rows[0].time
    assert statuses(panel(rows, building=["gaul"]))["gaul"] == "building"
    later = panel(rows, opened_at="2026-12-14T10:00:30.000+00:00")
    assert statuses(later) == {"sparta": "older", "gaul": "none"}


def test_latest_upload_decides_status():
    rows = [row("sparta", "01"), row("sparta", "02", "rejected")]
    assert statuses(panel(rows))["sparta"] == "failed"
    rows.append(row("sparta", "03"))
    assert statuses(panel(rows))["sparta"] == "passed"


def test_all_passing_needs_every_team():
    assert not rd.all_passing(panel([row("sparta", "01")]))
    assert not rd.all_passing(())
    assert rd.all_passing(panel([row("sparta", "01"), row("gaul", "02")]))


def test_pins_newest_accepted_else_starter():
    rows = [row("sparta", "01"), row("sparta", "02"), row("sparta", "03", "rejected")]
    pins = rd.pins_for(rows, ["sparta", "gaul"], {rows[1].id: "/league/sparta/02/bot"})
    assert pins[0].upload_id == rows[1].id and pins[0].source == "bot" and pins[0].path == "/league/sparta/02/bot"
    assert (pins[1].source, pins[1].sha) == ("starter", "")


def test_countdown_arms_fires_and_disarms():
    state = rd.RoundState(countdown_s=15)
    ready = panel([row("sparta", "01"), row("gaul", "02")])
    one = panel([row("sparta", "01")])
    armed = rd.plan_round(state, ready, 100.0)
    assert armed.state.countdown_deadline == 115.0 and not armed.start
    assert rd.plan_round(armed.state, ready, 114.9).start is False
    assert rd.countdown_left(armed.state, 110.0) == 5.0
    fired = rd.plan_round(armed.state, ready, 115.0)
    assert fired.start and fired.state.countdown_deadline is None
    off = rd.plan_round(armed.state, one, 105.0)
    assert off.state.countdown_deadline is None and not off.start


def test_cancel_holds_until_a_new_passing_bot():
    state = rd.RoundState(countdown_s=5)
    ready = panel([row("sparta", "01"), row("gaul", "02")])
    armed = rd.plan_round(state, ready, 0.0).state
    held = rd.cancel_countdown(armed, ready)
    assert held.countdown_deadline is None
    assert rd.plan_round(held, ready, 1.0).state.countdown_deadline is None
    changed = panel([row("sparta", "01"), row("gaul", "02"), row("gaul", "03")])
    assert rd.plan_round(held, changed, 2.0).state.countdown_deadline == 7.0


def test_no_countdown_when_locked_or_auto_start_off():
    ready = panel([row("sparta", "01"), row("gaul", "02")])
    live = rd.RoundState(phase="live")
    assert rd.plan_round(live, ready, 0.0).state.countdown_deadline is None
    off = rd.RoundState(auto_start=False)
    assert rd.plan_round(off, ready, 0.0).state.countdown_deadline is None
    armed = replace(rd.RoundState(), countdown_deadline=9.0)
    assert rd.plan_round(replace(armed, phase="live"), ready, 1.0).state.countdown_deadline is None


def test_start_failure_unlocks_and_does_not_retry():
    ready = panel([row("sparta", "01"), row("gaul", "02")])
    state = rd.begin_start(rd.RoundState(), ())
    assert state.locked
    failed = rd.start_failed(state, "runner down", ready)
    assert not failed.locked and failed.last_error == "runner down"
    assert rd.plan_round(failed, ready, 0.0).state.countdown_deadline is None


def test_next_round_unlocks_and_resets_window():
    live = rd.start_succeeded(rd.begin_start(rd.RoundState(round_no=2), ()))
    nxt = rd.open_next_round(live, "2026-12-14T11:00:00.000+00:00")
    assert (nxt.round_no, nxt.phase, nxt.locked, nxt.opened_at) == (3, "open", False, "2026-12-14T11:00:00.000+00:00")


def test_dataclasses_are_frozen():
    with pytest.raises(FrozenInstanceError):
        rd.RoundState().round_no = 9  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        panel([])[0].status = "passed"  # type: ignore[misc]


def test_upload_during_a_live_round_counts_for_the_next_round():
    """Mason: code changes go in next rounds. The next round opens at the moment the last one was pinned."""
    live = rd.start_succeeded(rd.begin_start(rd.RoundState(round_no=1), (), pinned_at="2026-12-14T10:00:10.000+00:00"))
    nxt = rd.open_next_round(live, "2026-12-14T10:30:00.000+00:00")
    assert (nxt.round_no, nxt.opened_at, nxt.pinned_at) == (2, "2026-12-14T10:00:10.000+00:00", None)
    during = [row("sparta", "20"), row("gaul", "05")]
    assert statuses(panel(during, opened_at=nxt.opened_at)) == {"sparta": "passed", "gaul": "older"}


def test_pins_ignore_uploads_from_before_the_team_joined():
    rows = [row("sparta", "01"), row("sparta", "30")]
    pins = rd.pins_for(rows, ["sparta"], joined_at={"sparta": "2026-12-14T10:00:20.000+00:00"})
    assert pins[0].upload_id == rows[1].id
    fresh = rd.pins_for(rows[:1], ["sparta"], joined_at={"sparta": "2026-12-14T10:00:20.000+00:00"})
    assert fresh[0].source == "starter"


def test_empty_slot_gets_the_starter_or_sits_out():
    rows = [row("gaul", "01")]
    filled = rd.pins_for(rows, ["sparta", "gaul"], joined_at={})
    assert [p.source for p in filled] == ["starter", "bot"]  # a per-slot key's upload still plays
    sitting = rd.pins_for(rows, ["sparta", "gaul"], joined_at={"gaul": "2026-12-14T10:00:00.000+00:00"}, empty_slot_mode="sit_out")
    assert [p.source for p in sitting] == ["idle", "bot"]
    joined_late = rd.pins_for(rows, ["gaul"], joined_at={"gaul": "2026-12-14T10:00:30.000+00:00"}, empty_slot_mode="sit_out")
    assert [p.source for p in joined_late] == ["starter"]  # a team that joined plays, never sits out


def test_join_and_upload_times_compare_as_instants_not_text():
    """Rehearsal bug: a team that joined at ...43Z and uploaded at ...43.711+00:00 got the starter bot."""
    upload = replace(row("persia", "43"), time="2026-12-17T16:29:43.711+00:00")
    pins = rd.pins_for([upload], ["persia"], joined_at={"persia": "2026-12-17T16:29:43Z"})
    assert pins[0].source == "bot"
    assert rd.is_at_or_after("2026-12-17T16:29:43.711+00:00", "2026-12-17T16:29:43Z")
    assert not rd.is_at_or_after("2026-12-17T16:29:42.999+00:00", "2026-12-17T16:29:43Z")
