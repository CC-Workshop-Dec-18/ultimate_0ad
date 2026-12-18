"""The tournament maker's admin routes (docs/TOURNAMENT.md; rules in `web.tournament_plan`).

    GET  /api/admin/tournament/maker        the plan, the form's defaults, the nations, the workflow steps
    POST /api/admin/tournament/new          New tournament (Setup or Finished only)
    POST /api/admin/teams/clear             Clear teams of one tournament (?tournament=<id>, default the current
                                            one): its people leave; history stays (never the one playing)
    GET  /api/admin/tournament/archive.zip  the current tournament: standings, every revealed round's
                                            prompts, bots, stats and replay, and its git branch/tag
    GET  /api/admin/whoami                  200 {"role": "admin"} for the admin key, else 403 (admininplace.js)
    PATCH /api/admin/tournaments/<id>       {name?, teams?, rounds?, match_min?, review_min?, team_size?, empty_slots?}:
                                            the name any time, the rest only while it is in Setup (409 otherwise)
    POST /api/admin/tournaments/<id>/archive a finished tournament leaves /tournaments (nothing is deleted)

All admin-only. The archive reuses the site's own JSON (the same the round pages show), so it never
drifts from what people saw.
"""

from __future__ import annotations

import asyncio
import inspect
import io
import json
import logging
import subprocess
import zipfile
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse, Response

from web import round_publish
from web import tournament_flow as tf
from web import tournament_plan as tp
from web.app_context import AppContext, error_json
from web.keys import lookup
from web.prompt_store import PromptStore, newest_by_team
from web.security import request_key

log = logging.getLogger("arena.admin")
ROOT = Path(__file__).resolve().parent.parent
ARCHIVE_TRIES = 6


def round_branch(tournament_id: str, round_no: int) -> str:
    """tools/publish_round.py's names: one branch and one tag per round."""
    return f"tournament/{tournament_id}/round-{round_no}"


def round_tag(tournament_id: str, round_no: int) -> str:
    return f"{tournament_id}-round-{round_no}"


