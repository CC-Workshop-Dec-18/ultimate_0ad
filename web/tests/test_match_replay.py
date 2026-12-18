"""The round page's replay: the builder (web/match_replay.py), its route, the runner's scenery rows and the
player's pure parts (web/static/js/replay.js, run in node)."""

from __future__ import annotations

import gzip
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from web import match_replay as mr

WEB = Path(__file__).resolve().parents[1]
REPLAY_JS = WEB / "static" / "js" / "replay.js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="needs node to load replay.js")

SLOTS = (mr.Slot("rome", "Rome", "#c0392b", 1), mr.Slot("gaul", "Gaul", "#2e86c1", 2))


def unit(unit_id, x, z, cls=("infantry",), kind="spearman"):
    return {"id": unit_id, "kind": kind, "cls": list(cls), "x": x, "z": z}


def rows():
    cc = {"id": 50, "kind": "civic_centre", "x": 100.0, "z": 100.0}
    return [
        mr.SnapshotRow(0.0, "rome", {"units": [unit(1, 100.0, 100.0), unit(2, 110.0, 100.0)], "buildings": [cc]}),
        mr.SnapshotRow(0.0, "gaul", {"units": [unit(9, 300.0, 300.0)], "buildings": []}),
        mr.SnapshotRow(5.0, "rome", {"units": [unit(1, 104.0, 97.0)], "buildings": [cc]}),
        mr.SnapshotRow(5.0, "gaul", {"units": [], "buildings": []}),
        mr.SnapshotRow(10.0, "rome", {"units": [unit(1, 108.0, 94.0), unit(2, 120.0, 100.0)], "buildings": []}),
        mr.SnapshotRow(10.0, "gaul", {"units": [], "buildings": []}),
    ]


def test_tracks_are_delta_coded_and_a_unit_that_comes_back_starts_a_new_track():
    replay = mr.build_replay({"id": "R1-M1", "size": 256}, SLOTS, rows(), [])
    assert replay["times"] == [0.0, 5.0, 10.0]
    assert replay["units"][0][:3] == [0, 0, 0] and replay["units"][0][3:] == [100, 100, 4, -3, 4, -3]
    # unit 2 vanished at 5 s and is back at 10 s: two tracks
    starts = sorted((track[2], track[3]) for track in replay["units"] if track[0] == 0)
    assert starts == [(0, 100), (0, 110), (2, 120)]
    assert replay["buildings"] == [[0, replay["buildings"][0][1], 0, 1, 100, 100]]  # gone at frame 2
    assert replay["types"][replay["buildings"][0][1]] == ["civic_centre", []]


def test_the_world_is_four_metres_a_tile_when_positions_run_past_the_tile_count():
    assert mr.world_size(256, 959.8) == 1024.0
    assert mr.world_size(1024, 900.0) == 1024.0
    assert mr.world_size(None, 500.0) == 525.0


def test_fights_need_two_deaths_in_one_cell_and_window():
    deaths = [(5.0, "rome", 100.0, 100.0), (5.0, "gaul", 110.0, 105.0), (500.0, "gaul", 900.0, 900.0)]
    fights = mr.find_fight_windows(deaths)
    assert len(fights) == 1 and fights[0]["deaths"] == 2 and fights[0]["losses"] == {"gaul": 1, "rome": 1}


def test_the_feed_keeps_kills_wins_and_diplomacy_but_never_rejects():
    events = [
        mr.EventRow(3.0, "rome", "game", "Rome killed 2"), mr.EventRow(4.0, "rome", "bot", "order rejected: nope"),
        mr.EventRow(9.0, "rome", "game", "Rome won"), mr.EventRow(2.0, "gaul", "diplomacy", "Gaul allied with Rome"),
    ]
    feed = mr.build_replay({"id": "x"}, SLOTS, rows(), events)["feed"]
    assert [(row["t"], row["kind"]) for row in feed] == [(2.0, "diplomacy"), (3.0, "kill"), (9.0, "victory")]


def test_scenery_marks_the_frame_a_node_was_gone_by():
    scenery = mr.build_scenery([(0.0, [(1, "tree", 10, 10), (2, "stone", 20, 20)]), (7.0, [(2, "stone", 20, 20)])], (0.0, 5.0, 10.0))
    assert scenery["kinds"] == ["tree", "stone"] and scenery["nodes"] == [[0, 10, 10, 2], [1, 20, 20, -1]]
    assert mr.scenery_rows({"scenery": [[1, "tree", 1.5, 2.5], {"id": 2, "k": "metal", "x": 3, "z": 4}, ["bad"]]}) == [(1, "tree", 1.5, 2.5), (2, "metal", 3.0, 4.0)]


