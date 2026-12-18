"""Before a round: prompt → delivered → picked up → bot, stuck rows, Resend, the summary line (web/round_readiness.py)."""

from __future__ import annotations

import sys
from pathlib import Path

from web import round_readiness as rr
from web.keys import by_role, by_slug
from web.tests.test_round_reveal import tournament_app  # noqa: F401 - the shared fixture

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import team_watcher as tw  # noqa: E402
from web.tests.test_prompts import join

NOW = rr.epoch_of("2026-12-18T20:10:00+00:00")


def row(team, status="waiting", prompt_id=None, sent=None):
    return {"team": team, "status": status, "prompt_id": prompt_id, "sent": sent}


def test_the_summary_and_each_teams_steps():
    rows = [row("rome", "ready", "P1", "2026-12-18T20:00:00+00:00"), row("gaul", "writing", "P2", "2026-12-18T20:05:00+00:00"),
            row("sparta", "queued", "P3", "2026-12-18T20:05:00+00:00"), row("athens")]
    beat = {"time": NOW - 5, "teams": {
        "rome": {"agent": "idle", "prompt_id": "P1", "delivered_at": "2026-12-18T20:00:02+00:00", "picked_at": "2026-12-18T20:00:05+00:00"},
        "gaul": {"agent": "working", "prompt_id": "P2", "delivered_at": "2026-12-18T20:06:00+00:00"},
        "sparta": {"agent": "missing", "prompt_id": None},
        "athens": {"agent": "idle"}}}
    out = rr.readiness(rows, beat, {"gaul": "x"}, NOW)
    assert out["summary"] == {"teams": 4, "prompts": 3, "ready": 1, "agents_online": 3, "watcher_online": True, "watcher_seen_s": 5.0}
    by = {r["team"]: r for r in out["teams"]}
    assert by["rome"]["picked_at"] == "2026-12-18T20:00:05+00:00" and not by["rome"]["stuck"]
    assert by["gaul"]["stuck"] and by["gaul"]["stuck_reason"] == "still writing after 4 min" and by["gaul"]["resend_pending"]
    assert by["sparta"]["stuck"] and "offline" in by["sparta"]["stuck_reason"] and by["sparta"]["delivered_at"] is None
    assert not by["athens"]["stuck"]  # no prompt: nothing to resend


def test_an_undelivered_prompt_is_stuck_after_three_minutes_and_a_dead_watcher_knows_nothing():
    rows = [row("rome", "queued", "P1", "2026-12-18T20:06:30+00:00"), row("gaul", "queued", "P2", "2026-12-18T20:08:00+00:00")]
    beat = {"time": NOW, "teams": {"rome": {"agent": "idle"}, "gaul": {"agent": "idle", "prompt_id": "OLD", "delivered_at": "2026-12-18T19:00:00+00:00"}}}
    by = {r["team"]: r for r in rr.readiness(rows, beat, {}, NOW)["teams"]}
    assert by["rome"]["stuck_reason"] == "not delivered to its agent after 3 min"
    assert not by["gaul"]["stuck"] and by["gaul"]["delivered_at"] is None  # the watcher's times are for another prompt
    dead = rr.readiness(rows, {"time": NOW - 120, "teams": beat["teams"]}, {}, NOW)
    assert dead["summary"]["agents_online"] == 0 and not dead["summary"]["watcher_online"] and not any(r["stuck"] for r in dead["teams"])
    assert rr.pending_resends({"rome": "2026-12-18T20:00", "gaul": "2026-12-18T20:05"}, {"rome": {"resend_seen": "2026-12-18T20:00"}}) == {"gaul": "2026-12-18T20:05"}


def test_the_watcher_reports_and_resends_only_new_requests():
    state = {"prompt_id": "P1", "status": "writing", "delivered_iso": "d", "picked_iso": None, "resend_seen": "a"}
    assert tw.heartbeat_row(state, "working") == {"agent": "working", "prompt_id": "P1", "status": "writing", "delivered_at": "d",
                                                   "picked_at": None, "resend_seen": "a"}
    assert tw.resends_to_do({"rome": "a", "gaul": "b"}, {"rome": {"resend_seen": "a"}}) == ["gaul"]


def test_heartbeat_resend_and_the_admin_view(tournament_app, settings):
    admin = {"X-Team-Key": by_role(settings, "admin").key}
    team = {"X-Team-Key": by_slug(settings, "gaul").key}
    join(tournament_app, "Ana", "gaul")  # only people on a team may send its prompt
    assert tournament_app.post("/api/prompt", json={"team": "gaul", "name": "Ana", "prompt": "Rush at 5:00."}).status_code == 200
    beat = {"teams": {"gaul": {"agent": "working", "prompt_id": "x", "delivered_at": None, "bogus": "dropped"}, "nowhere": {"agent": "idle"}}}
    for path, body in (("/api/admin/watcher", beat), ("/api/admin/generations/resend", {"team": "gaul"})):
        assert tournament_app.post(path, json=body).status_code == 403 and tournament_app.post(path, headers=team, json=body).status_code == 403
    assert tournament_app.post("/api/admin/watcher", headers=admin, json=beat).json() == {"ok": True, "resends": {}}
    view = tournament_app.get("/api/admin/generations", headers=admin).json()
    gaul = next(r for r in view["teams"] if r["team"] == "gaul")
    assert gaul["agent"] == "working" and gaul["agent_online"] and gaul["prompt_id"] and view["summary"]["prompts"] == 1
    assert view["summary"]["agents_online"] == 1 and view["summary"]["watcher_online"]
    assert tournament_app.post("/api/admin/generations/resend", headers=admin, json={"team": "rome"}).status_code == 409  # no prompt
    asked = tournament_app.post("/api/admin/generations/resend", headers=admin, json={"team": "gaul"}).json()
    assert asked["ok"] and next(r for r in tournament_app.get("/api/admin/generations", headers=admin).json()["teams"] if r["team"] == "gaul")["resend_pending"]
    assert tournament_app.post("/api/admin/watcher", headers=admin, json=beat).json()["resends"] == {"gaul": asked["asked"]}
    done = {"teams": {"gaul": {"agent": "working", "resend_seen": asked["asked"]}}}
    assert tournament_app.post("/api/admin/watcher", headers=admin, json=done).json()["resends"] == {}


def test_a_team_keeps_its_newest_ready_bot_from_an_earlier_round_of_this_tournament():
    from web.prompt_store import Generation, Prompt, belongs_to

    def prompt(pid, tournament):
        return Prompt(pid, "rome", "Ana", tournament, 1, "2026-12-18T20:00:00", "x", "s")

    def gen(pid, team, rnd, status="ready"):
        return Generation(pid, team, rnd, status, "2026-12-18T20:01:00")

    prompts = [prompt("A", "T20261218-190000"), prompt("B", "T20261218-190000"), prompt("C", "T20261218-190000"), prompt("OLD", "T20261217-190000")]
    gens = [gen("A", "rome", 1), gen("B", "gaul", 1, "failed"), gen("C", "athens", 2), gen("OLD", "sparta", 1)]
    assert rr.kept_rounds(prompts, gens, "T20261218-190000", 2, belongs_to) == {"rome": 1}  # athens' round 2 is the upcoming one
    assert rr.kept_rounds(prompts, gens, "T20261218-190000", 3, belongs_to) == {"rome": 1, "athens": 2}
