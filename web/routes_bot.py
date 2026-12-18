"""Bot upload and the participant files: /api/submit, /api/submissions, /api/bot*, /bot/*.

No team keys: an upload names its team with `team=<slug>` and who sent it with `name`. Participants
send prompts, not files (the prompt flow is separate), so a Python/zip file upload needs the ADMIN
key (Mason's override): `curl -H "Authorization: Bearer $ADMIN_KEY" -F team=rome -F name=Ada
-F bot=@strategy.py <arena>/api/submit`. Anyone else gets 403 "send a prompt instead". There is no
lock-in or confirm step: the newest accepted upload when a match starts is the one that plays.
Uploads are rate limited per team and per client address so one loop cannot flood them.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from arena.bot_file import find_bot_file
from web.app_context import WEB_DIR, AppContext, error_json
from web.config import KeyRecord
from web.keys import bearer, lookup, team_by_slug
from web.prompt_store import MAX_PROMPT_CHARS
from web.routes_prompts import DESKS, clean_name
from web.security import SUBMIT_FORM_OVERHEAD_BYTES, client_ip, request_viewer, retry_after_header_s
from web.submissions import (
    Submission,
    accept_text,
    looks_like_zip,
    rate_decision,
    reject_text,
    submission_to_json,
    validate_bot_py,
    validate_bot_zip,
    visible_submissions,
    wrap_bot_py,
)
from web.round_reveal import PinRecord, parse_pins, read_pins
from web.team_registry import parse_person_name

PARTICIPANT_RULES = WEB_DIR / "participant" / "AGENTS.md"
STARTER_BOT = WEB_DIR.parent / "factions" / "_template" / "strategy.py"
SUBMIT_TOOL = WEB_DIR.parent / "tools" / "submit.py"
PYTHON_TEXT = "text/x-python; charset=utf-8"
# A whole room can share one address: allow every team's budget from one IP, no more.
UPLOADS_PER_ADDRESS_FACTOR = 8
MAX_RATE_ENTRIES = 10_000
TEAM_FIELD_HELP = "which team? send team=<slug>, e.g. -F team=rome -F name=Ada -F bot=@strategy.py"
SOURCE_HIDDEN_MESSAGE = ("this bot has not played a revealed round yet: every team's source is shown after each match "
                         "on GET /api/rounds/<n>/bots")
FILE_UPLOAD_REFUSAL = ("file uploads are for the organiser only: send a prompt instead from your team page "
                       "(/team/<slug>); your prompt becomes your team's bot")


def public_origin(request: Request) -> str:
    """Scheme and host the participant used, for copy-paste commands. Trusts the proxy's
    X-Forwarded-Proto (the Cloudflare tunnel terminates TLS) and the Host header."""
    scheme = (request.headers.get("x-forwarded-proto") or request.url.scheme).split(",")[0].strip()
    host = request.headers.get("host") or request.url.netloc
    return f"{scheme}://{host}"


def bot_version_json(row: Submission) -> dict[str, Any]:
    return {"id": row.id, "hash": row.hash, "time": row.time, "files": list(row.files), "entry": row.entry, "uploaded_by": row.uploaded_by}


def bot_history_json(row: Submission) -> dict[str, Any]:
    return {"id": row.id, "hash": row.hash or None, "status": row.status, "errors": list(row.errors), "time": row.time,
            "uploaded_by": row.uploaded_by}


def submit_json(row: Submission) -> dict[str, Any]:
    return {"id": row.id, "hash": row.hash or None, "status": row.status, "errors": list(row.errors), "files": list(row.files),
            "team": row.team, "uploaded_by": row.uploaded_by}


def rejected_upload_json(error: str) -> dict[str, Any]:
    return {"id": None, "hash": None, "status": "rejected", "errors": [error]}


def newest_accepted(rows: Sequence[Submission]) -> Submission | None:
    """Rows are newest first; the live bot is the newest accepted one."""
    return next((row for row in rows if row.status == "accepted"), None)


def upload_team(settings: Any, team_field: str) -> KeyRecord | None:
    """The team an upload is for: `team=<slug>` (form field or query). A live round does not refuse:
    the upload waits for the next match."""
    return team_by_slug(settings, team_field)


def was_revealed(upload_id: str, revealed_pins: Sequence[PinRecord]) -> bool:
    """Pure: the upload played a round that is already revealed, so its source is public anyway."""
    return any(pin.upload_id == upload_id for pin in revealed_pins)


def may_upload_files(settings: Any, header_key: str) -> bool:
    """Only the admin key uploads Python/zip files; participants send prompts."""
    key_record = lookup(settings, header_key)
    return key_record is not None and key_record.role == "admin"


def uploader_name(raw: str) -> tuple[str, str | None]:
    """(cleaned name, problem). No name is allowed (shown as "someone"); a bad one is refused. Pure."""
    if not (raw or "").strip():
        return "", None
    name, problems = parse_person_name(raw)
    return name, (f"name: {problems[0]}" if problems else None)


def local_clock(iso_time: str) -> str:
    """`2026-12-18T17:41:05Z` → `12:41` in the server's local time (the room's clock). Pure but for the zone."""
    try:
        return datetime.fromisoformat(iso_time.replace("Z", "+00:00")).astimezone().strftime("%H:%M")
    except ValueError:
        return iso_time


async def prompt_fields(request: Request) -> dict[str, str] | None:
    """The small text fields of a multipart or JSON submit (team, name, prompt); None for a raw body."""
    content_type = request.headers.get("content-type", "").lower()
    if content_type.startswith("application/json"):
        try:
            body = await request.json()
        except ValueError:
            return None
        return {k: str(v) for k, v in body.items() if k in ("team", "name", "prompt")} if isinstance(body, dict) else None
    if content_type.startswith("application/x-www-form-urlencoded"):
        # body() is cached, so a raw strategy.py posted with curl --data-binary still reaches read_upload.
        parsed = parse_qs((await request.body())[: MAX_PROMPT_CHARS * 4 + 1024].decode("utf-8", errors="replace"))
        return {k: v[0] for k, v in parsed.items() if k in ("team", "name", "prompt") and v} if "prompt" in parsed else None
    if not content_type.startswith("multipart/form-data"):
        return None
    try:
        form = await request.form(max_files=1, max_fields=4)
    except Exception:  # noqa: BLE001 - read_upload reports a bad form
        return None
    fields = {}
    for key in ("team", "name", "prompt"):
        value = form.get(key)
        if isinstance(value, str):
            fields[key] = value
        elif value is not None and key == "prompt":  # curl -F prompt=@strategy.md
            fields[key] = (await value.read(MAX_PROMPT_CHARS * 4 + 1)).decode("utf-8", errors="replace")
    return fields


def queued_for_round(is_locked: bool, round_number: int) -> int:
    """The round whose pins take an upload made now: this one while it is open, else the next."""
    return round_number + 1 if is_locked else round_number


def bot_round(upload_id: str, pinned: Mapping[int, frozenset[str]], is_live: bool) -> tuple[int, str]:
    """(round, "playing" | "played" | "queued") from the pins that actually happened, not the clock. Pure.

    An upload in some round's pins played that round (or is playing it, if it is the live one); any
    other is queued for the round after the last one pinned. So an upload seconds before or after a
    match start is never off by one.
    """
    last = max(pinned, default=0)
    played = [round_no for round_no, ids in pinned.items() if upload_id in ids]
    if played:
        round_no = max(played)
        return round_no, "playing" if is_live and round_no == last else "played"
    return last + 1, "queued"


def read_pinned(league_root: Path, tournament_id: str | None) -> dict[int, frozenset[str]]:
    """I/O: this tournament's pinned upload ids per round, from `<vault>/rounds/<n>/pins.json`.

    Pins carry the tournament id they were made in; an earlier tournament's (or one with no id, while
    a tournament runs) are left out, so a rehearsal's round 3 never counts in the real one.
    """
    rounds_dir = league_root / "rounds"
    found: dict[int, frozenset[str]] = {}
    for path in sorted(rounds_dir.iterdir()) if rounds_dir.is_dir() else ():
        try:
            data = json.loads((path / "pins.json").read_text("utf-8")) if path.name.isdigit() else None
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or (tournament_id and data.get("tournament_id") != tournament_id):
            continue
        ids = frozenset(pin.upload_id for pin in parse_pins(data, int(path.name)) if pin.upload_id)
        if ids:
            found[int(path.name)] = ids
    return found


def director_tournament_id(director: Any) -> str | None:
    tournament = getattr(director, "tournament", None)
    return getattr(tournament, "id", None) if getattr(tournament, "stage", "idle") != "idle" else None


def queue_note(row: Submission, round_number: int, state: str = "queued") -> str:
    """Mason's wording: no lock-in or confirm step; the last accepted upload before a match starts plays."""
    if row.status != "accepted":
        return "not queued: fix the errors and upload again; your team's previous bot still plays"
    who = row.uploaded_by or "someone"
    sent = f"Submitted by {who} at {local_clock(row.time)}."
    if state == "playing":
        return f"{sent} It is playing round {round_number} now."
    if state == "played":
        return f"{sent} It played round {round_number}, and plays again unless someone on your team submits a newer bot."
    return (f"{sent} This is your team's bot for round {round_number} "
            f"unless someone on your team submits again before it starts.")


