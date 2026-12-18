"""Watch a finished match in the real 0 A.D. window: the engine's own replay, as the Observer (no fog).

    python tools/watch_native.py                  # the newest finished match of the current tournament
    python tools/watch_native.py --round 3        # round 3 of the current tournament
    python tools/watch_native.py --fullscreen --speed 4
    python tools/watch_native.py --list           # the finished rounds it can open

Made for the review: the match engine has just finished a round; this opens that round's native replay
(`-replay-visual`) in a separate 0 A.D. process with its own home (default ~/.cache/arena-work/native/home),
at lower CPU priority, so the live engine, its data and the next match are never touched: the
tournament database and the replay are only read. The camera is all yours (mouse, keys, minimap,
zoom); the speed menu sits at the top and the player menu switches to one team's view (Observer =
whole map). Close the window (or Menu → Exit) when done.

Which match: the current tournament is the newest one that has matches (as the web's team pages
use); a match is finished once it has an end time. Its replay folder is the one whose start line
names the match id (`"Name":"R1-M1-2"`). The arena's `user` mod (its win condition and template
changes) is copied beside the replay, or the replay goes out of sync; the old projector camera script
in it is left out, so nothing moves the camera but you.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

ENGINE_VERSION = "0.28.0"
LIVE_HOME = Path.home() / ".cache/arena-live/home"
WATCH_HOME = Path.home() / ".cache/arena-work/native/home"
PYROGENESIS = Path.home() / ".local/opt/0ad-r28/squashfs-root/usr/bin/pyrogenesis"
SKIP_IN_MOD = ("gui/session/z_arena_camera.js",)  # no automatic camera (Mason, Dec 18)
NICE_LEVEL = 10  # below the match engine, which runs at normal priority


@dataclass(frozen=True)
class FinishedMatch:
    match_id: str
    tournament_id: str
    round_no: int
    ended_at: str
    duration_s: float


@dataclass(frozen=True)
class Replay:
    folder: Path
    match_id: str
    modified_s: float


@dataclass(frozen=True)
class WatchOptions:
    speed: float = 1.0
    fullscreen: bool = False
    width: int = 1920
    height: int = 1080


# ---- pure -----------------------------------------------------------------------------------------


def match_name(first_line: str) -> str:
    """The match id the runner put in the replay's start line ("Name":"R1-M1-2"), or ""."""
    if not first_line.startswith("start "):
        return ""
    try:
        return str(json.loads(first_line[len("start "):]).get("settings", {}).get("Name") or "")
    except (ValueError, AttributeError):
        found = re.search(r'"Name":"([^"]*)"', first_line)
        return found.group(1) if found else ""


def pick_match(matches: list[FinishedMatch], round_no: int | None = None) -> FinishedMatch | None:
    """The newest finished match, or the newest finished match of that round."""
    chosen = [m for m in matches if round_no is None or m.round_no == round_no]
    return max(chosen, key=lambda m: m.ended_at) if chosen else None


def replay_of(replays: list[Replay], match_id: str) -> Replay | None:
    named = [r for r in replays if r.match_id == match_id]
    return max(named, key=lambda r: r.modified_s) if named else None


def with_speed(start_line: str, speed: float) -> str:
    """The start line with the game speed the replay opens at (the engine reads `gameSpeed`)."""
    attributes = json.loads(start_line[len("start "):])
    attributes["gameSpeed"] = speed
    return "start " + json.dumps(attributes, separators=(",", ":")) + "\n"


def engine_command(binary: Path, commands: Path, options: WatchOptions) -> list[str]:
    window = ["-conf=windowed:false"] if options.fullscreen else [
        "-conf=windowed:true", f"-conf=xres:{options.width}", f"-conf=yres:{options.height}"]
    return ["nice", "-n", str(NICE_LEVEL), str(binary), "-mod=public", "-mod=user", *window, "-nosound",
            f"-replay-visual={commands}"]


def engine_env(home: Path, base: dict[str, str]) -> dict[str, str]:
    """Our own home: the viewer's config, logs and cache never land in the live engine's."""
    return {**base, "HOME": str(home), "XDG_DATA_HOME": str(home / ".local/share"),
            "XDG_CONFIG_HOME": str(home / ".config"), "XDG_CACHE_HOME": str(home / ".cache"),
            "XDG_STATE_HOME": str(home / ".local/state")}


def format_game_clock(seconds: float) -> str:
    return f"{int(seconds // 60)}:{int(seconds % 60):02d}"


