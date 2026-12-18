"""Interactive API docs: /docs (Swagger UI), /redoc and /openapi.json.

Documentation is data here, not handler code: `ROUTE_DOCS` holds the tag, summary,
beginner description, request body and responses of every participant route, and
`build_openapi` folds it into FastAPI's generated schema. No handler signature changes,
so documenting a route can never change what it does.

Admin routes and the HTML pages are left out of the schema (`is_hidden_path`). No route here needs
a key (no team secrets) except the file upload, which takes the admin key.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from fastapi import APIRouter, FastAPI
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.openapi.utils import get_openapi
from fastapi.security import HTTPBearer
from pydantic import BaseModel
from pydantic.json_schema import models_json_schema
from starlette.responses import HTMLResponse

from web import api_models as models
from web.prompt_docs import prompt_route_docs
from web.api_models import BOT_UPLOAD, DATA_SQL, GAME_DATA, HISTORY, ORDERS, PUBLIC, TEAM_VIEW, TEAMS, TOURNAMENT, documented, error_responses

DOCS_PATH = "/docs"
REDOC_PATH = "/redoc"
OPENAPI_PATH = "/openapi.json"
DOCS_PATHS = (DOCS_PATH, REDOC_PATH, OPENAPI_PATH)

# Pinned CDN builds (FastAPI's defaults float on a major version).
CDN_ORIGIN = "https://cdn.jsdelivr.net"
SWAGGER_JS_URL = f"{CDN_ORIGIN}/npm/swagger-ui-dist@5.17.14/swagger-ui-bundle.js"
SWAGGER_CSS_URL = f"{CDN_ORIGIN}/npm/swagger-ui-dist@5.17.14/swagger-ui.css"
REDOC_JS_URL = f"{CDN_ORIGIN}/npm/redoc@2.1.5/bundles/redoc.standalone.js"

# The site CSP, plus the CDN for the two docs pages only (and blob: workers for ReDoc).
DOCS_CSP = "; ".join(
    (
        "default-src 'self'",
        f"script-src 'self' 'unsafe-inline' {CDN_ORIGIN} https://static.cloudflareinsights.com",
        f"style-src 'self' 'unsafe-inline' {CDN_ORIGIN}",
        f"img-src 'self' data: blob: {CDN_ORIGIN}",
        "worker-src 'self' blob:",
        "connect-src 'self' https://cloudflareinsights.com",
        "font-src 'self' data:",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    )
)

SWAGGER_PARAMETERS = {
    "persistAuthorization": False,  # never keep a key in localStorage
    "tryItOutEnabled": True,
    "displayRequestDuration": True,
    "defaultModelsExpandDepth": 0,
    "docExpansion": "list",
    # Anchors: /docs#/Teams/post_api_join_api_join_post opens that route (and the URL follows the reader).
    "deepLinking": True,
}

BEARER_SCHEME = "AdminKey"
ADMIN_SECURITY = [{BEARER_SCHEME: []}]


def security_schemes() -> dict[str, Any]:
    """The organiser's admin key as `Authorization: Bearer`, for the file upload only."""
    bearer = HTTPBearer(scheme_name=BEARER_SCHEME, description="The organiser's admin key. Only `POST /api/submit` with a file needs it.", auto_error=False)
    return {BEARER_SCHEME: bearer.model.model_dump(mode="json", by_alias=True, exclude_none=True)}


# ---- what is hidden -------------------------------------------------------------

# Admin and spectator tooling, and the HTML pages.
HIDDEN_PREFIXES = (
    "/team/",
    "/api/admin/",
    "/api/tournament/admin",
    "/api/qr",
    "/admin/",
    "/spectator/",
    "/t/",
    "/history/",
    "/data/",
    "/logs",
    "/enter",
    "/favicon.ico",
    "/rounds/",
    "/tournaments/",
)
HIDDEN_EXACT = frozenset({"/", "/join", "/join/", "/rounds", "/standings", "/spectate", "/live", "/tournaments", "/about", "/setup", "/setup/"})


# Shown although under a hidden prefix: the list of downloadable data files.
SHOWN_EXACT = frozenset({"/data/index.json"})


def is_hidden_path(path: str) -> bool:
    return path not in SHOWN_EXACT and (path in HIDDEN_EXACT or path.startswith(HIDDEN_PREFIXES))


# ---- route docs ----------------------------------------------------------------


@dataclass(frozen=True)
class RouteDoc:
    tag: str
    summary: str
    description: str
    responses: Mapping[int | str, Mapping[str, Any]] = field(default_factory=dict)
    request_body: Mapping[str, Any] | None = None
    needs_admin_key: bool = False
    takes_team: bool = False  # reads one team with `?team=<slug>`


def _json_body(model: type[BaseModel], example: Any, description: str) -> dict[str, Any]:
    return {
        "required": True,
        "description": description,
        "content": {"application/json": {"schema": {"$ref": f"#/components/schemas/{model.__name__}"}, "example": example}},
    }


def _text(media_type: str, description: str, example: str) -> dict[int | str, dict[str, Any]]:
    return {200: {"description": description, "content": {media_type: {"schema": {"type": "string"}, "example": example}}}}


UPLOAD_BODY = {
    "required": True,
    "description": (
        "A multipart form with **`team`** (the slug), **`name`** (who is uploading) and a file field **`bot`** "
        "(`strategy.py` or a `.zip` with `strategy.py` at the top); or the raw `strategy.py` text as the whole body "
        "with `?team=` and `?name=`."
    ),
    "content": {
        "multipart/form-data": {
            "schema": {"type": "object", "required": ["team", "bot"], "properties": {
                "team": {"type": "string", "description": "Team slug, e.g. `rome`."},
                "name": {"type": "string", "description": "Who is uploading, e.g. `Ada` (shown on the team page and the reveal)."},
                "bot": {"type": "string", "format": "binary", "description": "strategy.py or a .zip"}}},
        },
        "text/x-python": {"schema": {"type": "string"}, "example": "import arena\n\ndef act(view):\n    return []\n"},
    },
}

STATE_EXAMPLE = {
    "type": "snap", "role": "team", "match": "m-0042", "t": 312.5, "step": 1250,
    "me": {"player": 2, "team": "gaul", "civ": "gaul", "res": {"food": 340, "wood": 120, "stone": 0, "metal": 50}, "pop": 23, "popLimit": 40, "phase": "village"},
    "units": [{"id": 4211, "kind": "spearman", "cls": ["Infantry", "Melee"], "x": 401.0, "z": 377.5, "hp": 1.0}],
    "visible_enemies": [{"id": 5120, "owner": 3, "kind": "cavalry", "x": 512.0, "z": 300.0, "fogged": True, "last_seen_t": 298.0}],
}