def test_long_matches_are_thinned_evenly_keeping_both_ends():
    assert mr.thin_times([float(i) for i in range(10)], 4) == (0.0, 3.0, 6.0, 9.0)


def test_the_response_is_gzipped_immutable_and_answers_304():
    cached = mr.cached_replay({"a": 1})
    gzipped = mr.replay_response(cached, None, "gzip, br")
    assert gzipped.headers["content-encoding"] == "gzip" and "immutable" in gzipped.headers["cache-control"]
    assert json.loads(gzip.decompress(gzipped.body)) == {"a": 1}
    assert json.loads(mr.replay_response(cached, None, "").body) == {"a": 1}
    assert mr.replay_response(cached, cached.etag, "gzip").status_code == 304
    assert mr.is_safe_tournament_id("T20261218-001328") and not mr.is_safe_tournament_id("../x")


def test_the_history_sink_writes_one_spectator_scenery_row(tmp_path):
    import sys

    sys.path.insert(0, str(WEB.parent / "live"))
    from history_sink import HistorySink

    errors: list[str] = []
    sink = HistorySink(tmp_path / "arena.db", errors.append)
    teams = [{"slug": "rome", "name": "Rome", "color": "#c00", "civ": "rome", "player": 1}]
    assert sink.start_match("R1-M1", 1, map_name="m", map_size=256, seed=1, speed=1.0, teams=teams, pins={})
    assert sink.scenery(0.0, [[7, "tree", 10.0, 20.0]])
    from web.round_reveal import open_read_only

    connection = open_read_only(tmp_path / "arena.db")
    samples = mr.load_scenery_samples(connection, {"id": "R1-M1", "map": "m", "seed": 1})
    assert samples == [(0.0, [(7, "tree", 10.0, 20.0)])] and not errors
    # a later match on the same map and seed without its own rows borrows these (rounds share the map)
    assert mr.load_scenery_samples(connection, {"id": "R2-M1", "map": "m", "seed": 1}) == samples


# ---- the player's pure parts (node) --------------------------------------------------------------


def run(expression: str):
    program = (f"globalThis.window = undefined; const rp = require({json.dumps(str(REPLAY_JS))}); "
               f"const roleOf = (k, c) => (c || []).includes('worker') ? 'civilian' : k === 'civic_centre' ? 'civic' : 'infantry'; "
               f"console.log(JSON.stringify({expression}));")
    return json.loads(subprocess.run([NODE, "-e", program], capture_output=True, text=True, check=True, timeout=30).stdout)


@needs_node
def test_units_glide_between_frames_and_vanish_after_their_track():
    payload = mr.build_replay({"id": "R1-M1", "size": 1024, "duration_s": 10}, SLOTS, rows(), [])
    model = f"rp.buildModel({json.dumps(payload)}, [])"
    halfway = run(f"rp.snapAt({model}, 2.5, roleOf).teams[0].units.map(u => [u.x, u.z])")
    assert [102.0, 98.5] in halfway and [110, 100] in halfway  # unit 1 glides; unit 2 holds its last spot
    assert run(f"rp.snapAt({model}, 7, roleOf).teams[0].units.length") == 1
    assert run(f"rp.snapAt({model}, 10, roleOf).teams[0].buildings.length") == 0
    assert run("rp.frameAt([0, 5, 10], 7.5)") == {"frame": 1, "u": 0.5}


@needs_node
def test_the_feed_and_kills_follow_the_slider():
    feed = [{"t": 3, "kind": "kill", "team": "rome", "text": "Rome killed 2"}, {"t": 8, "kind": "kill", "team": "rome", "text": "Rome killed 1"}]
    assert run(f"rp.killsUntil({json.dumps(feed)}, 5)") == {"rome": 2}
    assert run(f"rp.killsUntil({json.dumps(feed)}, 9)") == {"rome": 3}
    assert run(f"rp.feedUntil({json.dumps(feed)}, 9, 1).map(r => r.t)") == [8]
    fights = [{"t": 10, "t_last": 20, "x": 1, "z": 1, "deaths": 4}]
    assert run(f"rp.activeFights({json.dumps(fights)}, 0).length") == 0
    assert run(f"rp.activeFights({json.dumps(fights)}, 15)[0].strength") == 1
    assert run(f"rp.activeFights({json.dumps(fights)}, 60).length") == 0
    assert run("rp.teamState('rome', 50, {rome: 40}, null, 100)") == "defeated"
    assert run("rp.teamState('gaul', 100, {}, 'gaul', 100)") == "won"


@needs_node
def test_each_teams_counts_are_said_in_words_like_the_map_badges():
    assert run("rp.countsText(5, 4, 0)") == "5 soldiers · 4 civilians · 0 kills"
    assert run("rp.countsText(1, 1, 1)") == "1 soldier · 1 civilian · 1 kill"
