from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from arena import tournament as tn
from arena.ingest import ingest_game
from arena.public_db import build_public_db
from arena.public_sql import run_query
from arena.standings import standings_history
from arena.tournament_view import payload, pick_tournament, trends
from tests.headless_support import make_scratch
from tests.support import migrated_db
from tests.test_standings import game, round_robin

ROOT = Path(__file__).resolve().parents[1]


def test_standings_history_one_snapshot_per_game() -> None:
    games = round_robin(["alpha", "bravo"], 4, lambda x, y: x)
    hist = standings_history(games)
    assert max(h.seq for h in hist) == 4 and len({h.seq for h in hist}) == 4
    assert [h.rank for h in hist if h.seq == 4] == [1, 2]
    assert all(h.provisional for h in hist if h.seq == 1)


def test_pick_tournament_prefers_requested_then_running_then_newest() -> None:
    ts = [{"id": "a", "status": "ended"}, {"id": "b", "status": "running"}, {"id": "c", "status": "draft"}]
    assert pick_tournament(ts, [], "a") == "a"
    assert pick_tournament(ts, [], None) == "b"
    assert pick_tournament(ts[:1] + ts[2:], [], None) == "c"
    assert pick_tournament([], ["default"], None) == "default"
    assert pick_tournament([], [], None) is None


def test_trends_compare_with_previous_round() -> None:
    hist = [
        {"seq": 1, "round": 1, "slug": "a", "rank": 1}, {"seq": 1, "round": 1, "slug": "b", "rank": 2},
        {"seq": 2, "round": 2, "slug": "a", "rank": 2}, {"seq": 2, "round": 2, "slug": "b", "rank": 1},
    ]
    assert trends(hist, 2) == {"a": -1, "b": 1}
    assert trends(hist, 1) == {} and trends(hist, None) == {}


@pytest.fixture()
def built(tmp_path: Path) -> Path:
    main = migrated_db(tmp_path / "main.db")
    tn.apply(main, "create", "ws", name="Workshop")
    tn.apply(main, "start", "ws")
    for i in range(4):
        a, b = ("alpha", "bravo") if i % 2 == 0 else ("bravo", "alpha")
        ingest_game(main, make_scratch(tmp_path / f"g{i}.db", f"g{i}", a, b, winner="alpha",
                                       ended_at=f"2026-12-18T18:0{i}:00Z"),
                    tournament_id="ws", round_n=1)
    ingest_game(main, make_scratch(tmp_path / "l.db", "live1", "bravo", "alpha", winner="bravo"), kind="live")
    out = tmp_path / "pub.db"
    build_public_db(main, out)
    main.close()
    return out


def test_payload_shapes_and_excludes_live_from_standings(built: Path) -> None:
    data = payload(built)
    assert data["tournament"]["id"] == "ws" and data["tournament"]["status"] == "running"
    assert [r["slug"] for r in data["leaderboard"]] == ["alpha", "bravo"]
    assert data["leaderboard"][0]["games"] == 4 and data["leaderboard"][0]["provisional"] is False
    assert [r["n"] for r in data["rounds"]] == [1]
    assert len(data["recent"]) == 4 and all(len(g["sides"]) == 2 for g in data["recent"])
    assert [m["match_id"] for m in data["live_matches"]] == ["live1"]
    assert len(data["history"]["alpha"]) == 4
    assert len(data["head_to_head"]) == 2 and data["quota"] == 4


def test_payload_empty_db(tmp_path: Path) -> None:
    main = migrated_db(tmp_path / "m.db")
    out = tmp_path / "p.db"
    build_public_db(main, out)
    data = payload(out)
    assert data["tournament"] is None and data["leaderboard"] == [] and data["recent"] == []


def test_public_tables_for_ui_are_queryable(built: Path) -> None:
    assert run_query(built, "SELECT COUNT(*) FROM leaderboard_history").rows[0][0] == 8
    assert run_query(built, "SELECT status FROM tournament_rounds_public").rows == (("open",),)


def test_cli_lifecycle(tmp_path: Path) -> None:
    db, pub = str(tmp_path / "m.db"), str(tmp_path / "p.db")
    env = {"PYTHONPATH": str(ROOT), "PATH": "/usr/bin:/bin"}

    def run(*args: str, ok: bool = True) -> subprocess.CompletedProcess:
        r = subprocess.run([sys.executable, "-m", "arena", "tournament", *args, "--db", db, "--public", pub],
                           cwd=ROOT, env=env, capture_output=True, text=True)
        assert (r.returncode == 0) == ok, r.stderr
        return r

    run("create", "--id", "ws", "--name", "Workshop", "--rounds", "2")
    run("start", "--id", "ws")
    run("next", "--id", "ws")
    run("next", "--id", "ws", ok=False)
    run("end", "--id", "ws")
    assert payload(pub)["tournament"]["status"] == "ended"
