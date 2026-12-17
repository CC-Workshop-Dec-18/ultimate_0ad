"""Disk side of bot uploads. Immutable submissions, append-only manifest, atomic active pointer.

league/
  submissions/<team>/<stamp>-<sha256>/{upload.zip, bot/...}   written once, never edited
  submissions/manifest.jsonl                                   one JSON row per upload
  active/<team> -> ../submissions/<team>/<id>/bot              symlink swapped with os.replace
"""

from __future__ import annotations

import json
import os
import shutil
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from web.submissions import (
    BotFile,
    Submission,
    Verdict,
    sha256_hex,
    submission_from_json,
    submission_id,
    submission_to_json,
)

MANIFEST_NAME = "manifest.jsonl"


@dataclass(frozen=True)
class LeagueDirs:
    root: Path

    @property
    def submissions(self) -> Path:
        return self.root / "submissions"

    @property
    def active(self) -> Path:
        return self.root / "active"

    @property
    def manifest(self) -> Path:
        return self.submissions / MANIFEST_NAME

    def team_dir(self, team: str) -> Path:
        return self.submissions / team

    def active_link(self, team: str) -> Path:
        return self.active / team


def stamp_for(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def iso_for(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="milliseconds")


def build_row(team: str, moment: datetime, raw: bytes, verdict: Verdict, uploaded_by: str = "") -> Submission:
    digest = sha256_hex(raw)
    return Submission(
        id=submission_id(stamp_for(moment), digest),
        team=team,
        time=iso_for(moment),
        hash=digest,
        size=len(raw),
        files=tuple(f.path for f in verdict.files),
        status="accepted" if verdict.ok else "rejected",
        errors=verdict.errors,
        entry=verdict.entry,
        uploaded_by=uploaded_by,
    )


def _write_tree(target: Path, raw: bytes, files: tuple[BotFile, ...]) -> None:
    target.mkdir(parents=True)
    (target / "upload.zip").write_bytes(raw)
    for bot_file in files:
        destination = target / "bot" / bot_file.path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(bot_file.data)
    for path in sorted(target.rglob("*"), reverse=True):
        os.chmod(path, 0o555 if path.is_dir() else 0o444)
    os.chmod(target, 0o555)


def store_submission(dirs: LeagueDirs, row: Submission, raw: bytes, verdict: Verdict) -> Path:
    """Write the upload dir via a temp name, then rename into place. Rejected uploads keep only the zip."""
    team_dir = dirs.team_dir(row.team)
    team_dir.mkdir(parents=True, exist_ok=True)
    final = team_dir / row.id
    staging = team_dir / f".tmp-{row.id}-{os.getpid()}"
    try:
        _write_tree(staging, raw, verdict.files if verdict.ok else ())
        os.rename(staging, final)
    finally:
        if staging.exists():
            _rm_readonly(staging)
    return final


def _rm_readonly(path: Path) -> None:
    for entry in [path, *path.rglob("*")]:
        try:
            os.chmod(entry, 0o755)
        except OSError:
            pass
    shutil.rmtree(path, ignore_errors=True)


def point_active(dirs: LeagueDirs, team: str, row: Submission) -> Path:
    """Atomically retarget league/active/<team> at this upload's bot dir."""
    dirs.active.mkdir(parents=True, exist_ok=True)
    link = dirs.active_link(team)
    target = os.path.relpath(dirs.team_dir(team) / row.id / "bot", dirs.active)
    staging = dirs.active / f".{team}.{os.getpid()}.{threading.get_ident()}"
    if staging.is_symlink() or staging.exists():
        staging.unlink()
    staging.symlink_to(target)
    os.replace(staging, link)
    return link


def append_row(dirs: LeagueDirs, row: Submission) -> None:
    dirs.submissions.mkdir(parents=True, exist_ok=True)
    line = json.dumps(submission_to_json(row), separators=(",", ":")) + "\n"
    descriptor = os.open(dirs.manifest, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(descriptor, line.encode())
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def read_rows(dirs: LeagueDirs) -> tuple[Submission, ...]:
    try:
        text = dirs.manifest.read_text()
    except FileNotFoundError:
        return ()
    rows: list[Submission] = []
    for line in text.splitlines():
        try:
            row = submission_from_json(json.loads(line))
        except json.JSONDecodeError:
            continue
        if row is not None:
            rows.append(row)
    return tuple(rows)


class SubmitVault:
    """Serialises writers so 'newest valid upload' is well defined."""

    def __init__(self, root: Path, clock: Callable[[], datetime] | None = None) -> None:
        self.dirs = LeagueDirs(root)
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._lock = threading.Lock()

    def record(self, team: str, raw: bytes, verdict: Verdict, moment: datetime | None = None, uploaded_by: str = "") -> Submission:
        moment = moment or self.clock()
        with self._lock:
            row = build_row(team, moment, raw, verdict, uploaded_by)
            store_submission(self.dirs, row, raw, verdict)
            if row.status == "accepted":
                point_active(self.dirs, team, row)
            append_row(self.dirs, row)
        return row

    def record_oversize(self, team: str, size: int, errors: tuple[str, ...], moment: datetime | None = None, uploaded_by: str = "") -> Submission:
        """Too big to keep: manifest row only, no bytes written."""
        moment = moment or self.clock()
        row = Submission(
            id=submission_id(stamp_for(moment), "0" * 64),
            team=team,
            time=iso_for(moment),
            hash="",
            size=size,
            files=(),
            status="rejected",
            errors=errors,
            uploaded_by=uploaded_by,
        )
        with self._lock:
            append_row(self.dirs, row)
        return row

    def rows(self) -> tuple[Submission, ...]:
        return read_rows(self.dirs)
