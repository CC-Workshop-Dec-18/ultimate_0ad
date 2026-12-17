import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

LIVE = Path(__file__).resolve().parent.parent / "live"
if str(LIVE) not in sys.path:
    sys.path.insert(0, str(LIVE))

import ctl as cli  # noqa: E402
import live_admin  # noqa: E402
import match_ctl as mc  # noqa: E402


def running(round_no: int = 1, match_no: int = 1, **kw) -> mc.Control:
    return mc.Control(phase="running", round_no=round_no, match_no=match_no, **kw)


class RulesTests(unittest.TestCase):
    def test_start_pins_and_resets(self) -> None:
        pins = {"sparta": {"sha": "aa", "path": "/l/a"}, "gaul": {"sha": "bb"}}
        out = mc.apply_command(mc.Control(), mc.Command("start", {"round": 3, "pins": pins}), 5.0)
        self.assertEqual(out.effect, "reset")
        self.assertEqual(out.control.match_id, "R3-M1")
        self.assertEqual(out.control.phase, "starting")
        self.assertEqual({p.team: p.sha for p in out.control.pins}, {"sparta": "aa", "gaul": "bb"})
        self.assertEqual(out.control.generation, 1)

    def test_next_and_restart_ids(self) -> None:
        nxt = mc.apply_command(running(2, 1), mc.Command("next", {}), 1.0)
        self.assertEqual(nxt.control.match_id, "R2-M2")
        self.assertEqual(nxt.effect, "reset")
        again = mc.apply_command(running(2, 2), mc.Command("restart", {}), 1.0)
        self.assertEqual(again.control.match_id, "R2-M2")
        self.assertEqual(again.control.generation, 1)

    def test_pause_resume_do_not_reset(self) -> None:
        p = mc.apply_command(running(), mc.Command("pause", {}), 1.0)
        self.assertTrue(p.control.paused)
        self.assertIsNone(p.effect)
        r = mc.apply_command(p.control, mc.Command("resume", {}), 2.0)
        self.assertFalse(r.control.paused)

    def test_speed_clamp_and_ladder(self) -> None:
        self.assertEqual(mc.step_speed(1.0, "up"), 2.0)
        self.assertEqual(mc.step_speed(2.0, "down"), 1.0)
        self.assertEqual(mc.step_speed(16.0, "up"), 16.0)
        self.assertEqual(mc.step_speed(0.5, "down"), 0.5)
        out = mc.apply_command(running(), mc.Command("speed", {"speed": 99}), 0)
        self.assertEqual(out.control.speed, 16.0)
        bad = mc.apply_command(running(), mc.Command("speed", {"speed": "fast"}), 0)
        self.assertFalse(bad.ok)

    def test_end_needs_a_match_and_blocks_auto_next(self) -> None:
        self.assertFalse(mc.apply_command(mc.Control(), mc.Command("end", {}), 0).ok)
        ended = mc.apply_command(running(auto_next_s=10), mc.Command("end", {}), 100.0).control
        self.assertEqual(ended.phase, "ended")
        self.assertFalse(mc.is_auto_next_due(ended, 500.0))

    def test_auto_next_waits_the_configured_delay_after_a_win(self) -> None:
        won = mc.note_win(running(auto_next_s=10), "Sparta", 50.0)
        self.assertEqual(mc.auto_next_in(won, 54.0), 6.0)
        self.assertIsNone(mc.tick(won, 59.9).effect)
        out = mc.tick(won, 60.0)
        self.assertEqual(out.effect, "reset")
        self.assertEqual(out.control.match_id, "R1-M2")
        self.assertEqual(out.control.last_action, "auto next match")

    def test_auto_next_off_with_negative_delay_never_without_a_win(self) -> None:
        self.assertIsNone(mc.tick(running(auto_next_s=0), 1e9).effect)
        won = mc.note_win(running(auto_next_s=-1), "Gaul", 0.0)
        self.assertIsNone(mc.tick(won, 1e9).effect)

    def test_auto_next_zero_means_off_after_a_win(self) -> None:
        """ARENA_AUTO_NEXT=0 must not start the next match (dress rehearsal follow-up)."""
        won = mc.note_win(running(auto_next_s=0), "Gaul", 0.0)
        self.assertIsNone(mc.tick(won, 1e9).effect)
        self.assertIsNone(mc.auto_next_in(won, 1e9))

    def test_measured_speed_counts_only_unpaused_wall_time(self) -> None:
        tally = mc.tally_after(mc.PaceTally(), 100.0, False)
        tally = mc.tally_after(tally, 110.0, False)  # 10 s running
        tally = mc.tally_after(tally, 130.0, True)  # 20 s paused: not counted
        tally = mc.tally_after(tally, 140.0, False)  # 10 s running
        self.assertEqual(tally.unpaused_wall_s, 20.0)
        self.assertEqual(mc.measured_speed(tally, 160.0), 8.0)
        self.assertIsNone(mc.measured_speed(mc.PaceTally(), 5.0))

    def test_stale_generation_cannot_mark_running_or_failed(self) -> None:
        starting = mc.apply_command(mc.Control(), mc.Command("start", {}), 0).control
        newer = mc.apply_command(starting, mc.Command("restart", {}), 1).control
        self.assertEqual(mc.note_started(newer, starting.generation).phase, "starting")
        self.assertEqual(mc.note_started(newer, newer.generation).phase, "running")
        failed = mc.note_failed(newer, newer.generation, "boom", 2)
        self.assertEqual((failed.phase, failed.error), ("idle", "boom"))

    def test_pace_sleep_and_rate(self) -> None:
        pace = mc.rebase_pace(100.0, 10.0, 2.0)
        self.assertEqual(mc.pace_sleep(pace, 100.0, 12.0), mc.MAX_SLEEP_S)
        self.assertAlmostEqual(mc.pace_sleep(pace, 100.5, 10.5), 0.0)
        self.assertEqual(mc.pace_sleep(pace, 200.0, 11.0), 0.0)
        samples = mc.push_sample(mc.push_sample((), 0.0, 0.0), 2.0, 4.0)
        self.assertEqual(mc.measured_rate(samples), 2.0)
        self.assertEqual(mc.push_sample(samples, 3.0, 1.0), ((3.0, 1.0),))