TOURNAMENT_EXAMPLE = {
    "id": "T-1218", "stage": "review", "round": 2, "rounds_total": 3, "review_left_s": 212.0, "is_paused": False,
    "revealed_through": 2, "next_match_round": 3, "match_id": "R2-M1",
}
NOT_REVEALED = {
    409: {"model": models.ErrorResponse, "description": "That round's match has not ended yet: everything stays hidden until it does.",
          "content": {"application/json": {"example": {"error": "round 3 opens when its match ends; bots, rejects and the full view are hidden until then", "round": 3}}}},
}

JOIN_TEAM_EXAMPLE = {
    "slug": "carthage", "nation": "Carthage", "civ": "cart", "color": "#7B3FA0", "people": ["Ana", "Bo", "@chen"],
    "size": 3, "size_max": 5, "is_full": False, "slack_channel": "#team-carthage", "slack_url": "https://ccworkshopdec18.slack.com/app_redirect?channel=team-carthage", "linear_project": "Carthage", "linear_url": "https://linear.app/cc-workshop-dec-18/project/carthage-ab2b3de00f89",
}
JOIN_EXAMPLE = {
    "ok": True,
    "person": {"id": 12, "name": "@chen", "team": "carthage", "joined_at": "2026-12-18T15:02:11Z", "moved_at": None, "removed": False},
    "team": JOIN_TEAM_EXAMPLE,
    "nation": "Carthage", "team_page": "/team/carthage",
    "team_url": "https://arena.gameplan-science.com/team/carthage",
    "slack_channel": "#team-carthage", "slack_url": "https://ccworkshopdec18.slack.com/app_redirect?channel=team-carthage", "linear_project": "Carthage", "linear_url": "https://linear.app/cc-workshop-dec-18/project/carthage-ab2b3de00f89",
    "prompt": "We are playing the Arena bot game. Our team is carthage; I am @chen.\n...",
}
JOIN_REFUSALS = {
    400: {"model": models.JoinRefusal, "description": "The name is not valid (`invalid`) or the team does not play (`unknown_team`).",
          "content": {"application/json": {"example": {"ok": False, "code": "invalid", "error": "your name is required", "problems": ["your name is required"]}}}},
    409: {"model": models.JoinRefusal, "description": "Someone with that name already joined (`name_taken`: add an initial), the team "
          "is full (`team_full`, with the teams now) or every team is full (`all_full`).",
          "content": {"application/json": {"example": {"ok": False, "code": "team_full", "error": "carthage is full (5 people); pick another team or anywhere",
                                                       "problems": ["carthage is full (5 people); pick another team or anywhere"], "teams": [JOIN_TEAM_EXAMPLE]}}}},
    429: {"model": models.JoinRefusal, "description": "Too many tries from this address; wait `Retry-After` seconds.",
          "headers": {"Retry-After": {"description": "Seconds to wait.", "schema": {"type": "integer"}}},
          "content": {"application/json": {"example": {"ok": False, "code": "rate_limited", "error": "too many tries; wait 5s", "retry_after": 5}}}},
}

