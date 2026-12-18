"""What every router shares: settings, the live store, the round director, the bot vault,
and the registry of teams of people (`web.team_registry`)."""

from __future__ import annotations

import html
from dataclasses import dataclass
from collections.abc import Callable
from pathlib import Path

from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from web.config import Settings
from web.round_director import RoundDirector
from web.slack_invite import fill_slack_invite
from web.store import Store
from web.submit_store import SubmitVault
from web.team_registry import TeamRegistry

WEB_DIR = Path(__file__).resolve().parent
STATIC = WEB_DIR / "static"
TEMPLATES = WEB_DIR / "templates"


@dataclass(frozen=True)
class AppContext:
    settings: Settings
    store: Store
    director: RoundDirector
    vault: SubmitVault
    registry: TeamRegistry | None = None


def page(name: str, status_code: int = 200) -> FileResponse:
    return FileResponse(TEMPLATES / name, status_code=status_code, media_type="text/html")


def invite_page(name: str, invite_url: str, linear_invite_url: str = "") -> Callable[[], FileResponse | HTMLResponse]:
    """The page with its Slack (and Linear) invites filled in. Built once, when the router is made (never per
    request); with no invite URL it is the plain file, as before."""
    if not invite_url and not linear_invite_url:
        return lambda: page(name)
    body = fill_slack_invite((TEMPLATES / name).read_text(encoding="utf-8"), invite_url, linear_invite_url).encode("utf-8")
    return lambda: HTMLResponse(body)


NOT_FOUND_HEADING = "<h1>Page not found</h1>"
NOT_FOUND_DETAIL_START = '<p id="nf-detail">'


def fill_not_found(template: str, heading: str, detail_html: str) -> str:
    """Pure: the not-found template with its heading (escaped) and detail paragraph (already safe HTML) replaced."""
    start = template.index(NOT_FOUND_DETAIL_START)
    end = template.index("</p>", start) + len("</p>")
    filled = template[:start] + NOT_FOUND_DETAIL_START + detail_html + "</p>" + template[end:]
    return filled.replace(NOT_FOUND_HEADING, f"<h1>{html.escape(heading)}</h1>", 1)


def team_links(teams: list[tuple[str, str]]) -> str:
    """Pure: 'Rome · Athens · …' as links to each team page."""
    return " · ".join(f'<a href="/team/{html.escape(slug)}">{html.escape(name)}</a>' for slug, name in teams)


def no_such_team_detail(slug: str, teams: list[tuple[str, str]]) -> tuple[str, str]:
    return (f"No team called ‘{slug}’", f"Pick yours: {team_links(teams)}. New here? <a href=\"/join\">Join a team</a>.")


def no_such_round_detail(round_no: int, rounds_total: int) -> tuple[str, str]:
    if rounds_total <= 0:
        return (f"Round {round_no} doesn’t exist", "The tournament hasn’t been set up yet. <a href=\"/rounds\">See the rounds page</a>.")
    plural = "round" if rounds_total == 1 else "rounds"
    return (f"Round {round_no} doesn’t exist", f"This tournament has {rounds_total} {plural}. <a href=\"/rounds\">See all rounds</a>.")


def not_found_page(heading: str = "Page not found", detail_html: str | None = None) -> HTMLResponse:
    template = (TEMPLATES / "notfound.html").read_text()
    if detail_html is not None:
        template = fill_not_found(template, heading, detail_html)
    return HTMLResponse(template, status_code=404)


def error_json(message: str, http_status: int, **extra: object) -> JSONResponse:
    return JSONResponse({"error": message, **extra}, status_code=http_status)
