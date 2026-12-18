"""The tournament of rounds, as the web shows it: round status, the post-match reveal, standings.

- `GET /api/rounds`: the tournament's stage, round x/total, the review countdown, and every round so far.
- `GET /api/rounds/<n>`: round n's omniscient post-match view (teams' stats, timeline, armies map,
  fights, every team's rejects, the replay link). Only once round n's match has ended.
- `GET /api/rounds/<n>/replay`: round n's match as a replay for the map (gzipped, immutable). Same rule.
- `GET /api/rounds/<n>/bots`: the source of every bot pinned for round n. Same rule.
- `GET /api/tournament/standings`: the cumulative standings per team (nation slot, people or not; who is
  on it as extra information), ranked by rounds won, then points, then infantry killed, civilians
  killed, civic centres destroyed (the four main metrics are the first columns).
- `GET /api/public/tournament` and `GET /api/public/rounds/<n>`: the same, with no key, for the public
  `/standings` and `/spectate` pages (no people's names, no bot sources).
- Pages: `/rounds/<n>` and `/{t|spectator|admin}/<key>/rounds/<n>`.

No key is needed (no team secrets). The rule for what is open is `web.round_reveal.is_round_revealed`,
fed by the director's `revealed_through()`: nothing about a match before it ends.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse

from arena import team_records as tr
from web import match_replay as rv_replay
from web import round_reveal as rv
from web.app_context import AppContext, error_json, no_such_round_detail, not_found_page, page
from web.keys import lookup
from web.routes_bot import STARTER_BOT

log = logging.getLogger("arena.web")

IDLE_TOURNAMENT: dict[str, Any] = {
    "id": None, "stage": "idle", "round": 0, "rounds_total": 0, "review_left_s": None, "is_paused": False,
    "revealed_through": 0, "next_match_round": None, "match_id": None,
}
RUNNER_STATUS_TTL_S = 15.0
CACHE_ENTRIES = 12
REPLAY_CACHE_ENTRIES = 24


def is_round_in_tournament(round_no: int, rounds_total: int) -> bool:
    """Pure: a round page exists for 1..rounds_total (any round >= 1 while the total is unknown)."""
    return round_no >= 1 and (rounds_total <= 0 or round_no <= rounds_total)


def tournament_status(director: Any) -> dict[str, Any]:
    """The director's tournament JSON, or an idle tournament when it has none (older director)."""
    method = getattr(director, "tournament_json", None)
    if method is None:
        return dict(IDLE_TOURNAMENT)
    try:
        status = method()
    except Exception:  # noqa: BLE001 — a broken director must not take the pages down
        log.exception("tournament_json failed")
        return dict(IDLE_TOURNAMENT)
    return {**IDLE_TOURNAMENT, **(status or {})}


def revealed_through(director: Any) -> int:
    """Last round whose match has ended (0 if none, or if the director cannot say)."""
    method = getattr(director, "revealed_through", None)
    if method is None:
        return 0
    try:
        return int(method() or 0)
    except Exception:  # noqa: BLE001
        log.exception("revealed_through failed")
        return 0


def practice_lane_status(runner_status: dict[str, Any] | None) -> dict[str, Any]:
    """Is the practice lane on? `enabled` None when the runner does not say (treated as off by pages)."""
    lane = (runner_status or {}).get("scrimmage")
    if not isinstance(lane, dict):
        return {"enabled": None, "paused": None}
    return {"enabled": bool(lane.get("enabled")), "paused": bool(lane.get("paused"))}