ROUTE_DOCS: Mapping[tuple[str, str], RouteDoc] = {
    # ---- Teams of people
    ("GET", "/api/join"): RouteDoc(
        TEAMS, "The teams, who is on each, and which have room",
        "No key needed. Every playing team in order (Rome, Athens, ...) with the people on it, its size and "
        "whether it is full, its Slack channel and Linear project. `/join` polls this so "
        "full teams grey out live.",
        models.ok(models.JoinStatus, "The teams.", {"team_count": 8, "size_max": 5, "is_all_full": False, "teams": [JOIN_TEAM_EXAMPLE]}),
    ),
    ("GET", "/api/tournaments/{tournament_id}/teams"): RouteDoc(
        TEAMS, "A tournament's teams, who is on each, and their room",
        "No key needed. People join a team **in a tournament** (the same name can join the next one). Each team: "
        "`slug`, `name`, `color`, `members`, `room` (places left), `size_max`, `is_full`, its Slack channel and Linear "
        "project. **404** for an unknown tournament. `GET /api/join` lists the tournaments you can join.",
        models.ok(dict, "The teams.", {"tournament_id": "T20261218-101500", "state": "setup", "is_joinable": True,
                                       "teams": [{**JOIN_TEAM_EXAMPLE, "name": "Carthage", "members": ["Ana", "Bo", "@chen"], "room": 2}]}),
    ),
    ("POST", "/api/tournaments/{tournament_id}/join"): RouteDoc(
        TEAMS, "Join a team in a tournament",
        "Send `{\"name\": \"Ana\", \"team\": \"rome\"}` (or `\"anywhere\"` for the team with the fewest people). "
        "The name must be free in **this** tournament. The answer has your team page `/tournaments/<id>/team/<slug>`, "
        "its Slack channel and Linear project. **404** unknown tournament, **409** `closed` once it has finished.",
        {**models.ok(models.JoinResult, "You joined.", {**JOIN_EXAMPLE, "tournament_id": "T20261218-101500",
                                                         "team_page": "/tournaments/T20261218-101500/team/carthage"}), **JOIN_REFUSALS},
        request_body=_json_body(models.JoinRequest, {"name": "@chen", "team": "anywhere"}, "Your name and a team slug, or `anywhere`."),
    ),
    ("GET", "/api/join/name"): RouteDoc(
        TEAMS, "Check a name before picking a team",
        "Step 1 of `/join`: send `?name=` and learn whether it can join, with the same rules as `POST /api/join` "
        "(at most 24 characters, no email, letters, digits, spaces and . ' - ( ); not already on a team). "
        "Nothing is saved. A taken name comes back with a free example that adds a last initial.",
        models.ok(models.NameCheckReply, "Whether the name can join.",
                  {"ok": False, "code": "name_taken", "name": "Ana", "error": "Someone called Ana is already on Carthage. Add your last initial, like Ana B.",
                   "problems": ["Someone called Ana is already on Carthage. Add your last initial, like Ana B."], "team": "carthage", "suggestion": "Ana B."}),
    ),
    ("POST", "/api/join"): RouteDoc(
        TEAMS, "Join a team",
        "Send your name and a team slug that still has room, or `anywhere` for the team with the fewest people. "
        "The answer has your team's public page `/team/<slug>`, Slack channel, Linear project and the copy-paste "
        "prompt for Claude Code. There is no key or PIN.",
        {**models.ok(models.JoinResult, "You joined.", JOIN_EXAMPLE), **JOIN_REFUSALS},
        request_body=_json_body(models.JoinRequest, {"name": "@chen", "team": "carthage"}, "You and the team you pick."),
    ),
    ("GET", "/api/team"): RouteDoc(
        TEAMS, "A team (`?team=<slug>`): people, Slack, Linear and record",
        "The people on the team, its Slack channel and Linear project, and its record in the tournament's "
        "matches (`kind: live`), overall and per bot version. Only the organiser moves or removes people.",
        documented(models.OwnTeamResponse, "The team.", 400, 429),
        takes_team=True,
    ),
    ("GET", "/api/scrimmages"): RouteDoc(
        TEAMS, "Your latest practice games (practice lane; off in the workshop)",
        "**Off in the workshop's tournament format: the list stays empty.** When an organiser turns the practice "
        "lane on, it plays headless games back to back with every team's **newest** upload. This lists your latest ones (newest first, `limit` 1-50) with your "
        "placement, score, bot version, and **your own** rejected orders and bot errors in each game.",
        documented(models.ScrimmagesResponse, "The team's practice games.", 400, 429),
        takes_team=True,
    ),
    # ---- Team view
    ("GET", "/api/state"): RouteDoc(
        TEAM_VIEW, "A team's live view of the match (or the full map)",
        "With `?team=<slug>`: everything that team may see right now: resources, units, buildings, diplomacy, enemies in sight "
        "(fogged ones show where you **last** saw them, with `fogged: true`), your feed and the scoreboard.\n\n"
        "This is the same data your bot's `view` is built from. Poll it at most a few times a second, or open the "
        "`/ws?team=<slug>` WebSocket for pushes. Without `team` you get the full live map (the `/live` page). "
        "**503** means no match is running yet.",
        {**models.ok(models.TeamStateDoc, "The team's view (the full field list is in the schema).", STATE_EXAMPLE), **error_responses(429, 503)},
        takes_team=True,
    ),
    ("GET", "/api/errors"): RouteDoc(
        TEAM_VIEW, "Why your orders or bot were rejected",
        "A team's (`?team=<slug>`) rejected orders and bot errors in the current match, oldest first; every team's "
        "without `team`. **Check this first** when units do nothing: a bad order is refused alone (with a reason "
        "here); the bot's other orders that tick still run.",
        documented(models.RejectsResponse, "Your rejects.", 429, 503,
                   example={"match": "m-0042", "team": "gaul", "player": 2, "rejects": [{"t": 301.2, "source": "order", "error": "entity 999 is not yours", "team": "gaul", "player": 2}], "errors": []}),
        takes_team=True,
    ),
    ("GET", "/api/rejects"): RouteDoc(
        TEAM_VIEW, "Same as /api/errors",
        "Another name for `GET /api/errors`, kept so older scripts work.",
        documented(models.RejectsResponse, "Rejects.", 429, 503),
        takes_team=True,
    ),
    ("GET", "/api/logs"): RouteDoc(
        TEAM_VIEW, "Your match log: events, feed, rejects, kills",
        "A compact log of the current match as a team (`?team=<slug>`) sees it, for an agent that wants one read instead of the whole state.",
        documented(models.LogsResponse, "The match log.", 429, 503),
        takes_team=True,
    ),
    ("GET", "/api/whoami"): RouteDoc(
        TEAM_VIEW, "Who a request reads as",
        "`team` with `?team=<slug>`, else `spectator` (public). Kept for older scripts.",
        documented(models.WhoAmI, "Who this request is.", 429, example={"role": "team", "slug": "gaul", "name": "Gaul"}),
        takes_team=True,
    ),
    # ---- Bot upload
    ("POST", "/api/submit"): RouteDoc(
        BOT_UPLOAD, "Upload a bot file (organiser only)",
        "**Participants send a prompt instead**: `team`, `name` and `prompt` fields here (no key; same as `POST /api/prompt`). "
        "A Python or zip file needs the organiser's admin key (**403** "
        "otherwise). Send `team` and `name` with the file. The bot is checked (it parses, defines `act(view)`, imports nothing blocked such as `socket` or "
        "`subprocess`, fits the size and file limits) and, if accepted, "
        "becomes the team's newest bot. No lock-in or confirm step: each **match** pins every team's last accepted bot "
        "when it starts, so an upload during a match or a review plays in the **next match** (`queued_for_round`; `note` "
        "says it in words). After that match, every team can read the code.\n\n"
        "```bash\ncurl -H \"Authorization: Bearer $ADMIN_KEY\" -F team=rome -F name=Ada -F bot=@strategy.py https://arena.gameplan-science.com/api/submit\n```\n\n"
        "**200** accepted, **400** no or unknown `team`, **403** not the admin key, **413** too large (1 MB for "
        "`strategy.py`, 2 MB for a zip), **422** stored but rejected (read `errors`: `strategy.py:<line>: ...`), "
        "**429** more than 6 uploads a minute for the team.",
        {
            **models.ok(models.UploadResult, "Accepted.", {"id": "u7", "hash": "3f2a9c…", "status": "accepted", "errors": [], "files": ["strategy.py"], "team": "rome", "uploaded_by": "Ada", "queued_for_round": 3,
                                                             "note": "Submitted by Ada at 12:41. This is your team's bot for round 3 unless someone on your team submits again before it starts."}),
            **error_responses(400, 403, 413, 422, 429),
        },
        request_body=UPLOAD_BODY,
        needs_admin_key=True,
    ),
    ("GET", "/api/bot"): RouteDoc(
        BOT_UPLOAD, "A team's next bot, and its recent uploads",
        "A team's (`?team=<slug>`) newest accepted upload, which plays the next match, who sent it (`current_note`), "
        "and its last uploads (newest first, `limit` 1–50).",
        documented(models.BotResponse, "The team's bot status.", 400, 429),
        takes_team=True,
    ),
    ("GET", "/api/bot/source"): RouteDoc(
        BOT_UPLOAD, "Download a team's newest bot's strategy.py",
        "The source of a team's (`?team=<slug>`) newest accepted bot, as text, once a revealed round played it "
        "(**409** until then: sources are revealed after each match on `/api/rounds/<n>/bots`). **404** before its first accepted upload.",
        {**_text("text/x-python", "strategy.py", "import arena\n\ndef act(view):\n    ..."), **error_responses(400, 404, 409, 429)},
        takes_team=True,
    ),
    ("GET", "/api/submissions"): RouteDoc(
        BOT_UPLOAD, "Every upload, or one team's",
        "Uploads with their check results and who sent them, newest first: one team's with `?team=<slug>`, else every team's.",
        documented(models.SubmissionsResponse, "Uploads.", 429),
        takes_team=True,
    ),
    # ---- Orders
    ("POST", "/api/orders"): RouteDoc(
        ORDERS, "Off: bots play only by upload",
        "Live orders are off for everyone: nothing a person sends can change a running match. **410** always.",
        {200: {"description": "Never sent."}, **error_responses(410)},
    ),
    # ---- Data & SQL
    ("POST", "/api/data/sql"): RouteDoc(
        DATA_SQL, "Run a read-only SQL query",
        "One SQLite `SELECT` over finished games (every table and column is listed below). "
        "3 s limit, 50,000 rows, 30 queries a minute per team (`?team=`) or per address. `format: csv` returns CSV text.",
        documented(models.SqlResult, "Query result.", 400, 429, 503,
                   example={"columns": ["slug", "wins", "score"], "rows": [["gaul", 5, 0.71], ["rome", 4, 0.62]], "row_count": 2, "truncated": False, "elapsed_s": 0.0021}),
    ),
    ("GET", "/api/data/query"): RouteDoc(
        DATA_SQL, "Run a read-only SQL query (GET)",
        "Same as `POST /api/data/sql` with the SQL in `q`, handy from a browser or `curl -G --data-urlencode q=...`.",
        documented(models.SqlResult, "Query result.", 400, 429, 503),
    ),
    ("GET", "/api/data/schema"): RouteDoc(
        DATA_SQL, "List the tables, columns and row counts",
        "The live list of public tables with their columns and row counts. Meanings and units are below and in `docs/DATA.md`.",
        documented(models.SchemaResponse, "Schema.", 429, 503),
    ),
    ("GET", "/api/data/revision"): RouteDoc(
        DATA_SQL, "Has new data landed?",
        "A number that goes up whenever a match ends and the database is rebuilt. Poll this; re-download only when it changes.",
        documented(models.RevisionResponse, "Revision.", 429, 503, example={"revision": 17}),
    ),
    ("GET", "/api/data/export/{name}"): RouteDoc(
        DATA_SQL, "Download the whole database, or a whole table (.csv or .parquet)",
        "`name` is `arena_public.db` (every table in one SQLite file, the revealed `prompts` and `bots` included: "
        "query it locally with `sqlite3` or DuckDB), or `<table>.csv` / `<table>.parquet`, e.g. `prompts.parquet`. "
        "The same files are at the short URLs `/data/<name>` (list: `GET /data/index.json`). Each is built once per "
        "revision; the `ETag` names the revision (send `If-None-Match` for a 304), `HEAD` and byte ranges work, so "
        "DuckDB can read a URL directly: `SELECT * FROM '$ARENA_URL/data/prompts.parquet'`.",
        {
            200: {"description": "The file.", "content": {
                "application/vnd.sqlite3": {"schema": {"type": "string", "format": "binary"}},
                "text/csv": {"schema": {"type": "string"}},
                "application/vnd.apache.parquet": {"schema": {"type": "string", "format": "binary"}}}},
            **error_responses(404, 429, 503),
        },
    ),
    ("GET", "/data/index.json"): RouteDoc(
        DATA_SQL, "List the downloadable data files",
        "Every file of the current revision: `arena_public.db` and each table as `.csv` and `.parquet`, with its short "
        "URL (`/data/<name>`) and size in bytes. Finished, revealed rounds only, so Cloudflare may cache them "
        "(`public, max-age=60, stale-while-revalidate=600`). The same list as a page: `/data/`.",
        documented(models.DataFilesResponse, "The files.", 503,
                   example={"revision": 17, "cache": "public, max-age=60, stale-while-revalidate=600",
                            "files": [{"name": "arena_public.db", "url": "/data/arena_public.db", "bytes": 2867200},
                                      {"name": "prompts.parquet", "url": "/data/prompts.parquet", "bytes": 2301}]}),
    ),
    # ---- History
    ("GET", "/api/history/matches"): RouteDoc(
        HISTORY, "Every ended match",
        "One card per ended match with each team's placement, kills, losses and resources. Live matches never appear.",
        documented(models.MatchesResponse, "Match cards.", 429),
    ),
    ("GET", "/api/history/match/{match_id}"): RouteDoc(
        HISTORY, "One ended match in detail",
        "Results by team, resources by type, army over time, key events and highlights.",
        documented(models.MatchResponse, "The match.", 404, 429),
    ),
    ("GET", "/api/history/team/{slug}"): RouteDoc(
        HISTORY, "One team across every ended match",
        "How a team (`slug`, e.g. `gaul`) did in each match and round.",
        documented(models.TeamHistoryResponse, "The team's history.", 404, 429),
    ),
    ("GET", "/api/history/tournament"): RouteDoc(
        HISTORY, "Tournament totals per team",
        "Every ended match of the tournament, totalled per team, side by side (the `tournament` field).",
        documented(models.TournamentTotalsResponse, "Tournament totals.", 429),
    ),
    ("GET", "/api/history/briefing"): RouteDoc(
        HISTORY, "Your round briefing (for your agent)",
        "A stats-only summary of how your team did in a round (default: the latest), written for an agent to read "
        "before improving the bot. Pick the team with `team=<slug>`.",
        documented(models.BriefingResponse, "Briefing.", 400, 404, 429),
        takes_team=True,
    ),
    ("GET", "/api/tournament"): RouteDoc(
        HISTORY, "Tournament leaderboard and head-to-head",
        "Standings, head-to-head, bot versions and recent games of a tournament (default: the current one). "
        "`empty: true` before any game has finished.",
        documented(models.TournamentResponse, "Tournament.", 429),
    ),
    # ---- Tournament of rounds
    ("GET", "/api/rounds"): RouteDoc(
        TOURNAMENT, "Where the tournament is: stage, round, countdown",
        "`stage` is `match` while a match runs (fog on) and `review` once it ended (everything about it revealed; "
        "`review_left_s` counts down to the next match). One row per round so far, with links to its reveal.",
        models.ok(models.RoundsResponse, "Tournament status and rounds.", {
            "tournament": TOURNAMENT_EXAMPLE, "revealed_through": 2,
            "rounds": [{"round": 1, "is_revealed": True, "match_id": "R1-M1", "ended_at": "2026-12-18T15:12:00Z", "ended_by": "cap", "winner": "rome", "api": "/api/rounds/1", "bots_api": "/api/rounds/1/bots"}],
            "practice_lane": {"enabled": False, "paused": None},
        }) | error_responses(429),
    ),
    ("GET", "/api/rounds/{round_no}"): RouteDoc(
        TOURNAMENT, "Everything about a finished round's match",
        "The omniscient post-match view: every team's stats (placement, points, kills and losses of units and buildings, "
        "resources gathered and spent by type, units trained, buildings built, peak population, elimination time), the "
        "timeline, a map of the armies over time and the fights, every team's rejected orders, and the replay link. "
        "**409** until that round's match has ended.",
        models.ok(models.RoundViewResponse, "The round.") | NOT_REVEALED | error_responses(404, 429),
    ),
    ("GET", "/api/rounds/{round_no}/replay"): RouteDoc(
        TOURNAMENT, "A finished round's match as a replay for the map",
        "What the round page's map plays: `times` (the game second of each frame, every 5 s), `teams`, `types` "
        "(`[kind, classes]`), `units` (one track per stretch a unit was seen: `[team, type, first_frame, x0, z0, dx1, dz1, …]`, "
        "whole metres, each step relative to the one before), `buildings` (`[team, type, first_frame, last_frame, x, z]`), "
        "`scenery` (`{kinds, nodes: [[kind, x, z, gone_frame or -1]]}`), `feed` (kills, wins, diplomacy) and `fights` "
        "(where units fell, per 48 m and 30 s). Gzipped and cached for good once the match ended (send `If-None-Match`). "
        "`?tournament=<id>` reads a round of an earlier tournament. **409** until the match has ended.",
        {200: {"description": "The replay (JSON, gzipped).", "content": {"application/json": {"example": {
            "version": 1, "match": "R4-M1", "round": 4, "size": 1024.0, "times": [0.2, 6.0, 11.0],
            "teams": [{"slot": "rome", "name": "Rome", "color": "#c0392b", "player": 1, "civ": "rome"}],
            "types": [["unit", ["worker"]], ["civic_centre", []]], "units": [[0, 0, 0, 206, 369, 1, -2, 0, 3]],
            "buildings": [[0, 1, 0, 2, 384, 176]], "scenery": {"kinds": ["tree"], "nodes": [[0, 410, 220, -1]]},
            "feed": [{"t": 376.0, "kind": "kill", "team": "rome", "text": "Rome killed 3"}],
            "fights": [{"t": 376.0, "t_last": 386.0, "x": 754, "z": 280, "deaths": 16, "losses": {"gaul": 9, "rome": 7}}]}}}}}
        | NOT_REVEALED | error_responses(404, 429, 503),
    ),
    ("GET", "/api/tournaments/{tournament_id}/rounds/{round_no}/replay"): RouteDoc(
        TOURNAMENT, "A round's replay, addressed by tournament",
        "The same as `GET /api/rounds/<n>/replay?tournament=<id>`: one round of that tournament as a replay for the map. "
        "A round of the running tournament opens when its match ends (**409** before); an earlier tournament's rounds are all open.",
        {200: {"description": "The replay (JSON, gzipped), as `/api/rounds/<n>/replay`."}} | NOT_REVEALED | error_responses(404, 429, 503),
    ),
    ("GET", "/api/rounds/{round_no}/bots"): RouteDoc(
        TOURNAMENT, "The source of every bot that played a finished round",
        "For each nation: the team (name, members), nation and civ, the upload hash, `strategy.py` and any other files. "
        "Only the bots pinned for that round: an upload made later plays the next match. **409** until the match has ended.",
        models.ok(models.RoundBotsResponse, "The bots.", {
            "round": 1, "match_id": "R1-M1", "tournament": TOURNAMENT_EXAMPLE,
            "bots": [{"slot": "rome", "nation": "Rome", "civ": "rome", "color": "#c0392b", "team": {"id": 4, "name": "Rome", "members": ["Ana", "Bo"]},
                      "source": "bot", "sha": "3f2a…", "upload_id": "20261218T150201Z-3f2a…", "strategy_py": "import arena\n...", "general_py": "import arena\n...",
                      "files": [{"path": "strategy.py", "bytes": 2048, "text": "import arena\n...", "note": ""}]}],
        }) | NOT_REVEALED | error_responses(429),
    ),
    ("GET", "/api/tournaments"): RouteDoc(
        TOURNAMENT, "Every tournament, newest first",
        "One entry per tournament: `id`, `name`, `state` (`live` while a match or review runs, `setup` before it starts, "
        "`finished`), `started_at`, `ended_at`, `rounds_played`, `rounds_planned`, `teams`, the `leader` (slug, name, colour) and "
        "the page `href`. `current` is the running tournament's id. Cached for 5 seconds.",
        {200: {"description": "The tournaments.", "content": {"application/json": {"example": {"current": "T20261218-140000", "tournaments": [
            {"id": "T20261218-140000", "name": "Tournament", "state": "live", "started_at": "2026-12-18T14:00:00Z", "ended_at": None,
             "rounds_played": 3, "rounds_planned": 3, "teams": 8, "leader": "persia", "leader_name": "Persia", "leader_color": "#CCBB44",
             "href": "/tournaments/T20261218-140000"}]}}}}},
    ),
    ("GET", "/api/tournaments/{tournament_id}"): RouteDoc(
        TOURNAMENT, "One tournament: leaderboard, charts, rounds and teams",
        "`leaderboard`: ranked by the one rule (`ranking_rule`): rounds won, points, infantry kills, civilian kills, civic centres "
        "destroyed; each row has the team's colour, members and its placement in every round. `charts`: the running total after each "
        "round of `rounds_won`, `infantry_killed`, `civilians_killed` and `civic_centres_destroyed`, per team. `rounds`: each finished "
        "round (winner, `ended_by`, `how`, game length `duration_s`, start and end); while the tournament runs, only rounds whose "
        "match has ended. `teams`: who played, with links to their pages. ETag and Cache-Control: a finished tournament is cached.",
        {200: {"description": "The tournament."}, 404: {"model": models.ErrorResponse, "description": "No such tournament."}},
    ),
    ("GET", "/api/tournaments/{tournament_id}/prompts"): RouteDoc(
        TOURNAMENT, "Every prompt a team sent in a tournament, round by round",
        "`?team=<slug>`. Newest round first; each round has the team's `result` (place, points, kills, link to the round page) "
        "and every `submission`: who sent it (`name`), when (`sent`, UTC), the `text` (null and `hidden` until that round's match "
        "ends), whether it `played` (the one its bot came from), and what the agent made of it (`generation`: status, reason, "
        "sha, build time, cost) with `code_api` once the round is revealed. `played_bot_round`: the round whose prompt made the bot that played "
        "(1 in round 3: the round 1 bot played again; null: the starter bot or an organiser upload).",
        {200: {"description": "The team's prompts.", "content": {"application/json": {"example": {"tournament_id": "T20261218-140000", "team": "rome", "rounds": [
            {"round": 2, "is_revealed": True, "played_source": "bot", "played_bot_round": 2,
             "result": {"placement": 3, "teams": 8, "points": 6, "result": "loss", "ended_by": "cap", "infantry_killed": 21,
                        "civilians_killed": 44, "civic_centres_destroyed": 0, "round_page": "/rounds/2?tournament=T20261218-140000"},
             "submissions": [{"id": "20261218T141500Z-rome-3f2a", "round": 2, "name": "Ana", "sent": "2026-12-18T14:15:00.000+00:00",
                              "text": "Boom to 40 workers, then spearmen.", "hidden": None, "played": True,
                              "generation": {"status": "ready", "reason": None, "sha": "3f2a…", "time": "2026-12-18T14:17:10Z", "seconds": 130.0, "usd": 0.42, "attempts": 1},
                              "code_api": "/api/prompts/code?team=rome&prompt_id=20261218T141500Z-rome-3f2a"}]}]}}}},
         404: {"model": models.ErrorResponse, "description": "No such tournament or team."}},
        takes_team=True,
    ),
    ("GET", "/api/tournaments/{tournament_id}/rounds/{round_no}/bots/{slug}"): RouteDoc(
        TOURNAMENT, "One team's bot code for one finished round",
        "The files of the bot that team played in that round (`strategy.py` first; older rounds may hold `general.py`), each with "
        "its `text` (or a `note` when too big or binary), where it came from (`source`) and who sent it. Never changes once "
        "revealed: `Cache-Control: immutable`, strong ETag. **409** while the match runs; **404** when that tournament's bots of "
        "this round are no longer on the server (they are in git: `tournament/<id>/round-<n>`).",
        {200: {"description": "The bot's files."}, **NOT_REVEALED, 404: {"model": models.ErrorResponse, "description": "No bot kept for that team and round."}},
    ),
    ("GET", "/api/tournaments/{tournament_id}/rounds/{round_no}"): RouteDoc(
        TOURNAMENT, "One finished round of a tournament: stats, prompts and bots",
        "The `match` (winner, how it ended, game length, replay), then every team in placement order: points, the main metrics, "
        "grouped stats (`groups`: kills, losses, army and town, gathered, spent), its `prompt` (text, who sent it, when) and its `bot` "
        "(its files' names and sizes, and `code_api`: the link to its source). A revealed round never changes: `Cache-Control: immutable` and a strong ETag (send "
        "`If-None-Match` for a 304). **409** while the round's match has not ended.",
        {200: {"description": "The round."}, **NOT_REVEALED, 404: {"model": models.ErrorResponse, "description": "No such round in that tournament."}},
    ),
    ("GET", "/api/tournament/standings"): RouteDoc(
        TOURNAMENT, "Tournament standings, per team of people",
        "Cumulative over the tournament's main matches: wins, placements, points, kills and losses (units and buildings), "
        "resources gathered by type and spent, units trained, buildings built, peak population, elimination time, average "
        "score and the bot versions that played. `tournament` picks another tournament id. Also in SQL as `tournament_standings`.",
        documented(models.StandingsResponse, "Standings.", 429),
    ),
    ("GET", "/api/public/tournament"): RouteDoc(
        TOURNAMENT, "Public: stage, countdown, rounds and standings (no key)",
        "No key needed: what the public `/standings` and `/spectate` pages show. The tournament stage and countdown, "
        "one row per round (facts only once its match ended) and the standings ranked by placement points, then wins, "
        "average score and units killed. No people's names, no bot sources, nothing of a match still playing.",
        models.ok(models.RoundsResponse, "The public tournament.", {
            "tournament": TOURNAMENT_EXAMPLE, "revealed_through": 1,
            "rounds": [{"round": 1, "is_revealed": True, "match_id": "R1-M1", "ended_at": "2026-12-18T15:12:00Z", "ended_by": "cap", "winner": "rome", "api": "/api/rounds/1", "bots_api": None}],
            "standings": [{"rank": 1, "name": "Rome", "points": 8, "wins": 1, "matches": 1}],
        }),
    ),
    ("GET", "/api/public/live"): RouteDoc(
        TOURNAMENT, "Public: the live match's clock (no key)",
        "No key needed: for the projector (`/spectate`) while a match plays. Only what every team already sees: "
        "whether a match is live, the round, the game clock, the map's name and the nations playing. No positions, "
        "armies, kills or rival numbers until the match ends (then `GET /api/public/rounds/<n>`).",
        models.ok(dict, "Live facts.", {"is_live": True, "round": 2, "game_time_s": 812.4, "map": "Mainland",
                                        "teams": [{"slug": "rome", "name": "Rome", "color": "#c0392b"}]}),
    ),
    ("GET", "/api/live/series"): RouteDoc(
        TOURNAMENT, "Public: population, army and resources gathered over the match on the map (no key)",
        "No key needed: for the map's tooltips. Per team, rows of `[t, pop, army, gathered]` (game seconds; at most "
        "90, evenly spaced) and `out_at`, the game time it lost its last unit (null while it has any). The match on "
        "the main lane: the one running, else the last one. With `?team=<slug>` during a match, only that team.",
        models.ok(dict, "Series.", {"match_id": "R2-M1", "is_live": True, "columns": ["t", "pop", "army", "gathered"],
                                    "teams": {"rome": {"points": [[60.0, 12, 3, 850], [120.0, 19, 6, 2210]], "out_at": None}}}),
        takes_team=True,
    ),
    ("GET", "/api/public/rounds/{round_no}"): RouteDoc(
        TOURNAMENT, "Public: a finished round's full view (no key)",
        "No key needed: the same omniscient post-match view as `GET /api/rounds/<n>`, without people's names. "
        "**409** until that round's match has ended.",
        models.ok(models.RoundViewResponse, "The round.") | NOT_REVEALED | error_responses(404),
    ),
    ("GET", "/api/replays"): RouteDoc(
        HISTORY, "List replays of ended matches",
        "Replays you can download and open in 0 A.D. (same engine version, see `engine`).",
        documented(models.ReplaysResponse, "Replays.", 429),
    ),
    ("GET", "/api/replays/{name}"): RouteDoc(
        HISTORY, "Download a replay (.zip)",
        "`name` is `<match_id>.zip`. Unzip into your 0 A.D. replays folder. **409** while the match is still running.",
        {200: {"description": "Replay zip.", "content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}}}, **error_responses(404, 409, 413, 429)},
    ),
    # ---- Game data
    ("GET", "/api/game/catalog"): RouteDoc(
        GAME_DATA, "What each civ trains and builds",
        "Every civ code (`rome`, `athen`, `spart`, `gaul`, `cart`, `pers`, `maur`, `brit`, ...), each unit kind "
        "(`worker`, `spearman`, `cavalry`, ...) and building kind (`house`, `barracks`, ...) with the 0.28.0 template "
        "it means for that civ, the kinds a civ cannot train (`untrainable`) and what each building trains and from "
        "which phase (`trainers`). Fixed for the workshop: cache it.",
        models.ok(dict, "The catalog.", {"source": "R28 0.28.0 public.zip", "civs": ["athen", "brit", "cart"],
                                         "units": {"spearman": {"rome": "units/rome/infantry_spearman_b"}},
                                         "structures": {"barracks": {"rome": "structures/rome/barracks"}},
                                         "untrainable": {"spearman": ["iber", "rome"]}, "trainers": {}}),
    ),
    ("GET", "/api/game/stats"): RouteDoc(
        GAME_DATA, "Costs, health, attack and speed of every unit and building",
        "Base numbers (rank b, before technologies) from the 0.28.0 templates, by kind then civ. Narrow it with "
        "`?civ=` (a civ code like `athen`, or a team slug like `athens`) and `?kind=` (`spearman`, `house`, ...). "
        "Fields: `cost` (food, wood, stone, metal), `population`, `build_time_s`, `health`, `armour` (resistance "
        "levels: each takes about 10% off that damage type), `attack` (`melee`/`ranged`: `damage`, `range_m`, "
        "`repeat_s`), `speed_m_s`, `vision_m`, `gather_per_s` (e.g. `food.fruit`), `population_bonus` (houses, "
        "civic centres) and `garrison`. **400** on an unknown civ or kind, with the valid ones.",
        models.ok(dict, "Stats.", {"source": "R28 0.28.0 public.zip", "units": {"spearman": {"rome": {
            "template": "units/rome/infantry_spearman_b", "cost": {"food": 50, "wood": 50}, "population": 1, "build_time_s": 10,
            "health": 100, "armour": {"hack": 5, "pierce": 5, "crush": 15}, "speed_m_s": 9.5,
            "attack": {"melee": {"damage": {"hack": 4.5, "pierce": 4}, "range_m": 4, "repeat_s": 1.0}}}}}, "structures": {}}),
    ),
    # ---- Public
    ("GET", "/api/health"): RouteDoc(
        PUBLIC, "Is the server up?",
        "No key needed. `has_snap` is true once a match is running.",
        models.ok(models.HealthResponse, "Health.", {"ok": True, "has_snap": True, "viewers": 9, "match": "m-0042", "status": "running", "t": 312.5, "map": "Mainland", "mapSize": 320}),
    ),
    ("GET", "/bot/AGENTS.md"): RouteDoc(
        PUBLIC, "The rules for your coding agent",
        "Markdown your agent should read first: the bot contract, the orders, limits and gotchas.",
        {**_text("text/markdown", "AGENTS.md", "# Agent rules: legal Arena bots\n..."), **error_responses(429)},
    ),
    ("GET", "/api/setup.md"): RouteDoc(
        PUBLIC, "Get a laptop ready: the /setup steps as Markdown",
        "No key needed. The same steps as the page `/setup`, in slide 1's order: Slack, Linear, GitHub, Claude Code, "
        "herdr, the repo, then your name (the site puts you on a team: `POST /api/tournaments/<id>/join` with "
        '`"team": "anywhere"`), a first message in your team\'s Slack channel, and the setup prompt to paste '
        "into Claude Code. Commands for Mac, Linux and Windows.",
        {**_text("text/markdown", "setup.md", "# Arena setup: 7 steps\n..."), **error_responses(429)},
    ),
    ("GET", "/api/room"): RouteDoc(
        PUBLIC, "Where each team sits in the room",
        "No key needed. The room map of the current tournament (or `?tournament=<id>`): table zones on a grid seen "
        "from the audience, row 1 at the front by the screen, each with its team's name and colour, and no people's names. Your team's table: the "
        "zone whose `team` is your slug (`label` says it: `back left`).",
        models.documented(models.RoomResponse, "The room map.", 404, 429, example={
            "tournament_id": "T20261218-0900", "layout": "2x4", "layout_title": "2 rows of 4", "rows": 2, "columns": 4,
            "zones": [{"index": 0, "label": "front left", "row": 1, "column": 1, "row_span": 1, "column_span": 1,
                       "team": "rome", "name": "Rome", "color": "#8B1A1A"}],
            "layouts": [{"key": "2x4", "title": "2 rows of 4"}]}),
    ),
    ("GET", "/bot/starter/strategy.py"): RouteDoc(
        PUBLIC, "A starter bot that works",
        "Copy this, upload it unchanged to check your setup, then improve it.",
        {**_text("text/x-python", "strategy.py", "import arena\n..."), **error_responses(429)},
    ),
    ("GET", "/bot/submit.py"): RouteDoc(
        PUBLIC, "The upload helper script",
        "Organiser tool: `TEAM=rome NAME=Ada ARENA_ADMIN_KEY=... python3 submit.py strategy.py` uploads a file and prints the result.",
        {**_text("text/x-python", "submit.py", "#!/usr/bin/env python3\n..."), **error_responses(429)},
    ),
}

ROUTE_DOCS = {**ROUTE_DOCS, **prompt_route_docs(RouteDoc, _json_body, _text, NOT_REVEALED)}

# Key parameters that the security schemes already cover (shown by Authorize instead).
KEY_PARAMETERS = frozenset({("header", "x-team-key"), ("header", "authorization")})

WEBSOCKET_NOTE = (
    "\n\n**Live pushes.** `wss://<host>/ws?team=<slug>` streams the same JSON as `GET /api/state?team=<slug>` "
    "whenever it changes; without `team`, the full live map."
)
TEAM_PARAMETER = {
    "name": "team", "in": "query", "required": False, "schema": {"type": "string"},
    "description": "Team slug (`rome`, `athens`, `sparta`, `gaul`, `carthage`, `persia`, `maurya`, `britain`).", "example": "gaul",
}


# ---- building the schema ---------------------------------------------------------


def documented_models() -> tuple[type[BaseModel], ...]:
    return (
        models.JoinRequest, models.JoinResult, models.JoinRefusal, models.JoinStatus, models.OwnTeamResponse,
        models.JoinTeam, models.JoinPerson, models.ScrimmagesResponse,
        models.ErrorResponse, models.RateLimitedResponse, models.RejectedUpload, models.TeamStateDoc,
        models.RejectsResponse, models.LogsResponse, models.WhoAmI, models.UploadResult, models.SubmissionsResponse,
        models.BotResponse, models.OrdersRequest, models.OrdersAccepted, models.OrdersRejected, models.SqlResult,
        models.SchemaResponse, models.RevisionResponse, models.DataFile, models.DataFilesResponse, models.MatchesResponse, models.MatchResponse,
        models.TeamHistoryResponse, models.TournamentTotalsResponse, models.BriefingResponse, models.TournamentResponse,
        models.ReplaysResponse, models.HealthResponse,
    )


def model_schemas(model_types: tuple[type[BaseModel], ...]) -> dict[str, Any]:
    _, top = models_json_schema([(model, "serialization") for model in model_types], ref_template="#/components/schemas/{model}")
    return dict(top.get("$defs", {}))


def _response_entry(entry: Mapping[str, Any]) -> dict[str, Any]:
    """A `responses` entry with `model` turned into a `$ref` to components.schemas."""
    out = {name: value for name, value in entry.items() if name != "model"}
    model = entry.get("model")
    if model is not None:
        content = dict(out.get("content") or {})
        json_content = dict(content.get("application/json") or {})
        json_content["schema"] = {"$ref": f"#/components/schemas/{model.__name__}"}
        content["application/json"] = json_content
        out["content"] = content
    return out


def documented_operation(operation: Mapping[str, Any], route_doc: RouteDoc) -> dict[str, Any]:
    """One OpenAPI operation with the route doc folded in."""
    out = dict(operation)
    out["tags"] = [route_doc.tag]
    out["summary"] = route_doc.summary
    out["description"] = route_doc.description
    parameters = []
    for parameter in operation.get("parameters", []):
        if (parameter.get("in"), str(parameter.get("name", "")).lower()) in KEY_PARAMETERS:
            continue
        if parameter.get("in") == "query" and parameter.get("name") in ("key", "team"):
            continue
        parameters.append(parameter)
    if route_doc.takes_team:
        parameters.insert(0, TEAM_PARAMETER)
    if parameters:
        out["parameters"] = parameters
    else:
        out.pop("parameters", None)
    if route_doc.request_body is not None:
        out["requestBody"] = dict(route_doc.request_body)
    if route_doc.responses:
        written = {str(status): _response_entry(entry) for status, entry in route_doc.responses.items()}
        out["responses"] = dict(sorted({**(operation.get("responses") or {}), **written}.items()))
    out["security"] = ADMIN_SECURITY if route_doc.needs_admin_key else []
    return out


@dataclass(frozen=True)
class DataDocs:
    """Generated from the real public database schema (web.data_docs)."""

    tag_description: str
    reference: str


# Data endpoints whose description carries the full table/column reference.
DATA_REFERENCE_ROUTES = frozenset({("POST", "/api/data/sql"), ("GET", "/api/data/schema")})


def with_route_docs(spec: Mapping[str, Any], route_docs: Mapping[tuple[str, str], RouteDoc], data_docs: DataDocs) -> dict[str, Any]:
    """The generated schema minus hidden paths, plus tags, summaries, models and security. Pure."""
    paths: dict[str, Any] = {}
    for path, operations in (spec.get("paths") or {}).items():
        if is_hidden_path(path):
            continue
        documented_path: dict[str, Any] = {}
        for method, operation in operations.items():
            route_key = (method.upper(), path)
            if route_key not in route_docs:
                documented_path[method] = operation
                continue
            documented_path[method] = documented_operation(operation, route_docs[route_key])
            if route_key in DATA_REFERENCE_ROUTES:
                documented_path[method]["description"] += data_docs.reference
        paths[path] = documented_path
    components = dict(spec.get("components") or {})
    components["schemas"] = {**(components.get("schemas") or {}), **model_schemas(documented_models())}
    components["securitySchemes"] = security_schemes()
    tag_descriptions = {**models.TAG_DESCRIPTIONS, DATA_SQL: data_docs.tag_description}
    return {
        **spec,
        "paths": paths,
        "components": components,
        "tags": [{"name": tag, "description": tag_descriptions[tag]} for tag in models.PUBLIC_TAGS],
    }


@lru_cache(maxsize=1)
def generated_data_docs() -> DataDocs:
    """Built once per process from a real (empty) public database."""
    from web import data_docs

    schema = data_docs.current_schema()
    return DataDocs(data_docs.render_openapi_tag(schema), data_docs.render_openapi_reference(schema))


def openapi_builder(app: FastAPI, data_docs: Callable[[], DataDocs] = generated_data_docs) -> Callable[[], dict[str, Any]]:
    def build_openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            spec = get_openapi(
                title=app.title,
                version=app.version,
                description=models.API_DESCRIPTION + WEBSOCKET_NOTE,
                routes=app.routes,
            )
            app.openapi_schema = with_route_docs(spec, ROUTE_DOCS, data_docs())
        return app.openapi_schema

    return build_openapi


# A plain top bar on the Swagger and ReDoc pages: back to the site, 44 px tap targets, and a phone-width
# viewport. DOCS_PHONE_CSS stacks Swagger's section headers on a phone (the title, a 180 px column of
# description and the chevron sat side by side) and keeps the page from scrolling sideways.
# FLOW-2: the site's one top bar (web/static/js/nav.js renders the same markup on every other page; keep the
# two in step), styled by the same nav.css. "Docs for agents" is marked as the page you are on.
NAV_CSS = '<link rel="stylesheet" href="/static/css/nav.css?v=fl4">'
DOCS_BAR_LINKS = (("/tournaments", "Tournaments", False), ("/setup", "Setup", False), ("/docs", "Docs for agents", True), ("/report?from=%2Fdocs", "Report a bug", False))
DOCS_TOP_BAR = (
    '<nav id="site-nav" class="site-nav docs-bar" aria-label="Site"><div class="nav-row">'
    '<a class="nav-brand" href="/tournaments">0 A.D. Arena</a><div class="nav-main">'
    + "".join(f'<a class="nav-item{" on" if on else ""}" href="{href}"{" aria-current=\"page\"" if on else ""}>{label}</a>'
              for href, label, on in DOCS_BAR_LINKS)
    + "</div></div></nav>"
)
DOCS_PHONE_CSS = """<style>
html, body { overflow-x: hidden; }
body { margin: 0; }
.swagger-ui .wrapper { padding: 0 12px; box-sizing: border-box; }
.swagger-ui .info { margin: 24px 0; }
.swagger-ui .markdown code, .swagger-ui .renderedMarkdown code { word-break: break-word; }
.swagger-ui .info, .swagger-ui .renderedMarkdown, .swagger-ui .info small { overflow-wrap: anywhere; max-width: 100%; }
.swagger-ui pre, .swagger-ui .highlight-code { max-width: 100%; overflow-x: auto; }
@media (max-width: 640px) {
  .swagger-ui .opblock-tag { flex-wrap: wrap; padding: 10px 0; }
  .swagger-ui .opblock-tag > a.nostyle { flex: 1 1 auto; font-size: 22px; }
  .swagger-ui .opblock-tag small { flex: 1 1 100%; order: 3; padding: 6px 0 0; font-size: 14px; line-height: 1.45; }
  .swagger-ui .opblock-tag .expand-operation { margin-left: auto; }
  .swagger-ui .opblock .opblock-summary { flex-wrap: wrap; }
  .swagger-ui .opblock .opblock-summary-method { min-width: 64px; }
  .swagger-ui .scheme-container { padding: 12px 0; }
  .swagger-ui table { display: block; overflow-x: auto; }
}
</style>"""
VIEWPORT = '<meta name="viewport" content="width=device-width, initial-scale=1">'


def with_top_bar(html: str) -> str:
    """Pure: the docs page with the viewport meta in <head> and the site's top bar first in <body>."""
    html = html.replace("<head>", "<head>\n" + VIEWPORT, 1)
    html = html.replace("</head>", NAV_CSS + "\n" + DOCS_PHONE_CSS + "\n</head>", 1)
    return html.replace("<body>", "<body>\n" + DOCS_TOP_BAR, 1)


def docs_page(page: HTMLResponse) -> HTMLResponse:
    return HTMLResponse(with_top_bar(page.body.decode()), headers={"content-security-policy": DOCS_CSP})


def docs_router() -> APIRouter:
    router = APIRouter()

    @router.get(DOCS_PATH, include_in_schema=False)
    async def swagger_ui() -> HTMLResponse:
        page = get_swagger_ui_html(
            openapi_url=OPENAPI_PATH,
            title="Docs for agents · Arena",
            swagger_js_url=SWAGGER_JS_URL,
            swagger_css_url=SWAGGER_CSS_URL,
            swagger_favicon_url="/favicon.ico",
            swagger_ui_parameters=SWAGGER_PARAMETERS,
        )
        return docs_page(page)

    @router.get(REDOC_PATH, include_in_schema=False)
    async def redoc() -> HTMLResponse:
        page = get_redoc_html(openapi_url=OPENAPI_PATH, title="Docs for agents · Arena", redoc_js_url=REDOC_JS_URL, redoc_favicon_url="/favicon.ico", with_google_fonts=False)
        return docs_page(page)

    return router


def install_api_docs(app: FastAPI) -> None:
    """Serve /docs and /redoc, hide admin/spectator routes, and document the rest."""
    app.include_router(docs_router())
    app.openapi = openapi_builder(app)  # type: ignore[method-assign]
