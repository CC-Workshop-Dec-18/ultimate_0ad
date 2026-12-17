#!/usr/bin/env python3
"""Permanent per-match archive: keep every historical game forever.

    python3 ops/archive.py            archive every ended match not archived yet (idempotent)
    python3 ops/archive.py --list     show archived matches
    python3 ops/archive.py --verify   re-hash every archived file against its manifest (exit 1 on a mismatch)

Each ended match is copied once to <archive>/<YYYY-MM-DD>/<match_id>/:
arena.db (consistent SQLite backup), replay/ (engine replay folder) and manifest.json
(teams, bot version hashes, winner, start and end times, sha256 of every file).
Nothing is ever deleted or overwritten. A later match that reuses an id gets its own folder.

Env (same names as ops/ and web/): ARENA_DB, ARENA_REPLAY_INDEX, ARENA_ARCHIVE_DIR.
Usually run through ./ops/archive.sh, which loads ~/.config/arena/env.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST_NAME = "manifest.json"
MANIFEST_VERSION = 1


@dataclass(frozen=True)
class ArchivePolicy:
    database_file_name: str = "arena.db"
    replay_dir_name: str = "replay"


@dataclass(frozen=True)
class TeamEntry:
    slug: str
    name: str
    player_id: int
    civ: str
    bot_versions: tuple[str, ...]


@dataclass(frozen=True)
class EndedMatch:
    match_id: str
    round_number: int | None
    started_at: str | None
    ended_at: str | None
    winner: str | None
    teams: tuple[TeamEntry, ...]
    engine_replay_path: str | None = None


@dataclass(frozen=True)
class ArchivedMatch:
    """One existing archive folder, as read from its manifest."""

    relative_dir: str
    manifest: Mapping


# ---- pure core ---------------------------------------------------------------


def archive_day(match: EndedMatch) -> str:
    """YYYY-MM-DD of the match end (else start, else 'undated')."""
    stamp = match.ended_at or match.started_at or ""
    return stamp[:10] if len(stamp) >= 10 else "undated"


def is_already_archived(match: EndedMatch, archived: tuple[ArchivedMatch, ...]) -> bool:
    """Same match id and the same start time: this exact game is in the archive."""
    return any(
        entry.manifest.get("match_id") == match.match_id
        and entry.manifest.get("started_at") == match.started_at
        for entry in archived
    )


def choose_archive_dir(match: EndedMatch, archived: tuple[ArchivedMatch, ...]) -> str | None:
    """Relative folder for a new archive, or None when this game is already archived.

    A different game that reused the id (a restart, or a later event) gets `<id>-<HHMMSS>` of its start.
    """
    if is_already_archived(match, archived):
        return None
    taken = {entry.relative_dir for entry in archived}
    day = archive_day(match)
    preferred = f"{day}/{match.match_id}"
    if preferred not in taken:
        return preferred
    start_clock = "".join(character for character in (match.started_at or "")[11:19] if character.isdigit())
    candidate = f"{preferred}-{start_clock or 'rerun'}"
    suffix = 2
    while candidate in taken:
        candidate = f"{preferred}-{start_clock or 'rerun'}-{suffix}"
        suffix += 1
    return candidate


def matches_to_archive(
    ended: tuple[EndedMatch, ...],
    archived: tuple[ArchivedMatch, ...],
) -> tuple[tuple[EndedMatch, str], ...]:
    """Every ended match with no archive yet, paired with its folder (later picks see earlier ones)."""
    plan: list[tuple[EndedMatch, str]] = []
    known = list(archived)
    for match in ended:
        relative_dir = choose_archive_dir(match, tuple(known))
        if relative_dir is None:
            continue
        plan.append((match, relative_dir))
        known.append(ArchivedMatch(relative_dir, {"match_id": match.match_id, "started_at": match.started_at}))
    return tuple(plan)


def build_manifest(
    match: EndedMatch,
    file_hashes: Mapping[str, str],
    archived_at: str,
    replay_source: str | None,
) -> dict:
    return {
        "manifest_version": MANIFEST_VERSION,
        "match_id": match.match_id,
        "round": match.round_number,
        "started_at": match.started_at,
        "ended_at": match.ended_at,
        "winner": match.winner,
        "teams": [
            {
                "slug": team.slug,
                "name": team.name,
                "player_id": team.player_id,
                "civ": team.civ,
                "bot_versions": list(team.bot_versions),
            }
            for team in match.teams
        ],
        "replay_source": replay_source,
        "archived_at": archived_at,
        "files": {path: file_hashes[path] for path in sorted(file_hashes)},
    }


def find_hash_problems(manifest: Mapping, actual_hashes: Mapping[str, str]) -> tuple[str, ...]:
    """Missing, changed and unlisted files, compared with the manifest's sha256 list."""
    expected = manifest.get("files") or {}
    problems = [
        f"missing {path}" if path not in actual_hashes else f"changed {path}"
        for path, digest in sorted(expected.items())
        if actual_hashes.get(path) != digest
    ]
    problems += [f"unlisted {path}" for path in sorted(actual_hashes) if path not in expected]
    return tuple(problems)


