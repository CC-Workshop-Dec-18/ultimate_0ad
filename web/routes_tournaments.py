"""Tournament-first pages and their APIs (Mason's walkthrough §1).

- `/tournaments`: every tournament, newest first, the live one marked.
- `/tournaments/<id>`: its leaderboard, charts across rounds, rounds (an accordion) and teams.
- `/standings`: opens the current (or last) tournament's page.
- `GET /api/tournaments`, `GET /api/tournaments/<id>`, `GET /api/tournaments/<id>/rounds/<n>`.

The running tournament shows a round only once its match ended (`web.round_reveal`); every other
tournament is over and shows everything. Payloads are cached: a finished round never changes, and a
tournament's payload is rebuilt only when a match ends (or every few seconds while one runs, for the
people who join its teams).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Header, Query
from fastapi.responses import RedirectResponse, Response

from arena import team_records as tr
from web import round_reveal as rv
from web import tournament_pages as tp
from web.app_context import AppContext, error_json, invite_page, not_found_page, page
from web.config import TEAM_DEFS
from web.prompt_store import PromptStore, belongs_to, generation_for_upload
from web.routes_prompts import team_pins
from web.team_registry import team_links
from web.routes_bot import STARTER_BOT
from web.routes_rounds import SmallCache, revealed_through, tournament_status

log = logging.getLogger("arena.web")
TOURNAMENT_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
LIVE_REFRESH_S = 5.0
IMMUTABLE_CACHE = "public, max-age=31536000, immutable"
FINISHED_CACHE = "public, max-age=60"
LIVE_CACHE = "public, max-age=5"


def is_tournament_id(text: str) -> bool:
    return bool(TOURNAMENT_ID.match(text or ""))


def etag_of(body_bytes: bytes) -> str:
    """A strong ETag for a JSON body. Pure."""
    return '"' + hashlib.sha256(body_bytes).hexdigest()[:32] + '"'


def cached_json(body: dict[str, Any], cache_control: str, if_none_match: str | None = None) -> Response:
    """JSON with Cache-Control and a strong ETag; 304 when the client already has these bytes."""
    body_bytes = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    tag = etag_of(body_bytes)
    headers = {"Cache-Control": cache_control, "ETag": tag}
    if if_none_match and tag in [part.strip() for part in if_none_match.split(",")]:
        return Response(status_code=304, headers=headers)
    return Response(body_bytes, media_type="application/json", headers=headers)


def tournaments_router(context: AppContext) -> APIRouter:
    router = APIRouter()
    settings, director = context.settings, context.director
    league_root = Path(context.vault.dirs.root)
    prompts = PromptStore(Path(settings.league_dir))
    lists, tournaments, round_views, team_prompts = SmallCache(4), SmallCache(16), SmallCache(64), SmallCache(32)
    sources = SmallCache(64)  # bot files by (team, sha, path, source): a pinned bot never changes
    known_slugs = frozenset(team.slug for team in TEAM_DEFS)
    team_view_response = invite_page("team_view.html", settings.slack_invite_url)

    def slot_names() -> dict[str, str]:
        registry = context.registry
        return {slug: nation.name for slug, nation in registry.nations_by_slug.items()} if registry is not None else {}

    def tournament_members(tournament_id: str) -> dict[str, list[str]] | None:
        """slot -> the people on that team in this tournament, when the registry keeps membership per tournament."""
        method = getattr(context.registry, "members_by_slot", None)
        if method is None:
            return None
        try:
            return {str(slot): [str(name) for name in names] for slot, names in (method(tournament_id) or {}).items()}
        except Exception:  # noqa: BLE001 - members are extra information: never take the page down
            log.exception("members_by_slot failed")
            return None

    def live_bucket(is_finished: bool) -> int:
        """0 for a finished tournament (cached until a match ends); a few-second bucket for a running one."""
        return 0 if is_finished else int(time.monotonic() // LIVE_REFRESH_S)

    def standings_of(rows: tuple[tr.ResultRow, ...], teams: dict, tournament_id: str, is_current: bool) -> tuple[tr.StandingRow, ...]:
        names = slot_names()
        registry = context.registry
        playing = list(registry.playing_teams()) if is_current and registry is not None else []
        return tr.tournament_standings(rows, teams, tournament_id, "live", include_slots=playing, slot_names=names or None)

    # ---- builders (run in a thread) ----------------------------------------------------------------

    def build_list(status: dict[str, Any]) -> list[dict[str, Any]]:
        current_id = status.get("id")
        state = tp.tournament_state(str(current_id or ""), status) if current_id else "finished"
        connection = rv.open_read_only(settings.history_db)
        try:
            stamp = tp.data_stamp(connection) if connection is not None else (0, None)
            key = ("list", stamp, current_id, status.get("stage"), live_bucket(state == "finished"))

            def build() -> list[dict[str, Any]]:
                if connection is None:
                    facts, rows, teams = [], (), {}
                else:
                    facts, rows, teams = tp.load_tournament_facts(connection), tr.load_result_rows(connection), tr.load_teams(connection)
                if current_id and all(fact.id != current_id for fact in facts):
                    facts.append(tp.TournamentFacts(str(current_id), "", None, None, None, int(status.get("rounds_total") or 0) or None, 0, None))
                standings = {fact.id: standings_of(rows, teams, fact.id, fact.id == current_id) for fact in facts}
                return [tp.summary_to_json(summary) for summary in tp.tournament_summaries(facts, standings, status)]

            return lists.get(key, build)
        finally:
            if connection is not None:
                connection.close()

    def build_tournament(tournament_id: str, status: dict[str, Any], through: int) -> dict[str, Any] | None:
        connection = rv.open_read_only(settings.history_db)
        if connection is None:
            return None
        try:
            stamp = tp.data_stamp(connection)
            is_current = tournament_id == status.get("id")
            state = tp.tournament_state(tournament_id, status)
            key = (tournament_id, stamp, through if is_current else None, state, live_bucket(state == "finished"))

            def build() -> dict[str, Any] | None:
                facts = [fact for fact in tp.load_tournament_facts(connection, include_hidden=True) if fact.id == tournament_id]
                if not facts and not is_current:
                    return None
                fact = facts[0] if facts else tp.TournamentFacts(tournament_id, "", None, None, None, None, 0, None)
                rows, teams = tr.load_result_rows(connection), tr.load_teams(connection)
                if is_current:  # a result lands when its match ends; show it with its round, once revealed
                    rows = tuple(row for row in rows if row.tournament_id != tournament_id or (row.round or 0) <= through)
                standings = standings_of(rows, teams, tournament_id, is_current)
                summary = tp.tournament_summaries([fact], {tournament_id: standings}, status)[0]
                matches = tp.load_round_matches(connection, tournament_id)
                payload = tp.tournament_payload(tournament_id, summary, standings, rows, matches, through if is_current else None)
                members = tournament_members(tournament_id)
                if members is not None:  # people join a tournament's team (join lane); else today's members
                    payload["leaderboard"] = [{**row, "members": members.get(row["slot"], [])} for row in payload["leaderboard"]]
                    payload["teams"] = [{**team, "members": members.get(team["slot"], [])} for team in payload["teams"]]
                payload["teams"] = [{**team, **team_links(team["slot"], team["name"], settings.linear_project_format)} for team in payload["teams"]]
                return {**payload, "is_current": is_current, "stage": status.get("stage") if is_current else "finished"}

            return tournaments.get(key, build)
        finally:
            connection.close()

    def revealed_round(connection, tournament_id: str, round_no: int, is_current: bool, through: int):
        """(error status, error body) or (None, (match, our pins, pins file stamp)) for one round of one tournament."""
        if is_current and not rv.is_round_revealed(round_no, through):
            return 409, {"error": f"round {round_no} opens when its match ends", "round": round_no}
        match = next((match for match in tp.load_round_matches(connection, tournament_id) if match.round == round_no), None)
        if match is None:
            return 404, {"error": f"tournament {tournament_id} has no finished round {round_no}", "round": round_no}
        pins = rv.read_pins(league_root, round_no, tournament_id)
        pins_file = rv.pins_file(league_root, round_no, tournament_id)
        pins_tournament = read_pins_tournament(pins_file)
        is_pins_ours = bool(pins) and (pins_tournament == tournament_id or (pins_tournament is None and is_current))
        return None, (match, pins if is_pins_ours else (), file_stamp(pins_file) if is_pins_ours else None)

    def bot_of(pin: rv.PinRecord, match_id: str, round_no: int) -> dict[str, Any]:
        """One pinned bot with its files' text (strategy.py first; old rounds may hold general.py)."""
        files = sources.get((pin.team, pin.sha, pin.path, pin.source), lambda: rv.read_bot_files(pin, league_root, STARTER_BOT))
        return rv.bots_json(round_no, (pin,), {pin.team: files}, {}, {}, match_id)["bots"][0]

    def build_round(tournament_id: str, round_no: int, status: dict[str, Any], through: int) -> tuple[int, dict[str, Any]]:
        is_current = tournament_id == status.get("id")
        connection = rv.open_read_only(settings.history_db)
        if connection is None:
            return 404, {"error": "no history yet"}
        try:
            refused, found = revealed_round(connection, tournament_id, round_no, is_current, through)
            if refused is not None:
                return refused, found
            match, our_pins, stamp = found

            def build() -> dict[str, Any]:
                all_rows = tr.load_result_rows(connection)
                teams = tp.load_round_teams(connection, match.match_id, all_rows)
                in_match = [row for row in all_rows if row.match_id == match.match_id]
                points = {row.slot: tr.points_of(row, len(in_match)) for row in in_match}
                bots = {pin.team: {**bot_of(pin, match.match_id, round_no), "code_api": f"/api/tournaments/{tournament_id}/rounds/{round_no}/bots/{pin.team}"}
                        for pin in our_pins}
                prompt_rows = round_prompts(tournament_id, round_no, our_pins)
                note = None if our_pins else (
                    f"The bots of this round are kept in git: branch tournament/{tournament_id}/round-{round_no}." if not is_current else "No bot was pinned for this round."
                )
                return tp.round_summary_payload(tournament_id, match, teams, points, prompt_rows, bots, tp.load_rejects_count(connection, match.match_id), is_current, note)

            return 200, round_views.get((match.match_id, match.ended_at, stamp), build)
        finally:
            connection.close()

    def build_bot(tournament_id: str, round_no: int, slug: str, status: dict[str, Any], through: int) -> tuple[int, dict[str, Any]]:
        is_current = tournament_id == status.get("id")
        connection = rv.open_read_only(settings.history_db)
        if connection is None:
            return 404, {"error": "no history yet"}
        try:
            refused, found = revealed_round(connection, tournament_id, round_no, is_current, through)
        finally:
            connection.close()
        if refused is not None:
            return refused, found
        match, our_pins, _ = found
        pin = next((pin for pin in our_pins if pin.team == slug), None)
        if pin is None:
            return 404, {"error": f"no bot of {slug} is kept for round {round_no} of this tournament (see git: tournament/{tournament_id}/round-{round_no})"}
        bot = bot_of(pin, match.match_id, round_no)
        return 200, {"tournament_id": tournament_id, "round": round_no, "slot": slug, "source": bot.get("source"),
                     "uploaded_by": bot.get("uploaded_by"), "sha": bot.get("sha"),
                     "files": [{key: item.get(key) for key in ("path", "bytes", "text", "note")} for item in bot.get("files") or []]}

    def round_prompts(tournament_id: str, round_no: int, pins: tuple[rv.PinRecord, ...]) -> dict[str, dict[str, Any]]:
        """slot -> the prompt behind its pinned bot (else its newest prompt for that round of this tournament)."""
        every = prompts.prompts()
        generations = prompts.generations()
        by_id = {prompt.id: prompt for prompt in every}
        ours = [prompt for prompt in every if prompt.round == round_no and belongs_to(prompt, tournament_id, every)]
        newest = {prompt.team: prompt for prompt in sorted(ours, key=lambda prompt: prompt.time)}
        out: dict[str, dict[str, Any]] = {}
        for pin in pins:
            generation = generation_for_upload(generations, pin.upload_id, None) if pin.upload_id else None
            prompt = by_id.get(generation.prompt_id) if generation else newest.get(pin.team)
            played = "prompt" if generation else ("organiser upload" if pin.source == "bot" else ("starter bot" if pin.source == "starter" else "no bot"))
            out[pin.team] = tp.prompt_entry(prompt, played)
        for team, prompt in newest.items():
            out.setdefault(team, tp.prompt_entry(prompt, "prompt"))
        return out

    def build_team_prompts(tournament_id: str, team: str, status: dict[str, Any], through: int) -> dict[str, Any]:
        is_current = tournament_id == status.get("id")
        state = tp.tournament_state(tournament_id, status)

        def build() -> dict[str, Any]:
            every = prompts.prompts()
            ours = [prompt for prompt in every if prompt.team == team and belongs_to(prompt, tournament_id, every)]
            connection = rv.open_read_only(settings.history_db)
            try:
                rows = tr.load_result_rows(connection) if connection is not None else ()
                matches = tp.load_round_matches(connection, tournament_id) if connection is not None else []
            finally:
                if connection is not None:
                    connection.close()
            visible = {match.round for match in matches if not is_current or match.round <= through}
            in_match: dict[str, int] = {}
            for row in rows:
                in_match[row.match_id] = in_match.get(row.match_id, 0) + 1
            results = {
                int(row.round): {
                    "placement": row.placement, "teams": in_match[row.match_id], "points": tr.points_of(row, in_match[row.match_id]),
                    "result": row.result, "ended_by": row.ended_by, "infantry_killed": row.infantry_killed,
                    "civilians_killed": row.civilians_killed, "civic_centres_destroyed": row.civic_centres_destroyed,
                    "round_page": f"/rounds/{row.round}?tournament={tournament_id}",
                }
                for row in rows
                if row.kind == "live" and row.tournament_id == tournament_id and row.slot == team and row.round in visible
            }
            pins = team_pins(league_root, tournament_id, team)
            return tp.team_prompts_payload(tournament_id, team, ours, prompts.generations(), pins, results,
                                           through if is_current else None, visible)

        stamp = (len(prompts.prompts()), len(prompts.generations())) if state != "finished" else None
        return team_prompts.get((tournament_id, team, through if is_current else None, stamp, live_bucket(state == "finished")), build)

    # ---- pages -------------------------------------------------------------------------------------

    @router.get("/tournaments")
    @router.get("/tournaments/")
    async def tournaments_page():
        return page("tournaments.html")

    @router.get("/tournaments/{tournament_id}")
    async def tournament_page(tournament_id: str):
        if not is_tournament_id(tournament_id):
            return not_found_page("No such tournament", 'See <a href="/tournaments">every tournament</a>.')
        return page("tournament_page.html")

    @router.get("/tournaments/{tournament_id}/team/{slug}")
    async def tournament_team_page(tournament_id: str, slug: str):
        """A participant's page: the prompt box, the team's prompts per round, the leaderboard."""
        if not is_tournament_id(tournament_id) or slug not in known_slugs:
            return not_found_page("No such team", 'See <a href="/tournaments">every tournament</a> or <a href="/join">join one</a>.')
        return team_view_response()

    @router.get("/standings")
    async def standings_page():
        """The old Standings link: the current tournament's page, else the newest one, else the list."""
        status = tournament_status(director)
        target = status.get("id")
        if not target:
            listed = await asyncio.to_thread(build_list, status)
            target = listed[0]["id"] if listed else None
        return RedirectResponse(tp.tournament_href(target) if target else "/tournaments", status_code=307)

    # ---- API ---------------------------------------------------------------------------------------

    @router.get("/api/tournaments")
    async def api_tournaments(if_none_match: str | None = Header(None)):
        """Every tournament, newest first (the running one first): name, state (live, setup, finished),
        rounds played, leader, start and end."""
        status = tournament_status(director)
        listed = await asyncio.to_thread(build_list, status)
        return cached_json({"current": status.get("id"), "tournaments": listed}, LIVE_CACHE, if_none_match)

    @router.get("/api/tournaments/{tournament_id}")
    async def api_tournament(tournament_id: str, if_none_match: str | None = Header(None)):
        """One tournament: leaderboard (ranked by the one rule), running totals per round for the charts,
        its rounds (only revealed ones while it runs) and the teams that played. `current` names the
        running (or set-up) tournament, else the newest."""
        if not is_tournament_id(tournament_id):
            return error_json("no such tournament", 404)
        status = tournament_status(director)
        is_alias = tournament_id == "current"  # its answer changes when a new tournament is made: never cache it long
        if is_alias:
            listed = await asyncio.to_thread(build_list, status)
            tournament_id = str(status.get("id") or (listed[0]["id"] if listed else ""))
            if not tournament_id:
                return error_json("no tournament yet: the organiser makes one in the tournament maker", 404)
        through = revealed_through(director)
        payload = await asyncio.to_thread(build_tournament, tournament_id, status, through)
        if payload is None:
            return error_json(f"no tournament {tournament_id}", 404)
        is_finished = bool(payload.get("summary")) and payload["summary"]["state"] == "finished" and not is_alias
        return cached_json(payload, FINISHED_CACHE if is_finished else LIVE_CACHE, if_none_match)

    @router.get("/api/tournaments/{tournament_id}/prompts")
    async def api_tournament_prompts(tournament_id: str, team: str = Query(..., max_length=40), if_none_match: str | None = Header(None)):
        """Every prompt a team sent in a tournament, by round: who, when, what (once the round is revealed),
        which one played, what the engineer built (status, time, cost) and how the round went."""
        if not is_tournament_id(tournament_id) or team not in known_slugs:
            return error_json("no such tournament or team", 404)
        status = tournament_status(director)
        body = await asyncio.to_thread(build_team_prompts, tournament_id, team, status, revealed_through(director))
        is_finished = tp.tournament_state(tournament_id, status) == "finished"
        return cached_json(body, FINISHED_CACHE if is_finished else LIVE_CACHE, if_none_match)

    @router.get("/api/tournaments/{tournament_id}/rounds/{round_no}/bots/{slug}")
    async def api_tournament_round_bot(tournament_id: str, round_no: int, slug: str, if_none_match: str | None = Header(None)):
        """One team's bot for one finished round: its files with their source. 409 until the match ends."""
        if not is_tournament_id(tournament_id) or slug not in known_slugs:
            return error_json("no such tournament or team", 404)
        status = tournament_status(director)
        http_status, body = await asyncio.to_thread(build_bot, tournament_id, round_no, slug, status, revealed_through(director))
        if http_status != 200:
            return error_json(body.pop("error"), http_status, **body)
        return cached_json(body, IMMUTABLE_CACHE, if_none_match)

    @router.get("/api/tournaments/{tournament_id}/rounds/{round_no}")
    async def api_tournament_round(tournament_id: str, round_no: int, if_none_match: str | None = Header(None)):
        """One finished round: result, how it ended, length, every team's stats, prompt and bot code."""
        if not is_tournament_id(tournament_id):
            return error_json("no such tournament", 404)
        status = tournament_status(director)
        http_status, body = await asyncio.to_thread(build_round, tournament_id, round_no, status, revealed_through(director))
        if http_status != 200:
            return error_json(body.pop("error"), http_status, **body)
        # A revealed round never changes (its match, stats, prompts and pinned bots are final).
        return cached_json(body, IMMUTABLE_CACHE, if_none_match)

    return router


def read_pins_tournament(path: Path) -> str | None:
    """I/O: the tournament a round's pins.json was written for (None if it does not say)."""
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None
    return str(data.get("tournament_id")) if isinstance(data, dict) and data.get("tournament_id") else None


def file_stamp(path: Path) -> int | None:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None
