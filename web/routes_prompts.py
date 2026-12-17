"""Prompts: participants send a strategy prompt; the team engineers turn it into the team's bot.

    POST /api/prompt                       team, name, prompt (form or JSON): store it for the next round
    GET  /api/prompts?team=<slug>          a team's prompts and their generations (public, like the team page)
    GET  /api/rounds/{n}/prompts           the prompt behind every team's bot in round n (once revealed)
    GET  /api/admin/prompts                the watcher's view: upcoming round, each team's newest prompt for it
    POST /api/admin/generations            the watcher reports a generation step (waiting/writing/ready/failed)
    GET  /api/admin/generations            the admin page: every team's status and the running cost
    GET  /api/admin/bot/source?team=<slug> the team's current bot (the engineer starts from it)

`/api/submit` with a `prompt` field lands here too (`submit_prompt`).
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from web import tournament_flow as tf
from web.app_context import AppContext, error_json
from web.keys import lookup
from web.prompt_store import (
    MAX_PROMPT_CHARS,
    Generation,
    PromptStore,
    generation_for_upload,
    generation_from_json,
    latest_generations,
    newest_by_team,
    prompt_problem,
    prompt_round,
    prompt_to_json,
    team_panel,
    total_usd,
)
from web.security import request_key
from web.submissions import RUNNER_ENTRY, rate_decision, visible_submissions

PROMPT_CUTOFF_S = float(os.environ.get("ARENA_PROMPT_CUTOFF_S") or 120)
DESKS: dict[int, Any] = {}  # id(AppContext) -> submit_prompt(team, name, text)
MAX_NAME_CHARS = 40


def clean_name(raw: Any) -> str:
    return " ".join(str(raw or "").split())[:MAX_NAME_CHARS]


def round_note(prompt_round_no: int, name: str, sent: str) -> str:
    return (f"Prompt from {name or 'your team'} at {sent[11:16]} UTC, for round {prompt_round_no}. Your team's engineer turns your team's "
            f"newest prompt for that round into its bot; send another one to replace it. Everyone sees it, and the code, once that match ends.")


def prompts_router(context: AppContext) -> APIRouter:
    router = APIRouter()
    settings, director, vault = context.settings, context.director, context.vault
    store = PromptStore(settings.league_dir)
    prompt_times_by_team: dict[str, tuple[float, ...]] = {}

    def team_slugs() -> list[str]:
        return [slug for slug, _ in director.teams()]

    def is_admin(key: str) -> bool:
        record = lookup(settings, key)
        return record is not None and record.role == "admin"

    def tournament_now() -> tuple[str | None, str | None, int, float | None, float]:
        """(tournament id, stage, round the next prompt is for, review time left, review length)."""
        tournament = getattr(director, "tournament", None)
        clock = getattr(director, "clock", time.monotonic)
        stage = getattr(tournament, "stage", None)
        left = tf.review_left(tournament, clock()) if tournament is not None else None
        review_s = float(getattr(tournament, "review_s", 0.0) or 0.0)
        round_no = prompt_round(bool(director.locked), int(director.state.round_no), stage, left, review_s, PROMPT_CUTOFF_S)
        tournament_id = getattr(tournament, "id", None) if tournament is not None and tf.is_running(tournament) else None
        return tournament_id, stage, round_no, left, review_s

    def upcoming_round() -> int:
        return int(director.state.round_no) + 1 if director.locked else int(director.state.round_no)

    async def submit_prompt(team: str, name: str, text: str) -> JSONResponse:
        if team not in team_slugs():
            return JSONResponse({"status": "rejected", "errors": [f"unknown team {team!r}: send team=<slug>, one of {', '.join(team_slugs())}"]}, status_code=400)
        problem = prompt_problem(text)
        if problem:
            return JSONResponse({"status": "rejected", "errors": [problem]}, status_code=422)
        decision = rate_decision(prompt_times_by_team.get(team, ()), time.monotonic(), settings.submit_policy)
        if not decision.allowed:
            seconds = max(1, int(decision.retry_after + 0.999))
            return JSONResponse({"status": "rejected", "errors": [f"rate limit: try again in {seconds}s"]}, status_code=429, headers={"Retry-After": str(seconds)})
        prompt_times_by_team[team] = decision.history
        tournament_id, _, round_no, _, _ = tournament_now()
        prompt = await asyncio.to_thread(store.record, team, name, text, tournament_id, round_no)
        return JSONResponse({"status": "accepted", "id": prompt.id, "team": team, "name": name, "tournament_id": tournament_id,
                             "round": round_no, "queued_for_round": round_no, "note": round_note(round_no, name, prompt.time)})

    async def read_prompt_fields(request: Request) -> dict[str, str]:
        content_type = request.headers.get("content-type", "").lower()
        if content_type.startswith("application/json"):
            body = await request.json()
            return {k: str(body.get(k) or "") for k in ("team", "name", "prompt")} if isinstance(body, dict) else {}
        form = await request.form(max_files=1, max_fields=6)
        fields: dict[str, str] = {}
        for key in ("team", "name", "prompt"):
            value = form.get(key)
            if value is not None and not isinstance(value, str):
                value = (await value.read(MAX_PROMPT_CHARS * 4 + 1)).decode("utf-8", errors="replace")
            fields[key] = value or request.query_params.get(key, "")
        return fields

    DESKS[id(context)] = submit_prompt  # /api/submit's prompt field calls the same code

    @router.post("/api/prompt")
    async def api_prompt(request: Request):
        try:
            fields = await read_prompt_fields(request)
        except Exception:  # noqa: BLE001 - a malformed body is the sender's problem
            return JSONResponse({"status": "rejected", "errors": ["send team, name and prompt as form fields (curl -F) or JSON"]}, status_code=400)
        return await submit_prompt(fields.get("team", "").strip().lower(), clean_name(fields.get("name")), fields.get("prompt", ""))

    @router.get("/api/prompts")
    async def api_prompts(team: str = Query(...), limit: int = Query(20, ge=1, le=100)):
        if team not in team_slugs():
            return error_json("unknown team", 404)
        prompts = [p for p in store.prompts() if p.team == team][::-1][:limit]
        generations = latest_generations(store.generations())
        _, _, round_no, _, _ = tournament_now()
        mine = newest_by_team(store.prompts(), upcoming_round(), tournament_now()[0]).get(team)
        rows = []
        for prompt in prompts:
            generation = generations.get(prompt.id)
            rows.append({**prompt_to_json(prompt), "generation": generation_json(generation)})
        return {"team": team, "next_prompt_round": round_no, "upcoming_round": upcoming_round(),
                "current": {**prompt_to_json(mine), "generation": generation_json(generations.get(mine.id))} if mine else None,
                "prompts": rows}

    @router.get("/api/prompts/code")
    async def api_prompt_code(team: str = Query(...), prompt_id: str = Query(...)):
        """The general.py a prompt became (the team page shows it once it is made)."""
        generation = latest_generations(store.generations()).get(prompt_id)
        if team not in team_slugs() or generation is None or generation.team != team or generation.status != "ready" or not generation.upload_id:
            return error_json("no code for this prompt yet", 404)
        path = vault.dirs.team_dir(team) / generation.upload_id / "bot" / RUNNER_ENTRY
        if not path.is_file():
            return error_json("no code for this prompt yet", 404)
        return PlainTextResponse(path.read_text("utf-8", errors="replace"), media_type="text/x-python; charset=utf-8")

    @router.get("/api/rounds/{round_no}/prompts")
    async def api_round_prompts(round_no: int):
        if round_no > int(director.revealed_through()):
            return error_json(f"round {round_no} is not revealed yet: prompts show once its match ends", 403)
        pins_path = vault.dirs.root / "rounds" / str(round_no) / "pins.json"
        pins = json.loads(pins_path.read_text()).get("pins") or [] if pins_path.exists() else []
        generations = store.generations()
        out = []
        for pin in pins:
            generation = generation_for_upload(generations, pin.get("upload_id"), None)
            prompt = store.prompt(generation.prompt_id) if generation else None
            out.append({"team": pin.get("team"), "sha": pin.get("sha"), "source": pin.get("source"),
                        "prompt": prompt_to_json(prompt) if prompt else None,
                        "made_by": "prompt" if prompt else ("organiser" if pin.get("source") == "bot" else pin.get("source"))})
        return {"round": round_no, "teams": out}

    @router.get("/api/admin/prompts")
    async def admin_prompts(key: str = Depends(request_key)):
        if not is_admin(key):
            return error_json("admin key required", 403)
        tournament_id, stage, next_prompt_round, left, review_s = tournament_now()
        upcoming = upcoming_round()
        newest = newest_by_team(store.prompts(), upcoming, tournament_id)
        return {"tournament_id": tournament_id, "stage": stage, "upcoming_round": upcoming, "next_prompt_round": next_prompt_round,
                "review_left_s": left, "cutoff_s": PROMPT_CUTOFF_S, "revealed_through": int(director.revealed_through()),
                "teams": team_slugs(), "prompts": {team: prompt_to_json(p) for team, p in newest.items()}}

    @router.post("/api/admin/generations")
    async def admin_report_generation(request: Request, key: str = Depends(request_key)):
        if not is_admin(key):
            return error_json("admin key required", 403)
        body = await request.json()
        generation = generation_from_json(body if isinstance(body, dict) else {})
        if generation is None:
            return error_json("bad generation row", 400)
        return {"ok": True, "generation": generation_json(await asyncio.to_thread(store.report, generation))}

    @router.get("/api/admin/generations")
    async def admin_generations(key: str = Depends(request_key)):
        if not is_admin(key):
            return error_json("admin key required", 403)
        tournament_id = tournament_now()[0]
        upcoming = upcoming_round()
        rows = store.generations()
        newest = newest_by_team(store.prompts(), upcoming, tournament_id)
        return {"round": upcoming, "tournament_id": tournament_id, "total_usd": total_usd(rows), "generations": len(latest_generations(rows)),
                "teams": team_panel(team_slugs(), newest, latest_generations(rows), upcoming)}

    @router.get("/api/admin/bot/source")
    async def admin_bot_source(team: str = Query(...), key: str = Depends(request_key)):
        if not is_admin(key):
            return error_json("admin key required", 403)
        current = next((row for row in visible_submissions(vault.rows(), role="team", slug=team) if row.status == "accepted"), None)
        path = vault.dirs.team_dir(team) / current.id / "bot" / RUNNER_ENTRY if current else None
        if path is None or not path.is_file():
            return error_json("no accepted bot yet", 404)
        return PlainTextResponse(path.read_text("utf-8", errors="replace"), media_type="text/x-python; charset=utf-8")

    return router


def generation_json(generation: Generation | None) -> dict[str, Any] | None:
    if generation is None:
        return None
    return {"status": generation.status, "round": generation.round, "upload_id": generation.upload_id, "sha": generation.sha,
            "reason": generation.reason, "attempts": generation.attempts, "seconds": generation.seconds, "usd": generation.usd, "time": generation.time}