class FakeEngine:
    """Costs real wall time per step, like the RL interface. 0.2 sim s per turn."""

    def __init__(self, cost_s: float = 0.02) -> None:
        self.t = 0.0
        self.cost_s = cost_s

    def step(self) -> float:
        time.sleep(self.cost_s)
        self.t += 0.2
        return self.t


def run_loop(controller: live_admin.LiveController, engine: FakeEngine, stop: threading.Event) -> None:
    """Same shape as play_match: pause skips the step, pace_sleep sets the speed."""
    pace = mc.rebase_pace(time.monotonic(), engine.t, controller.snapshot().speed)
    shown = controller.snapshot().speed
    while not stop.is_set():
        cur = controller.snapshot()
        if cur.speed != shown:
            shown = cur.speed
            pace = mc.rebase_pace(time.monotonic(), engine.t, cur.speed)
        if cur.paused:
            time.sleep(0.01)
            pace = mc.rebase_pace(time.monotonic(), engine.t, cur.speed)
            continue
        controller.progress(engine.step())
        time.sleep(mc.pace_sleep(pace, time.monotonic(), engine.t))


class SpeedTests(unittest.TestCase):
    def measure(self, controller: live_admin.LiveController, seconds: float) -> float:
        time.sleep(1.0)
        start_t = controller.status()["sim_t"]
        w0 = time.monotonic()
        time.sleep(seconds)
        return (controller.status()["sim_t"] - start_t) / (time.monotonic() - w0)

    def test_speed_changes_sim_seconds_per_wall_second(self) -> None:
        controller = live_admin.LiveController()
        stop = threading.Event()
        engine = FakeEngine()
        controller.submit(mc.Command("start", {}), wait_s=0)
        controller.take_reset()
        controller.started(controller.snapshot().generation)
        th = threading.Thread(target=run_loop, args=(controller, engine, stop), daemon=True)
        th.start()
        try:
            rates = {}
            for speed in (1.0, 2.0, 4.0):
                code, _ = live_admin.dispatch(controller, "POST", "/speed", {"speed": speed})
                self.assertEqual(code, 200)
                rates[speed] = self.measure(controller, 2.0)
            code, body = live_admin.dispatch(controller, "POST", "/speed", {"step": "down"})
            self.assertEqual(body["speed"], 2.0)
            for speed, rate in rates.items():
                self.assertAlmostEqual(rate / speed, 1.0, delta=0.15, msg=f"{speed}x measured {rate:.2f}")
            self.assertGreater(rates[4.0], 3.0 * rates[1.0])
        finally:
            stop.set()
            th.join(2)

    def test_pause_really_stops_sim_time(self) -> None:
        controller = live_admin.LiveController()
        stop = threading.Event()
        engine = FakeEngine()
        controller.submit(mc.Command("start", {}), wait_s=0)
        controller.take_reset()
        threading.Thread(target=run_loop, args=(controller, engine, stop), daemon=True).start()
        try:
            time.sleep(0.6)
            live_admin.dispatch(controller, "POST", "/pause", {})
            time.sleep(0.1)
            frozen = engine.t
            time.sleep(0.6)
            self.assertEqual(engine.t, frozen)
            live_admin.dispatch(controller, "POST", "/resume", {})
            time.sleep(0.6)
            self.assertGreater(engine.t, frozen)
        finally:
            stop.set()


