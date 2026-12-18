"""FastAPI app factory: wires settings, the live store, background tasks and the routers.

Routes live in `routes_pages` (HTML), `routes_team` (live state, errors, orders, /ws),
`routes_bot` (uploads and participant files), `routes_admin` (match control),
`routes_teams` (/join, a team's name, members and scrimmages, admin team actions),
`routes_rounds` (the tournament of rounds: round status, the post-match reveal, standings) and the
history/data/tournament/replays routers. Each route reads input, calls a pure core
function and writes the response.
"""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware

from web.api_docs import install_api_docs
from web.bug_reports import ReportSender, ReportStore, linear_config_from_env
from web.live_series import live_series_router
from web.app_context import STATIC, AppContext, not_found_page
from web.config import TEAM_DEFS, Settings
from web.data import data_router
from web.fake import FakePublisher, port_open
from web.history import history_router
from web.ingest import ingest_loop
from web.keys import install_redaction
from web.orders import sink_from_env
from web.replays import replays_router
from web.admin_host import AdminHost
from web.response_cache import ResponseCache, StaticCacheHeaders
from web.round_director import RoundDirector, RunnerClient
from web.routes_admin import admin_router
from web.routes_game import game_router
from web.routes_bot import bot_router
from web.routes_prompts import prompts_router
from web.routes_tmaker import tmaker_router
from web.routes_pages import pages_router
from web.routes_room import room_router
from web.setup_page import setup_router
from web.table_cards import table_cards_router
from web.routes_report import report_retry_loop, report_router
from web.routes_rounds import rounds_router
from web.routes_team import team_router
from web.routes_teams import teams_router
from web.security import EdgeGuard, RateLimiter
from web.store import Store
from web.submit_store import SubmitVault
from web.team_registry import TEAM_ORDER, Nation, TeamRegistry
from web.tournament_plan import PlanStore
from web.tournament import tournament_router
from web.routes_tournaments import tournaments_router

log = logging.getLogger("arena.web")
ROUND_TICK_S = 1.0
FAKE_BIND_TIMEOUT_S = 2.0
PUBLIC_URL = "https://arena.gameplan-science.com"


def should_start_fake(fake_mode: str, is_runner_port_busy: bool, key_mode: str = "random") -> bool:
    """`always` starts the fake publisher (unless the port is taken); `auto` only on a free port.
    Never in workshop key mode: fake battles, kills and PRs must not reach a real team's page."""
    if key_mode == "workshop":
        return False
    mode = (fake_mode or "auto").lower()
    if mode == "always":
        return not is_runner_port_busy
    return mode == "auto" and not is_runner_port_busy


def roster_nations() -> tuple[Nation, ...]:
    """The teams in Mason's fixed order (rome athens sparta gaul carthage persia maurya britain);
    ARENA_TEAM_COUNT plays the first N. Roster teams outside that list follow, in roster order."""
    rank = {slug: index for index, slug in enumerate(TEAM_ORDER)}
    ordered = sorted(TEAM_DEFS, key=lambda team_def: rank.get(team_def.slug, len(TEAM_ORDER)))
    return tuple(Nation(team_def.slug, team_def.name, team_def.civ, team_def.color) for team_def in ordered)


def tournament_token(tournament: Any) -> tuple:
    """Pure: what changes every public answer at once (a match starts or ends, a round is revealed, the review
    is paused, resumed or extended). The response cache keys on it; stage is second (`ResponseCache` reads it)."""
    if tournament is None:
        return ()
    return (getattr(tournament, "id", None), getattr(tournament, "stage", ""), getattr(tournament, "round", 0),
            getattr(tournament, "revealed_through", 0), getattr(tournament, "rounds_total", 0),
            getattr(tournament, "is_paused", False), getattr(tournament, "review_deadline", None))


def wants_page(path: str, accept: str) -> bool:
    """Pure: a browser asking for a page (not the API, sockets or static files) gets the HTML not-found page."""
    return "text/html" in accept and not path.startswith(("/api/", "/ws", "/static/", "/openapi.json"))


def short_team_link(path: str, slugs: tuple[str, ...] = TEAM_ORDER) -> str | None:
    """Pure: a typed short link, /rome (any case, a trailing slash too), opens /setup at its last step with that team
    chosen, the earlier steps above it (the table cards and laptops: Mason, Dec 18); None for anything else. Only
    paths no route answers get here, so it shadows nothing."""
    name = path.strip("/")
    return f"/setup?team={name.lower()}#step-join" if name and "/" not in name and name.lower() in slugs else None


async def not_found(request: Request, exc: Exception) -> Response:
    short = short_team_link(request.url.path) if request.method in ("GET", "HEAD") else None
    if short is not None:
        return RedirectResponse(short, status_code=307)
    if wants_page(request.url.path, request.headers.get("accept", "")):
        return not_found_page()
    detail = getattr(exc, "detail", None) or "Not Found"
    return JSONResponse({"detail": detail}, status_code=404)


