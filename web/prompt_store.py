"""Team prompts and what the team agents made of them. Append-only, like uploads.

    <league>/prompts/manifest.jsonl     one row per prompt: id, team, name, tournament_id, round, time, text, sha
    <league>/prompts/generations.jsonl  one row per status change of a prompt's generation (the newest row wins)

Participants send only prompts (POST /api/submit with team, name, prompt). Each prompt is for one
round of one tournament: the round whose match starts next, or the one after once the review's
prompt cutoff has passed. The team's newest prompt for a round is the one its agent (a Claude
Code session, tools/team_agents.py) turns into strategy.py; tools/team_watcher.py uploads the result
with the admin key and reports each step here.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Literal, Mapping, Sequence

MAX_PROMPT_CHARS = 40000
GENERATION_STATUSES = ("waiting", "queued", "writing", "checking", "ready", "failed")
GenerationStatus = Literal["waiting", "queued", "writing", "checking", "ready", "failed"]


@dataclass(frozen=True)
class Prompt:
    id: str
    team: str
    name: str
    tournament_id: str | None
    round: int
    time: str
    text: str
    sha: str


@dataclass(frozen=True)
class Generation:
    """Where one prompt is on its way to a bot."""

    prompt_id: str
    team: str
    round: int
    status: GenerationStatus
    time: str
    upload_id: str | None = None
    sha: str | None = None  # sha256 of the strategy.py that was uploaded
    reason: str | None = None
    attempts: int = 0
    seconds: float | None = None
    tokens: dict[str, int] = field(default_factory=dict)
    usd: float | None = None


# ---- pure ------------------------------------------------------------------------------------


def prompt_problem(text: str) -> str | None:
    if not text.strip():
        return "the prompt is empty: describe your team's strategy in plain words"
    if len(text) > MAX_PROMPT_CHARS:
        return f"the prompt is too long ({len(text)} characters; at most {MAX_PROMPT_CHARS})"
    return None


GENERATE_S = 160.0  # an agent writes and tests a bot in about 2.5 minutes; a little slack


def effective_cutoff(review_s: float, cutoff_s: float, generate_s: float = GENERATE_S) -> float:
    """How far into the review a prompt still makes the next match: the configured cutoff, but never so late
    that the agent can't finish before the review ends (a 3-minute review leaves 20 s, not 2 minutes). Pure."""
    return max(0.0, min(cutoff_s, review_s - generate_s))


def prompt_round(is_locked: bool, round_no: int, stage: str | None, review_left_s: float | None, review_s: float, cutoff_s: float,
                 is_manual_start: bool = False) -> int:
    """The round a prompt sent now is for.

    During a match (`is_locked`) the next one; before it, this one. In a timed review, prompts close
    `cutoff_s` into it: after that they wait for the round after the next match. When the organiser
    starts the next round by hand (`is_manual_start`), the review has no end time, so a prompt sent
    in it always goes to the next match.
    """
    upcoming = round_no + 1 if is_locked else round_no
    if stage == "review" and not is_manual_start and review_left_s is not None and review_s - review_left_s >= effective_cutoff(review_s, cutoff_s):
        return upcoming + 1
    return upcoming


def prompt_id(stamp: str, team: str, sha: str) -> str:
    return f"{stamp}-{team}-{sha[:12]}"


def tournament_start(tournament_id: str | None) -> str | None:
    """`T20261218-014111` → `2026-12-18T01:41:11` (UTC, the id is the start time); None if it isn't one. Pure."""
    text = str(tournament_id or "")
    if len(text) != 16 or not text.startswith("T") or text[9] != "-" or not (text[1:9] + text[10:]).isdigit():
        return None
    return f"{text[1:5]}-{text[5:7]}-{text[7:9]}T{text[10:12]}:{text[12:14]}:{text[14:16]}"


def belongs_to(prompt: Prompt, tournament_id: str | None, prompts: Sequence[Prompt]) -> bool:
    """Is `prompt` one of this tournament's (or, with None, of the Setup before the next one)? Pure.

    A prompt sent in Setup has no tournament id: it belongs to the tournament that starts next, so it counts
    for tournament T only if it was sent after the tournament before T started and before T started, and in
    Setup only if it was sent after the last tournament started. An older Setup's prompt never comes back.
    """
    if prompt.tournament_id is not None:
        return prompt.tournament_id == tournament_id
    starts = sorted({start for start in (tournament_start(p.tournament_id) for p in prompts) if start} | ({tournament_start(tournament_id)} - {None}))
    sent = prompt.time[:19]
    if tournament_id is None:
        return not starts or sent >= starts[-1]
    start = tournament_start(tournament_id)
    if start is None:
        return False
    earlier = [s for s in starts if s < start]
    return sent < start and (not earlier or sent >= earlier[-1])


def newest_by_team(prompts: Iterable[Prompt], round_no: int, tournament_id: str | None) -> dict[str, Prompt]:
    """Each team's last prompt for this round of this tournament (Setup prompts count for the next): the last submission wins."""
    prompts = list(prompts)
    newest: dict[str, Prompt] = {}
    for prompt in prompts:
        if prompt.round == round_no and belongs_to(prompt, tournament_id, prompts):
            if prompt.team not in newest or prompt.time >= newest[prompt.team].time:
                newest[prompt.team] = prompt
    return newest


