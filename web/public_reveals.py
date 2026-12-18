"""The data API's database: `arena_public.db` plus the revealed rounds' prompts and bots.

The runner rebuilds `arena_public.db` (ended-match stats only, `arena.public_db`) when a match ends. The web
serves a copy of it with two more tables, filled from the league folder:

- `prompts`: every prompt a team sent for a revealed round (author, time in UTC, text, and whether it is the
  one that became the team's bot in that round);
- `bots`: the bot each team played in a revealed round (its sha, where it came from, its strategy.py, or
  general.py for older uploads).

Fog: a round is revealed when its match has ended, and `matches_public` holds ended matches only. Rows are
added only for a (tournament, round) whose live match is in that table, so a prompt for the next round or a
bot of the match in play can never be in the file.

The copy is built once per public revision (single flight, in a worker thread), into
`<public db dir>/export/rev<N>-<stamp>/arena_public.db`, with SQLite's backup API (a consistent snapshot
even while the runner swaps the file in). Older copies are removed.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
import threading
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from arena.public_db import REVEAL_DDL, REVEAL_TABLES
from web.prompt_store import Generation, Prompt, PromptStore, belongs_to, generation_for_upload
from web.round_reveal import PinRecord, parse_pins, read_bot_files

log = logging.getLogger("arena.web")
SNAPSHOT_NAME = "arena_public.db"
EXPORT_DIR = "export"
KEEP_SNAPSHOTS = 2
# The data API refuses a value over 100 KB (arena.public_sql.QueryLimits.max_value_bytes): a longer file is
# left out (source NULL, bytes says how long it was).
MAX_SOURCE_BYTES = 100_000

RoundKey = tuple[str, int]


@dataclass(frozen=True)
class RoundPins:
    tournament_id: str
    round: int
    pins: tuple[PinRecord, ...]


@dataclass(frozen=True)
class BotFile:
    """A pinned bot's main file: its name, text (None when too long or unreadable) and size."""

    file: str | None
    source: str | None
    bytes: int | None


# ---- pure ---------------------------------------------------------------------------------------


def revealed_rounds(match_rows: Iterable[Sequence[Any]]) -> frozenset[RoundKey]:
    """(tournament, round) of every ended live match: `(kind, tournament_id, round)` rows of matches_public. Pure."""
    return frozenset((str(tournament_id), int(round_no)) for kind, tournament_id, round_no in match_rows
                     if kind == "live" and tournament_id and round_no is not None)


def utc_text(stamp: str) -> str:
    """`2026-12-18T00:12:42.431+00:00` → `2026-12-18T00:12:42Z`; text it cannot read is kept as is. Pure."""
    try:
        moment = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return stamp
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def played_prompt_ids(pins: Iterable[RoundPins], generations: Sequence[Generation]) -> dict[RoundKey, dict[str, str]]:
    """Per revealed round, the prompt behind each team's pinned bot (team -> prompt id). Pure."""
    out: dict[RoundKey, dict[str, str]] = {}
    for round_pins in pins:
        for pin in round_pins.pins:
            generation = generation_for_upload(generations, pin.upload_id, None) if pin.upload_id else None
            if generation is not None:
                out.setdefault((round_pins.tournament_id, round_pins.round), {})[pin.team] = generation.prompt_id
    return out


def prompt_rows(prompts: Sequence[Prompt], generations: Sequence[Generation], pins: Sequence[RoundPins],
                revealed: frozenset[RoundKey]) -> list[tuple[Any, ...]]:
    """One `prompts` row per prompt sent for a revealed round, oldest first. Pure."""
    played = played_prompt_ids([round_pins for round_pins in pins if (round_pins.tournament_id, round_pins.round) in revealed], generations)
    rows = []
    for tournament_id, round_no in sorted(revealed):
        for prompt in sorted(prompts, key=lambda p: p.time):
            if prompt.round != round_no or not belongs_to(prompt, tournament_id, prompts):
                continue
            is_played = played.get((tournament_id, round_no), {}).get(prompt.team) == prompt.id
            rows.append((prompt.id, tournament_id, round_no, prompt.team, prompt.name, utc_text(prompt.time), prompt.text, int(is_played)))
    return rows


def pin_origin(pin: PinRecord, played_prompt: str | None) -> str:
    """Where a pinned bot came from, in a word: prompt, upload, starter or idle. Pure."""
    if pin.source == "bot":
        return "prompt" if played_prompt else "upload"
    return pin.source


def bot_rows(pins: Sequence[RoundPins], revealed: frozenset[RoundKey], files: Mapping[tuple[str, int, str], BotFile],
             played: Mapping[RoundKey, Mapping[str, str]]) -> list[tuple[Any, ...]]:
    """One `bots` row per team per revealed round (only rounds whose pins are still on disk). Pure."""
    rows = []
    for round_pins in sorted(pins, key=lambda r: (r.tournament_id, r.round)):
        key = (round_pins.tournament_id, round_pins.round)
        if key not in revealed:
            continue
        for pin in sorted(round_pins.pins, key=lambda p: p.team):
            bot_file = files.get((*key, pin.team), BotFile(None, None, None))
            rows.append((*key, pin.team, pin.sha or None, pin_origin(pin, played.get(key, {}).get(pin.team)),
                         bot_file.file, bot_file.source, bot_file.bytes))
    return rows


