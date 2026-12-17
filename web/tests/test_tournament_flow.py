"""Tournament of rounds: match -> review (everything revealed) -> next match, ARENA_ROUNDS times."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

from web import tournament_flow as tf
from web.config import Settings
from web.round_director import Reply, RoundDirector
from web.store import Store
from web.submit_store import SubmitVault


def test_a_round_is_a_match_then_a_review_then_the_next_match():
    t = tf.started("T1", rounds_total=3, review_s=300)
    assert (t.stage, t.round, t.revealed_through) == ("match", 1, 0)
    t = tf.match_ended(t, now=100)
    assert (t.stage, t.revealed_through, tf.review_left(t, 100)) == ("review", 1, 300)
    assert tf.next_step(t, 399) == "none" and tf.next_step(t, 400) == "start_match"
    t = tf.match_began(t, tf.next_round(t), now=400)
    assert (t.stage, t.round, t.revealed_through) == ("match", 2, 1)  # round 2 is never revealed while it runs


def test_the_last_match_finishes_the_tournament_without_a_review_countdown():
    t = tf.match_ended(replace(tf.started("T1", 2, 300), round=2), now=10)
    assert (t.stage, t.revealed_through, tf.next_step(t, 10_000)) == ("finished", 2, "none")


def test_pause_freezes_the_review_and_extend_adds_two_minutes():
    t = tf.match_ended(tf.started("T1", 3, 300), now=0)
    t = tf.paused(t, now=100)
    assert tf.review_left(t, 10_000) == 200 and tf.next_step(t, 10_000) == "none"
    t = tf.extended(t, now=10_000)
    assert tf.review_left(t, 10_000) == 320
    t = tf.resumed(t, now=20_000)
    assert tf.review_left(t, 20_000) == 320 and tf.next_step(t, 20_320) == "start_match"


def test_a_pause_during_the_match_holds_the_following_review():
    t = tf.paused(tf.started("T1", 3, 300), now=0)
    t = tf.match_ended(t, now=50)
    assert tf.review_left(t, 9_999) == 300 and tf.next_step(t, 9_999) == "none"


def test_ending_the_tournament_mid_match_ends_and_reveals_that_match():
    t = tf.finished(replace(tf.started("T1", 6, 300), round=3, revealed_through=2))
    assert (t.stage, t.revealed_through) == ("finished", 3)


def test_saved_state_resumes_the_countdown_after_a_restart():
    t = tf.match_ended(tf.started("T1", 3, 300), now=1_000)
    saved = tf.to_disk(t, now=1_100, wall_now=50_000)
    back = tf.from_disk(saved, now=7, wall_now=50_060)
    assert (back.stage, back.round, back.revealed_through) == ("review", 1, 1)
    assert round(tf.review_left(back, 7)) == 140


@dataclass
class FakeRunner:
    """The runner admin API as the director sees it: phase per round, every call logged."""
    phase: str = "idle"
    round: int = 0
    calls: list[tuple[str, str, dict]] = field(default_factory=list)
    is_stub: bool = False

    def call(self, method: str, path: str, body: dict[str, Any] | None = None) -> Reply:
        self.calls.append((method, path, body or {}))
        if path == "/start":
            self.phase, self.round = "running", int((body or {})["round"])
        if path == "/end":
            self.phase = "ended"
        return Reply(True, 200, {"phase": self.phase, "round": self.round, "winner": None, "scrimmage": {"enabled": False}})


class Clock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


def director_for(tmp_path, rounds=3, review_s=60.0):
    settings = Settings()
    settings = replace(settings, tournament_rounds=rounds, review_s=review_s, round_teams=("rome", "gaul"))
    clock = Clock()
    runner = FakeRunner()
    director = RoundDirector(settings, SubmitVault(tmp_path / "league"), Store(settings), runner, clock=clock)
    return director, runner, clock


def test_director_runs_three_rounds_with_reviews_between(tmp_path):
    director, runner, clock = director_for(tmp_path)
    assert director.start_tournament().ok
    assert ("POST", "/config", {"auto_next_s": 0}) in runner.calls  # the director, not the runner, starts matches
    assert any(path == "/speed" for _, path, _ in runner.calls)
    assert (runner.round, director.revealed_through()) == (1, 0)
    director.tick()
    assert director.tournament_json()["stage"] == "match"
    runner.phase = "ended"
    director.tick()
    assert (director.tournament_json()["stage"], director.revealed_through(), director.state.round_no) == ("review", 1, 2)
    assert not director.locked  # uploads now go to match 2
    clock.now += 59
    director.tick()
    assert runner.round == 1
    clock.now += 1
    director.tick()
    assert (runner.round, director.tournament_json()["stage"], director.revealed_through()) == (2, "match", 1)
    runner.phase = "ended"
    director.tick()
    assert director.next_match_now().ok and runner.round == 3
    runner.phase = "ended"
    director.tick()
    assert (director.tournament_json()["stage"], director.revealed_through()) == ("finished", 3)
    clock.now += 10_000
    director.tick()
    assert runner.round == 3  # no fourth match


def test_director_state_survives_a_web_restart(tmp_path):
    director, runner, clock = director_for(tmp_path)
    director.start_tournament()
    runner.phase = "ended"
    director.tick()
    again = RoundDirector(director.settings, director.vault, director.store, runner, clock=clock)
    assert (again.tournament_json()["stage"], again.revealed_through(), again.state.round_no) == ("review", 1, 2)


def test_admin_end_during_a_match_ends_it_then_reveals_it(tmp_path):
    director, runner, _ = director_for(tmp_path)
    director.start_tournament()
    assert director.end_tournament().ok
    assert ("POST", "/end", {}) in runner.calls
    assert (director.tournament_json()["stage"], director.revealed_through()) == ("finished", 1)


def test_a_second_start_is_refused_while_one_runs(tmp_path):
    director, _, _ = director_for(tmp_path)
    director.start_tournament()
    reply = director.start_tournament()
    assert not reply.ok and reply.status == 409


def test_a_web_restart_mid_match_resumes_the_match_then_its_review(tmp_path):
    """The tournament lives in <vault>/tournament.json (not the DB): a new process picks up the running
    match without starting another, and moves to review when the runner reports it ended."""
    director, runner, clock = director_for(tmp_path)
    director.start_tournament()
    starts = [call for call in runner.calls if call[1] == "/start"]
    again = RoundDirector(director.settings, director.vault, director.store, runner, clock=clock)
    assert (again.tournament_json()["stage"], again.tournament_json()["round"], again.state.phase) == ("match", 1, "live")
    again.tick()
    assert [call for call in runner.calls if call[1] == "/start"] == starts  # no second start: it only polls /status
    runner.phase = "ended"
    again.tick()
    assert (again.tournament_json()["stage"], again.revealed_through()) == ("review", 1)
