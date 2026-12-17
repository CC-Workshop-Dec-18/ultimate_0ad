"""Teams of people: the public /join page, a team's own name/members/scrimmages, admin team actions.

The rules live in `web.team_registry` (join, names, members, slots) and `arena.team_records`
(stats). These handlers read input, call them, and write JSON. Keys are never logged; the
admin sees a team's key only through the explicit "show key" action.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse

from arena import team_records as tr
from web.app_context import AppContext, error_json, page
from web.config import KeyRecord
from web.keys import by_slug, lookup
from web.routes_bot import PARTICIPANT_RULES, public_origin
from web.scrimmage_feed import DEFAULT_GAMES_SHOWN, MAX_GAMES_SHOWN, game_to_json, load_scrimmage_games
from web.security import Bucket, BucketLimit, client_ip, next_bucket, request_key, retry_after_header_s
from web.team_registry import (
    EMPTY_SLOT_MODES,
    JoinDecision,
    RegistryError,
    TeamRegistry,
    WorkshopTeam,
    join_prompt,
    team_to_public_json,
)

log = logging.getLogger("arena.web")

# /join is keyless, so it has its own per-IP budget. A whole room can share one IP: the burst
# covers every group joining at once plus typos.
JOIN_LIMIT = BucketLimit(tokens_per_s=0.2, burst_tokens=30.0)
ADMIN_TEAM_ACTIONS = ("show-key", "rename", "free", "remove", "assign")
JOIN_STATUS_HTTP = {"invalid": 400, "name_taken": 409, "arena_full": 409}


def join_status_json(registry: TeamRegistry) -> dict[str, Any]:
    """Public: who has joined (names, members, nation) and how many nations are free. No keys."""
    teams = registry.all_teams(include_removed=False)
    nations = registry.nations_by_slug
    free = registry.free_slots()
    return {
        "slots_total": len(registry.slot_order),
        "slots_free": len(free),
        "is_full": not free,
        "teams": [team_to_public_json(team, nations) for team in teams if team.holds_key],
    }


def join_refusal_json(decision: JoinDecision, registry: TeamRegistry) -> dict[str, Any]:
    out: dict[str, Any] = {
        "ok": False,
        "code": decision.outcome,
        "error": decision.problems[0] if decision.problems else decision.outcome,
        "problems": list(decision.problems),
    }
    if decision.outcome == "arena_full":
        out["teams"] = join_status_json(registry)["teams"]
    return out


def admin_team_json(team: WorkshopTeam, registry: TeamRegistry) -> dict[str, Any]:
    """Public fields plus what the admin needs to manage the team. Still no key."""
    return {**team_to_public_json(team, registry.nations_by_slug), "key_slug": team.key_slug, "holds_key": team.holds_key, "removed_at": team.removed_at}


def read_records(db_path: str) -> tuple[tuple[tr.TeamRecord, ...], tuple[tr.VersionRecord, ...]]:
    path = Path(db_path)
    if not path.is_file():
        return (), ()
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5.0)
    try:
        rows = tr.load_result_rows(connection)
        teams = tr.load_teams(connection)
    finally:
        connection.close()
    return tr.team_records(rows, teams), tr.version_records(rows, teams)


def teams_router(context: AppContext) -> APIRouter:
    router = APIRouter()
    settings, director = context.settings, context.director
    registry: TeamRegistry = context.registry  # type: ignore[assignment]
    join_buckets: dict[str, Bucket] = {}
    join_buckets_lock = threading.Lock()

    def team_key(key: str) -> KeyRecord | None:
        key_record = lookup(settings, key)
        return key_record if key_record is not None and key_record.role == "team" else None

    def is_admin(key: str) -> bool:
        key_record = lookup(settings, key)
        return key_record is not None and key_record.role == "admin"

    def spend_join_token(request: Request) -> float:
        """0 when allowed, else seconds to wait."""
        address = client_ip(request.scope)
        with join_buckets_lock:
            if len(join_buckets) > 10_000:
                join_buckets.clear()
            decision = next_bucket(join_buckets.get(address), time.monotonic(), JOIN_LIMIT)
            join_buckets[address] = decision.bucket
        return 0.0 if decision.is_allowed else decision.retry_after_s

    # ---- public join ----------------------------------------------------------------

    @router.get("/join")
    @router.get("/join/")
    async def join_page():
        return page("join.html")

    @router.get("/api/join")
    async def api_join_status():
        return await asyncio.to_thread(join_status_json, registry)

    @router.post("/api/join")
    async def api_join(request: Request):
        retry_after_s = spend_join_token(request)
        if retry_after_s:
            seconds = retry_after_header_s(retry_after_s)
            return JSONResponse({"ok": False, "code": "rate_limited", "error": f"too many tries; wait {seconds}s", "retry_after": seconds},
                                status_code=429, headers={"Retry-After": str(seconds)})
        try:
            body = await request.json()
        except ValueError:
            return error_json('body must be JSON: {"name": "...", "members": ["...", "..."]}', 400, ok=False, code="invalid")
        if not isinstance(body, dict):
            return error_json('body must be a JSON object', 400, ok=False, code="invalid")
        decision, team = await asyncio.to_thread(registry.join, body.get("name"), body.get("members"))
        if team is None or team.slot is None:
            return JSONResponse(join_refusal_json(decision, registry), status_code=JOIN_STATUS_HTTP.get(decision.outcome, 409))
        key_record = by_slug(settings, team.slot)
        if key_record is None:
            log.error("join: slot %s has no key record", team.slot)
            return error_json("this nation has no key configured; ask the organiser", 500, ok=False, code="no_key")
        origin = public_origin(request)
        rules_text = PARTICIPANT_RULES.read_text() if PARTICIPANT_RULES.is_file() else ""
        public_team = team_to_public_json(team, registry.nations_by_slug)
        log.info("team %r joined as %s (id %s)", team.name, team.slot, team.id)
        return {
            "ok": True,
            "team": public_team,
            "nation": public_team["nation"],
            "key": key_record.key,
            "team_page": f"/t/{key_record.key}",
            "team_url": f"{origin}/t/{key_record.key}",
            "prompt": join_prompt(rules_text, key_record.key, origin),
        }

    # ---- a team's own record ----------------------------------------------------------

    def own_team_json(key_record: KeyRecord) -> dict[str, Any]:
        team = registry.team_for_slot(key_record.slug)
        records, versions = read_records(settings.history_db)
        own_records = [tr.record_to_json(record) for record in records if team and record.workshop_team_id == team.id]
        own_versions = [tr.record_to_json(record) for record in versions if team and record.workshop_team_id == team.id]
        return {
            "slot": key_record.slug,
            "nation": key_record.name,
            "civ": key_record.civ,
            "color": key_record.color,
            "team": team_to_public_json(team, registry.nations_by_slug) if team else None,
            "join_url": "/join",
            "records": own_records,
            "versions": own_versions,
        }

    @router.get("/api/team")
    async def api_team(key: str = Depends(request_key)):
        key_record = team_key(key)
        if key_record is None:
            return error_json("team key required", 403)
        return await asyncio.to_thread(own_team_json, key_record)

    async def change_members(request: Request, key: str):
        key_record = team_key(key)
        if key_record is None:
            return error_json("team key required", 403)
        team = await asyncio.to_thread(registry.team_for_slot, key_record.slug)
        if team is None:
            return error_json(f"no team has joined as {key_record.name} yet; join at /join", 404, ok=False)
        try:
            body = await request.json()
        except ValueError:
            return error_json('body must be JSON: {"members": ["...", "..."]}', 400, ok=False)
        if not isinstance(body, dict) or "members" not in body:
            return error_json('body must be JSON: {"members": ["...", "..."]}', 400, ok=False)
        try:
            updated = await asyncio.to_thread(registry.update_members, team.id, body["members"])
        except RegistryError as refusal:
            return error_json(str(refusal), refusal.http_status, ok=False, problems=str(refusal).split("; "))
        return {"ok": True, "team": team_to_public_json(updated, registry.nations_by_slug)}

    @router.patch("/api/team")
    async def api_team_patch(request: Request, key: str = Depends(request_key)):
        return await change_members(request, key)

    @router.put("/api/team")
    async def api_team_put(request: Request, key: str = Depends(request_key)):
        return await change_members(request, key)

    @router.get("/api/scrimmages")
    async def api_scrimmages(key: str = Depends(request_key), limit: int = Query(DEFAULT_GAMES_SHOWN, ge=1, le=MAX_GAMES_SHOWN)):
        key_record = team_key(key)
        if key_record is None:
            return error_json("team key required", 403)

        def collect() -> dict[str, Any]:
            team = registry.team_for_slot(key_record.slug)
            team_id = team.id if team else None
            games = load_scrimmage_games(settings.history_db, team_id, key_record.slug, limit)
            records, _ = read_records(settings.history_db)
            record = next((r for r in records if team_id is not None and r.workshop_team_id == team_id and r.kind == "scrimmage"), None)
            return {
                "slot": key_record.slug,
                "team_id": team_id,
                "team_name": team.name if team else None,
                "record": tr.record_to_json(record) if record else None,
                "scrimmages": [game_to_json(game) for game in games],
            }

        return await asyncio.to_thread(collect)

    # ---- admin --------------------------------------------------------------------------

    def admin_teams_json() -> dict[str, Any]:
        teams = registry.all_teams()
        records, versions = read_records(settings.history_db)
        nations = registry.nations_by_slug
        return {
            "teams": [admin_team_json(team, registry) for team in teams],
            "free_slots": [{"slug": slug, "nation": nations[slug].name} for slug in registry.free_slots()],
            "nations": [{"slug": nation.slug, "nation": nation.name, "civ": nation.civ, "color": nation.color} for nation in registry.nations],
            "empty_slot_mode": registry.empty_slot_mode(),
            "empty_slot_modes": list(EMPTY_SLOT_MODES),
            "settings_file": str(registry.settings_path),
            "records": [tr.record_to_json(record) for record in records],
            "versions": [tr.record_to_json(record) for record in versions],
        }

    @router.get("/api/admin/teams")
    async def api_admin_teams(key: str = Depends(request_key)):
        if not is_admin(key):
            return error_json("admin key required", 403)
        return await asyncio.to_thread(admin_teams_json)

    @router.post("/api/admin/teams/{team_id}/{action}")
    async def api_admin_team_action(team_id: int, action: str, request: Request, key: str = Depends(request_key)):
        if not is_admin(key):
            return error_json("admin key required", 403)
        if action not in ADMIN_TEAM_ACTIONS:
            return error_json(f"action must be one of {', '.join(ADMIN_TEAM_ACTIONS)}", 404, ok=False)
        try:
            body = await request.json()
        except ValueError:
            body = {}
        body = body if isinstance(body, dict) else {}
        if action == "show-key":
            team = await asyncio.to_thread(registry.team, team_id)
            if team is None:
                return error_json(f"no team with id {team_id}", 404, ok=False)
            key_record = by_slug(settings, team.slot) if team.holds_key and team.slot else None
            log.info("admin: showed the key of team id %s", team_id)
            return {
                "ok": True, "action": action, "team_id": team_id,
                "key": key_record.key if key_record else None,
                "team_page": f"/t/{key_record.key}" if key_record else None,
                "text": f"{team.name} holds {key_record.name}" if key_record else f"{team.name} holds no nation (freed or removed)",
            }
        try:
            if action == "rename":
                team = await asyncio.to_thread(registry.rename, team_id, body.get("name"))
                text = f"renamed team {team_id} to {team.name}"
            elif action == "free":
                team = await asyncio.to_thread(registry.free_slot, team_id)
                text = f"freed the nation of {team.name}; it keeps its history"
            elif action == "remove":
                team = await asyncio.to_thread(registry.remove, team_id)
                text = f"removed {team.name}; its history stays"
            else:
                team = await asyncio.to_thread(registry.assign, team_id, str(body.get("slot") or ""))
                text = f"{team.name} now plays {team.slot}"
        except RegistryError as refusal:
            director.log_action(f"team-{action}", False, str(refusal))
            return error_json(str(refusal), refusal.http_status, ok=False)
        director.log_action(f"team-{action}", True, text)
        return {"ok": True, "action": action, "team": admin_team_json(team, registry), "text": text}

    @router.post("/api/admin/empty-slot-mode")
    async def api_admin_empty_slot_mode(request: Request, key: str = Depends(request_key)):
        if not is_admin(key):
            return error_json("admin key required", 403)
        try:
            body = await request.json()
        except ValueError:
            body = {}
        mode_value = body.get("mode") if isinstance(body, dict) else None
        try:
            mode = await asyncio.to_thread(registry.set_empty_slot_mode, mode_value)
        except RegistryError as refusal:
            return error_json(str(refusal), 400, ok=False)
        text = "empty nations: the house starter bot fills them" if mode == "starter" else "empty nations sit out the main game"
        director.log_action("empty-slot-mode", True, text)
        return {"ok": True, "empty_slot_mode": mode, "text": text}

    return router