def local_time(iso_utc: str) -> str:
    """'2026-12-18T13:46:06Z' as this machine's local time, '2026-12-18 08:46'."""
    try:
        return datetime.fromisoformat(iso_utc.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return iso_utc


# ---- I/O ------------------------------------------------------------------------------------------


def finished_matches(database_path: Path, tournament_id: str | None = None) -> list[FinishedMatch]:
    """The finished matches of that tournament (default: the newest tournament with matches), read only."""
    if not database_path.is_file():
        return []
    connection = sqlite3.connect(f"file:{database_path}?mode=ro", uri=True, timeout=5.0)
    try:
        if not tournament_id:
            row = connection.execute(
                "SELECT t.id FROM tournaments t WHERE EXISTS (SELECT 1 FROM matches m WHERE m.tournament_id = t.id) "
                "ORDER BY COALESCE(t.started_at, t.created_at) DESC, t.rowid DESC LIMIT 1").fetchone()
            if row is None:
                return []
            tournament_id = str(row[0])
        rows = connection.execute(
            "SELECT id, tournament_id, COALESCE(round, 0), ended_at, COALESCE(duration_s, 0) FROM matches "
            "WHERE tournament_id = ? AND ended_at IS NOT NULL", (tournament_id,)).fetchall()
    finally:
        connection.close()
    return [FinishedMatch(str(r[0]), str(r[1]), int(r[2]), str(r[3]), float(r[4])) for r in rows]


def read_first_line(path: Path) -> str:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as stream:
            return stream.readline(1 << 20)
    except OSError:
        return ""


def list_replays(root: Path) -> list[Replay]:
    if not root.is_dir():
        return []
    replays = []
    for folder in root.iterdir():
        commands = folder / "commands.txt"
        if commands.is_file():
            replays.append(Replay(folder, match_name(read_first_line(commands)), commands.stat().st_mtime))
    return replays


def prepare_home(replay: Replay, mod_source: Path, home: Path, speed: float) -> Path:
    """Copy the replay (with its speed) and the user mod into the watch home; returns its commands.txt."""
    share = home / ".local/share/0ad"
    mod_target = share / "mods" / "user"
    if mod_target.exists():
        shutil.rmtree(mod_target)
    if mod_source.is_dir():
        shutil.copytree(mod_source, mod_target, ignore=lambda folder, names: [
            n for n in names if Path(folder, n).relative_to(mod_source).as_posix() in SKIP_IN_MOD])
    else:
        print(f"note: no user mod at {mod_source}; the replay may go out of sync", file=sys.stderr)
    target = share / "replays" / ENGINE_VERSION / replay.folder.name / "commands.txt"
    target.parent.mkdir(parents=True, exist_ok=True)
    with (replay.folder / "commands.txt").open("r", encoding="utf-8") as source, target.open("w", encoding="utf-8") as target_stream:
        target_stream.write(with_speed(source.readline(), speed))
        shutil.copyfileobj(source, target_stream)
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Watch a finished match in the real 0 A.D. window (Observer, no fog, camera by hand).")
    parser.add_argument("--round", type=int, help="this round of the tournament (default: the newest finished one)")
    parser.add_argument("--tournament", help="another tournament's id (default: the current one)")
    parser.add_argument("--match", help="a match id instead, e.g. R1-M1-2")
    parser.add_argument("--fullscreen", action="store_true", help="fullscreen (for the projector) instead of a window")
    parser.add_argument("--size", default="1920x1080", help="window size, WIDTHxHEIGHT (default 1920x1080)")
    parser.add_argument("--speed", type=float, default=1.0, help="game speed it opens at (1 = normal; 2, 5, 10, 20 ...); the speed menu in game changes it")
    parser.add_argument("--list", action="store_true", help="list the tournament's finished rounds and exit")
    parser.add_argument("--live-home", type=Path, default=Path(os.environ.get("ARENA_LIVE_HOME", LIVE_HOME)),
                        help="the match engine's HOME (read only)")
    parser.add_argument("--home", type=Path, default=WATCH_HOME, help="this viewer's own HOME (config, logs, copies)")
    args = parser.parse_args(argv)

    share = args.live_home / ".local/share"
    database_path = share / "arena/arena.db"
    matches = finished_matches(database_path, args.tournament)
    if args.list:
        for match in sorted(matches, key=lambda m: m.ended_at):
            print(f"round {match.round_no}  {match.match_id}  ended {local_time(match.ended_at)}  {format_game_clock(match.duration_s)} game time  ({match.tournament_id})")
        return 0 if matches else 1
    match_id = args.match
    if not match_id:
        chosen = pick_match(matches, args.round)
        if chosen is None:
            which = f"round {args.round}" if args.round is not None else "finished match"
            where = f"tournament {args.tournament}" if args.tournament else "the current tournament"
            print(f"no {which} in {where} ({database_path}); try --list", file=sys.stderr)
            return 2
        match_id = chosen.match_id
    replay = replay_of(list_replays(share / "0ad/replays" / ENGINE_VERSION), match_id)
    if replay is None:
        print(f"no engine replay for {match_id} in {share / '0ad/replays' / ENGINE_VERSION}", file=sys.stderr)
        return 2
    binary = Path(os.environ.get("PYROGENESIS", PYROGENESIS))
    if not binary.is_file():
        print(f"no engine at {binary} (set PYROGENESIS)", file=sys.stderr)
        return 2
    width, _, height = args.size.partition("x")
    options = WatchOptions(speed=args.speed, fullscreen=args.fullscreen, width=int(width), height=int(height or 1080))
    commands = prepare_home(replay, share / "0ad/mods/user", args.home, options.speed)
    print(f"opening {match_id} ({replay.folder.name}) at speed {options.speed:g}; close the window when done", flush=True)
    return subprocess.call(engine_command(binary, commands, options), env=engine_env(args.home, dict(os.environ)), cwd=str(args.home))


if __name__ == "__main__":
    sys.exit(main())