def create_app(settings: Settings | None = None, *, ingest: bool = True, report_sender: ReportSender | None = None) -> FastAPI:
    settings = settings or Settings()
    store = Store(settings)
    vault = SubmitVault(settings.league_dir)
    director = RoundDirector(settings, vault, store, RunnerClient(settings.runner_admin))
    registry = TeamRegistry(Path(settings.history_db), roster_nations(), default_team_count=settings.team_count, team_size_max=settings.team_size_max)
    director.registry = registry  # round_director pins joined teams and reads the empty-slot setting
    director.plans = PlanStore(settings.history_db)  # the tournament maker's plans (web/tournament_plan.py)
    context = AppContext(settings=settings, store=store, director=director, vault=vault, registry=registry)
    # Bug reports (/report) -> SQLite first, then the 'CC Workshop Dec 18' Linear workspace (web/bug_reports.py).
    report_sender = report_sender or ReportSender(ReportStore(settings.history_db), linear_config_from_env(os.environ),
                                                  public_base_url=os.environ.get("ARENA_PUBLIC_URL", PUBLIC_URL))
    stop = asyncio.Event()
    tasks: list[asyncio.Task[Any]] = []

    async def round_loop() -> None:
        while not stop.is_set():
            try:
                state_before = director.state
                await asyncio.to_thread(director.tick)
                if director.state != state_before and store.full is not None:
                    await store.broadcast()
            except Exception:
                log.exception("round tick failed")
            try:
                await asyncio.wait_for(stop.wait(), timeout=ROUND_TICK_S)
            except TimeoutError:
                pass

    async def start_fake_publisher() -> FakePublisher | None:
        is_busy = await port_open(settings.runner_host, settings.runner_port)
        if (settings.fake_mode or "").lower() == "always" and is_busy:
            log.warning("port %s busy; not starting fake publisher", settings.runner_port)
        if not should_start_fake(settings.fake_mode, is_busy, settings.key_policy.mode):
            if (settings.fake_mode or "").lower() == "always" and settings.key_policy.mode == "workshop":
                log.warning("not starting the fake publisher: workshop key mode (use ARENA_KEY_MODE=random for a demo)")
            return None
        fake = FakePublisher(settings, store.control)
        tasks.append(asyncio.create_task(fake.run(), name="fake-publisher"))
        try:
            await asyncio.wait_for(fake.ready.wait(), timeout=FAKE_BIND_TIMEOUT_S)
            log.info("fake publisher on %s:%s", settings.runner_host, settings.runner_port)
        except TimeoutError:
            log.warning("fake publisher did not bind in time")
        return fake

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        fake: FakePublisher | None = None
        if ingest:
            fake = await start_fake_publisher()
            tasks.append(asyncio.create_task(ingest_loop(store, settings, stop=stop), name="ingest"))
            tasks.append(asyncio.create_task(round_loop(), name="round-loop"))
            tasks.append(asyncio.create_task(report_retry_loop(report_sender, stop), name="bug-reports"))
        yield
        stop.set()
        if fake:
            fake.stop()
        for task in tasks:
            task.cancel()
        for task in tasks:
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

    # FastAPI's own /docs and /redoc are replaced by web.api_docs (pinned CDN, per-page CSP).
    app = FastAPI(title="Arena API", version="2026.12", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.add_exception_handler(404, not_found)
    limiter = RateLimiter()
    # Innermost first: the cache sits inside the edge guard, so rate limits and security headers still apply.
    app.add_middleware(StaticCacheHeaders)
    app.add_middleware(ResponseCache, state_token=lambda: tournament_token(getattr(director, "tournament", None))
                       + (getattr(getattr(director, "plans", None), "revision", 0),),  # made, renamed or archived: listed anew
                       is_enabled=os.environ.get("ARENA_RESPONSE_CACHE", "on").strip().lower() not in ("off", "0", "false", "no"))
    # gzip for every other text answer over 1 KB (cached ones and /api/state arrive already compressed; zips are skipped).
    app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=5)
    app.add_middleware(EdgeGuard, settings=settings, limiter=limiter)
    # Outermost: on admin.gameplan-science.com every request is the admin's (web/admin_host.py), before the guard and cache.
    app.add_middleware(AdminHost, settings=settings)
    app.state.limiter = limiter
    app.state.order_sink = sink_from_env()
    app.state.store = store
    app.state.settings = settings
    app.state.vault = vault
    app.state.director = director
    app.state.report_sender = report_sender
    install_redaction(settings)

    app.include_router(history_router(settings))
    app.include_router(data_router(settings))
    app.include_router(tournaments_router(context))  # /standings, /tournaments, /api/tournaments
    app.include_router(tournament_router(settings))
    app.include_router(replays_router(settings))
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    app.include_router(room_router(context))  # before pages_router: its /admin/{key} would take /admin/roster
    app.include_router(table_cards_router(context))  # before pages_router: its /admin/{key} would take /admin/table-cards
    app.include_router(pages_router(context))
    app.include_router(setup_router(context))
    app.include_router(team_router(context))
    app.include_router(teams_router(context))
    app.include_router(rounds_router(context))
    app.include_router(live_series_router(settings))
    app.include_router(tmaker_router(context))  # before admin_router: its /api/admin/tournament/{action} would take /new
    app.include_router(admin_router(context))
    app.include_router(prompts_router(context))
    app.include_router(bot_router(context))
    app.include_router(game_router(context))
    app.include_router(report_router(context, report_sender))
    install_api_docs(app)
    return app


app = create_app()
