"""Put every tournament round's pinned bots in git: one commit and one tag per round.

    python tools/publish_round.py --dry-run           # print what it would commit, change nothing
    python tools/publish_round.py --push              # publish every revealed round not yet tagged
    python tools/publish_round.py --round 2 --push    # backfill one round

For each round it reads the round's pins (<league>/rounds/<N>/pins.json, frozen when the match
started) and copies each team's pinned upload (the unpacked folder, entry general.py) to
factions/<slug>/. It works in its own git worktree on branch `tournament/<tournament_id>`, never
in the server's checkout, makes the commit "Round N (match R?-M?): rome <sha8> by Ada, ...", tags it
`<tournament_id>-round-N` and, with --push, pushes the branch and the tags to origin. main is never
touched: open a pull request from the branch if you want the bots there.

Only rounds whose match has ended are published (`revealed_through` in tournament.json): a bot's
source stays secret while its match runs. A run publishes every revealed round that has no tag yet,
so a round that failed (no network, say) goes out with the next one. The web's round director
starts this after each match through ARENA_ROUND_PUBLISH_CMD (see ops/env.example).
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path.home() / ".local" / "share" / "arena"
SLUG_PATTERN = re.compile(r"^[a-z][a-z0-9_-]{0,39}$")
UPLOADER_KEYS = ("uploader", "uploaded_by", "person", "name", "by")  # manifest field naming the person
SKIPPED_PARTS = ("__pycache__", ".git")
BOT_AUTHOR = ("Arena tournament", "arena-tournament@users.noreply.github.com")


# ---- pure: pins, file plan, commit message -------------------------------------------------


@dataclass(frozen=True)
class Pin:
    """One team's bot for one round, as the round director froze it."""

    team: str
    sha: str
    path: str
    source: str  # "bot" (an upload), "starter" or "idle"
    upload_id: str | None = None

    @property
    def is_upload(self) -> bool:
        return self.source == "bot" and bool(self.path)


@dataclass(frozen=True)
class FileCopy:
    source: Path
    target: str  # repo-relative, e.g. factions/rome/general.py


@dataclass(frozen=True)
class RoundPlan:
    round_no: int
    match_id: str
    tag: str
    replaced_folders: tuple[str, ...]  # factions/<slug>, emptied before the copies
    copies: tuple[FileCopy, ...]
    message: str


def pins_from_json(raw: Mapping[str, Any]) -> tuple[Pin, ...]:
    pins = []
    for row in raw.get("pins") or ():
        pins.append(Pin(
            team=str(row.get("team") or ""),
            sha=str(row.get("sha") or ""),
            path=str(row.get("path") or ""),
            source=str(row.get("source") or ""),
            upload_id=row.get("upload_id") or None,
        ))
    return tuple(pins)