def round_rows(through: int, current_round: int, matches: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    """One row per round played or playing; facts only for revealed rounds. Pure."""
    last = max(through, current_round)
    rows = []
    for round_no in range(1, last + 1):
        is_open = rv.is_round_revealed(round_no, through)
        match = matches.get(round_no) if is_open else None
        rows.append(
            {
                "round": round_no,
                "is_revealed": is_open,
                "match_id": match["id"] if match else None,
                "ended_at": match["ended_at"] if match else None,
                "ended_by": match["ended_by"] if match else None,
                "winner": match["winner_team"] if match else None,
                "api": f"/api/rounds/{round_no}" if is_open else None,
                "bots_api": f"/api/rounds/{round_no}/bots" if is_open else None,
            }
        )
    return rows


class SmallCache:
    """Edge: a few finished-round payloads. A finished match never changes, so no expiry is needed."""

    def __init__(self, size: int = CACHE_ENTRIES) -> None:
        self.size = size
        self.entries: OrderedDict[tuple, Any] = OrderedDict()
        self.lock = threading.Lock()

    def get(self, key: tuple, build: Callable[[], Any]) -> Any:
        with self.lock:
            if key in self.entries:
                self.entries.move_to_end(key)
                return self.entries[key]
        value = build()
        with self.lock:
            self.entries[key] = value
            while len(self.entries) > self.size:
                self.entries.popitem(last=False)
        return value


def rounds_router(context: AppContext) -> APIRouter:
    router = APIRouter()
    settings, director = context.settings, context.director
    league_root = Path(context.vault.dirs.root)
    views = SmallCache()
    sources = SmallCache()
    replays = SmallCache(size=REPLAY_CACHE_ENTRIES)  # gzipped bytes, ~100 kB each
    replay_build_lock = threading.Lock()
    runner_cache: dict[str, Any] = {"at": -1e9, "status": None}

    def cached_runner_status() -> dict[str, Any] | None:
        now = time.monotonic()
        if now - runner_cache["at"] > RUNNER_STATUS_TTL_S:
            try:
                runner_cache["status"] = director.runner_status()
            except Exception:  # noqa: BLE001
                runner_cache["status"] = None
            runner_cache["at"] = now
        return runner_cache["status"]

    def nations() -> dict[str, dict[str, Any]]:
        registry = context.registry
        if registry is None:
            return {}
        return {slug: {"name": nation.name, "civ": nation.civ, "color": nation.color} for slug, nation in registry.nations_by_slug.items()}

    def tournament_id_of(status: dict[str, Any]) -> str | None:
        return status.get("id") or None

    def round_matches(through: int, tournament_id: str | None) -> dict[int, dict[str, Any]]:
        connection = rv.open_read_only(settings.history_db)
        if connection is None:
            return {}
        try:
            return {round_no: match for round_no in range(1, through + 1) if (match := rv.round_match(connection, round_no, tournament_id))}
        finally:
            connection.close()

    def refusal(round_no: int, status: dict[str, Any]) -> JSONResponse | None:
        refused = rv.reveal_refusal(round_no, revealed_through(director), status.get("rounds_total") or None)
        if refused is None:
            return None
        http_status, reason = refused
        return error_json(reason, http_status, round=round_no, tournament=status)

    # ---- pages ----------------------------------------------------------------------

    def keyed_page(key: str, role: str) -> FileResponse:
        """Only the admin path needs its key; team and spectator paths are public like /rounds/<n>."""
        key_record = lookup(settings, key)
        if role == "admin" and (key_record is None or key_record.role != "admin"):
            return page("denied.html", 403)
        return page("round.html")

    @router.get("/rounds")
    @router.get("/rounds/{round_no}")
    async def rounds_page(round_no: int | None = None, tournament: str = Query("", max_length=64)):
        status = tournament_status(director)
        rounds_total = int(status.get("rounds_total") or 0)
        is_other_tournament = bool(tournament) and tournament != tournament_id_of(status)
        if round_no is not None and not is_other_tournament and not is_round_in_tournament(round_no, rounds_total):
            return not_found_page(*no_such_round_detail(round_no, rounds_total))
        return page("round.html")

    # Old keyed links (a team key or the spectator token in the path): the round pages are public now.
    @router.get("/t/{key}/rounds")
    @router.get("/t/{key}/rounds/{round_no}")
    @router.get("/spectator/{key}/rounds")
    @router.get("/spectator/{key}/rounds/{round_no}")
    async def old_keyed_rounds_page(key: str, round_no: int | None = None):
        return RedirectResponse("/rounds" + (f"/{round_no}" if round_no is not None else ""), status_code=307)

    @router.get("/admin/{key}/rounds")
    @router.get("/admin/{key}/rounds/{round_no}")
    async def admin_rounds_page(key: str, round_no: int | None = None):
        return keyed_page(key, "admin")

    # ---- API --------------------------------------------------------------------------

    async def rounds_payload() -> dict[str, Any]:
        status = tournament_status(director)
        through = revealed_through(director)
        matches = await asyncio.to_thread(round_matches, through, tournament_id_of(status))
        lane = practice_lane_status(await asyncio.to_thread(cached_runner_status))
        return {
            "tournament": status,
            "revealed_through": through,
            "rounds": round_rows(through, int(status.get("round") or 0), matches),
            "practice_lane": lane,
        }

    @router.get("/api/rounds")
    async def api_rounds():
        return await rounds_payload()

    async def round_payload(round_no: int, tournament: str = "") -> dict[str, Any] | JSONResponse:
        """Round n of the current tournament, or (`tournament` = an earlier one's id) of that tournament:
        only ended matches are ever read, so an earlier tournament's rounds are all open."""
        status = tournament_status(director)
        is_other_tournament = bool(tournament) and tournament != tournament_id_of(status)
        if is_other_tournament and not rv_replay.is_safe_tournament_id(tournament):
            return error_json("no such tournament", 404, round=round_no)
        refused = None if is_other_tournament else refusal(round_no, status)
        if refused is not None:
            return refused
        if round_no < 1:
            return error_json(f"there is no round {round_no}", 404, round=round_no)

        def build() -> dict[str, Any] | None:
            connection = rv.open_read_only(settings.history_db)
            if connection is None:
                return None
            try:
                match = rv.round_match(connection, round_no, tournament or tournament_id_of(status))
                if match is None or (is_other_tournament and match.get("tournament_id") != tournament):
                    return None
                return views.get((match["id"], match["ended_at"]), lambda: rv.load_round_view(connection, match))
            finally:
                connection.close()

        view = await asyncio.to_thread(build)
        if view is None and is_other_tournament:
            return error_json(f"tournament {tournament} has no finished round {round_no}", 404, round=round_no)
        if view is None:
            return error_json(f"round {round_no} ended but its match is not in the history database (yet)", 404, round=round_no, tournament=status)
        return {"round": round_no, "tournament": status, **view}

    @router.get("/api/rounds/{round_no}")
    async def api_round(round_no: int, tournament: str = Query("", max_length=64)):
        return await round_payload(round_no, tournament)

    @router.get("/api/rounds/{round_no}/bots")
    async def api_round_bots(round_no: int, tournament: str = Query("", max_length=64)):
        """Round n's bots; `?tournament=<id>` (default: the current one) shows that tournament's round n only (B7)."""
        status = tournament_status(director)
        current = tournament_id_of(status)
        tournament_id = tournament.strip() or current
        if tournament_id == current:  # an earlier tournament's rounds have all ended
            refused = refusal(round_no, status)
            if refused is not None:
                return refused

        def build() -> dict[str, Any]:
            pins_file = rv.pins_file(league_root, round_no, tournament_id)
            try:
                stamp = pins_file.stat().st_mtime_ns
            except OSError:
                stamp = None
            connection = rv.open_read_only(settings.history_db)
            try:
                match = rv.round_match(connection, round_no, tournament_id) if connection else None
                people = rv.round_people(connection, match)
            finally:
                if connection is not None:
                    connection.close()

            def read_sources() -> tuple[tuple[rv.PinRecord, ...], dict[str, tuple[rv.SourceFile, ...]]]:
                pins = rv.read_pins(league_root, round_no, tournament_id)
                return pins, {pin.team: rv.read_bot_files(pin, league_root, STARTER_BOT) for pin in pins}

            pins, files = sources.get((round_no, tournament_id, str(pins_file), stamp), read_sources)
            pinned = {pin.upload_id for pin in pins if pin.upload_id}
            uploader_of = {row.id: row.uploaded_by for row in context.vault.rows() if row.id in pinned and row.uploaded_by}
            return rv.bots_json(round_no, pins, files, people, nations(), match["id"] if match else None, uploader_of)

        return {**(await asyncio.to_thread(build)), "tournament": status, "tournament_id": tournament_id}

    @router.get("/api/tournaments/{tournament_id}/rounds/{round_no}/replay")
    async def api_tournament_round_replay(request: Request, tournament_id: str, round_no: int):
        """The same replay, addressed by tournament (the tournament pages link here)."""
        if not rv_replay.is_safe_tournament_id(tournament_id):
            return error_json("no such tournament", 404)
        return await api_round_replay(request, round_no, tournament_id)

    @router.get("/api/rounds/{round_no}/replay")
    async def api_round_replay(request: Request, round_no: int, tournament: str = Query("", max_length=64)):
        """Round n's match as a replay for the round page's map (web/match_replay.py: unit paths every 5 game
        seconds, buildings, scenery, kill feed, fights). Gzipped JSON, immutable once the match ended.
        `?tournament=<id>` reads a round of an earlier, finished tournament."""
        status = tournament_status(director)
        current_id = tournament_id_of(status)
        is_other_tournament = bool(tournament) and tournament != current_id
        if not is_other_tournament:
            refused = refusal(round_no, status)
            if refused is not None:
                return refused
        if round_no < 1:
            return error_json(f"there is no round {round_no}", 404, round=round_no)

        def build() -> rv_replay.CachedReplay | None:
            connection = rv.open_read_only(settings.history_db)
            if connection is None:
                return None
            try:
                match = rv.round_match(connection, round_no, tournament or current_id)
                if match is None or (is_other_tournament and match.get("tournament_id") != tournament):
                    return None
                with replay_build_lock:  # a burst at the reveal builds it once; cache hits hold the lock for microseconds
                    return replays.get(("replay", match["id"], match["ended_at"]), lambda: rv_replay.cached_replay(rv_replay.load_replay(connection, match)))
            finally:
                connection.close()

        try:
            cached = await asyncio.to_thread(build)
        except Exception:  # noqa: BLE001  (fail soft: a broken row must not 500 the round page)
            log.exception("replay for round %s failed", round_no)
            return error_json(f"the replay of round {round_no} could not be built; the rest of the round page still works", 503, round=round_no)
        if cached is None:
            return error_json(f"round {round_no} has no recorded match to replay", 404, round=round_no)
        return rv_replay.replay_response(cached, request.headers.get("if-none-match"), request.headers.get("accept-encoding"))

    async def standings_payload(tournament: str = "") -> dict[str, Any]:
        status = tournament_status(director)

        def build() -> dict[str, Any]:
            connection = rv.open_read_only(settings.history_db)
            if connection is None:
                rows, teams, names = (), {}, {}
            else:
                try:
                    rows, teams, names = tr.load_result_rows(connection), tr.load_teams(connection), tr.load_slot_names(connection)
                finally:
                    connection.close()
            registry = context.registry
            if registry is not None:
                names = {**names, **{slug: nation.name for slug, nation in registry.nations_by_slug.items()}}
            tournament_id = tournament or tournament_id_of(status) or tr.latest_tournament_id(rows)
            is_current = tournament_id is not None and tournament_id == tournament_id_of(status)
            playing = list(registry.playing_teams()) if is_current and registry is not None else []
            main = tr.tournament_standings(rows, teams, tournament_id, "live", include_slots=playing, slot_names=names)
            practice = tr.tournament_standings(rows, teams, tournament_id, "scrimmage")
            return {
                "tournament_id": tournament_id,
                "tournament": status,
                "kind": "live",
                "ranking_rule": tr.RANKING_RULE,
                "standings": [tr.standing_to_json(row) for row in main],
                "scrimmage": [tr.standing_to_json(row) for row in practice],
            }

        return await asyncio.to_thread(build)

    @router.get("/api/tournament/standings")
    async def api_tournament_standings(tournament: str = Query("", max_length=64)):
        return await standings_payload(tournament)

    # ---- public, no key: only what is already revealed --------------------------------

    @router.get("/api/public/tournament")
    async def api_public_tournament():
        """For /standings and /spectate: the stage and countdown, the rounds (facts only once revealed)
        and the standings. No positions of a match in play, no people's names."""
        rounds, standings = await rounds_payload(), await standings_payload()
        return {
            "tournament": rounds["tournament"],
            "revealed_through": rounds["revealed_through"],
            "rounds": [{**row, "bots_api": None} for row in rounds["rounds"]],
            "ranking_rule": standings["ranking_rule"],
            "standings": [public_standing(row) for row in standings["standings"]],
        }

    @router.get("/api/public/live")
    async def api_public_live():
        """For the projector (/spectate) during a match: only what every team already sees on its own page:
        the match clock, the map's name and which nations play. No positions, armies, kills or rival numbers."""
        return public_live(context.store.full, tournament_status(director))

    @router.get("/api/public/rounds/{round_no}")
    async def api_public_round(round_no: int, tournament: str = Query("", max_length=64)):
        """A finished round's revealed view (409/404 before its match ends, like /api/rounds/<n>), without people's names."""
        view = await round_payload(round_no, tournament)
        return view if isinstance(view, JSONResponse) else public_round(view)

    return router


def public_standing(row: dict[str, Any]) -> dict[str, Any]:
    """A standings row without the people on the team. Pure."""
    return without_members(row)


def without_members(value: Any) -> Any:
    """The same JSON with every `members` list (people's names) taken out. Pure."""
    if isinstance(value, dict):
        return {key: without_members(item) for key, item in value.items() if key != "members"}
    if isinstance(value, list):
        return [without_members(item) for item in value]
    return value


def public_round(view: dict[str, Any]) -> dict[str, Any]:
    """A revealed round for the public pages: no people's names. Pure."""
    return {**view, "teams": without_members(view.get("teams") or [])}


def public_live(full: dict[str, Any] | None, status: dict[str, Any]) -> dict[str, Any]:
    """The fog-safe live facts of the current match. Pure."""
    from web.deaths import sim_t

    is_live = bool(full) and status.get("stage") == "match"
    teams = (full or {}).get("teams") or [] if is_live else []
    return {
        "is_live": is_live,
        "round": status.get("round"),
        "game_time_s": round(sim_t(full), 1) if is_live else None,
        "map": ((full or {}).get("map") or {}).get("name") if is_live else None,
        "teams": [{"slug": team.get("team"), "name": team.get("name"), "color": team.get("color")} for team in teams],
    }
