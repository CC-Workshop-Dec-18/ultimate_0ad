import json
import sys
import tempfile
import unittest
from pathlib import Path

LIVE = Path(__file__).resolve().parent.parent / "live"
if str(LIVE) not in sys.path:
    sys.path.insert(0, str(LIVE))

import history_rows as hr  # noqa: E402
import history_sink  # noqa: E402

try:
    import arena  # noqa: F401
    HAVE_ARENA = True
except ImportError:
    HAVE_ARENA = False

TEAMS = [
    {"slug": "sparta", "name": "Sparta", "color": "#D9561F", "civ": "spart", "player": 1},
    {"slug": "gaul", "name": "Gaul", "color": "#2F6FDE", "civ": "gaul", "player": 2},
]


def unit(i, cls=("infantry", "melee")):
    return {"id": i, "kind": cls[0], "cls": list(cls), "x": 1.0, "z": 2.0, "hp": 1.0}


def cc(i):
    return {"id": i, "kind": "civic_centre", "x": 0.0, "z": 0.0, "hp": 1.0}


def view(slug, name, units, buildings, res=None, pop=None, eng=None):
    return hr.TeamView(slug, name, len(units) if pop is None else pop, tuple(units), tuple(buildings), res or {}, eng)


class RowsTests(unittest.TestCase):
    def test_first_sample_only_seeds(self) -> None:
        v = [view("sparta", "Sparta", [unit(1)], [cc(100)]), view("gaul", "Gaul", [unit(2)], [cc(200)])]
        track, events = hr.advance_track(hr.Track(), v)
        self.assertEqual((events, dict(track.losses)), ((), {}))

    def test_losses_kills_and_cc_event(self) -> None:
        a = [view("sparta", "Sparta", [unit(1), unit(2)], [cc(100)], {"food": 10}), view("gaul", "Gaul", [unit(3)], [cc(200)], {"food": 0})]
        t0, _ = hr.advance_track(hr.Track(), a)
        b = [view("sparta", "Sparta", [unit(1)], [cc(100)], {"food": 35}), view("gaul", "Gaul", [], [], {"food": 0})]
        t1, ev = hr.advance_track(t0, b)
        self.assertEqual(t1.losses, {"sparta": 1, "gaul": 1})
        self.assertEqual(t1.kills, {"gaul": 1, "sparta": 1})
        self.assertEqual(len(ev), 1)
        self.assertEqual((ev[0].team, ev[0].kind), ("gaul", "game"))
        self.assertEqual(dict(ev[0].data), {"building": "civic_centre", "by": "sparta", "id": 200})
        self.assertEqual(t1.gathered["sparta"]["food"], 25)

    def test_three_teams_name_no_killer(self) -> None:
        v0 = [view(s, s, [unit(i)], [cc(10 + i)]) for i, s in enumerate("abc")]
        t0, _ = hr.advance_track(hr.Track(), v0)
        v1 = [view("a", "a", [unit(0)], [cc(10)]), view("b", "b", [], []), view("c", "c", [unit(2)], [cc(12)])]
        t1, ev = hr.advance_track(t0, v1)
        self.assertIsNone(ev[0].data["by"])
        self.assertEqual(dict(t1.kills), {})

    def test_stat_json_shape_and_engine_override(self) -> None:
        v = [view("sparta", "Sparta", [unit(1), unit(2, ("worker",))], [cc(1)], eng={"enemyUnitsKilled": 7, "unitsLost": 3, "percentMapControlled": 12.5, "resourcesGathered": {"food": 100, "wood": 5}})]
        row = hr.stat_rows(hr.Track(), v)[0].json
        self.assertEqual(row["enemyUnitsKilled"], 7)
        self.assertEqual(row["unitsLost"], 3)
        self.assertEqual(row["percentMapControlled"], 12.5)
        self.assertEqual(row["resourcesGathered"], {"food": 100, "wood": 5, "stone": 0, "metal": 0})
        self.assertEqual((row["pop"], row["army"], row["buildings"]), (2, 1, 1))

    def test_engine_gathered_beats_delta_fallback(self) -> None:
        t0, _ = hr.advance_track(hr.Track(), [view("a", "A", [], [], {"food": 0})])
        t1, _ = hr.advance_track(t0, [view("a", "A", [], [], {"food": 500})])
        fallback = hr.stat_rows(t1, [view("a", "A", [], [])])[0].json["resourcesGathered"]["food"]
        self.assertEqual(fallback, 500)
        eng = {"resourcesGathered": {"food": 900}, "enemyUnitsKilled": 4}
        row = hr.stat_rows(t1, [view("a", "A", [], [], eng=eng)])[0].json
        self.assertEqual((row["resourcesGathered"]["food"], row["enemyUnitsKilled"]), (900, 4))

    def test_engine_stats_fetched_exactly_when_a_row_is_written(self) -> None:
        for last, t, won in [(None, 0, False), (10, 12, False), (10, 15, False), (10, 12, True), (100, 2, False)]:
            self.assertEqual(hr.needs_engine_stats(last, t, 5, won), won or hr.should_sample(last, t, 5))
        self.assertFalse(hr.needs_engine_stats(10, 12, 5, False))

    def test_army_classes_are_arena_history_classes(self) -> None:
        for cls in ("siege", "hero", "champion", "ranged", "melee", "cavalry"):
            self.assertTrue(hr.is_military([cls]), cls)
        self.assertFalse(hr.is_military(["infantry"]))
        self.assertFalse(hr.is_military(["worker"]))
        self.assertEqual(set(hr.MILITARY), {"melee", "ranged", "siege", "champion", "cavalry", "hero"})
        if HAVE_ARENA:
            from arena.history import MILITARY_CLASSES

            self.assertIs(hr.MILITARY, MILITARY_CLASSES)

    def test_template_tokens(self) -> None:
        tok = hr.template_class_tokens
        self.assertEqual(tok("units/spart_infantry_spearman_b"), ("melee",))
        self.assertEqual(tok("units/gaul_infantry_javelinist_b"), ("ranged",))
        self.assertEqual(tok("units/gaul_cavalry_swordsman_b"), ("melee", "cavalry"))
        self.assertEqual(tok("units/spart_champion_infantry_spear"), ("champion", "melee"))
        self.assertEqual(tok("units/mace_siege_oxybeles_packed"), ("siege",))
        self.assertEqual(tok("units/spart_support_female_citizen"), ())

    def test_snapshot_is_team_scoped(self) -> None:
        v = [view("sparta", "Sparta", [unit(1)], [cc(1)])]
        snap = hr.snap_rows(v)[0].json
        self.assertEqual(set(snap), {"me", "units", "buildings"})
        self.assertEqual(snap["me"], {"pop": 1})
        self.assertEqual(snap["units"][0]["cls"], ["infantry", "melee"])

    def test_sampling_cadence_and_event_kinds(self) -> None:
        self.assertTrue(hr.should_sample(None, 0, 5))
        self.assertFalse(hr.should_sample(10, 12, 5))
        self.assertTrue(hr.should_sample(10, 15, 5))
        self.assertTrue(hr.should_sample(100, 3, 5))
        self.assertEqual(hr.map_event_kind("victory"), "game")
        self.assertEqual(hr.map_event_kind("engine"), "runner")
        self.assertEqual(hr.map_event_kind("admin"), "admin")
        self.assertEqual(hr.map_event_kind("weird"), "runner")


