"""Pre-named teams: the public /join page (a person picks a team), a team's own record, admin people actions.

The rules live in `web.team_registry` (people, teams, team count) and `arena.team_records`
(stats). These handlers read input, call them, and write JSON. No team secrets: /join sends a
person to their team's public page /team/<slug>; a team's record is read with `?team=<slug>`.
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
from web.keys import lookup
from web.routes_bot import PARTICIPANT_RULES, public_origin
from web.scrimmage_feed import DEFAULT_GAMES_SHOWN, MAX_GAMES_SHOWN, game_to_json, load_scrimmage_games
from web.security import Bucket, BucketLimit, client_ip, next_bucket, request_key, request_viewer, retry_after_header_s
from web.team_registry import (
    EMPTY_SLOT_MODES,
    NameCheck,
    PersonJoinDecision,
    RegistryError,
    TeamRegistry,
    WorkshopTeam,
    check_person_name,
    join_prompt,
    person_to_json,
    team_links,
    team_to_public_json,
)

log = logging.getLogger("arena.web")

# /join is keyless, so it has its own per-IP budget. A whole room can share one IP: the burst
# covers every group joining at once plus typos.
JOIN_LIMIT = BucketLimit(tokens_per_s=0.2, burst_tokens=30.0)
# Step 1's name check saves nothing and is cheap: a looser budget of its own, so a room behind one IP that checks
# names never uses up the join budget it needs a moment later.
NAME_CHECK_LIMIT = BucketLimit(tokens_per_s=2.0, burst_tokens=80.0)
NO_STORE = {"Cache-Control": "private, no-store"}
ADMIN_PERSON_ACTIONS = ("move", "remove")
JOIN_STATUS_HTTP = {"invalid": 400, "unknown_team": 400, "name_taken": 409, "team_full": 409, "all_full": 409}


def teams_json(registry: TeamRegistry, linear_format: str) -> list[dict[str, Any]]:
    """Every playing team with the people on it, its size and whether it has room. No keys."""
    nations = registry.nations_by_slug
    people = registry.people()
    size_max = registry.size_max()
    out = []
    for slug in registry.playing_teams():
        nation = nations[slug]
        names = [person.name for person in people if person.team == slug]
        out.append({
            "slug": slug, "nation": nation.name, "civ": nation.civ, "color": nation.color,
            "people": names, "size": len(names), "size_max": size_max,
            "is_full": len(names) >= size_max, **team_links(slug, nation.name, linear_format),
        })
    return out


def join_status_json(registry: TeamRegistry, linear_format: str) -> dict[str, Any]:
    """Public: the teams, who is on each and which still have room. No keys."""
    teams = teams_json(registry, linear_format)
    return {
        "team_count": len(teams),
        "size_max": registry.size_max(),
        "is_all_full": all(team["is_full"] for team in teams),
        "teams": teams,
    }


def join_refusal_json(decision: PersonJoinDecision, registry: TeamRegistry, linear_format: str) -> dict[str, Any]:
    out: dict[str, Any] = {
        "ok": False,
        "code": decision.outcome,
        "error": decision.problems[0] if decision.problems else decision.outcome,
        "problems": list(decision.problems),
    }
    if decision.outcome in ("team_full", "all_full", "unknown_team"):
        out["teams"] = teams_json(registry, linear_format)
    return out


def name_check_json(checked: NameCheck) -> dict[str, Any]:
    """Step 1 of /join, as JSON: whether the name can join, why not, and a free example with a last initial."""
    return {
        "ok": checked.is_ok, "code": checked.outcome, "name": checked.name,
        "error": checked.problems[0] if checked.problems else None, "problems": list(checked.problems),
        "team": checked.team, "suggestion": checked.suggestion or None,
    }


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

    def team_required() -> JSONResponse:
        return error_json("which team? add ?team=<slug>, e.g. ?team=rome", 400)

    def is_admin(key: str) -> bool:
        key_record = lookup(settings, key)
        return key_record is not None and key_record.role == "admin"

    name_check_buckets: dict[str, Bucket] = {}

    def spend_token(request: Request, buckets: dict[str, Bucket], limit: BucketLimit) -> float:
        """0 when allowed, else seconds to wait."""
        address = client_ip(request.scope)
        with join_buckets_lock:
            if len(buckets) > 10_000:
                buckets.clear()
            decision = next_bucket(buckets.get(address), time.monotonic(), limit)
            buckets[address] = decision.bucket
        return 0.0 if decision.is_allowed else decision.retry_after_s

    def spend_join_token(request: Request) -> float:
        return spend_token(request, join_buckets, JOIN_LIMIT)

    # ---- public join ----------------------------------------------------------------

    @router.get("/join")
    @router.get("/join/")
    async def join_page():
        return page("join.html")

    @router.get("/api/join")
    async def api_join_status():
        return await asyncio.to_thread(join_status_json, registry, settings.linear_project_format)

    @router.get("/api/join/name")
    async def api_join_name(request: Request, name: str = Query("", max_length=200)):
        """Step 1 of /join: the name rules and the duplicate check, before any team is picked. Saves nothing."""
        retry_after_s = spend_token(request, name_check_buckets, NAME_CHECK_LIMIT)
        if retry_after_s:
            seconds = retry_after_header_s(retry_after_s)
            return JSONResponse({"ok": False, "code": "rate_limited", "error": f"too many tries; wait {seconds}s", "retry_after": seconds},
                                status_code=429, headers={"Retry-After": str(seconds), **NO_STORE})
        try:
            checked = await asyncio.to_thread(lambda: check_person_name(name, registry.people(), registry.policy))
        except sqlite3.Error:
            log.exception("name check failed")
            return JSONResponse({"ok": False, "code": "unavailable", "error": "could not check names just now; try again"},
                                status_code=503, headers=NO_STORE)
        return JSONResponse(name_check_json(checked), headers=NO_STORE)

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
            return error_json('body must be JSON: {"name": "...", "team": "rome" or "anywhere"}', 400, ok=False, code="invalid")
        if not isinstance(body, dict):
            return error_json('body must be a JSON object', 400, ok=False, code="invalid")
        try:
            decision, person = await asyncio.to_thread(registry.join_person, body.get("name"), body.get("team"))
        except RegistryError as refusal:
            return error_json(str(refusal), refusal.http_status, ok=False, code="conflict")
        if person is None:
            return JSONResponse(join_refusal_json(decision, registry, settings.linear_project_format),
                                status_code=JOIN_STATUS_HTTP.get(decision.outcome, 409))
        origin = public_origin(request)
        rules_text = PARTICIPANT_RULES.read_text() if PARTICIPANT_RULES.is_file() else ""
        team = next(t for t in teams_json(registry, settings.linear_project_format) if t["slug"] == person.team)
        log.info("person id %s joined %s", person.id, person.team)
        return {
            "ok": True,
            "person": person_to_json(person),
            "team": team,
            "nation": team["nation"],
            "team_page": f"/team/{person.team}",
            "team_url": f"{origin}/team/{person.team}",
            "slack_channel": team["slack_channel"],
            "slack_url": team["slack_url"],
            "linear_project": team["linear_project"],
            "linear_url": team["linear_url"],
            "prompt": join_prompt(rules_text, person.team, origin, person.name),
        }

    # ---- a team's own record ----------------------------------------------------------

    def own_team_json(key_record: KeyRecord) -> dict[str, Any]:
        team = registry.team_for_slot(key_record.slug)
        records, versions = read_records(settings.history_db)
        own_records = [tr.record_to_json(record) for record in records if team and record.workshop_team_id == team.id]
        own_versions = [tr.record_to_json(record) for record in versions if team and record.workshop_team_id == team.id]
        people = [person.name for person in registry.people() if person.team == key_record.slug]
        return {
            "slot": key_record.slug,
            "nation": key_record.name,
            "civ": key_record.civ,
            "color": key_record.color,
            "people": people,
            **team_links(key_record.slug, key_record.name, settings.linear_project_format),
            "team": team_to_public_json(team, registry.nations_by_slug) if team else None,
            "join_url": "/join",
            "records": own_records,
            "versions": own_versions,
        }

    @router.get("/api/team")
    async def api_team(key_record: KeyRecord = Depends(request_viewer)):
        if key_record.role != "team":
            return team_required()
        return await asyncio.to_thread(own_team_json, key_record)

    @router.get("/api/scrimmages")
    async def api_scrimmages(key_record: KeyRecord = Depends(request_viewer), limit: int = Query(DEFAULT_GAMES_SHOWN, ge=1, le=MAX_GAMES_SHOWN)):
        if key_record.role != "team":
            return team_required()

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

    def is_before_tournament() -> bool:
        tournament_json = getattr(director, "tournament_json", None)
        # Between tournaments too: once one has finished, the next one's team count is open again.
        return tournament_json is None or tournament_json().get("stage") in ("idle", "finished")

    def admin_teams_json() -> dict[str, Any]:
        records, versions = read_records(settings.history_db)
        people = registry.people()
        teams = teams_json(registry, settings.linear_project_format)
        for team in teams:
            team["people"] = [person_to_json(person) for person in people if person.team == team["slug"]]
        return {
            "teams": teams,
            "people_elsewhere": [person_to_json(person) for person in people if person.team not in registry.playing_teams()],
            "team_count": registry.team_count(),
            "team_count_max": len(registry.nations),
            "can_change_team_count": is_before_tournament(),
            "size_max": registry.size_max(),
            "empty_teams": list(registry.empty_teams()),
            "empty_slot_mode": registry.empty_slot_mode(),
            "empty_slot_modes": list(EMPTY_SLOT_MODES),
            "settings_file": str(registry.settings_path),
            "records": [tr.record_to_json(record) for record in records],
            "versions": [tr.record_to_json(record) for record in versions],
        }

    async def admin_body(request: Request) -> dict[str, Any]:
        try:
            body = await request.json()
        except ValueError:
            return {}
        return body if isinstance(body, dict) else {}

    @router.get("/api/admin/teams")
    async def api_admin_teams(key: str = Depends(request_key)):
        if not is_admin(key):
            return error_json("admin key required", 403)
        return await asyncio.to_thread(admin_teams_json)

    @router.post("/api/admin/people/{person_id}/{action}")
    async def api_admin_person_action(person_id: int, action: str, request: Request, key: str = Depends(request_key)):
        if not is_admin(key):
            return error_json("admin key required", 403)
        if action not in ADMIN_PERSON_ACTIONS:
            return error_json(f"action must be one of {', '.join(ADMIN_PERSON_ACTIONS)}", 404, ok=False)
        body = await admin_body(request)
        try:
            if action == "move":
                person = await asyncio.to_thread(registry.move_person, person_id, body.get("team"))
                text = f"moved {person.name} to {person.team}"
            else:
                person = await asyncio.to_thread(registry.remove_person, person_id)
                text = f"removed {person.name} from {person.team}"
        except RegistryError as refusal:
            director.log_action(f"person-{action}", False, str(refusal))
            return error_json(str(refusal), refusal.http_status, ok=False)
        director.log_action(f"person-{action}", True, text)
        return {"ok": True, "action": action, "person": person_to_json(person), "text": text}

    @router.post("/api/admin/team-count")
    async def api_admin_team_count(request: Request, key: str = Depends(request_key)):
        if not is_admin(key):
            return error_json("admin key required", 403)
        if not is_before_tournament():
            return error_json("the team count is fixed once the tournament has started", 409, ok=False)
        body = await admin_body(request)
        try:
            count = await asyncio.to_thread(registry.set_team_count, body.get("count"))
        except RegistryError as refusal:
            return error_json(str(refusal), refusal.http_status, ok=False)
        text = f"{count} teams play: {', '.join(registry.playing_teams())}"
        director.log_action("team-count", True, text)
        return {"ok": True, "team_count": count, "teams": list(registry.playing_teams()), "text": text}

    @router.post("/api/admin/team-size")
    async def api_admin_team_size(request: Request, key: str = Depends(request_key)):
        """Raise the people-per-team cap when every open team is full (allowed any time)."""
        if not is_admin(key):
            return error_json("admin key required", 403)
        body = await admin_body(request)
        try:
            size_max = await asyncio.to_thread(registry.set_team_size_max, body.get("size"))
        except RegistryError as refusal:
            return error_json(str(refusal), refusal.http_status, ok=False)
        text = f"teams take up to {size_max} people"
        director.log_action("team-size", True, text)
        return {"ok": True, "size_max": size_max, "text": text}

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
