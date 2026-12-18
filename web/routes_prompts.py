"""Prompts: participants send a strategy prompt; the team agents turn it into the team's bot.

    POST /api/prompt                       team, prompt (+ name, tournament: optional) (form or JSON): store it for the next round
    GET  /api/prompts?team=<slug>          a team's prompts and their generations (public, like the team page)
    GET  /api/rounds/{n}/prompts           the prompt behind every team's bot in round n (once revealed)
    GET  /api/admin/prompts                the watcher's view: upcoming round, each team's newest prompt for it
    POST /api/admin/generations            the watcher reports a generation step (waiting/writing/ready/failed)
    GET  /api/admin/generations            the admin page: every team's status, the watcher's view (delivered, picked up,
                                           agent online, stuck) and the summary line (web/round_readiness.py)
    POST /api/admin/generations/resend     team: ask the watcher to send that team's newest prompt to its agent again
    POST /api/admin/watcher                the watcher's heartbeat (every look); the answer carries the pending resends
    GET  /api/admin/bot/source?team=<slug> the team's current bot (the agent starts from it)

`/api/submit` with a `prompt` field lands here too (`submit_prompt`).
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import os
import time
from datetime import datetime, timezone
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from arena.bot_file import find_bot_file
from web import tournament_flow as tf
from web.round_readiness import is_watcher_online, kept_rounds, pending_resends, readiness
from web.app_context import AppContext, error_json
from web.keys import lookup
from web.prompt_store import (
    MAX_PROMPT_CHARS,
    effective_cutoff,
    Generation,
    Prompt,
    PromptStore,
    generation_for_upload,
    generation_from_json,
    latest_generations,
    belongs_to,
    newest_by_team,
    prompt_problem,
    prompt_round,
    prompt_to_json,
    team_panel,
    total_usd,
)
from web.round_reveal import is_round_revealed, pins_data, reveal_refusal, tournament_pin_rounds
from web.security import request_key
from web.submissions import rate_decision, visible_submissions

log = logging.getLogger(__name__)
PROMPT_CUTOFF_S = float(os.environ.get("ARENA_PROMPT_CUTOFF_S") or 120)
DESKS: dict[int, Any] = {}  # id(AppContext) -> submit_prompt(team, name, text)
MAX_NAME_CHARS = 40


def clean_name(raw: Any) -> str:
    return " ".join(str(raw or "").split())[:MAX_NAME_CHARS]


PROMPT_FIELDS = ("team", "name", "prompt", "tournament")
PUBLIC_SITE = "https://arena.gameplan-science.com"


def same_name(first_name: Any, second_name: Any) -> bool:
    """Names match trimmed, spaces collapsed, case-insensitive ('  ana b. ' == 'Ana B.'). Pure."""
    return " ".join(str(first_name or "").split()).casefold() == " ".join(str(second_name or "").split()).casefold()


def not_member_message(team: str, team_name: str, site: str = PUBLIC_SITE) -> str:
    return f"Only people on {team_name} can send {team_name}'s prompt. Join {team_name} first: {site}/join?team={team}"


def is_team_member(name: str, team: str, people: Iterable[Any]) -> bool:
    """Mason, Dec 18: only someone who joined THAT team (in the current tournament) may send its prompt. Pure."""
    return bool(name.strip()) and any(person.team == team and same_name(person.name, name) for person in people)


def wrong_tournament(sent_for: str, taking: str | None) -> str:
    """Pure: why a prompt for another tournament is refused (a page left open from an old tournament)."""
    if not taking:
        return f"tournament {sent_for} is not taking prompts now"
    return f"tournament {sent_for} is not taking prompts now: prompts go to {taking} (open its team page)"


def local_clock(iso_time: str) -> str:
    """`2026-12-18T22:29:05.123+00:00` → `14:29` in the server's local time (the room's clock, as the upload notes). Pure but for the zone."""
    try:
        return datetime.fromisoformat(iso_time.replace("Z", "+00:00")).astimezone().strftime("%H:%M")
    except ValueError:
        return iso_time


def round_note(prompt_round_no: int, name: str, sent: str) -> str:
    return (f"Prompt from {name or 'your team'} at {local_clock(sent)}, for round {prompt_round_no}. Your team's agent turns your team's "
            f"newest prompt for that round into its bot; send another one to replace it. Everyone sees it, and the code, once that match ends.")


def prompts_router(context: AppContext) -> APIRouter:
    router = APIRouter()
    settings, director, vault = context.settings, context.director, context.vault
    store = PromptStore(settings.league_dir)
    prompt_times_by_team: dict[str, tuple[float, ...]] = {}
    watcher_beat: dict[str, Any] = {}  # the watcher's last heartbeat: {"time": epoch, "teams": {slug: {...}}}
    resends: dict[str, str] = {}  # team -> when the admin asked to resend (ISO); dropped once the watcher reports it handled

    def team_slugs() -> list[str]:
        return [slug for slug, _ in director.teams()]

    def is_admin(key: str) -> bool:
        record = lookup(settings, key)
        return record is not None and record.role == "admin"

    def is_manual_start_now() -> bool:
        """Does the organiser start the next round by hand (the review has no end time)?"""
        return bool(getattr(director, "is_manual_next_round", lambda: False)())

    def tournament_now() -> tuple[str | None, str | None, int, float | None, float]:
        """(tournament id, stage, round the next prompt is for, review time left, review length)."""
        tournament = getattr(director, "tournament", None)
        clock = getattr(director, "clock", time.monotonic)
        stage = getattr(tournament, "stage", None)
        left = tf.review_left(tournament, clock()) if tournament is not None else None
        review_s = float(getattr(tournament, "review_s", 0.0) or 0.0)
        round_no = prompt_round(bool(director.locked), int(director.state.round_no), stage, left, review_s, PROMPT_CUTOFF_S, is_manual_start_now())
        # Running, or set up with the tournament maker (idle with its id): round 1 prompts sent during
        # Setup belong to that tournament, never to the last group's.
        is_set_up = tournament is not None and getattr(tournament, "stage", None) == "idle" and getattr(tournament, "id", None)
        tournament_id = getattr(tournament, "id", None) if tournament is not None and (tf.is_running(tournament) or is_set_up) else None
        return tournament_id, stage, round_no, left, review_s

    def upcoming_round() -> int:
        return int(director.state.round_no) + 1 if director.locked else int(director.state.round_no)

    def member_problem(team: str, name: str) -> str | None:
        """Why this name may not send this team's prompt, or None. No registry (tests, old setups): no limit.
        The registry unreadable: let it through (fail soft) rather than block a team mid-review."""
        registry = context.registry
        if registry is None:
            return None
        try:
            if is_team_member(name, team, registry.people()):
                return None
            nation = registry.nations_by_slug.get(team)
        except sqlite3.Error:
            log.exception("prompt member check failed; letting %s through", team)
            return None
        return not_member_message(team, getattr(nation, "name", None) or team.capitalize())

    async def submit_prompt(team: str, name: str, text: str, tournament: str = "", is_admin_sender: bool = False) -> JSONResponse:
        if team not in team_slugs():
            return JSONResponse({"status": "rejected", "errors": [f"unknown team {team!r}: send team=<slug>, one of {', '.join(team_slugs())}"]}, status_code=400)
        if not is_admin_sender:  # the organiser (admin key, or the admin host) may send for any team
            problem = await asyncio.to_thread(member_problem, team, name)
            if problem:
                return JSONResponse({"status": "rejected", "code": "not_on_team", "errors": [problem]}, status_code=403)
        problem = prompt_problem(text)
        if problem:
            return JSONResponse({"status": "rejected", "errors": [problem]}, status_code=422)
        decision = rate_decision(prompt_times_by_team.get(team, ()), time.monotonic(), settings.submit_policy)
        if not decision.allowed:
            seconds = max(1, int(decision.retry_after + 0.999))
            return JSONResponse({"status": "rejected", "errors": [f"rate limit: try again in {seconds}s"]}, status_code=429, headers={"Retry-After": str(seconds)})
        prompt_times_by_team[team] = decision.history
        tournament_id, stage, round_no, _, _ = tournament_now()
        if tournament and tournament != tournament_id:
            return JSONResponse({"status": "rejected", "errors": [wrong_tournament(tournament, tournament_id)]}, status_code=409)
        rounds_total = int(getattr(getattr(director, "tournament", None), "rounds_total", 0) or 0)
        if tournament_id and is_past_last_round(stage, round_no, rounds_total):
            return JSONResponse({"status": "rejected", "errors": [
                f"the tournament ends after round {rounds_total}: a prompt sent now would not play"]}, status_code=409)
        prompt = await asyncio.to_thread(store.record, team, name, text, tournament_id, round_no)
        return JSONResponse({"status": "accepted", "id": prompt.id, "team": team, "name": name, "tournament_id": tournament_id,
                             "round": round_no, "queued_for_round": round_no, "time": prompt.time, "note": round_note(round_no, name, prompt.time)})

    async def read_prompt_fields(request: Request) -> dict[str, str]:
        content_type = request.headers.get("content-type", "").lower()
        if content_type.startswith("application/json"):
            body = await request.json()
            return {k: str(body.get(k) or "") for k in PROMPT_FIELDS} if isinstance(body, dict) else {}
        form = await request.form(max_files=1, max_fields=8)
        fields: dict[str, str] = {}
        for key in PROMPT_FIELDS:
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
            return JSONResponse({"status": "rejected", "errors": ["send team and prompt (name optional) as form fields (curl -F) or JSON"]}, status_code=400)
        return await submit_prompt(fields.get("team", "").strip().lower(), clean_name(fields.get("name")), fields.get("prompt", ""),
                                   fields.get("tournament", "").strip()[:80], is_admin_sender=is_admin(request_key(request)))

    def shown(prompt: Prompt, key: str) -> dict[str, Any]:
        """A prompt as this viewer may see it: its text only once its round's match ended (or for the admin)."""
        out = prompt_to_json(prompt)
        if not is_admin(key) and not is_round_revealed(prompt.round, int(director.revealed_through())):
            out["text"] = None
            out["hidden"] = f"shown to everyone when match {prompt.round} ends"
        return out

    @router.get("/api/prompts")
    async def api_prompts(team: str = Query(...), key: str = Depends(request_key), limit: int = Query(20, ge=1, le=100)):
        """A team's prompts, newest first, and what became of each. Texts open with their round."""
        if team not in team_slugs():
            return error_json("unknown team", 404)
        all_prompts, all_generations = store.prompts(), store.generations()
        prompts = [p for p in all_prompts if p.team == team][::-1][:limit]
        generations = latest_generations(all_generations)
        tournament_id, stage, round_no, review_left_s, review_s = tournament_now()
        # Ours: the newest prompt for a round not yet played (the next match, or the one after once the cutoff passed).
        pending = [p for p in all_prompts if p.team == team and p.round >= upcoming_round() and belongs_to(p, tournament_id, all_prompts)]
        mine = max(pending, key=lambda p: p.time) if pending else None

        def row(prompt: Prompt) -> dict[str, Any]:
            return {**shown(prompt, key), "generation": generation_json(generations.get(prompt.id)), "steps": status_steps(all_generations, prompt.id)}

        team_prompts = [p for p in all_prompts if p.team == team]
        pins = team_pins(vault.dirs.root, tournament_id, team) if tournament_id else {}
        played = [played_in_round(n, pins[n], team_prompts, all_generations) for n in sorted(pins, reverse=True)[:20]]
        return {"team": team, "stage": stage, "next_prompt_round": round_no, "upcoming_round": upcoming_round(),
                "review_left_s": review_left_s, "review_s": review_s, "cutoff_s": effective_cutoff(review_s, PROMPT_CUTOFF_S), "manual_start": is_manual_start_now(),
                "rounds_total": int(getattr(getattr(director, "tournament", None), "rounds_total", 0) or 0) or None,
                "current": row(mine) if mine else None, "prompts": [row(p) for p in prompts], "played": played}

    @router.get("/api/prompts/code")
    async def api_prompt_code(prompt_id: str = Query(...), team: str = Query(...), key: str = Depends(request_key)):
        """The strategy.py a prompt became: for everyone once its round's match ended, like the bots."""
        generation = latest_generations(store.generations()).get(prompt_id)
        if generation is not None and not is_admin(key) and not is_round_revealed(generation.round, int(director.revealed_through())):
            return error_json(f"the code shows when match {generation.round} ends, like every bot", 409)
        if team not in team_slugs() or generation is None or generation.team != team or generation.status != "ready" or not generation.upload_id:
            return error_json("no code for this prompt yet", 404)
        path = find_bot_file(vault.dirs.team_dir(team) / generation.upload_id / "bot")
        if path is None:
            return error_json("no code for this prompt yet", 404)
        return PlainTextResponse(path.read_text("utf-8", errors="replace"), media_type="text/x-python; charset=utf-8")

    @router.get("/api/rounds/{round_no}/prompts")
    async def api_round_prompts(round_no: int, tournament: str = Query("", max_length=80)):
        """Public once round n's match ended (409 before, like the bots): each team's prompt and the bot it became.
        `?tournament=<id>` (default: the current one) shows that tournament's round n only."""
        from web.routes_rounds import tournament_status  # here: routes_rounds imports routes_bot, which imports this module

        current = tournament_status(director).get("id") or None  # the same 'current' as /api/rounds/<n>/bots
        tournament_id = tournament.strip() or current
        if tournament_id == current:  # an earlier tournament's rounds have all ended
            refused = reveal_refusal(round_no, int(director.revealed_through()), None)
            if refused is not None:
                return error_json(refused[1].replace("bots, rejects", "prompts, bots, rejects"), refused[0], round=round_no)

        def build() -> list[dict[str, Any]]:
            data = pins_data(vault.dirs.root, round_no, tournament_id) or {}
            return round_prompt_rows(round_no, data.get("pins") or [], store.prompts(), store.generations(), team_slugs(), tournament_id)

        return {"round": round_no, "tournament_id": tournament_id, "teams": await asyncio.to_thread(build)}

    @router.get("/api/admin/prompts")
    async def admin_prompts(key: str = Depends(request_key)):
        if not is_admin(key):
            return error_json("admin key required", 403)
        tournament_id, stage, next_prompt_round, left, review_s = tournament_now()
        upcoming = upcoming_round()
        newest = newest_by_team(store.prompts(), upcoming, tournament_id)
        return {"tournament_id": tournament_id, "stage": stage, "upcoming_round": upcoming, "next_prompt_round": next_prompt_round,
                "review_left_s": left, "cutoff_s": effective_cutoff(review_s, PROMPT_CUTOFF_S), "manual_start": is_manual_start_now(), "revealed_through": int(director.revealed_through()),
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
        all_prompts = store.prompts()
        kept = kept_rounds(all_prompts, rows, tournament_id, upcoming, belongs_to)
        panel = [{**row, "kept_round": kept.get(row["team"])} for row in team_panel(team_slugs(), newest, latest_generations(rows), upcoming)]
        readiness_view = readiness(panel, watcher_beat, resends, time.time())
        return {"round": upcoming, "tournament_id": tournament_id, "total_usd": total_usd(rows), "generations": len(latest_generations(rows)),
                "teams": readiness_view["teams"], "summary": readiness_view["summary"]}

    @router.post("/api/admin/generations/resend")
    async def admin_resend(request: Request, key: str = Depends(request_key)):
        """Send a team's newest prompt to its agent again (the watcher does it at its next look, within ~10 s)."""
        if not is_admin(key):
            return error_json("admin key required", 403)
        try:
            body = await request.json()
        except ValueError:
            body = {}
        team = str((body or {}).get("team") or "").strip().lower() if isinstance(body, dict) else ""
        if team not in team_slugs():
            return error_json("unknown team", 404)
        if team not in newest_by_team(store.prompts(), upcoming_round(), tournament_now()[0]):
            return error_json("this team has sent no prompt for the next round", 409)
        resends[team] = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        note = "" if is_watcher_online(watcher_beat, time.time()) else " The team watcher is not running: start it, or nothing is sent."
        return {"ok": True, "team": team, "asked": resends[team], "note": "Sent to the team watcher; it resends within about 10 s." + note}

    @router.post("/api/admin/watcher")
    async def admin_watcher_beat(request: Request, key: str = Depends(request_key)):
        if not is_admin(key):
            return error_json("admin key required", 403)
        try:
            body = await request.json()
        except ValueError:
            return error_json("send JSON: {teams: {slug: {agent, prompt_id, delivered_at, picked_at, resend_seen}}}", 400)
        teams = body.get("teams") if isinstance(body, dict) else None
        if not isinstance(teams, dict):
            return error_json("send JSON: {teams: {slug: {agent, prompt_id, delivered_at, picked_at, resend_seen}}}", 400)
        beat_teams = {str(slug): {field: (None if value is None else str(value)[:80]) for field, value in row.items() if field in WATCHER_FIELDS}
                 for slug, row in teams.items() if isinstance(row, dict) and str(slug) in team_slugs()}
        watcher_beat.clear()
        watcher_beat.update({"time": time.time(), "teams": beat_teams})
        still_pending = pending_resends(resends, beat_teams)
        resends.clear()
        resends.update(still_pending)
        return {"ok": True, "resends": dict(resends)}

    @router.get("/api/admin/bot/source")
    async def admin_bot_source(team: str = Query(...), key: str = Depends(request_key)):
        if not is_admin(key):
            return error_json("admin key required", 403)
        current = next((row for row in visible_submissions(vault.rows(), role="team", slug=team) if row.status == "accepted"), None)
        path = find_bot_file(vault.dirs.team_dir(team) / current.id / "bot") if current else None
        if path is None:
            return error_json("no accepted bot yet", 404)
        return PlainTextResponse(path.read_text("utf-8", errors="replace"), media_type="text/x-python; charset=utf-8")

    return router


WATCHER_FIELDS = ("agent", "prompt_id", "status", "delivered_at", "picked_at", "resend_seen")


def is_past_last_round(stage: str | None, round_no: int, rounds_total: int) -> bool:
    """Would a prompt sent now be for a round after the tournament's last one? Pure."""
    return stage == "finished" or (rounds_total > 0 and round_no > rounds_total)


def round_prompt_rows(round_no: int, pins: list[dict[str, Any]], prompts: list[Prompt], generations: list[Generation], teams: list[str],
                      tournament_id: str | None = None) -> list[dict[str, Any]]:
    """Each team's prompt for round n of this tournament and the bot that played. Only this tournament's prompts
    (B6: round 1 of a new tournament showed the last one's), and only round n's: a team that sent nothing new
    has `prompt` null and `played` 'earlier prompt' with `bot_round` (its round 1 bot played again). A round n
    prompt whose bot did not play has `prompt_bot`: its status and when it was ready (after the start). Pure."""
    prompts = [prompt for prompt in prompts if belongs_to(prompt, tournament_id, prompts)]
    by_id = {prompt.id: prompt for prompt in prompts}
    newest = {prompt.team: prompt for prompt in sorted(prompts, key=lambda p: p.time) if prompt.round == round_no}  # the last one sent wins
    latest = latest_generations(generations)
    pinned = {str(pin.get("team")): pin for pin in pins}
    rows = []
    for team in sorted(set(teams) | set(pinned)):
        pin = pinned.get(team) or {}
        generation = generation_for_upload(generations, pin.get("upload_id"), None) if pin.get("upload_id") else None
        bot_prompt = by_id.get(generation.prompt_id) if generation else None
        is_this_rounds_bot = bot_prompt is not None and bot_prompt.round == round_no
        prompt = bot_prompt if is_this_rounds_bot else newest.get(team)
        if generation is not None:
            played = "prompt" if is_this_rounds_bot else "earlier prompt" if bot_prompt is not None else "organiser upload"
        else:
            played = "organiser upload" if pin.get("source") == "bot" else (pin.get("source") or ("prompt" if prompt is not None else "no bot"))
        unplayed = prompt if prompt is not None and not is_this_rounds_bot and pin else None
        rows.append({
            "team": team, "played": played, "sha": pin.get("sha") or None,
            "bot_round": bot_prompt.round if bot_prompt is not None else None,
            "prompt": prompt.text if prompt else None, "by": prompt.name if prompt else None, "sent": prompt.time if prompt else None,
            "prompt_id": prompt.id if prompt else None,
            "prompt_bot": unplayed_bot(unplayed, latest.get(unplayed.id), generations) if unplayed is not None else None,
            "code": f"/rounds/{round_no}#bot-{team}", "code_api": f"/api/rounds/{round_no}/bots",
        })
    return rows


def unplayed_bot(prompt: Prompt, generation: Generation | None, generations: Iterable[Generation]) -> dict[str, Any]:
    """Why a round's prompt did not play: its bot's status (ready later, failed, still writing or never picked up)
    and when it was first ready. Pure."""
    ready_times = [row.time for row in generations if row.prompt_id == prompt.id and row.status == "ready"]
    return {"status": generation.status if generation is not None else "waiting", "ready_at": min(ready_times) if ready_times else None,
            "reason": generation.reason if generation is not None and generation.status == "failed" else None}


def status_steps(rows: Iterable[Generation], prompt_id: str) -> list[dict[str, str]]:
    """When the agent reached each status for one prompt (first time each), oldest first. Pure."""
    steps: list[dict[str, str]] = []
    for row in rows:
        if row.prompt_id == prompt_id and (not steps or steps[-1]["status"] != row.status):
            steps.append({"status": row.status, "time": row.time})
    return steps


def played_in_round(round_no: int, pin: Mapping[str, Any] | None, prompts: Iterable[Prompt], generations: Iterable[Generation]) -> dict[str, Any]:
    """What a team's pinned bot for a round was, in words the page can use: one of our prompts (which, when,
    by whom), an organiser upload, the starter bot, or nothing. Pure."""
    if not pin:
        return {"round": round_no, "kind": "none"}
    source = str(pin.get("source") or "")
    if source != "bot":
        return {"round": round_no, "kind": "starter" if source == "starter" else "idle"}
    generation = generation_for_upload(list(generations), pin.get("upload_id"), None) if pin.get("upload_id") else None
    prompt = next((p for p in prompts if generation and p.id == generation.prompt_id), None)
    if prompt is None:
        return {"round": round_no, "kind": "upload"}
    return {"round": round_no, "kind": "prompt", "prompt_id": prompt.id, "prompt_round": prompt.round, "by": prompt.name, "sent": prompt.time}


def team_pins(league_root: Path, tournament_id: str | None, team: str) -> dict[int, dict[str, Any]]:
    """I/O: this team's pin in each round of this tournament (`<vault>/rounds/<id>/<n>/pins.json`, else the shared one)."""
    found: dict[int, dict[str, Any]] = {}
    for round_no, data in tournament_pin_rounds(league_root, tournament_id).items():
        pin = next((row for row in data.get("pins") or [] if isinstance(row, dict) and row.get("team") == team), None)
        if pin:
            found[round_no] = pin
    return found


def generation_json(generation: Generation | None) -> dict[str, Any] | None:
    if generation is None:
        return None
    return {"status": generation.status, "round": generation.round, "upload_id": generation.upload_id, "sha": generation.sha,
            "reason": generation.reason, "attempts": generation.attempts, "seconds": generation.seconds, "usd": generation.usd, "time": generation.time}