def replay_dir_for(match: EndedMatch, replay_index: Mapping) -> str | None:
    entry = replay_index.get(match.match_id)
    if isinstance(entry, dict) and entry.get("dir"):
        return str(entry["dir"])
    return match.engine_replay_path or None


# ---- edges -------------------------------------------------------------------


def table_columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}


def read_ended_matches(connection: sqlite3.Connection) -> tuple[EndedMatch, ...]:
    if "matches" not in {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
        return ()
    match_columns = table_columns(connection, "matches")
    round_column = "round" if "round" in match_columns else "NULL"
    matches: list[EndedMatch] = []
    for match_row in connection.execute(
        f"SELECT id, {round_column}, started_at, ended_at, winner_team, engine_replay_path "
        "FROM matches WHERE status = 'ended' ORDER BY ended_at, id"
    ).fetchall():
        teams = tuple(
            TeamEntry(
                slug=team_row[1],
                name=team_row[2],
                player_id=int(team_row[3]),
                civ=team_row[4] or "",
                bot_versions=tuple(
                    sha for (sha,) in connection.execute(
                        "SELECT git_sha FROM bot_versions WHERE team_id = ? ORDER BY loaded_at, id", (team_row[0],)
                    )
                ),
            )
            for team_row in connection.execute(
                "SELECT id, slug, name, player_id, civ FROM teams WHERE match_id = ? ORDER BY player_id",
                (match_row[0],),
            )
        )
        matches.append(EndedMatch(
            match_id=match_row[0],
            round_number=match_row[1],
            started_at=match_row[2],
            ended_at=match_row[3],
            winner=match_row[4],
            teams=teams,
            engine_replay_path=match_row[5],
        ))
    return tuple(matches)


def read_replay_index(path: Path) -> dict:
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def read_archived(archive_root: Path) -> tuple[ArchivedMatch, ...]:
    archived: list[ArchivedMatch] = []
    if not archive_root.is_dir():
        return ()
    for manifest_path in sorted(archive_root.glob(f"*/*/{MANIFEST_NAME}")):
        try:
            manifest = json.loads(manifest_path.read_text())
        except (OSError, json.JSONDecodeError):
            manifest = {}
        archived.append(ArchivedMatch(manifest_path.parent.relative_to(archive_root).as_posix(), manifest))
    return tuple(archived)


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def hash_tree(folder: Path) -> dict[str, str]:
    """sha256 of every file under `folder` except the manifest, keyed by posix relative path."""
    return {
        path.relative_to(folder).as_posix(): sha256_of(path)
        for path in sorted(folder.rglob("*"))
        if path.is_file() and path.name != MANIFEST_NAME
    }


def open_database(database_path: Path) -> sqlite3.Connection:
    """Read-only when possible; a WAL DB without its -shm file needs a normal open (we only SELECT)."""
    try:
        connection = sqlite3.connect(f"file:{database_path}?mode=ro", uri=True, timeout=10.0)
        connection.execute("SELECT 1 FROM sqlite_master LIMIT 1")
        return connection
    except sqlite3.OperationalError:
        return sqlite3.connect(str(database_path), timeout=10.0)


def backup_database(database_path: Path, destination: Path) -> None:
    """Consistent copy through the SQLite backup API (safe while the runner writes, WAL included)."""
    source = open_database(database_path)
    try:
        target = sqlite3.connect(str(destination))
        try:
            source.backup(target)
        finally:
            target.close()
    finally:
        source.close()


def link_or_copy(source: Path, destination: Path) -> None:
    """Hard-link (same bytes, no extra disk) when on one filesystem, else copy."""
    try:
        os.link(source, destination)
    except OSError:
        shutil.copy2(source, destination)


def make_read_only(folder: Path) -> None:
    for path in folder.rglob("*"):
        if path.is_file():
            path.chmod(0o444)


def archive_one(
    match: EndedMatch,
    relative_dir: str,
    database_snapshot: Path,
    replay_index: Mapping,
    archive_root: Path,
    now_utc: datetime,
    policy: ArchivePolicy = ArchivePolicy(),
) -> Path:
    """Write one archive folder via a staging folder renamed into place (never a half archive)."""
    final_dir = archive_root / relative_dir
    final_dir.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{final_dir.name}.staging-", dir=final_dir.parent))
    link_or_copy(database_snapshot, staging / policy.database_file_name)
    replay_source = replay_dir_for(match, replay_index)
    if replay_source and Path(replay_source).is_dir():
        shutil.copytree(replay_source, staging / policy.replay_dir_name, symlinks=False)
    else:
        replay_source = None
    manifest = build_manifest(
        match, hash_tree(staging), now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"), replay_source,
    )
    (staging / MANIFEST_NAME).write_text(json.dumps(manifest, indent=2) + "\n")
    make_read_only(staging)
    os.rename(staging, final_dir)  # fails rather than overwrite if final_dir appeared meanwhile
    return final_dir


def run_archive(database_path: Path, replay_index_path: Path, archive_root: Path, *, quiet: bool) -> int:
    if not database_path.is_file():
        if not quiet:
            print(f"archive: no database at {database_path}; nothing to archive")
        return 0
    connection = open_database(database_path)
    try:
        ended = read_ended_matches(connection)
    finally:
        connection.close()
    archive_root.mkdir(parents=True, exist_ok=True)
    os.chmod(archive_root, 0o700)
    plan = matches_to_archive(ended, read_archived(archive_root))
    if not plan:
        if not quiet:
            print(f"archive: up to date ({len(ended)} ended matches in {database_path})")
        return 0
    replay_index = read_replay_index(replay_index_path)
    # One consistent backup per run, hard-linked into every folder archived in this run.
    with tempfile.TemporaryDirectory(prefix=".run-", dir=archive_root) as run_dir:
        database_snapshot = Path(run_dir) / "arena.db"
        backup_database(database_path, database_snapshot)
        for match, relative_dir in plan:
            folder = archive_one(
                match, relative_dir, database_snapshot, replay_index, archive_root, datetime.now(timezone.utc),
            )
            print(f"archive: {match.match_id} -> {folder}")
    return 0


def list_archive(archive_root: Path) -> int:
    archived = read_archived(archive_root)
    if not archived:
        print(f"archive: nothing archived in {archive_root}")
        return 0
    print(f"{'folder':32} {'winner':12} {'teams':>5} {'files':>5}  ended_at")
    for entry in archived:
        manifest = entry.manifest
        print(f"{entry.relative_dir:32} {str(manifest.get('winner') or '-'):12} "
              f"{len(manifest.get('teams') or []):>5} {len(manifest.get('files') or {}):>5}  {manifest.get('ended_at') or '-'}")
    print(f"{len(archived)} matches in {archive_root}")
    return 0


def verify_archive(archive_root: Path) -> int:
    archived = read_archived(archive_root)
    failures = 0
    for entry in archived:
        problems = find_hash_problems(entry.manifest, hash_tree(archive_root / entry.relative_dir))
        if not entry.manifest.get("files"):
            problems = ("manifest unreadable or lists no files", *problems)
        if problems:
            failures += 1
            print(f"FAIL {entry.relative_dir}: " + "; ".join(problems))
        else:
            print(f"ok   {entry.relative_dir} ({len(entry.manifest['files'])} files)")
    print(f"archive verify: {len(archived) - failures} ok, {failures} failed")
    return 1 if failures else 0


def default_path(env_name: str, fallback: Path) -> Path:
    value = os.environ.get(env_name, "").strip()
    return Path(value).expanduser() if value else fallback


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--list", action="store_true", help="show archived matches")
    mode.add_argument("--verify", action="store_true", help="re-hash every archived file against its manifest")
    parser.add_argument("--quiet", action="store_true", help="print only what was archived")
    parser.add_argument("--db", type=Path, default=default_path("ARENA_DB", ROOT / "data" / "arena.db"))
    parser.add_argument("--replay-index", type=Path,
                        default=default_path("ARENA_REPLAY_INDEX", ROOT / "data" / "replays" / "index.json"))
    parser.add_argument("--archive-dir", type=Path,
                        default=default_path("ARENA_ARCHIVE_DIR", Path.home() / ".local/share/arena/archive"))
    args = parser.parse_args(argv)
    if args.list:
        return list_archive(args.archive_dir)
    if args.verify:
        return verify_archive(args.archive_dir)
    return run_archive(args.db, args.replay_index, args.archive_dir, quiet=args.quiet)


if __name__ == "__main__":
    sys.exit(main())
