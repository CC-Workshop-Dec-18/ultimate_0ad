"""The fast practice lane: newest uploads, recorded as kind 'scrimmage', pausable, named by team of people."""
import json
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "live"))

import match_ctl as match_control  # noqa: E402

from runner.scrimmage import LaneState, is_ready, lane_to_json, scrimmage_id  # noqa: E402


def test_lane_rules():
    pins = (match_control.Pin("sparta", "abcdef0123456789", "/v/1/bot"),)
    assert not is_ready(LaneState())  # nothing uploaded yet
    assert is_ready(LaneState(pins=pins))
    assert not is_ready(LaneState(pins=pins, is_paused=True))
    assert lane_to_json(LaneState(pins=pins))["pinned"] == {"sparta": "abcdef012345"}
    assert scrimmage_id(0.0, 0) == "S19700101-000000-1" != scrimmage_id(0.0, 1)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def call(base: str, path: str, body: dict | None = None) -> dict:
    request = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(), method="GET" if body is None else "POST")
    with urllib.request.urlopen(request, timeout=5) as reply:
        return json.loads(reply.read())


def test_practice_lane_end_to_end_with_fake_engines(tmp_path: Path):
    from arena import db as arena_db

    database = tmp_path / "arena.db"
    connection = arena_db.connect(str(database))
    arena_db.migrate(connection)
    connection.execute("INSERT INTO workshop_teams (id, name, name_folded, key_slug, slot) VALUES (3, 'Night Owls', 'night owls', 'gaul', 'gaul')")
    connection.commit()
    connection.close()
    admin_port, publish_port = free_port(), free_port()
    process = subprocess.Popen(
        [sys.executable, "-m", "runner.service", "--fake", "--config", "match/two.json", "--admin-port", str(admin_port),
         "--publish-port", str(publish_port), "--db", str(database), "--public-db", "", "--replay-index", str(tmp_path / "index.json"),
         "--replay-root", str(tmp_path / "replays"), "--scrimmage", "1", "--scrimmage-port", "1", "--scrimmage-limit-min", "0.03"],
        cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{admin_port}"
    try:
        for _ in range(100):
            try:
                status = call(base, "/status")
                break
            except OSError:
                time.sleep(0.1)
        assert status["scrimmage"]["enabled"] and status["scrimmage"]["played"] == 0
        call(base, "/scrimmage/pins", {"pins": {"sparta": {"sha": "", "source": "starter"}, "gaul": {"sha": "", "source": "starter"}}})
        for _ in range(300):
            if call(base, "/status")["scrimmage"]["played"] >= 1:
                break
            time.sleep(0.1)
        lane = call(base, "/scrimmage/pause", {})
        assert lane["paused"] and lane["played"] >= 1 and lane["last"]["ended_by"] in ("win", "cap")
        played = lane["played"]
        time.sleep(1.5)
        assert call(base, "/status")["scrimmage"]["played"] <= played + 1  # at most the one in flight finishes
    finally:
        process.terminate()
        process.wait(timeout=10)
    connection = sqlite3.connect(database)
    assert connection.execute("SELECT DISTINCT kind FROM matches").fetchall() == [("scrimmage",)]
    assert connection.execute("SELECT COUNT(*) FROM matches WHERE status = 'ended' AND ended_by IN ('win', 'cap')").fetchone()[0] >= 1
    named = connection.execute("SELECT name, workshop_team_id FROM teams WHERE slug = 'gaul' LIMIT 1").fetchone()
    assert named == ("Night Owls", 3)
    rolled = connection.execute("SELECT COUNT(*) FROM team_match_results WHERE workshop_team_id = 3 AND kind = 'scrimmage'").fetchone()[0]
    assert rolled >= 1
