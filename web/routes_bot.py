"""Bot upload and the participant files: /api/submit, /api/submissions, /api/bot*, /bot/*."""

from __future__ import annotations

import asyncio
import time
from urllib.parse import parse_qs
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from web.app_context import WEB_DIR, AppContext, error_json
from web.config import KeyRecord
from web.keys import bearer, lookup
from web.prompt_store import MAX_PROMPT_CHARS
from web.routes_prompts import DESKS, clean_name
from web.security import SUBMIT_FORM_OVERHEAD_BYTES, request_key, retry_after_header_s
from web.submissions import (
    RUNNER_ENTRY,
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

PARTICIPANT_RULES = WEB_DIR / "participant" / "AGENTS.md"
STARTER_BOT = WEB_DIR.parent / "factions" / "_template" / "general.py"
SUBMIT_TOOL = WEB_DIR.parent / "tools" / "submit.py"
PYTHON_TEXT = "text/x-python; charset=utf-8"


def public_origin(request: Request) -> str:
    """Scheme and host the participant used, for copy-paste commands. Trusts the proxy's
    X-Forwarded-Proto (the Cloudflare tunnel terminates TLS) and the Host header."""
    scheme = (request.headers.get("x-forwarded-proto") or request.url.scheme).split(",")[0].strip()
    host = request.headers.get("host") or request.url.netloc
    return f"{scheme}://{host}"


def bot_version_json(row: Submission) -> dict[str, Any]:
    return {"id": row.id, "hash": row.hash, "time": row.time, "files": list(row.files), "entry": row.entry}


def bot_history_json(row: Submission) -> dict[str, Any]:
    return {"id": row.id, "hash": row.hash or None, "status": row.status, "errors": list(row.errors), "time": row.time}


def submit_json(row: Submission) -> dict[str, Any]:
    return {"id": row.id, "hash": row.hash or None, "status": row.status, "errors": list(row.errors), "files": list(row.files)}


def rejected_upload_json(error: str) -> dict[str, Any]:
    return {"id": None, "hash": None, "status": "rejected", "errors": [error]}


def newest_accepted(rows: Sequence[Submission]) -> Submission | None:
    """Rows are newest first; the live bot is the newest accepted one."""
    return next((row for row in rows if row.status == "accepted"), None)


@dataclass(frozen=True)
class UploadRefusal:
    http_status: int
    payload: dict[str, Any]


def upload_refusal(key_record: KeyRecord | None) -> UploadRefusal | None:
    """Only a team key may upload. A live round does not refuse: the upload waits for the next round."""
    if key_record is None or key_record.role != "team":
        return UploadRefusal(403, {"error": "team key required in X-Team-Key"})
    return None


def organiser_for_team(admin: KeyRecord, team: str, teams: Sequence[str]) -> KeyRecord | None:
    """The admin key uploading as a team (the organiser's override, or the team engineer's watcher)."""
    if team not in teams:
        return None
    return replace(admin, role="team", slug=team, player=None)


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
        # body() is cached, so a raw general.py posted with curl --data-binary still reaches read_upload.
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


def queue_note(row: Submission, round_number: int) -> str:
    if row.status != "accepted":
        return "not queued: fix the errors and upload again"
    return (f"queued for round {round_number}: if it is still your newest accepted upload when match {round_number} starts, it plays that match; "
            f"its source is shown to everyone once that match ends")


def bot_router(context: AppContext) -> APIRouter:
    router = APIRouter()
    settings, store, director, vault = context.settings, context.store, context.director, context.vault
    policy = settings.submit_policy
    upload_times_by_team: dict[str, tuple[float, ...]] = {}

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

    async def read_upload(request: Request) -> tuple[bytes, str | None] | JSONResponse:
        """Multipart field "bot" (a .zip or a .py), or the raw body (general.py text, or zip bytes).

        Any non-multipart body is taken raw, so `curl --data-binary @general.py` works whatever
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
            return b"".join(chunks)[:read_limit_bytes], None
        try:
            form = await request.form(max_files=1, max_fields=4)
        except Exception:
            return bad_request('send multipart field "bot" with general.py or a .zip, or post general.py as the raw body')
        upload = form.get("bot")
        if upload is None:
            return bad_request('missing multipart file field "bot"')
        if isinstance(upload, str):
            return upload.encode()[:read_limit_bytes], None
        return await upload.read(read_limit_bytes), upload.filename

    async def record_oversize(key_record: KeyRecord, size_bytes: int, what: str = "upload", cap_bytes: int | None = None) -> JSONResponse:
        cap_bytes = policy.max_zip_bytes if cap_bytes is None else cap_bytes
        row = vault.record_oversize(key_record.slug, size_bytes, (f"{what} too large ({size_bytes} > {cap_bytes} bytes)",))
        await post_submission_event(key_record, row)
        return JSONResponse(submit_json(row), status_code=413)

    @router.post("/api/submit")
    async def api_submit(request: Request):
        # Header only (X-Team-Key or Authorization: Bearer): uploads never carry the key in the URL.
        header_key = (request.headers.get("x-team-key") or "").strip() or bearer(request.headers.get("authorization"))
        key_record = lookup(settings, header_key)
        fields = await prompt_fields(request)
        if fields is not None and "prompt" in fields and (key_record is None or key_record.role != "admin"):
            submit_prompt = DESKS.get(id(context))  # web/routes_prompts.py: prompts need no key
            if submit_prompt is not None:
                return await submit_prompt(fields.get("team", "").strip().lower(), clean_name(fields.get("name")), fields["prompt"])
        if key_record is not None and key_record.role == "admin" and fields is not None and fields.get("team"):
            key_record = organiser_for_team(key_record, fields["team"].strip().lower(), [slug for slug, _ in director.teams()])
        refusal = upload_refusal(key_record)
        if refusal is not None:
            return JSONResponse(refusal.payload, status_code=refusal.http_status)
        decision = rate_decision(upload_times_by_team.get(key_record.slug, ()), time.monotonic(), policy)
        if not decision.allowed:
            retry_after_s = retry_after_header_s(decision.retry_after)
            return JSONResponse(
                rejected_upload_json(f"rate limit: try again in {retry_after_s}s"),
                status_code=429,
                headers={"Retry-After": str(retry_after_s)},
            )
        upload_times_by_team[key_record.slug] = decision.history
        declared_bytes = request.headers.get("content-length")
        if declared_bytes and declared_bytes.isdigit() and int(declared_bytes) > policy.max_zip_bytes + SUBMIT_FORM_OVERHEAD_BYTES:
            return await record_oversize(key_record, int(declared_bytes))
        upload = await read_upload(request)
        if isinstance(upload, JSONResponse):
            return upload
        raw, filename = upload
        if len(raw) > policy.max_zip_bytes:
            return await record_oversize(key_record, len(raw))
        is_zip = looks_like_zip(raw, filename)
        if not is_zip and len(raw) > policy.max_file_bytes:
            return await record_oversize(key_record, len(raw), "general.py", policy.max_file_bytes)
        if is_zip:
            verdict = validate_bot_zip(raw, policy)
        else:
            verdict = validate_bot_py(raw, policy)
            raw = wrap_bot_py(raw)
        director.mark_building(key_record.slug, True)
        try:
            row = await asyncio.to_thread(vault.record, key_record.slug, raw, verdict)
        finally:
            director.mark_building(key_record.slug, False)
        await post_submission_event(key_record, row)
        round_number = queued_for_round(director.locked, director.state.round_no)
        payload = {**submit_json(row), "queued_for_round": round_number if row.status == "accepted" else None, "note": queue_note(row, round_number)}
        return JSONResponse(payload, status_code=200 if row.status == "accepted" else 422)

    @router.get("/api/submissions")
    async def api_submissions(
        key: str = Depends(request_key),
        team: str | None = Query(None),
    ):
        key_record = lookup(settings, key)
        if key_record is None:
            return error_json("unknown key", 403)
        rows = visible_submissions(vault.rows(), role=key_record.role, slug=key_record.slug, team=team)
        return {
            "scope": "own" if key_record.role == "team" else "all",
            "submissions": [submission_to_json(row) for row in rows],
        }

    def team_key_record(key: str) -> KeyRecord | None:
        key_record = lookup(settings, key)
        return key_record if key_record is not None and key_record.role == "team" else None

    @router.get("/api/bot")
    async def api_bot(key: str = Depends(request_key), limit: int = Query(10, ge=1, le=50)):
        """Your team's live (newest accepted) bot plus recent uploads, newest first."""
        key_record = team_key_record(key)
        if key_record is None:
            return error_json("team key required in X-Team-Key", 403)
        rows = visible_submissions(vault.rows(), role="team", slug=key_record.slug)
        current = newest_accepted(rows)
        return {
            "team": key_record.slug,
            "uploads_open": True,
            "round": director.state.round_no,
            "queued_for_round": queued_for_round(director.locked, director.state.round_no),
            "current": bot_version_json(current) if current else None,
            "history": [bot_history_json(row) for row in rows[:limit]],
        }

    @router.get("/api/bot/source")
    async def api_bot_source(key: str = Depends(request_key)):
        """The general.py of your team's live bot, as text."""
        key_record = team_key_record(key)
        if key_record is None:
            return error_json("team key required in X-Team-Key", 403)
        current = newest_accepted(visible_submissions(vault.rows(), role="team", slug=key_record.slug))
        source_path = vault.dirs.team_dir(key_record.slug) / current.id / "bot" / RUNNER_ENTRY if current else None
        if source_path is None or not source_path.is_file():
            return error_json("no accepted bot yet", 404)
        return PlainTextResponse(source_path.read_text("utf-8", errors="replace"), media_type=PYTHON_TEXT)

    @router.get("/bot/AGENTS.md")
    async def bot_rules(request: Request):
        text = PARTICIPANT_RULES.read_text("utf-8").replace("{{ARENA_URL}}", public_origin(request))
        return PlainTextResponse(text, media_type="text/markdown; charset=utf-8")

    @router.get("/bot/starter/general.py")
    async def bot_starter():
        return PlainTextResponse(STARTER_BOT.read_text("utf-8"), media_type=PYTHON_TEXT)

    @router.get("/bot/submit.py")
    async def bot_submit_tool():
        return PlainTextResponse(SUBMIT_TOOL.read_text("utf-8"), media_type=PYTHON_TEXT)

    return router