def uploader_of(row: Mapping[str, Any]) -> str | None:
    """The person's name on a manifest row, under whichever key the upload path uses."""
    for key in UPLOADER_KEYS:
        value = row.get(key)
        if isinstance(value, Mapping):
            value = value.get("name")
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def uploaders_by_upload_id(manifest_rows: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    names = {}
    for row in manifest_rows:
        name = uploader_of(row)
        if row.get("id") and name:
            names[str(row["id"])] = name
    return names


def is_safe_relative(path: str) -> bool:
    parts = Path(path).parts
    return bool(parts) and not Path(path).is_absolute() and ".." not in parts and not any(p in SKIPPED_PARTS for p in parts)


def file_plan(pins: Iterable[Pin], files_by_team: Mapping[str, Iterable[str]]) -> tuple[tuple[str, ...], tuple[FileCopy, ...]]:
    """Which factions/<slug>/ folders get replaced and which files land in them.

    `files_by_team` lists each pinned upload's files relative to its folder (a single-file pin,
    whose path is the file itself, lists "general.py"). Starter and idle pins change nothing.
    """
    folders: list[str] = []
    copies: list[FileCopy] = []
    for pin in pins:
        if not pin.is_upload or not SLUG_PATTERN.match(pin.team):
            continue
        folder = f"factions/{pin.team}"
        files = sorted(f for f in files_by_team.get(pin.team, ()) if is_safe_relative(f))
        if not files:
            continue
        folders.append(folder)
        base = Path(pin.path)
        for relative in files:
            source = base if relative == "general.py" and base.suffix == ".py" else base / relative
            copies.append(FileCopy(source, f"{folder}/{relative}"))
    return tuple(folders), tuple(copies)


def team_note(pin: Pin, uploaders: Mapping[str, str]) -> str:
    if not pin.is_upload:
        return f"{pin.team} {pin.source or 'starter'}"
    name = uploaders.get(pin.upload_id or "")
    return f"{pin.team} {pin.sha[:8]}" + (f" by {name}" if name else "")


def commit_message(round_no: int, match_id: str, tournament_id: str, pins: Iterable[Pin], uploaders: Mapping[str, str]) -> str:
    pins = tuple(pins)
    subject = f"Round {round_no} (match {match_id}): " + ", ".join(team_note(pin, uploaders) for pin in pins)
    body = [f"Tournament {tournament_id}, round {round_no}: the bots exactly as they were pinned for match {match_id}.", ""]
    for pin in pins:
        if pin.is_upload:
            body.append(f"{pin.team}: upload {pin.upload_id or '?'} sha256 {pin.sha}")
        else:
            body.append(f"{pin.team}: {pin.source or 'starter'} (no upload)")
    return subject + "\n\n" + "\n".join(body) + "\n"


def tag_name(tournament_id: str, round_no: int) -> str:
    return f"{tournament_id}-round-{round_no}"


def branch_name(tournament_id: str) -> str:
    return f"tournament/{tournament_id}"


def rounds_to_publish(revealed_through: int, rounds_with_pins: Iterable[int], tagged: Iterable[int], only_round: int | None) -> tuple[int, ...]:
    """Revealed rounds with pins and no tag yet, oldest first (or just `only_round`, if revealed)."""
    revealed = {r for r in rounds_with_pins if 1 <= r <= revealed_through}
    if only_round is not None:
        return (only_round,) if only_round in revealed else ()
    return tuple(sorted(revealed - set(tagged)))


def is_valid_tournament_id(tournament_id: str) -> bool:
    return bool(re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$", tournament_id or ""))


# ---- impure: league data ------------------------------------------------------------------


def read_json(path: Path) -> Any:
    return json.loads(path.read_text())


def read_manifest(league: Path) -> list[dict[str, Any]]:
    path = league / "submissions" / "manifest.jsonl"
    rows = []
    if path.exists():
        for line in path.read_text().splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    return rows


def files_of(pin: Pin) -> list[str]:
    path = Path(pin.path)
    if not pin.is_upload or not path.exists():
        return []
    if path.is_file():
        return ["general.py"]
    return sorted(str(p.relative_to(path)) for p in path.rglob("*") if p.is_file() and is_safe_relative(str(p.relative_to(path))))


def match_id_of(db: Path, tournament_id: str, round_no: int) -> str:
    """The live match of this round, read-only; "R<N>-M?" when the history has none."""
    try:
        with sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5) as history:
            row = history.execute(
                "SELECT id FROM matches WHERE tournament_id = ? AND round = ? AND kind = 'live' ORDER BY started_at DESC LIMIT 1",
                (tournament_id, round_no),
            ).fetchone()
    except sqlite3.Error:
        row = None
    return str(row[0]) if row else f"R{round_no}-M?"


def round_numbers(league: Path) -> list[int]:
    rounds = league / "rounds"
    return sorted(int(p.name) for p in rounds.iterdir() if p.name.isdigit() and (p / "pins.json").exists()) if rounds.exists() else []


def plan_round(league: Path, db: Path, tournament_id: str, round_no: int, manifest: list[dict[str, Any]]) -> RoundPlan:
    pins = pins_from_json(read_json(league / "rounds" / str(round_no) / "pins.json"))
    match_id = match_id_of(db, tournament_id, round_no)
    folders, copies = file_plan(pins, {pin.team: files_of(pin) for pin in pins})
    message = commit_message(round_no, match_id, tournament_id, pins, uploaders_by_upload_id(manifest))
    return RoundPlan(round_no, match_id, tag_name(tournament_id, round_no), folders, copies, message)


# ---- impure: git ---------------------------------------------------------------------------


def git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=check)


def has_ref(repo: Path, ref: str) -> bool:
    return git(repo, "rev-parse", "-q", "--verify", ref, check=False).returncode == 0


def tagged_rounds(repo: Path, tournament_id: str) -> set[int]:
    listed = git(repo, "tag", "--list", f"{tournament_id}-round-*").stdout.split()
    return {int(tag.rsplit("-", 1)[1]) for tag in listed if tag.rsplit("-", 1)[1].isdigit()}


def ensure_worktree(repo: Path, worktree: Path, branch: str, base: str) -> None:
    if (worktree / ".git").exists():
        return
    worktree.parent.mkdir(parents=True, exist_ok=True)
    if has_ref(repo, f"refs/heads/{branch}"):
        git(repo, "worktree", "add", str(worktree), branch)
    else:
        git(repo, "worktree", "add", "-b", branch, str(worktree), base)


def apply_plan(worktree: Path, plan: RoundPlan) -> None:
    for folder in plan.replaced_folders:
        shutil.rmtree(worktree / folder, ignore_errors=True)
    for copy in plan.copies:
        target = worktree / copy.target
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(copy.source, target)
        target.chmod(0o644)  # the upload vault is read-only; the repo copy is not


