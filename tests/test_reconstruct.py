from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from arena.replay import reconstruct
from tests.support import FIXTURE_DIR, migrated_db, seed_match_a

ROOT = Path(__file__).resolve().parents[1]


def test_reconstruct_match_from_fixture_snapshots(tmp_path: Path) -> None:
    conn = migrated_db(tmp_path / "arena.db")
    match_id = seed_match_a(conn)
    timeline = reconstruct(conn, match_id)
    expected = json.loads((FIXTURE_DIR / "expected.json").read_text())

    assert timeline["winner_team"] == expected["winner_team"]
    assert [tick["t_game"] for tick in timeline["ticks"]] == expected["tick_times"]
    assert [ev["text"] for ev in timeline["events"]] == expected["event_texts"]

    first = timeline["ticks"][0]
    last = timeline["ticks"][-1]
    assert [ev["text"] for ev in first["events"]] == expected["events_on_first_tick"]

    rome = last["snapshots"]["rome"]
    cart = last["snapshots"]["cart"]
    spec = last["snapshots"]["spectator"]
    assert rome["me"]["pop"] == expected["rome_last_pop"]
    assert rome["me"]["phase"] == expected["rome_last_phase"]
    assert spec["teams"]["cart"]["state"] == expected["cart_last_state"]
    assert len(cart["units"]) == expected["cart_last_units"]
    assert sorted(spec["teams"]) == expected["spectator_teams"]

    # Team view still only has `me` (SPEC 4.4); spectator has both factions.
    assert "me" in rome and "teams" not in rome
    assert last["stats"]["rome"]["percentMapControlled"] == 62

    engine = timeline["engine_replay"]
    assert engine["present"] is True
    assert engine["has_commands"] is True
    assert sorted(engine["files"]) == expected["engine_replay_files"]
    assert engine["sha256"]
    assert timeline["prs"][0]["number"] in expected["prs"]
    assert timeline["issues"][0]["identifier"] in expected["issues"]
    assert timeline["match"]["map"] == "maps/scenarios/arcadia"
    conn.close()


def test_cli_reconstruct(tmp_path: Path) -> None:
    db_path = tmp_path / "arena.db"
    out = tmp_path / "timeline.json"
    conn = migrated_db(db_path)
    seed_match_a(conn)
    conn.close()
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    subprocess.check_call(
        [
            sys.executable,
            "-m",
            "arena",
            "replay",
            "reconstruct",
            "--db",
            str(db_path),
            "--match",
            "A",
            "--out",
            str(out),
        ],
        cwd=ROOT,
        env=env,
    )
    timeline = json.loads(out.read_text())
    assert timeline["winner_team"] == "rome"
    assert len(timeline["ticks"]) == 3