@unittest.skipUnless(HAVE_ARENA, "needs the arena package (PR #18) on PYTHONPATH")
class SinkTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "arena.db"
        self.errors: list[str] = []
        self.sink = history_sink.HistorySink(self.db, self.errors.append, every_s=5)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def play(self, match_id="R1-M1", winner="sparta") -> None:
        self.assertTrue(self.sink.start_match(match_id, 1, map_name="Mainland Giant", map_size=256, seed=7, speed=1.0, teams=TEAMS, pins={"sparta": "abc123"}))
        self.sink.event(None, "admin", "started", 0.0)
        for t in range(0, 31, 5):
            gone = t >= 20
            v = [
                view("sparta", "Sparta", [unit(1), unit(2)], [cc(100)], {"food": t * 2, "wood": t}),
                view("gaul", "Gaul", [] if gone else [unit(3)], [] if gone else [cc(200)], {"food": t}),
            ]
            self.sink.sample(float(t), v, force=(t == 30))
        self.assertTrue(self.sink.end_match(winner))

    def rows(self, sql, *a):
        import sqlite3

        c = sqlite3.connect(self.db)
        c.row_factory = sqlite3.Row
        try:
            return c.execute(sql, a).fetchall()
        finally:
            c.close()

    def test_full_match_lands_in_history(self) -> None:
        self.play()
        self.assertEqual(self.errors, [])
        m = self.rows("SELECT * FROM matches WHERE id='R1-M1'")[0]
        self.assertEqual((m["status"], m["winner_team"], m["round"], m["map"], m["seed"]), ("ended", "sparta", 1, "Mainland Giant", 7))
        self.assertTrue(m["started_at"] and m["ended_at"])
        self.assertEqual([r["slug"] for r in self.rows("SELECT slug FROM teams WHERE match_id='R1-M1' ORDER BY player_id")], ["sparta", "gaul"])
        shas = {r["slug"]: r["git_sha"] for r in self.rows("SELECT t.slug, b.git_sha, b.status FROM bot_versions b JOIN teams t ON t.id=b.team_id")}
        self.assertEqual(shas, {"sparta": "abc123", "gaul": "starter"})
        self.assertEqual(len(self.rows("SELECT 1 FROM stats")), 14)
        self.assertEqual(len(self.rows("SELECT 1 FROM snapshots WHERE team_id IS NOT NULL")), 14)
        ev = self.rows("SELECT * FROM events WHERE kind='game'")
        self.assertEqual(len(ev), 1)
        self.assertEqual(json.loads(ev[0]["data_json"]), {"building": "civic_centre", "by": "sparta", "id": 200})
        res = {r["slug"]: r for r in self.rows("SELECT * FROM history_results")}
        self.assertEqual((res["sparta"]["result"], res["sparta"]["placement"]), ("win", 1))
        self.assertEqual((res["sparta"]["cc_destroyed"], res["gaul"]["cc_lost"]), (1, 1))
        self.assertEqual(res["sparta"]["kills"], 1)
        self.assertGreater(len(self.rows("SELECT 1 FROM history_series")), 0)

    def test_kill_lines_sum_to_engine_kills_in_history_events(self) -> None:
        self.sink.start_match("R1-M1", 1, map_name="m", map_size=1, seed=1, speed=1.0, teams=TEAMS, pins={})
        totals = [(0, 0), (1, 0), (14, 5), (14, 5), (28, 7)]
        for i, (g, sp) in enumerate(totals):
            v = [
                view("sparta", "Sparta", [unit(1)], [cc(100)], eng={"enemyUnitsKilled": sp}),
                view("gaul", "Gaul", [unit(2)], [cc(200)], eng={"enemyUnitsKilled": g}),
            ]
            self.sink.sample(i * 5.0, v, force=(i == len(totals) - 1))
        self.assertTrue(self.sink.end_match("gaul"))
        self.assertEqual(self.errors, [])
        rows = self.rows("SELECT team, text FROM history_events WHERE text LIKE '% killed %'")
        by = {}
        for r in rows:
            by[r["team"]] = by.get(r["team"], 0) + int(r["text"].rsplit(" ", 1)[1])
        self.assertEqual(by, {"gaul": 28, "sparta": 7})
        self.assertEqual(len(rows), 5)

    def test_results_roll_up_by_team_of_people_not_nation(self) -> None:
        """Mason: track the people. Two matches, the same team plays two different nations."""
        import sqlite3

        self.sink._connect().execute("INSERT INTO workshop_teams (id, name, name_folded, key_slug, slot) VALUES (7, 'Owls', 'owls', 'sparta', 'sparta')")
        self.sink._connect().commit()
        owls_as_sparta = [{**TEAMS[0], "workshop_team_id": 7}, TEAMS[1]]
        owls_as_gaul = [TEAMS[0], {**TEAMS[1], "workshop_team_id": 7}]
        for match_id, teams, kind in (("R1-M1", owls_as_sparta, "live"), ("S-1", owls_as_gaul, "scrimmage")):
            self.assertTrue(self.sink.start_match(match_id, 1, map_name="m", map_size=1, seed=1, speed=1.0, teams=teams, pins={}, kind=kind))
            for t in range(0, 31, 5):
                gone = t >= 20
                self.sink.sample(float(t), [
                    view("sparta", "Sparta", [unit(1)], [cc(100)], {}),
                    view("gaul", "Gaul", [] if gone else [unit(3)], [] if gone else [cc(200)], {}),
                ], force=(t == 30))
            self.assertTrue(self.sink.end_match("sparta"))
        self.assertEqual(self.errors, [])
        rows = self.rows("SELECT match_id, slot, civ, kind, result, score, eliminated_t FROM team_match_results WHERE workshop_team_id = 7 ORDER BY match_id")
        self.assertEqual([tuple(r) for r in rows], [("R1-M1", "sparta", "spart", "live", "win", 1.0, None), ("S-1", "gaul", "gaul", "scrimmage", "eliminated", 0.0, 20.0)])
        house = self.rows("SELECT COUNT(*) FROM team_match_results WHERE workshop_team_id IS NULL")[0][0]
        self.assertEqual(house, 2)

    def test_tournament_match_records_points_and_engine_statistics_per_team(self) -> None:
        """Mason: kills, losses, gathered/spent by type, trained, built, peak pop, per team of people, per match."""
        self.sink._connect().execute("INSERT INTO workshop_teams (id, name, name_folded, key_slug, slot) VALUES (7, 'Owls', 'owls', 'sparta', 'sparta')")
        self.sink._connect().commit()
        teams = [{**TEAMS[0], "workshop_team_id": 7}, TEAMS[1]]
        self.assertTrue(self.sink.start_match("R2-M1", 2, map_name="m", map_size=1, seed=1, speed=16.0, teams=teams, pins={}, tournament_id="T1"))
        self.sink.sample(0.0, [view("sparta", "Sparta", [unit(1), unit(2)], [cc(100)], {}), view("gaul", "Gaul", [unit(3)], [cc(200)], {})], force=True)
        tracker = {
            "enemyUnitsKilled": {"total": 12, "Infantry": 12}, "unitsLost": {"total": 3}, "enemyBuildingsDestroyed": {"total": 2},
            "buildingsLost": {"total": 0}, "unitsTrained": {"total": 40}, "buildingsConstructed": {"total": 9},
            "resourcesGathered": {"food": 1500, "wood": 900, "stone": 0, "metal": 120, "vegetarianFood": 1200},
            "resourcesUsed": {"food": 1400, "wood": 800, "stone": 0, "metal": 100},
        }
        self.assertTrue(self.sink.end_match("sparta", ended_by="win", engine_stats={"sparta": tracker}))
        self.assertEqual(self.errors, [])
        owls = self.rows("SELECT * FROM team_match_results WHERE workshop_team_id = 7")[0]
        self.assertEqual(
            (owls["tournament_id"], owls["round"], owls["points"], owls["ended_by"], owls["units_killed"], owls["units_lost"],
             owls["buildings_destroyed"], owls["units_trained"], owls["buildings_built"], owls["food_gathered"],
             owls["metal_gathered"], owls["wood_spent"], owls["peak_population"]),
            ("T1", 2, 2, "win", 12, 3, 2, 40, 9, 1500, 120, 800, 2),
        )
        gaul = self.rows("SELECT points, units_killed FROM team_match_results WHERE slot = 'gaul'")[0]
        self.assertEqual(tuple(gaul), (1, None))  # not measured is NULL, never a made-up 0
        standing = self.rows("SELECT matches, wins, points, units_killed, food_gathered FROM tournament_standings WHERE workshop_team_id = 7")[0]
        self.assertEqual(tuple(standing), (1, 1, 2, 12, 1500))
        self.assertEqual(self.rows("SELECT status FROM tournaments WHERE id = 'T1'")[0][0], "running")

    def test_timeout_is_recorded_as_cap(self) -> None:
        self.sink.start_match("R1-M1", 1, map_name="m", map_size=1, seed=1, speed=1.0, teams=TEAMS, pins={})
        self.assertTrue(self.sink.end_match("gaul", ended_by="cap"))
        self.assertEqual(tuple(self.rows("SELECT winner_team, ended_by FROM matches")[0]), ("gaul", "cap"))

    def test_records_requested_and_measured_speed(self) -> None:
        """matches.speed said 1.0 when 16x was requested mid-match (dress rehearsal follow-up)."""
        self.sink.start_match("R1-M1", 1, map_name="m", map_size=1, seed=1, speed=1.0, teams=TEAMS, pins={})
        self.assertTrue(self.sink.record_speed(16.0))
        self.assertTrue(self.sink.end_match("sparta", measured_speed=8.734))
        self.assertEqual(self.errors, [])
        row = self.rows("SELECT speed, measured_speed FROM matches WHERE id = 'R1-M1'")[0]
        self.assertEqual((row[0], row[1]), (16.0, 8.73))

    def test_writes_from_two_threads(self) -> None:
        import threading

        self.sink.start_match("R1-M1", 1, map_name="m", map_size=1, seed=1, speed=1.0, teams=TEAMS, pins={})
        self.sink.event(None, "admin", "from game thread", 0.0)

        def other() -> None:
            for i in range(20):
                self.sink.event("sparta", "rejected_order", f"api {i}", float(i))

        threads = [threading.Thread(target=other) for _ in range(2)]
        for t in threads:
            t.start()
        for i in range(20):
            self.sink.event("gaul", "admin", f"game {i}", float(i))
        for t in threads:
            t.join()
        self.assertEqual(self.errors, [])
        self.assertEqual(len(self.rows("SELECT 1 FROM events")), 1 + 40 + 20)

    def test_default_db_is_repo_local_and_overridable(self) -> None:
        import os

        old = os.environ.pop("ARENA_DB", None)
        try:
            p = history_sink.default_db_path()
            self.assertEqual(p.parts[-2:], ("data", "arena.db"))
            self.assertNotIn("/tmp", str(p))
            os.environ["ARENA_DB"] = ""
            self.assertIsNone(history_sink.default_db_path())
            os.environ["ARENA_DB"] = "/x/y.db"
            self.assertEqual(str(history_sink.default_db_path()), "/x/y.db")
        finally:
            os.environ.pop("ARENA_DB", None)
            if old is not None:
                os.environ["ARENA_DB"] = old

    def test_sink_creates_missing_data_dir(self) -> None:
        sink = history_sink.HistorySink(Path(self.tmp.name) / "data" / "arena.db", self.errors.append)
        self.assertTrue(sink.start_match("R1-M1", 1, map_name="m", map_size=1, seed=1, speed=1.0, teams=TEAMS, pins={}))
        self.assertTrue((Path(self.tmp.name) / "data" / "arena.db").exists())

    def test_failure_logs_traceback(self) -> None:
        with self.assertLogs("arena.live.history", level="ERROR") as cm:
            self.sink._fail("event", ValueError("boom"))
        self.assertIsNotNone(cm.records[0].exc_info)

    def test_record_is_idempotent_and_a_reused_id_never_deletes_history(self) -> None:
        """Keep everything forever: a runner restart that reuses R1-M1 gets R1-M1-2; the first match stays."""
        self.play()
        from arena import db as arena_db, history_db

        conn = arena_db.connect(self.db)
        history_db.record_match(conn, "R1-M1", round_n=1)
        conn.close()
        self.assertEqual(len(self.rows("SELECT 1 FROM history_results")), 2)
        first_snapshots = len(self.rows("SELECT 1 FROM snapshots WHERE match_id = 'R1-M1'"))
        self.play()
        self.play()
        self.assertEqual(self.errors, [])
        self.assertEqual([r["id"] for r in self.rows("SELECT id FROM matches ORDER BY started_at, id")], ["R1-M1", "R1-M1-2", "R1-M1-3"])
        self.assertEqual(len(self.rows("SELECT 1 FROM history_results")), 6)
        self.assertEqual(len(self.rows("SELECT 1 FROM snapshots WHERE match_id = 'R1-M1'")), first_snapshots)
        self.assertEqual({r["match_id"] for r in self.rows("SELECT match_id FROM team_match_results")}, {"R1-M1", "R1-M1-2", "R1-M1-3"})

    def test_a_fresh_id_skips_every_stored_one(self) -> None:
        from history_sink import like_prefix, unused_match_id

        self.assertEqual(unused_match_id("R1-M1", set()), "R1-M1")
        self.assertEqual(unused_match_id("R1-M1", {"R1-M1", "R1-M1-2"}), "R1-M1-3")
        self.assertEqual(like_prefix("a_b%c"), "a\\_b\\%c")

    def test_admin_end_without_winner(self) -> None:
        self.sink.start_match("R1-M2", 1, map_name="m", map_size=1, seed=None, speed=1, teams=TEAMS, pins={})
        self.sink.sample(0.0, [view("sparta", "Sparta", [unit(1)], [cc(1)]), view("gaul", "Gaul", [unit(2)], [cc(2)])])
        self.assertTrue(self.sink.end_match(None))
        self.assertIsNone(self.rows("SELECT winner_team FROM matches")[0][0])
        self.assertFalse(self.sink.active)

    def test_failure_is_reported_not_raised(self) -> None:
        bad = history_sink.HistorySink(Path(self.tmp.name) / "nodir" / "x" / "\0bad", self.errors.append)
        self.assertFalse(bad.start_match("X", 1, map_name="m", map_size=1, seed=None, speed=1, teams=TEAMS, pins={}))
        self.assertTrue(any("start_match" in e for e in self.errors))

    def test_disabled_without_path(self) -> None:
        off = history_sink.HistorySink(None)
        self.assertFalse(off.start_match("X", 1, map_name="m", map_size=1, seed=None, speed=1, teams=TEAMS, pins={}))
        self.assertFalse(off.end_match(None))


if __name__ == "__main__":
    unittest.main()
