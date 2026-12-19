"""HTML pages. No team secrets: /team/<slug> and /live are public. Only /admin/<key> needs a key.

Old links keep working mid-workshop: /t/<key> redirects to /team/<slug>, /spectator/<key> to /live.
"""

from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

from web.app_context import STATIC, TEMPLATES, AppContext, no_such_team_detail, not_found_page, page
from web.config import TEAM_DEFS
from web.config import KeyRecord
from web.keys import lookup, team_by_slug
from web.landing import fill_landing

LIVE_PAGE = "/live"


def team_page_path(slug: str) -> str:
    return f"/team/{slug}"


def tournament_team_path(tournament_id: str, slug: str) -> str:
    """A participant's page (CONTRACT.md): their team's view in one tournament."""
    return f"/tournaments/{quote(tournament_id, safe='')}/team/{slug}"


def has_tournament_team_view(routes: Any) -> bool:
    """Pure: does the app serve `/tournaments/<id>/team/<slug>` (the tournament lane's page)? Looks inside
    included routers too: FastAPI 0.168 keeps each `include_router` as one `_IncludedRouter` entry."""
    for route in routes:
        path = getattr(route, "path", "") or ""
        if path.startswith("/tournaments/{") and "/team/{" in path:
            return True
        inner = getattr(getattr(route, "original_router", None), "routes", None)
        if inner and has_tournament_team_view(inner):
            return True
    return False


def entry_redirect_path(key_record: KeyRecord) -> str:
    """Where a pasted key lands: the admin page, a team's public page, or the live map."""
    if key_record.role == "admin":
        return "/admin/" + key_record.key
    if key_record.role == "team":
        return team_page_path(key_record.slug)
    return LIVE_PAGE


def pages_router(context: AppContext) -> APIRouter:
    router = APIRouter()
    settings = context.settings

    def role_page(key: str, role: str, template: str) -> FileResponse:
        key_record = lookup(settings, key)
        if key_record is None or key_record.role != role:
            return page("denied.html", 403)
        return page(template)

    @router.get("/favicon.ico")
    async def favicon():
        return FileResponse(STATIC / "favicon.svg", media_type="image/svg+xml")

    landing_body = fill_landing((TEMPLATES / "landing.html").read_text(encoding="utf-8"), settings.slack_invite_url,
                                getattr(settings, "linear_invite_url", "") or "").encode("utf-8")

    @router.get("/")
    async def root():
        """The landing page (FLOW-2): what this is, how a round works, how to get connected, the roles.
        Built once (the Slack step from ARENA_SLACK_INVITE_URL); its JS points the button at the current tournament."""
        return HTMLResponse(landing_body)

    @router.get("/about")
    async def about():
        """How it works, in a few lines (the old home page), linked from the front page."""
        return page("home.html")

    @router.get("/enter")
    async def enter(key: str = ""):
        key_record = lookup(settings, key.strip()) or team_by_slug(settings, key)
        if key_record is None:
            return RedirectResponse(url=LIVE_PAGE, status_code=303)
        return RedirectResponse(url=entry_redirect_path(key_record), status_code=303)

    @router.get("/team/{slug}")
    async def team_page(slug: str, request: Request):
        if team_by_slug(settings, slug) is None or slug != slug.lower():
            teams = [(team.slug, team.name) for team in TEAM_DEFS if team_by_slug(settings, team.slug) is not None]
            return not_found_page(*no_such_team_detail(slug[:40], teams))
        # FLOW.md: a team lives in a tournament. Old links go to that team's view in the current tournament,
        # once that page exists in this app (fail soft: without it, or with no tournament, the team page stays).
        registry = context.registry
        if registry is not None and has_tournament_team_view(request.app.routes):
            tournament_id = await asyncio.to_thread(registry.current_tournament_id)
            if tournament_id:
                query = ("?" + request.url.query) if request.url.query else ""
                return RedirectResponse(url=tournament_team_path(tournament_id, slug) + query, status_code=307)
        return page("team.html")

    @router.get("/live")
    async def live_page():
        return page("spectator.html")

    @router.get("/t/{key}")
    async def old_team_link(key: str):
        """An old team link (key or slug) lands on the team's public page."""
        key_record = lookup(settings, key) or team_by_slug(settings, key)
        if key_record is None or key_record.role != "team":
            return not_found_page()
        return RedirectResponse(url=team_page_path(key_record.slug), status_code=307)

    @router.get("/spectator/{key}")
    async def old_spectator_link(key: str):
        return RedirectResponse(url=LIVE_PAGE, status_code=307)

    @router.get("/admin/{key}")
    async def admin_page(key: str):
        return role_page(key, "admin", "admin.html")

    @router.get("/logs")
    @router.get("/logs/")
    async def logs_page():
        return page("logs.html")

    return router