def published_tags(tournament_id: str) -> set[str]:
    """The round tags git already has (round publishing pushes them); empty when git is unavailable."""
    try:
        listed = subprocess.run(["git", "-C", str(ROOT), "tag", "-l", f"{tournament_id}-round-*"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return set()
    return set(listed.stdout.split()) if listed.returncode == 0 else set()


def git_rounds(tournament_id: str | None, revealed_through: int, is_publishing: bool, tags: set[str]) -> list[dict[str, Any]]:
    """Per revealed round: its branch and tag, and whether the tag exists yet. Pure."""
    if not tournament_id or not is_publishing:
        return []
    return [{"round": n, "branch": round_branch(tournament_id, n), "tag": round_tag(tournament_id, n),
             "is_published": round_tag(tournament_id, n) in tags} for n in range(1, revealed_through + 1)]


def archive_readme(plan: dict[str, Any] | None, tournament: dict[str, Any], rounds: list[dict[str, Any]], git: list[dict[str, Any]]) -> str:
    lines = [f"Arena tournament {tournament.get('id')}", ""]
    if plan:
        lines.append(f"Teams: {', '.join(plan['teams'])}. {plan['rounds']} rounds of {plan['match_min']:g} min + {plan['review_min']:g} min review.")
    lines += [f"Stage when archived: {tournament.get('stage')}; rounds revealed: {tournament.get('revealed_through')}.", "",
              "standings.json            final standings (per team, every metric)",
              "tournament.json, plan.json the tournament and the organiser's plan",
              "round-<N>/round.json      the full round: map, timeline, fights, stats, rejects",
              "round-<N>/bots.json       every team's bot source for that match",
              "round-<N>/prompts.json    every team's prompt and what its agent made of it",
              "round-<N>/replay.zip      the 0 A.D. replay (open it in 0 A.D. 0.28.0)", ""]
    lines += [f"round {r['round']}: {r.get('winner') or 'no winner'}" + (" (time cap)" if r.get("ended_by") == "cap" else "") for r in rounds]
    if git:
        lines += ["", "Git (round publishing):"] + [f"round {g['round']}: branch {g['branch']}, tag {g['tag']}"
                                                   + ("" if g["is_published"] else " (not published yet)") for g in git]
    return "\n".join(lines) + "\n"


SETTING_FIELDS = ("teams", "rounds", "match_min", "review_min", "team_size", "empty_slots", "next_round", "game_speed")
RUNNING_FIELDS = frozenset({"next_round", "game_speed"})  # may change while it runs: the next review / match obeys them


@dataclass(frozen=True)
class TournamentPatch:
    """A PATCH body, checked: the new name (None = keep) and the settings to change ({} = none). Pure."""

    name: str | None = None
    settings: dict[str, Any] = field(default_factory=dict)
    error: str = ""


def parse_patch(raw: Any) -> TournamentPatch:
    if not isinstance(raw, dict) or not raw:
        return TournamentPatch(error="send a JSON object: {\"name\": ...} and/or the settings to change")
    unknown = sorted(set(raw) - {"name", *SETTING_FIELDS})
    if unknown:
        return TournamentPatch(error=f"unknown field: {', '.join(unknown)}")
    name = None
    if "name" in raw:
        checked = tp.plan_name(raw["name"])
        if isinstance(checked, tp.PlanRefusal):
            return TournamentPatch(error=checked.error)
        name = checked
    return TournamentPatch(name=name, settings={k: raw[k] for k in SETTING_FIELDS if k in raw})


def clear_people(registry: Any, tournament_id: str | None) -> int:
    """One tournament's people leave their teams: the registry keeps membership per tournament
    (`clear_people(tournament_id)`); an older registry without it clears everyone."""
    if "tournament_id" in inspect.signature(registry.clear_people).parameters:
        return int(registry.clear_people(tournament_id))
    return int(registry.clear_people())


def tmaker_router(context: AppContext) -> APIRouter:
    router = APIRouter()
    settings, director, registry = context.settings, context.director, context.registry
    prompts = PromptStore(settings.league_dir)

    def is_admin(key: str) -> bool:
        key_record = lookup(settings, key)
        return key_record is not None and key_record.role == "admin"

    def facts() -> tp.WorkflowFacts:
        tournament = director.tournament
        plan = director.current_plan()
        people = registry.people() if registry is not None else ()
        playing = registry.playing_teams() if registry is not None else ()
        with_people = {p.team for p in people if p.team in playing}
        prompted = set(newest_by_team(prompts.prompts(), 1, tournament.id)) & with_people if tournament.id else set()
        ready = {r.team for r in director.vault.rows() if r.status == "accepted" and tp.is_upload_for_plan(r.time, plan)} & with_people
        return tp.WorkflowFacts(stage=tournament.stage, plan=plan, people=len(people), teams_with_people=len(with_people),
                                teams_prompted=len(prompted), teams_ready=len(ready))

    def maker_json() -> dict[str, Any]:
        state = facts()
        last = director.plans.latest() if getattr(director, "plans", None) is not None else None
        defaults = tp.default_plan_fields(
            registry.slot_order if registry is not None else (), settings.team_count, settings.tournament_rounds,
            settings.match_min, settings.review_s, registry.empty_slot_mode() if registry is not None else "starter",
            settings.team_size_max, getattr(settings, "next_round", "manual"), float(getattr(settings, "match_speed", tp.MAX_GAME_SPEED)))
        if last is not None:  # the last plan's teams are the best guess for the next group; the times stay the workshop's
            defaults = {**defaults, **{k: v for k, v in last.to_json().items() if k in ("teams", "team_size")}}
        nations = [{"slug": n.slug, "name": n.name, "color": n.color} for n in (registry.nations if registry is not None else ())]
        tournament = director.tournament_json()
        git = git_rounds(tournament.get("id"), int(tournament.get("revealed_through") or 0),
                         bool(round_publish.publish_command()), published_tags(tournament.get("id") or "") if tournament.get("id") else set())
        return {
            "tournament": tournament, "plan": state.plan.to_json() if state.plan else None, "defaults": defaults,
            "nations": nations, "limits": tp.DEFAULT_LIMITS.__dict__, "workflow": tp.workflow_json(state),
            "people": state.people, "teams_with_people": state.teams_with_people, "teams_prompted": state.teams_prompted,
            "teams_ready": state.teams_ready, "git": git, "is_publishing": bool(round_publish.publish_command()),
            "slack_invite_url": getattr(settings, "slack_invite_url", "") or "",
        }

    @router.get("/api/admin/tournament/maker", include_in_schema=False)
    async def maker(key: str = Depends(request_key)):
        if not is_admin(key):
            return error_json("admin key required", 403)
        return await asyncio.to_thread(maker_json)

    @router.post("/api/admin/tournament/new", include_in_schema=False)
    async def new_tournament(request: Request, key: str = Depends(request_key)):
        if not is_admin(key):
            return error_json("admin key required", 403)
        try:
            raw = await request.json()
        except (json.JSONDecodeError, ValueError):
            return error_json("send the form as JSON", 400)
        if not isinstance(raw, dict):
            return error_json("send the form as a JSON object", 400)
        reply = await asyncio.to_thread(director.new_tournament, raw)
        if not reply.ok:
            return JSONResponse({"ok": False, "error": reply.error}, status_code=reply.status)
        return {"ok": True, "text": "tournament set up", **reply.payload, "maker": await asyncio.to_thread(maker_json)}

    @router.get("/api/admin/whoami", include_in_schema=False)
    async def whoami(key: str = Depends(request_key)):
        """Is this browser's key the admin's? admininplace.js asks once per page."""
        if not key or not is_admin(key):
            return error_json("admin key required", 403)
        return JSONResponse({"ok": True, "role": "admin"}, headers={"Cache-Control": "no-store"})

    def is_in_setup(tournament_id: str) -> bool:
        plan, tournament = director.plans.get(tournament_id), director.tournament
        return plan is not None and tournament_id == tournament.id and tournament.stage == "idle" and not plan.started_at and not plan.finished_at

    def patch_tournament_now(tournament_id: str, patch: TournamentPatch) -> tuple[int, dict[str, Any]]:
        if patch.settings and set(patch.settings) <= RUNNING_FIELDS and not is_in_setup(tournament_id):
            # auto/manual and the game speed may change while it runs (the next review and match obey them)
            plan = director.plans.get(tournament_id)
            if plan is None or plan.finished_at:
                return 409, {"ok": False, "error": "only a tournament that has not finished has a next round"}
            mode = str(patch.settings.get("next_round", plan.next_round) or "").strip().lower()
            if mode not in tp.NEXT_ROUND_CHOICES:
                return 400, {"ok": False, "error": "next round must be 'auto' or 'manual'"}
            speed = tp.parse_game_speed(patch.settings.get("game_speed", plan.game_speed))
            if isinstance(speed, tp.PlanRefusal):
                return 400, {"ok": False, "error": speed.error}
            saved = director.plans.save(replace(plan, next_round=mode, game_speed=speed, name=patch.name or plan.name))
            if patch.name:
                director.plans.rename(tournament_id, patch.name)
            director.log_action("tournament-next-round", True, f"tournament {tournament_id}: next round {'starts by itself' if mode == 'auto' else 'waits for the admin'}"
                                f", game speed {'Max' if speed >= tp.MAX_GAME_SPEED else f'{speed:g}x'} from the next match")
            return 200, {"ok": True, "text": "saved", "plan": saved.to_json()}
        if patch.settings:
            plan = director.plans.get(tournament_id)
            tournament = director.tournament
            if plan is None or tournament_id != tournament.id or tournament.stage != "idle" or plan.started_at or plan.finished_at:
                return 409, {"ok": False, "error": "the settings change only while the tournament is in Setup (the name can change any time)"}
            raw = {**plan.to_json(), **patch.settings, "name": patch.name or plan.name}
            reply = director.new_tournament(raw)  # Setup keeps the id: the people who joined stay
            if not reply.ok:
                return reply.status, {"ok": False, "error": reply.error}
            return 200, {"ok": True, "text": "settings saved", "plan": reply.payload.get("plan")}
        if not director.plans.rename(tournament_id, patch.name or ""):
            return 404, {"ok": False, "error": f"no tournament {tournament_id}"}
        director.log_action("tournament-rename", True, f"tournament {tournament_id} renamed to {patch.name}")
        plan = director.plans.get(tournament_id)
        return 200, {"ok": True, "text": "renamed", "name": patch.name, "plan": plan.to_json() if plan else None}

    @router.patch("/api/admin/tournaments/{tournament_id}", include_in_schema=False)
    async def patch_tournament(tournament_id: str, request: Request, key: str = Depends(request_key)):
        if not is_admin(key):
            return error_json("admin key required", 403)
        if len(tournament_id) > 64:
            return error_json("no such tournament", 404)
        try:
            raw = await request.json()
        except (json.JSONDecodeError, ValueError):
            return error_json("send the changes as JSON", 400)
        patch = parse_patch(raw)
        if patch.error:
            return error_json(patch.error, 400)
        status, body = await asyncio.to_thread(patch_tournament_now, tournament_id, patch)
        return JSONResponse(body, status_code=status)

    def hide_tournament_now(tournament_id: str) -> tuple[int, dict[str, Any]]:
        tournament = director.tournament
        if tournament_id == tournament.id and tf.is_running(tournament):
            return 409, {"ok": False, "error": "only a finished tournament (or one still in Setup) can be archived: end it first"}
        if not director.plans.hide(tournament_id):
            return 404, {"ok": False, "error": f"no tournament {tournament_id}"}
        director.log_action("tournament-hide", True, f"tournament {tournament_id} archived: no longer listed (nothing deleted)")
        return 200, {"ok": True, "text": "archived", "tournament": tournament_id}

    @router.post("/api/admin/tournaments/{tournament_id}/archive", include_in_schema=False)
    async def hide_tournament(tournament_id: str, key: str = Depends(request_key)):
        if not is_admin(key):
            return error_json("admin key required", 403)
        if len(tournament_id) > 64:
            return error_json("no such tournament", 404)
        status, body = await asyncio.to_thread(hide_tournament_now, tournament_id)
        return JSONResponse(body, status_code=status)

    @router.post("/api/admin/teams/clear", include_in_schema=False)
    async def clear_teams(key: str = Depends(request_key), tournament: str = Query("", max_length=64)):
        """Empty one tournament's teams (default: the current one). Never the one that is playing."""
        if not is_admin(key):
            return error_json("admin key required", 403)
        if registry is None:
            return error_json("no team registry", 503)
        current_id = director.tournament.id or ""
        tournament_id = tournament.strip() or current_id
        is_current = tournament_id == current_id
        if is_current and tf.is_running(director.tournament):
            return error_json("a tournament is running: end it before you clear the teams", 409)
        if not is_current and await asyncio.to_thread(director.plans.get, tournament_id) is None:
            return error_json(f"no tournament {tournament_id}", 404)
        removed = await asyncio.to_thread(clear_people, registry, tournament_id or None)
        if is_current and director.tournament.stage == "finished":
            await asyncio.to_thread(director.mark_plan, "cleared_at")
        elif not is_current:
            await asyncio.to_thread(director.plans.mark, tournament_id, "cleared_at")
        label = tournament_id or "the current tournament"
        director.log_action("teams-clear", True, f"{label}: teams cleared, {removed} people left their teams (results stay in history)")
        return {"ok": True, "removed": removed, "tournament": tournament_id or None, "text": f"{removed} people cleared",
                "maker": await asyncio.to_thread(maker_json)}

    @router.get("/api/admin/tournament/archive.zip", include_in_schema=False)
    async def archive(request: Request, key: str = Depends(request_key)):
        if not is_admin(key):
            return error_json("admin key required", 403)
        tournament = director.tournament_json()
        tournament_id = tournament.get("id")
        if not tournament_id or int(tournament.get("revealed_through") or 0) < 1:
            return error_json("no round of this tournament has ended yet: nothing to archive", 409)
        data = await build_archive(request.app, key, tournament)
        await asyncio.to_thread(director.mark_plan, "archived_at")
        director.log_action("tournament-archive", True, f"tournament {tournament_id} archived ({len(data) // 1024} KB zip)")
        return Response(data, media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="arena-{tournament_id}.zip"', "Cache-Control": "no-store"})

    async def build_archive(app: Any, key: str, tournament: dict[str, Any]) -> bytes:
        """Read the site's own JSON (standings, rounds, bots, prompts) and each replay; zip them."""
        tournament_id = tournament["id"]
        headers = {"Authorization": "Bearer " + key}

        async def fetch(client: httpx.AsyncClient, path: str) -> httpx.Response:
            for _ in range(ARCHIVE_TRIES):  # the admin rate limit is shared with the open admin page
                response = await client.get(path, headers=headers)
                if response.status_code != 429:
                    return response
                await asyncio.sleep(min(5.0, float(response.headers.get("retry-after") or 1)))
            return response

        buffer = io.BytesIO()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://arena.internal", timeout=120) as client:
            standings = (await fetch(client, f"/api/tournament/standings?tournament={tournament_id}")).json()
            rounds = [row for row in ((await fetch(client, "/api/rounds")).json().get("rounds") or []) if row.get("is_revealed")]
            plan = director.current_plan()
            git = git_rounds(tournament_id, int(tournament.get("revealed_through") or 0), bool(round_publish.publish_command()),
                             await asyncio.to_thread(published_tags, tournament_id))
            with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive_zip:
                base = f"arena-{tournament_id}/"
                archive_zip.writestr(base + "README.txt", archive_readme(plan.to_json() if plan else None, tournament, rounds, git))
                archive_zip.writestr(base + "tournament.json", json.dumps(tournament, indent=2))
                archive_zip.writestr(base + "plan.json", json.dumps(plan.to_json() if plan else None, indent=2))
                archive_zip.writestr(base + "standings.json", json.dumps(standings, indent=2))
                archive_zip.writestr(base + "git.json", json.dumps(git, indent=2))
                for row in rounds:
                    number = int(row["round"])
                    folder = f"{base}round-{number}/"
                    round_json = await fetch(client, f"/api/rounds/{number}")
                    if round_json.status_code == 200:
                        archive_zip.writestr(folder + "round.json", round_json.content)
                        replay = (round_json.json() or {}).get("replay")
                        if replay:
                            replay_zip = await fetch(client, replay)
                            if replay_zip.status_code == 200:
                                archive_zip.writestr(folder + "replay.zip", replay_zip.content)
                    for name, path in (("bots.json", f"/api/rounds/{number}/bots"), ("prompts.json", f"/api/rounds/{number}/prompts")):
                        answer = await fetch(client, path)
                        if answer.status_code == 200:
                            archive_zip.writestr(folder + name, answer.content)
        return buffer.getvalue()

    return router