class DispatchTests(unittest.TestCase):
    def test_reset_with_no_game_thread_is_a_visible_failure(self) -> None:
        events: list[tuple[str, str]] = []
        controller = live_admin.LiveController(on_event=lambda k, t: events.append((k, t)))
        code, body = live_admin.dispatch(controller, "POST", "/start", {"round": 1}, wait_s=0.3)
        self.assertEqual(code, 504)
        self.assertFalse(body["ok"])
        self.assertIn("did not pick up", body["error"])
        self.assertEqual(body["phase"], "idle")
        self.assertTrue(any(k == "engine" for k, _ in events))

    def test_start_reaches_game_thread_and_reports_running(self) -> None:
        controller = live_admin.LiveController()
        seen: list[mc.Control] = []

        def game() -> None:
            for _ in range(100):
                got = controller.take_reset()
                if got:
                    seen.append(got)
                    controller.started(got.generation)
                    return
                time.sleep(0.01)

        th = threading.Thread(target=game)
        th.start()
        code, body = live_admin.dispatch(controller, "POST", "/start", {"round": 2, "pins": {"sparta": {"sha": "ab"}}})
        th.join(2)
        self.assertEqual(code, 200)
        self.assertEqual(seen[0].match_id, "R2-M1")
        self.assertEqual(controller.status()["phase"], "running")
        self.assertEqual(body["pins"][0]["sha"], "ab")

    def test_routes_and_errors(self) -> None:
        controller = live_admin.LiveController()
        self.assertEqual(live_admin.dispatch(controller, "GET", "/status")[0], 200)
        self.assertEqual(live_admin.dispatch(controller, "GET", "/matches/A/status")[0], 200)
        self.assertEqual(live_admin.dispatch(controller, "POST", "/nope")[0], 404)
        self.assertEqual(live_admin.dispatch(controller, "POST", "/end")[0], 409)
        self.assertEqual(live_admin.dispatch(controller, "POST", "/matches/A/pause")[0], 200)
        self.assertEqual(live_admin.dispatch(controller, "POST", "/config", {"auto_next_s": 7})[1]["auto_next_s"], 7.0)


class CliTests(unittest.TestCase):
    def test_pins_from_league(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            league = Path(tmp)
            bot = league / "submissions" / "sparta" / "20260101T000000000000Z-abc123" / "bot"
            bot.mkdir(parents=True)
            (league / "active").mkdir()
            (league / "active" / "sparta").symlink_to(bot)
            pins = cli.pins_from_league(league, ["sparta", "gaul"])
            self.assertEqual(pins["sparta"]["sha"], "abc123")
            self.assertEqual(pins["sparta"]["source"], "bot")
            self.assertEqual(pins["gaul"]["source"], "starter")

    def test_build_request(self) -> None:
        self.assertEqual(cli.build_request(["next"]), ("POST", "/next", {}))
        self.assertEqual(cli.build_request(["end"]), ("POST", "/end", {}))
        self.assertEqual(cli.build_request(["speed", "2"]), ("POST", "/speed", {"speed": 2.0}))
        self.assertEqual(cli.build_request(["speed", "up"]), ("POST", "/speed", {"step": "up"}))
        method, path, body = cli.build_request(["start", "4"], Path("/nonexistent"), ["a"])
        self.assertEqual((method, path, body["round"]), ("POST", "/start", 4))
        with self.assertRaises(ValueError):
            cli.build_request(["bogus"])


if __name__ == "__main__":
    unittest.main()