def latest_generations(rows: Iterable[Generation]) -> dict[str, Generation]:
    """Newest status of each prompt's generation (rows are oldest first)."""
    latest: dict[str, Generation] = {}
    for row in rows:
        latest[row.prompt_id] = row
    return latest


def generation_for_upload(rows: Iterable[Generation], upload_id: str | None, sha: str | None = None) -> Generation | None:
    """The ready generation that produced an upload (by upload id, else by the file's hash)."""
    for row in reversed(list(rows)):
        if row.status == "ready" and ((upload_id and row.upload_id == upload_id) or (sha and row.sha == sha)):
            return row
    return None


def bot_prompt_round(pin: Mapping[str, Any] | None, prompts: Iterable[Prompt], generations: Iterable[Generation]) -> int | None:
    """The round whose prompt made a pinned bot ('your round 1 bot'), or None: no team bot (starter, sitting out)
    or an organiser upload no prompt made. Pure."""
    if not pin or pin.get("source") != "bot" or not pin.get("upload_id"):
        return None
    generation = generation_for_upload(generations, pin.get("upload_id"))
    prompt = next((p for p in prompts if generation is not None and p.id == generation.prompt_id), None)
    return int(prompt.round) if prompt is not None else None


def total_usd(rows: Iterable[Generation]) -> float:
    """Spend so far: the newest cost of every prompt (a row carries the prompt's running total)."""
    return round(sum(row.usd or 0.0 for row in latest_generations(rows).values()), 4)


def team_panel(teams: Iterable[str], newest: Mapping[str, Prompt], generations: Mapping[str, Generation], round_no: int) -> list[dict[str, Any]]:
    """One row per team for the admin page: its prompt for this round and where its bot is."""
    rows = []
    for team in teams:
        prompt = newest.get(team)
        generation = generations.get(prompt.id) if prompt else None
        rows.append({
            "team": team,
            "round": round_no,
            "status": generation.status if generation else ("queued" if prompt else "waiting"),
            "prompt_id": prompt.id if prompt else None,
            "by": prompt.name if prompt else None,
            "sent": prompt.time if prompt else None,
            "sha": generation.sha if generation else None,
            "reason": generation.reason if generation else None,
            "seconds": generation.seconds if generation else None,
            "usd": generation.usd if generation else None,
        })
    return rows


def prompt_to_json(prompt: Prompt, *, with_text: bool = True) -> dict[str, Any]:
    out = asdict(prompt)
    if not with_text:
        out.pop("text")
    return out


def prompt_from_json(raw: Mapping[str, Any]) -> Prompt | None:
    try:
        return Prompt(str(raw["id"]), str(raw["team"]), str(raw.get("name") or ""), raw.get("tournament_id"), int(raw["round"]),
                      str(raw["time"]), str(raw.get("text") or ""), str(raw.get("sha") or ""))
    except (KeyError, TypeError, ValueError):
        return None


def generation_from_json(raw: Mapping[str, Any]) -> Generation | None:
    try:
        status = str(raw["status"])
        if status not in GENERATION_STATUSES:
            return None
        return Generation(
            prompt_id=str(raw["prompt_id"]), team=str(raw["team"]), round=int(raw["round"]), status=status,  # type: ignore[arg-type]
            time=str(raw.get("time") or ""), upload_id=raw.get("upload_id"), sha=raw.get("sha"), reason=raw.get("reason"),
            attempts=int(raw.get("attempts") or 0), seconds=None if raw.get("seconds") is None else float(raw["seconds"]),
            tokens={str(k): int(v) for k, v in (raw.get("tokens") or {}).items()},
            usd=None if raw.get("usd") is None else float(raw["usd"]),
        )
    except (KeyError, TypeError, ValueError):
        return None


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="milliseconds")


# ---- disk ------------------------------------------------------------------------------------


def read_rows(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text("utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def append_row(path: Path, row: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(descriptor, (json.dumps(row, separators=(",", ":")) + "\n").encode())
    finally:
        os.close(descriptor)


class PromptStore:
    def __init__(self, league_dir: Path) -> None:
        self.root = Path(league_dir) / "prompts"
        self._lock = threading.Lock()

    @property
    def manifest(self) -> Path:
        return self.root / "manifest.jsonl"

    @property
    def generations_file(self) -> Path:
        return self.root / "generations.jsonl"

    def record(self, team: str, name: str, text: str, tournament_id: str | None, round_no: int, moment: datetime | None = None) -> Prompt:
        moment = moment or datetime.now(timezone.utc)
        sha = hashlib.sha256(text.encode()).hexdigest()
        prompt = Prompt(prompt_id(moment.strftime("%Y%m%dT%H%M%S%fZ"), team, sha), team, name, tournament_id, round_no, iso(moment), text, sha)
        with self._lock:
            append_row(self.manifest, prompt_to_json(prompt))
        return prompt

    def prompts(self) -> list[Prompt]:
        return [p for p in (prompt_from_json(r) for r in read_rows(self.manifest)) if p is not None]

    def prompt(self, prompt_id_text: str) -> Prompt | None:
        return next((p for p in self.prompts() if p.id == prompt_id_text), None)

    def report(self, generation: Generation) -> Generation:
        generation = replace(generation, time=generation.time or iso(datetime.now(timezone.utc)))
        with self._lock:
            append_row(self.generations_file, asdict(generation))
        return generation

    def generations(self) -> list[Generation]:
        return [g for g in (generation_from_json(r) for r in read_rows(self.generations_file)) if g is not None]
