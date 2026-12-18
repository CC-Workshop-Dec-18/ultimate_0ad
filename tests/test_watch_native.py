"""tools/watch_native.py: which match it opens, the replay copy and the engine command (no engine runs here)."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from tools import watch_native as wn

START = 'start {"settings":{"Name":"R2-M1-2","Size":256},"gameSpeed":1,"map":"maps/random/mainland"}\n'


def make_live_home(home: Path) -> Path:
    share = home / ".local/share"
    (share / "arena").mkdir(parents=True)
    with sqlite3.connect(share / "arena/arena.db") as database:
        database.executescript(
            "CREATE TABLE tournaments (id TEXT, created_at TEXT, started_at TEXT);"
            "CREATE TABLE matches (id TEXT, tournament_id TEXT, round INTEGER, ended_at TEXT, duration_s REAL);"
            "INSERT INTO tournaments VALUES ('T-old', '2026-12-17T10:00:00Z', '2026-12-17T10:00:00Z'), ('T-new', '2026-12-18T10:00:00Z', '2026-12-18T10:00:00Z');"
            "INSERT INTO matches VALUES ('R1-M1', 'T-old', 1, '2026-12-17T11:00:00Z', 2000),"
            " ('R1-M1-2', 'T-new', 1, '2026-12-18T11:00:00Z', 1800), ('R2-M1-2', 'T-new', 2, '2026-12-18T11:10:00Z', 1900),"
            " ('R3-M1-2', 'T-new', 3, NULL, NULL);")
    for folder, line in (("2026-12-18_0001", START.replace("R2-M1-2", "R1-M1-2")), ("2026-12-18_0002", START)):
        target = share / "0ad/replays/0.28.0" / folder
        target.mkdir(parents=True)
        (target / "commands.txt").write_text(line + "turn 0 200\nend\n")
    camera = share / "0ad/mods/user/gui/session"
    camera.mkdir(parents=True)
    (camera / "z_arena_camera.js").write_text("// moves the camera")
    (share / "0ad/mods/user/mod.json").write_text("{}")
    return share


def test_no_arguments_open_the_newest_finished_match_of_the_current_tournament(tmp_path):
    share = make_live_home(tmp_path / "live")
    matches = wn.finished_matches(share / "arena/arena.db")
    assert {m.match_id for m in matches} == {"R1-M1-2", "R2-M1-2"}  # not the old tournament, not the running round 3
    assert wn.pick_match(matches).match_id == "R2-M1-2"
    assert wn.pick_match(matches, 1).match_id == "R1-M1-2"
    assert wn.pick_match(matches, 3) is None
    assert wn.pick_match(wn.finished_matches(share / "arena/arena.db", "T-old")).match_id == "R1-M1"


def test_the_replay_is_found_by_the_match_name_in_its_start_line(tmp_path):
    share = make_live_home(tmp_path / "live")
    replays = wn.list_replays(share / "0ad/replays/0.28.0")
    assert wn.replay_of(replays, "R2-M1-2").folder.name == "2026-12-18_0002"
    assert wn.replay_of(replays, "R9-M1") is None
    assert wn.match_name("turn 1 200") == ""


def test_the_copy_opens_at_the_asked_speed_with_the_user_mod_but_no_camera_script(tmp_path):
    share = make_live_home(tmp_path / "live")
    replay = wn.replay_of(wn.list_replays(share / "0ad/replays/0.28.0"), "R2-M1-2")
    before = (replay.folder / "commands.txt").read_text()
    commands = wn.prepare_home(replay, share / "0ad/mods/user", tmp_path / "watch", 4)
    lines = commands.read_text().splitlines()
    assert json.loads(lines[0][len("start "):])["gameSpeed"] == 4 and lines[1:] == ["turn 0 200", "end"]
    assert (replay.folder / "commands.txt").read_text() == before  # the live replay is only read
    mod = tmp_path / "watch/.local/share/0ad/mods/user"
    assert (mod / "mod.json").is_file() and not (mod / "gui/session/z_arena_camera.js").exists()


def test_the_engine_runs_as_a_lower_priority_visual_replay_in_its_own_home(tmp_path):
    command = wn.engine_command(Path("/x/pyrogenesis"), Path("/w/commands.txt"), wn.WatchOptions(fullscreen=True))
    assert command[:3] == ["nice", "-n", "10"] and "-replay-visual=/w/commands.txt" in command
    assert "-mod=user" in command and "-conf=windowed:false" in command and not any("rl-interface" in c for c in command)
    windowed = wn.engine_command(Path("/x/p"), Path("/w/c"), wn.WatchOptions(width=1280, height=720))
    assert "-conf=windowed:true" in windowed and "-conf=xres:1280" in windowed
    env = wn.engine_env(tmp_path, {"HOME": "/home/mason", "XDG_DATA_HOME": "/home/mason/.local/share"})
    assert env["HOME"] == str(tmp_path) and env["XDG_DATA_HOME"].startswith(str(tmp_path))