def identity_args(worktree: Path) -> list[str]:
    """The repo's own git identity, or the tournament's when it has none (a fresh server)."""
    if git(worktree, "config", "user.email", check=False).stdout.strip():
        return []
    return ["-c", f"user.name={BOT_AUTHOR[0]}", "-c", f"user.email={BOT_AUTHOR[1]}"]


def commit_round(worktree: Path, plan: RoundPlan) -> None:
    identity = identity_args(worktree)
    git(worktree, "add", "--all", "--", "factions")
    # --allow-empty: a round where nobody changed their bot still gets its commit and tag.
    subprocess.run(["git", *identity, "commit", "--allow-empty", "-q", "-F", "-"], cwd=worktree, input=plan.message,
                   text=True, capture_output=True, check=True)


def describe(plan: RoundPlan) -> str:
    lines = [f"--- round {plan.round_no}: tag {plan.tag}", plan.message.rstrip(), "files:"]
    lines += [f"  replace {folder}/" for folder in plan.replaced_folders]
    lines += [f"  {copy.target}  <-  {copy.source}" for copy in plan.copies]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--league-dir", default=os.environ.get("ARENA_LEAGUE_DIR") or str(DATA_DIR / "league"))
    parser.add_argument("--db", default=os.environ.get("ARENA_DB") or str(DATA_DIR / "arena.db"))
    parser.add_argument("--repo", default=str(ROOT), help="the git repository to branch from (only its refs are used)")
    parser.add_argument("--worktree-root", default=os.environ.get("ARENA_ROUND_PUBLISH_DIR") or str(DATA_DIR / "tournament-git"))
    parser.add_argument("--base", default="origin/main", help="what a new tournament branch starts from")
    parser.add_argument("--remote", default="origin")
    parser.add_argument("--tournament", help="tournament id (default: the league's tournament.json)")
    parser.add_argument("--round", type=int, help="publish only this round (backfill)")
    parser.add_argument("--dry-run", action="store_true", help="print the commits it would make; change nothing")
    parser.add_argument("--push", action="store_true", help="push the branch and the round tags to the remote")
    args = parser.parse_args(argv)
    league, db, repo = Path(args.league_dir), Path(args.db), Path(args.repo)

    tournament = read_json(league / "tournament.json") if (league / "tournament.json").exists() else {}
    tournament_id = args.tournament or str(tournament.get("id") or "")
    if not is_valid_tournament_id(tournament_id):
        print(f"publish_round: no usable tournament id ({tournament_id!r})", file=sys.stderr)
        return 2
    if args.tournament and args.tournament != tournament.get("id"):
        print(f"publish_round: the league's pins belong to tournament {tournament.get('id')!r}, not {args.tournament!r}", file=sys.stderr)
        return 2
    revealed_through = int(tournament.get("revealed_through") or 0)
    branch = branch_name(tournament_id)
    already = set() if args.dry_run else tagged_rounds(repo, tournament_id)
    todo = rounds_to_publish(revealed_through, round_numbers(league), already, args.round)
    if args.round is not None and not todo:
        print(f"publish_round: round {args.round} has no pins or its match has not ended (revealed through {revealed_through})", file=sys.stderr)
        return 1
    manifest = read_manifest(league)
    plans = [plan_round(league, db, tournament_id, round_no, manifest) for round_no in todo]
    print(f"tournament {tournament_id}, branch {branch}, revealed through round {revealed_through}; to publish: {list(todo) or 'nothing'}")
    if args.dry_run:
        for plan in plans:
            print(describe(plan))
        return 0

    worktree = Path(args.worktree_root) / tournament_id
    worktree.parent.mkdir(parents=True, exist_ok=True)
    with open(worktree.parent / f"{tournament_id}.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # one publisher at a time; a later round waits its turn
        if plans:
            ensure_worktree(repo, worktree, branch, args.base)
        for plan in plans:
            if has_ref(repo, f"refs/tags/{plan.tag}"):
                continue
            apply_plan(worktree, plan)
            commit_round(worktree, plan)
            git(worktree, *identity_args(worktree), "tag", "-a", plan.tag, "-m", plan.message.splitlines()[0])
            print(f"committed and tagged {plan.tag}")
        if args.push and has_ref(repo, f"refs/heads/{branch}"):
            tags = [f"refs/tags/{tag_name(tournament_id, r)}" for r in sorted(tagged_rounds(repo, tournament_id))]
            pushed = git(worktree, "push", args.remote, f"refs/heads/{branch}:refs/heads/{branch}", *tags, check=False)
            if pushed.returncode != 0:
                print(f"publish_round: push failed (the next run retries): {pushed.stderr.strip()}", file=sys.stderr)
                return 1
            print(f"pushed {branch} and {len(tags)} tag(s) to {args.remote}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