def bot_router(context: AppContext) -> APIRouter:
    router = APIRouter()
    settings, store, director, vault = context.settings, context.store, context.director, context.vault
    policy = settings.submit_policy
    address_policy = replace(policy, rate_max=policy.rate_max * UPLOADS_PER_ADDRESS_FACTOR)
    upload_times_by_team: dict[str, tuple[float, ...]] = {}
    upload_times_by_address: dict[str, tuple[float, ...]] = {}
    rate_lock = threading.Lock()

    async def post_submission_event(key_record: KeyRecord, row: Submission) -> None:
        if key_record.player is None:
            return
        game_seconds = float((store.full or {}).get("t") or 0)
        if row.status == "accepted":
            event = {"kind": "github", "text": accept_text(row), "t": game_seconds}
        else:
            event = {"kind": "reject", "source": "bot", "error": reject_text(row), "sha": row.hash[:12] or None, "t": game_seconds}
        if store.full is None:
            return
        store.apply_event({**event, "player": key_record.player, "team": key_record.slug})
        await store.broadcast()

    def bad_request(text: str) -> JSONResponse:
        return JSONResponse(rejected_upload_json(text), status_code=400)

    async def read_upload(request: Request) -> tuple[bytes, str | None, dict[str, str]] | JSONResponse:
        """Multipart fields "bot" (a .zip or a .py), "team" and "name"; or the raw body (strategy.py text,
        or zip bytes) with `?team=` and `?name=`.

        Any non-multipart body is taken raw, so `curl --data-binary @strategy.py` works whatever
        Content-Type curl picks. Reads at most max + 1 bytes so the caller can say 413.
        """
        read_limit_bytes = policy.max_zip_bytes + 1
        content_type = request.headers.get("content-type", "").lower()
        if not content_type.startswith("multipart/form-data"):
            chunks: list[bytes] = []
            received_bytes = 0
            async for chunk in request.stream():
                chunks.append(chunk)
                received_bytes += len(chunk)
                if received_bytes >= read_limit_bytes:
                    break
            return b"".join(chunks)[:read_limit_bytes], None, {}
        try:
            form = await request.form(max_files=1, max_fields=4)
        except Exception:
            return bad_request('send multipart fields "team", "name" and "bot" (strategy.py or a .zip), or post strategy.py as the raw body with ?team=')
        fields = {name: value for name in ("team", "name") if isinstance(value := form.get(name), str)}
        upload = form.get("bot")
        if upload is None:
            return bad_request('missing multipart file field "bot"')
        if isinstance(upload, str):
            return upload.encode()[:read_limit_bytes], None, fields
        return await upload.read(read_limit_bytes), upload.filename, fields

    async def record_oversize(key_record: KeyRecord, size_bytes: int, what: str = "upload", cap_bytes: int | None = None,
                              uploaded_by: str = "") -> JSONResponse:
        cap_bytes = policy.max_zip_bytes if cap_bytes is None else cap_bytes
        row = vault.record_oversize(key_record.slug, size_bytes, (f"{what} too large ({size_bytes} > {cap_bytes} bytes)",), uploaded_by=uploaded_by)
        await post_submission_event(key_record, row)
        return JSONResponse(submit_json(row), status_code=413)

    def spend_upload(times: dict[str, tuple[float, ...]], bucket_id: str, upload_policy: Any) -> JSONResponse | None:
        """None when allowed; else the 429 to send."""
        with rate_lock:
            if len(times) > MAX_RATE_ENTRIES:
                times.clear()
            decision = rate_decision(times.get(bucket_id, ()), time.monotonic(), upload_policy)
            if decision.allowed:
                times[bucket_id] = decision.history
                return None
        retry_after_s = retry_after_header_s(decision.retry_after)
        return JSONResponse(rejected_upload_json(f"rate limit: try again in {retry_after_s}s"), status_code=429,
                            headers={"Retry-After": str(retry_after_s)})

    @router.post("/api/submit")
    async def api_submit(request: Request):
        header_key = (request.headers.get("x-team-key") or "").strip() or bearer(request.headers.get("authorization"))
        # A prompt (team, name, prompt) needs no key: it goes to the team's engineer (web/routes_prompts.py).
        admin = lookup(settings, header_key)
        fields = await prompt_fields(request)
        if fields is not None and "prompt" in fields and (admin is None or admin.role != "admin"):
            submit_prompt = DESKS.get(id(context))
            if submit_prompt is not None:
                return await submit_prompt(fields.get("team", "").strip().lower(), clean_name(fields.get("name")), fields["prompt"])
        if not may_upload_files(settings, header_key):
            return JSONResponse(rejected_upload_json(FILE_UPLOAD_REFUSAL), status_code=403)
        too_many = spend_upload(upload_times_by_address, client_ip(request.scope), address_policy)
        if too_many is not None:
            return too_many
        query_team = upload_team(settings, request.query_params.get("team") or "")
        declared_bytes = request.headers.get("content-length")
        if declared_bytes and declared_bytes.isdigit() and int(declared_bytes) > policy.max_zip_bytes + SUBMIT_FORM_OVERHEAD_BYTES:
            if query_team is None:
                return JSONResponse(rejected_upload_json(f"upload too large ({declared_bytes} > {policy.max_zip_bytes} bytes)"), status_code=413)
            return await record_oversize(query_team, int(declared_bytes))
        upload = await read_upload(request)
        if isinstance(upload, JSONResponse):
            return upload
        raw, filename, fields = upload
        key_record = upload_team(settings, fields.get("team") or request.query_params.get("team") or "")
        if key_record is None:
            return bad_request(TEAM_FIELD_HELP)
        uploaded_by, name_problem = uploader_name(fields.get("name") or request.query_params.get("name") or "")
        if name_problem is not None:
            return bad_request(name_problem)
        too_many = spend_upload(upload_times_by_team, key_record.slug, policy)
        if too_many is not None:
            return too_many
        if len(raw) > policy.max_zip_bytes:
            return await record_oversize(key_record, len(raw), uploaded_by=uploaded_by)
        is_zip = looks_like_zip(raw, filename)
        if not is_zip and len(raw) > policy.max_file_bytes:
            return await record_oversize(key_record, len(raw), "strategy.py", policy.max_file_bytes, uploaded_by)
        if is_zip:
            verdict = validate_bot_zip(raw, policy)
        else:
            verdict = validate_bot_py(raw, policy)
            raw = wrap_bot_py(raw)
        director.mark_building(key_record.slug, True)
        try:
            row = await asyncio.to_thread(vault.record, key_record.slug, raw, verdict, None, uploaded_by)
        finally:
            director.mark_building(key_record.slug, False)
        await post_submission_event(key_record, row)
        round_number, state = bot_round(row.id, read_pinned(vault.dirs.root, director_tournament_id(director)), director.locked)
        payload = {**submit_json(row), "queued_for_round": round_number if row.status == "accepted" else None, "note": queue_note(row, round_number, state)}
        return JSONResponse(payload, status_code=200 if row.status == "accepted" else 422)

    @router.get("/api/submissions")
    async def api_submissions(
        key_record: KeyRecord = Depends(request_viewer),
        team: str | None = Query(None),
    ):
        rows = visible_submissions(vault.rows(), role=key_record.role, slug=key_record.slug, team=team)
        return {
            "scope": "own" if key_record.role == "team" else "all",
            "submissions": [submission_to_json(row) for row in rows],
        }

    def team_required() -> JSONResponse:
        return error_json("which team? add ?team=<slug>, e.g. /api/bot?team=rome", 400)

    @router.get("/api/bot")
    async def api_bot(key_record: KeyRecord = Depends(request_viewer), limit: int = Query(10, ge=1, le=50)):
        """A team's (`?team=<slug>`) live (newest accepted) bot plus recent uploads, newest first."""
        if key_record.role != "team":
            return team_required()
        rows = visible_submissions(vault.rows(), role="team", slug=key_record.slug)
        current = newest_accepted(rows)
        pinned = read_pinned(vault.dirs.root, director_tournament_id(director))
        round_number, state = bot_round(current.id, pinned, director.locked) if current else (max(pinned, default=0) + 1, "queued")
        return {
            "team": key_record.slug,
            "uploads_open": True,
            "round": director.state.round_no,
            "queued_for_round": round_number if state == "queued" else max(pinned, default=0) + 1,
            "current_round": round_number,
            "current_state": state,
            "current": bot_version_json(current) if current else None,
            "current_note": queue_note(current, round_number, state) if current else None,
            "history": [bot_history_json(row) for row in rows[:limit]],
        }

    @router.get("/api/bot/source")
    async def api_bot_source(key_record: KeyRecord = Depends(request_viewer)):
        """The strategy.py of a team's (`?team=<slug>`) newest accepted bot, as text, once a revealed round played it.
        With no team secrets anyone can name any team, so an unplayed bot stays hidden until its round's reveal."""
        if key_record.role != "team":
            return team_required()
        current = newest_accepted(visible_submissions(vault.rows(), role="team", slug=key_record.slug))
        through = int(director.revealed_through() or 0) if hasattr(director, "revealed_through") else 0
        pins = tuple(pin for round_no in range(1, through + 1) for pin in read_pins(vault.dirs.root, round_no))
        if current and not was_revealed(current.id, pins):
            return error_json(SOURCE_HIDDEN_MESSAGE, 409)
        source_path = find_bot_file(vault.dirs.team_dir(key_record.slug) / current.id / "bot") if current else None
        if source_path is None:
            return error_json("no accepted bot yet", 404)
        return PlainTextResponse(source_path.read_text("utf-8", errors="replace"), media_type=PYTHON_TEXT)

    @router.get("/bot/AGENTS.md")
    async def bot_rules(request: Request, team: str = Query(""), name: str = Query("")):
        """The participant rules. `?team=rome&name=Ada` fills the copy-paste block; otherwise it reads <your-team>."""
        slug = team.strip().lower() if team_by_slug(settings, team.strip().lower()) else ""
        person, problem = uploader_name(name)
        text = (PARTICIPANT_RULES.read_text("utf-8").replace("{{ARENA_URL}}", public_origin(request))
                .replace("{{TEAM}}", slug or "<your-team>").replace("{{NAME}}", (person if person and not problem else "") or "<your name>"))
        return PlainTextResponse(text, media_type="text/markdown; charset=utf-8")

    @router.get("/bot/starter/strategy.py")
    @router.get("/bot/starter/general.py", include_in_schema=False)  # the old name, for links already printed
    async def bot_starter():
        return PlainTextResponse(STARTER_BOT.read_text("utf-8"), media_type=PYTHON_TEXT)

    @router.get("/bot/submit.py")
    async def bot_submit_tool():
        return PlainTextResponse(SUBMIT_TOOL.read_text("utf-8"), media_type=PYTHON_TEXT)

    return router