def snapshot_dir_name(revision: int, stamp: tuple[int, int]) -> str:
    """One folder per public revision and file version (size, mtime), so a rebuilt file is never served stale. Pure."""
    return f"rev{revision}-{stamp[0]}-{stamp[1]}"


# ---- I/O ----------------------------------------------------------------------------------------


def read_all_pins(league_root: Path) -> list[RoundPins]:
    """Every `<vault>/rounds/<n>/pins.json` (the newest tournament's rounds; older ones are overwritten)."""
    rounds_dir = league_root / "rounds"
    found = []
    for path in sorted(rounds_dir.iterdir()) if rounds_dir.is_dir() else ():
        if not path.name.isdigit():
            continue
        try:
            data = json.loads((path / "pins.json").read_text("utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("tournament_id"):
            found.append(RoundPins(str(data["tournament_id"]), int(path.name), parse_pins(data, int(path.name))))
    return found


def main_bot_file(pin: PinRecord, league_root: Path, starter_bot: Path) -> BotFile:
    """The bot's strategy.py (general.py in older uploads): the first file the reveal shows."""
    files = read_bot_files(pin, league_root, starter_bot)
    if not files:
        return BotFile(None, None, None)
    first = files[0]
    text = first.text if first.text is not None and len(first.text.encode()) <= MAX_SOURCE_BYTES else None
    return BotFile(first.path, text, first.bytes)


def build_snapshot(public_db: Path, output: Path, league_root: Path, starter_bot: Path) -> Path:
    """Copy `public_db` (backup API: a consistent snapshot) and add the revealed prompts and bots."""
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.name + ".tmp")
    temporary.unlink(missing_ok=True)
    source = sqlite3.connect(f"file:{public_db.resolve()}?mode=ro", uri=True)
    target = sqlite3.connect(str(temporary))
    try:
        source.backup(target)
        revealed = revealed_rounds(target.execute("SELECT kind, tournament_id, round FROM matches_public"))
        store = PromptStore(league_root)
        prompts, generations = store.prompts(), store.generations()
        pins = [round_pins for round_pins in read_all_pins(league_root) if (round_pins.tournament_id, round_pins.round) in revealed]
        played = played_prompt_ids(pins, generations)
        files = {(round_pins.tournament_id, round_pins.round, pin.team): main_bot_file(pin, league_root, starter_bot)
                 for round_pins in pins for pin in round_pins.pins}
        target.execute("PRAGMA journal_mode = DELETE")
        for table in REVEAL_TABLES:
            target.execute(f"DROP TABLE IF EXISTS {table}")
            target.execute(f"CREATE TABLE {table} ({REVEAL_DDL[table]})")
        target.executemany("INSERT INTO prompts VALUES (?, ?, ?, ?, ?, ?, ?, ?)", prompt_rows(prompts, generations, pins, revealed))
        target.executemany("INSERT INTO bots VALUES (?, ?, ?, ?, ?, ?, ?, ?)", bot_rows(pins, revealed, files, played))
        target.commit()
    finally:
        target.close()
        source.close()
    os.replace(temporary, output)
    return output


@dataclass(frozen=True)
class Snapshot:
    path: Path
    revision: int
    etag: str


class SnapshotBuilder:
    """Edge: the current snapshot, built once per public revision (one build at a time), old ones removed."""

    def __init__(self, public_db: Path, league_root: Path, starter_bot: Path) -> None:
        self.public_db = public_db
        self.league_root = league_root
        self.starter_bot = starter_bot
        self.lock = threading.Lock()
        self.current: Snapshot | None = None

    def get(self, revision: int) -> Snapshot | None:
        """The snapshot for this revision (built if needed); None if the public file is missing or the build failed."""
        try:
            status = self.public_db.stat()
        except OSError:
            return None
        name = snapshot_dir_name(revision, (status.st_size, status.st_mtime_ns))
        current = self.current
        if current is not None and current.path.parent.name == name and current.path.is_file():
            return current
        with self.lock:
            current = self.current
            if current is not None and current.path.parent.name == name and current.path.is_file():
                return current
            export_dir = self.public_db.parent / EXPORT_DIR
            output = export_dir / name / SNAPSHOT_NAME
            try:
                if not output.is_file():
                    build_snapshot(self.public_db, output, self.league_root, self.starter_bot)
            except (OSError, sqlite3.Error, ValueError) as failure:
                log.warning("public snapshot rev %s not built: %s", revision, failure)
                return None
            self.current = Snapshot(output, revision, f'"{name}"')
            self.remove_old(export_dir, keep=name)
            return self.current

    @staticmethod
    def remove_old(export_dir: Path, keep: str) -> None:
        """Keep the newest few snapshot folders (a download in flight may still read the one before)."""
        folders = sorted((path for path in export_dir.glob("rev*-*-*") if path.is_dir()), key=lambda path: path.stat().st_mtime)
        for folder in folders[:-KEEP_SNAPSHOTS]:
            if folder.name != keep:
                shutil.rmtree(folder, ignore_errors=True)
