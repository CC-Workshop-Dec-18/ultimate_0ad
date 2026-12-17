"""HTML pages. A key in the path opens its page: keep team keys to the team (see web/README.md)."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import FileResponse, RedirectResponse

from web.app_context import STATIC, AppContext, page
from web.config import KeyRecord
from web.keys import lookup

ROLE_PAGES = {"team": "/t/", "spectator": "/spectator/", "admin": "/admin/"}


def entry_redirect_path(key_record: KeyRecord) -> str:
    """Where a pasted key lands: its role's page."""
    return ROLE_PAGES[key_record.role] + key_record.key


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

    @router.get("/")
    async def root():
        return page("home.html")

    @router.get("/enter")
    async def enter(key: str = ""):
        key_record = lookup(settings, key.strip())
        if key_record is None:
            return page("denied.html", 403)
        return RedirectResponse(url=entry_redirect_path(key_record), status_code=303)

    @router.get("/t/{key}")
    async def team_page(key: str):
        return role_page(key, "team", "team.html")

    @router.get("/spectator/{key}")
    async def spectator_page(key: str):
        return role_page(key, "spectator", "spectator.html")

    @router.get("/admin/{key}")
    async def admin_page(key: str):
        return role_page(key, "admin", "admin.html")

    @router.get("/logs")
    @router.get("/logs/")
    async def logs_page():
        return page("logs.html")

    return router
