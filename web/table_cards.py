"""Table cards (Mason, Dec 18): people are put on teams by where they sit. /admin/table-cards prints one table tent
per team of the current tournament, two to a US-letter page: the team colour and name, the address to type on a
laptop in huge type (`arena.gameplan-science.com/rome`, a short link to `/join?team=rome`: the join page asks only
for a name), a small QR code of the join link for phones, and the Slack channel. Each card
folds along a dashed line into a tent; its top half is printed upside down so both sides read upright.

The QR codes stay valid all day: /join?team=<slug> always joins the current tournament (the one set up, or the
one playing). Only the admin sees this page: it needs the admin key in a header, which only the admin host adds
(web/admin_host.py), so on the public host it is a plain 404."""

from __future__ import annotations

import asyncio
import html
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from web.app_context import AppContext, not_found_page
from web.keys import lookup
from web.qr import host_name

CARDS_CSS = "/static/css/table-cards.css?v=tc5"


def join_origin(host_header: str, scheme: str = "https") -> str:
    """The public site the QR codes point at: admin.<domain> → https://arena.<domain>; any other host as asked. Pure."""
    host = str(host_header or "").strip().lower()
    if host_name(host).startswith("admin."):
        return "https://arena." + host_name(host)[len("admin."):]
    return f"{scheme or 'https'}://{host}" if host else "https://arena.gameplan-science.com"


def join_link(origin: str, slug: str) -> str:
    """The link on a team's card: the join page with the team chosen. Pure."""
    return f"{origin}/join?team={quote(slug, safe='')}"


def short_link(link: str) -> str:
    """'https://arena.example.com/rome' → 'arena.example.com/rome'. Pure."""
    return link.split("://", 1)[-1]


def typed_link(origin: str, slug: str) -> str:
    """The link people type on a laptop: <arena>/rome (web/app.py short_team_link sends it to /join?team=rome). Pure."""
    return f"{origin}/{quote(slug, safe='')}"


def card_face(team: dict[str, Any], origin: str, *, is_flipped: bool = False, linear_invite: str = "") -> str:
    """One side of a tent: the team in its colour, the typed address huge (laptops), a small QR code (phones),
    the line and the Slack channel. Pure."""
    slug = str(team.get("slug") or "")
    name = html.escape(str(team.get("name") or slug))
    host = html.escape(short_link(origin))
    qr = "/api/qr?format=png&data=" + quote(join_link(origin, slug), safe="")
    return (f'<div class="tc-face{" is-flipped" if is_flipped else ""}">'
            f'<h2 class="tc-band">{name}</h2>'
            f'<p class="tc-url" aria-label="{host}/{html.escape(slug)}"><span class="tc-host">{host}</span><span class="tc-path">/{html.escape(slug)}</span></p>'
            f'<div class="tc-body"><div class="tc-words"><p class="tc-sit">Sit here = you\'re on <b>{name}</b>. '
            f'Type the address, type your name, done.</p><p class="tc-slack">Slack: #team-{html.escape(slug)}</p>'
            f'{f"<p class=\"tc-linear\">Linear invite: {html.escape(short_link(linear_invite))}</p>" if linear_invite else ""}</div>'
            f'<div class="tc-qr-box"><img class="tc-qr" src="{html.escape(qr)}" alt="QR code: join {name}"><span>phone? scan</span></div></div></div>')


def ink_on(color: str) -> str:
    """Dark text on a light team colour (Athens, Persia, Maurya), white on a dark one. Pure."""
    raw = str(color or "").lstrip("#")
    if len(raw) == 3:
        raw = "".join(c * 2 for c in raw)
    try:
        red, green, blue = (int(raw[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return "#ffffff"
    return "#1c1c1e" if 0.299 * red + 0.587 * green + 0.114 * blue > 160 else "#ffffff"


def card_html(team: dict[str, Any], origin: str, linear_invite: str = "") -> str:
    """A table tent: the top face upside down, the fold, the bottom face. Pure."""
    color = html.escape(str(team.get("color") or "#888888"))
    ink = ink_on(str(team.get("color") or ""))
    return (f'<section class="tc-card" style="--team:{color};--ink:{ink}" data-team="{html.escape(str(team.get("slug") or ""))}">'
            f'{card_face(team, origin, is_flipped=True, linear_invite=linear_invite)}<div class="tc-fold" aria-hidden="true"><span>fold</span></div>'
            f'{card_face(team, origin, linear_invite=linear_invite)}</section>')


def cards_page(teams: list[dict[str, Any]], origin: str, tournament_label: str = "", linear_invite: str = "") -> str:
    """The whole printable page: two cards per sheet, no site chrome. Pure."""
    sheets = []
    for start in range(0, len(teams), 2):
        pair = "".join(card_html(team, origin, linear_invite) for team in teams[start:start + 2])
        sheets.append(f'<div class="tc-sheet">{pair}</div>')
    title = html.escape(tournament_label or "the current tournament")
    body = "".join(sheets) or '<p class="tc-empty">No teams yet: create a tournament first.</p>'
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <meta name="robots" content="noindex">
  <title>Table cards · Arena</title>
  <link rel="icon" href="/favicon.ico" type="image/svg+xml">
  <link rel="stylesheet" href="{CARDS_CSS}">
</head>
<body>
  <header class="tc-tools">
    <div><b>Table cards</b> for {title}: {len(teams)} teams, 2 per US-letter page (landscape).
      Print, cut down the middle, fold each card on the dashed line into a tent.</div>
    <button type="button" onclick="window.print()">Print</button>
  </header>
  <main>{body}</main>
</body>
</html>"""


def table_cards_router(context: AppContext) -> APIRouter:
    """GET /admin/table-cards. Included before the pages router, whose /admin/{key} would take this path."""
    router = APIRouter()
    settings, registry = context.settings, context.registry

    def is_admin_request(request: Request) -> bool:
        auth = request.headers.get("authorization") or ""
        key = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        record = lookup(settings, key) if key else None
        return record is not None and record.role == "admin"

    def collect() -> tuple[list[dict[str, Any]], str]:
        from web.routes_teams import teams_json  # routes_teams imports routes_pages; late import keeps it one-way
        tournament = registry.tournament(None)
        teams = teams_json(registry, settings.linear_project_format, tournament.id if tournament is not None else None)
        return teams, f"tournament {tournament.id}" if tournament is not None else ""

    @router.get("/admin/table-cards")
    async def table_cards(request: Request):
        if registry is None or not is_admin_request(request):
            return not_found_page()
        teams, name = await asyncio.to_thread(collect)
        scheme = (request.headers.get("x-forwarded-proto") or request.url.scheme).split(",")[0].strip()
        return HTMLResponse(cards_page(teams, join_origin(request.headers.get("host", ""), scheme), name,
                                       getattr(settings, "linear_invite_url", "") or ""))

    return router
