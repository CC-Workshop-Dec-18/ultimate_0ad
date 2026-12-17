"""Pydantic edge models for the API docs (`/docs`, `/redoc`, `/openapi.json`).

The core stays frozen dataclasses and plain dicts; these models only *describe* what
the routes already return. Routes attach them with `responses=` (documentation), not
`response_model=` (which would filter or re-validate the output), so documenting a
route can never change what it sends.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from web.models import Building, FeedItem, Me, ScoreboardRow, Unit, VisibleEnemy

# ---- tags -------------------------------------------------------------------

TEAM_VIEW = "Team view"
BOT_UPLOAD = "Bot upload"
ORDERS = "Orders"
DATA_SQL = "Data & SQL"
HISTORY = "History"
PUBLIC = "Public"

PUBLIC_TAGS: tuple[str, ...] = (TEAM_VIEW, BOT_UPLOAD, ORDERS, DATA_SQL, HISTORY, PUBLIC)

TAG_DESCRIPTIONS: dict[str, str] = {
    TEAM_VIEW: (
        "What your team can see **right now** in the live match: your units and buildings, "
        "enemies you can see (fog applied on the server), your feed and your rejected orders. "
        "You only ever get your own team's view."
    ),
    BOT_UPLOAD: (
        "Upload `general.py` (or a .zip) and check which version is live. While a round is "
        "running, bots are pinned and uploads answer **423**; they reopen with the next round."
    ),
    ORDERS: (
        "Optional HTTP sidecar: send orders yourself instead of (or as well as) your uploaded bot. "
        "Most teams only need **Bot upload**. Off unless the organiser turns it on (then 503)."
    ),
    DATA_SQL: "",  # filled from the real schema by web.data_docs at app start
    HISTORY: (
        "Finished matches: results, per-team history, your round briefing, the tournament "
        "leaderboard and replay downloads. Every team sees every *ended* match; never a live one."
    ),
    PUBLIC: "No key needed: health check, the participant rules, the starter bot and the upload tool.",
}

API_DESCRIPTION = """\
The Arena API for the Claude Code 0 A.D. workshop. Your team's agent can use every route here.

**Your key.** Your team card has a key like `ccworkshop_gaul`. Send it as a header:

```
X-Team-Key: ccworkshop_gaul
```

(`Authorization: Bearer ccworkshop_gaul` works too.) Click **Authorize** above, paste the key
into *TeamKey*, and **Try it out** sends it for you. A missing or wrong key gets **403**.

**Start here:** `GET /bot/AGENTS.md` (the rules for your agent), `GET /bot/starter/general.py`
(a bot that works), `POST /api/submit` (upload it), `GET /api/state` (watch it play).

**Limits.** Each key has a request budget per route group (for example 5 per second, burst 20,
on `/api/state`). Over budget you get **429** with a `Retry-After` header in seconds: wait
that long and try again. Uploads: 6 per minute per team.
"""

# ---- shared bodies ------------------------------------------------------------


class ErrorResponse(BaseModel):
    error: str = Field(description="What went wrong, in plain words.")


class RateLimitedResponse(BaseModel):
    error: str = Field(description="`rate limit: try again in <n>s`.")
    retry_after: int = Field(description="Seconds to wait (same as the `Retry-After` header).")


class RejectedUpload(BaseModel):
    id: str | None = Field(None, description="Always null when the upload was refused before it was stored.")
    hash: str | None = Field(None, description="Always null here.")
    status: Literal["rejected"] = Field("rejected", description="The upload was not accepted.")
    errors: list[str] = Field(description="Why, in plain words.")


_ERRORS: dict[int, tuple[str, type[BaseModel], dict[str, Any]]] = {
    400: ("Bad request: the body or a parameter is malformed.", ErrorResponse, {"error": 'body must be JSON: {"orders": [...]}'}),
    403: ("Missing or unknown key, or a key without the right role.", ErrorResponse, {"error": "unknown key"}),
    404: ("Nothing there (no such match, table, or no accepted bot yet).", ErrorResponse, {"error": "no accepted bot yet"}),
    409: ("Conflict with the match state (your team is not in this match).", ErrorResponse, {"error": "team gaul is not in the current match"}),
    413: ("Request body too large.", ErrorResponse, {"error": "request body too large (cap 65536 bytes)"}),
    422: ("The upload was stored but did not pass the checks.", RejectedUpload, {"id": "u7", "hash": "3f2a…", "status": "rejected", "errors": ["general.py: no act(view) function"]}),
    423: ("A round is live: bots are pinned and uploads are closed.", RejectedUpload, {"id": None, "hash": None, "status": "rejected", "errors": ["round 2 is live and bots are pinned; uploads reopen when the admin opens the next round"]}),
    429: ("Too many requests for this key. Wait `Retry-After` seconds.", RateLimitedResponse, {"error": "rate limit: try again in 2s", "retry_after": 2}),
    503: ("Not ready yet (no match running, or no data until a game ends).", ErrorResponse, {"error": "no snapshot yet"}),
}


def error_responses(*statuses: int) -> dict[int | str, dict[str, Any]]:
    """`responses=` entries with a model and an example for each listed status."""
    out: dict[int | str, dict[str, Any]] = {}
    for status in statuses:
        description, model, example = _ERRORS[status]
        entry: dict[str, Any] = {"model": model, "description": description, "content": {"application/json": {"example": example}}}
        if status == 429:
            entry["headers"] = {"Retry-After": {"description": "Seconds to wait.", "schema": {"type": "integer"}}}
        out[status] = entry
    return out


def ok(model: type[BaseModel], description: str, example: Any = None) -> dict[int | str, dict[str, Any]]:
    entry: dict[str, Any] = {"model": model, "description": description}
    if example is not None:
        entry["content"] = {"application/json": {"example": example}}
    return {200: entry}


def documented(model: type[BaseModel], description: str, *error_statuses: int, example: Any = None) -> dict[int | str, dict[str, Any]]:
    return {**ok(model, description, example), **error_responses(*error_statuses)}


# ---- team view ----------------------------------------------------------------


class TeamStateDoc(BaseModel):
    """`GET /api/state` for a team key (the main fields; more may be added)."""

    model_config = {"extra": "allow"}
    type: Literal["snap"] = Field(description="Always `snap`.")
    role: Literal["team"] = Field(description="Always `team` for a team key.")
    match: str = Field(description="Match id.")
    t: float = Field(description="Game time.", json_schema_extra={"unit": "game seconds"})
    step: int = Field(description="Simulation step (one per turn).")
    me: Me = Field(description="Your player: id, civ, resources, population and phase.")
    diplomacy: dict[str, str] = Field(description="Player id → `ally`, `neutral` or `enemy`.")
    units: list[Unit] = Field(description="Your units (`x`, `z` in game metres, `hp` 0..1).")
    buildings: list[Building] = Field(description="Your buildings.")
    visible_enemies: list[VisibleEnemy] = Field(description="Enemies you can see; `fogged: true` means last seen at `last_seen_t`.")
    stats: dict[str, float | int] = Field(description="Your running counters (kills, losses, gathered ...).")
    feed: list[FeedItem] = Field(description="Your feed lines, newest last.")
    scoreboard: list[ScoreboardRow] = Field(description="Every team; rivals' numbers are hidden (`hidden: true`) under fog.")
    status: str = Field(description="`running`, `paused` or `ended`.")


class RejectRow(BaseModel):
    t: float = Field(description="Game time of the reject.", json_schema_extra={"unit": "game seconds"})
    source: Literal["bot", "order"] = Field(description="`bot`: your uploaded code failed. `order`: one order was refused.")
    error: str = Field(description="Why, in plain words. Fix this first.")
    team: str | None = Field(None, description="Your team slug.")
    player: int | None = Field(None, description="Your player id in this match.")


class RejectsResponse(BaseModel):
    match: str | None = Field(None, description="Match id.")
    team: str | None = Field(None, description="Your team slug.")
    player: int | None = Field(None, description="Your player id.")
    rejects: list[RejectRow] = Field(description="Your rejected orders and bot errors, newest last.")
    errors: list[RejectRow] = Field(description="Same list as `rejects` (older name, kept for compatibility).")


class LogsResponse(BaseModel):
    match: str | None = Field(None, description="Match id.")
    t: float | None = Field(None, description="Game time.", json_schema_extra={"unit": "game seconds"})
    status: str | None = Field(None, description="`running`, `paused` or `ended`.")
    map: str | None = Field(None, description="Map name.")
    events: list[dict[str, Any]] = Field(description="Key match events you may see.")
    feed: list[dict[str, Any]] = Field(description="Your feed lines.")
    errors: list[dict[str, Any]] = Field(description="Your rejects (see `/api/errors`).")
    kills: list[dict[str, Any]] = Field(description="Kill lines you may see.")
    standings: list[dict[str, Any]] = Field(description="Standings, if the view has them (spectator).")


class WhoAmI(BaseModel):
    role: Literal["team", "spectator", "admin"] = Field(description="What this key is.")
    slug: str = Field(description="Your team slug (empty for spectator/admin).")
    name: str = Field(description="Display name.")


# ---- bot upload -----------------------------------------------------------------


class UploadResult(BaseModel):
    id: str | None = Field(description="Upload id (`u1`, `u2`, ...).")
    hash: str | None = Field(description="Content hash of the stored bot.")
    status: Literal["accepted", "rejected"] = Field(description="`accepted`: it passed the checks and is your newest bot.")
    errors: list[str] = Field(description="Why it was rejected (empty when accepted).")
    files: list[str] = Field(description="Files stored for this upload.")


class SubmissionRow(BaseModel):
    id: str = Field(description="Upload id.")
    team: str = Field(description="Team slug.")
    time: float = Field(description="Upload time.", json_schema_extra={"unit": "unix seconds"})
    hash: str = Field(description="Content hash (empty if refused before storing).")
    size: int = Field(description="Upload size.", json_schema_extra={"unit": "bytes"})
    files: list[str] = Field(description="Files in the upload.")
    status: str = Field(description="`accepted` or `rejected`.")
    errors: list[str] = Field(description="Why it was rejected.")
    entry: str = Field(description="Entry file the runner loads (`general.py`).")


class SubmissionsResponse(BaseModel):
    scope: Literal["own", "all"] = Field(description="`own` for a team key: you only see your own uploads.")
    submissions: list[SubmissionRow] = Field(description="Newest first.")


class BotVersion(BaseModel):
    id: str = Field(description="Upload id of the live bot.")
    hash: str = Field(description="Its content hash.")
    time: float = Field(description="When it was uploaded.", json_schema_extra={"unit": "unix seconds"})
    files: list[str] = Field(description="Its files.")
    entry: str = Field(description="Entry file (`general.py`).")


class BotHistoryRow(BaseModel):
    id: str = Field(description="Upload id.")
    hash: str | None = Field(description="Content hash (null if refused before storing).")
    status: str = Field(description="`accepted` or `rejected`.")
    errors: list[str] = Field(description="Why it was rejected.")
    time: float = Field(description="Upload time.", json_schema_extra={"unit": "unix seconds"})


class BotResponse(BaseModel):
    team: str = Field(description="Your team slug.")
    uploads_open: bool = Field(description="False while a round is live (bots pinned).")
    round: int = Field(description="Current round number.")
    current: BotVersion | None = Field(description="Your live bot: the newest accepted upload. Null before your first accepted upload.")
    history: list[BotHistoryRow] = Field(description="Recent uploads, newest first.")


# ---- orders -----------------------------------------------------------------------


class OrdersRequest(BaseModel):
    orders: list[dict[str, Any]] = Field(
        description="Up to 50 orders. Each has a `type` (walk, attack-walk, attack, gather, train, construct, stance, "
        "formation, diplomacy, tribute, stop, garrison, ungarrison) and up to 200 of **your own** entity ids.",
        examples=[[{"type": "attack-walk", "entities": [4211, 4212], "x": 400, "z": 380, "queued": False}]],
    )
    note: str | None = Field(None, description="Optional note for your own logs (max 200 characters).")


class OrdersAccepted(BaseModel):
    accepted: int = Field(description="Orders the runner queued.")
    player: int = Field(description="Your player id in this match.")
    team: str = Field(description="Your team slug.")


class OrdersRejected(BaseModel):
    error: str = Field(description="The first problem.")
    problems: list[str] = Field(default_factory=list, description="Every problem found (up to 20). Nothing was sent.")
    accepted: int = Field(0, description="Always 0: a batch is all or nothing.")


# ---- data & SQL ---------------------------------------------------------------------


class SqlResult(BaseModel):
    columns: list[str] = Field(description="Column names, in order.")
    rows: list[list[Any]] = Field(description="Rows, each a list in column order.")
    row_count: int = Field(description="Number of rows returned.")
    truncated: bool = Field(description="True if the 50,000-row limit cut the result.")
    elapsed_s: float = Field(description="Query time.", json_schema_extra={"unit": "seconds"})


class SchemaTable(BaseModel):
    name: str = Field(description="Table name.")
    columns: list[str] = Field(description="Column names.")
    rows: int = Field(description="Row count right now.")


class SchemaResponse(BaseModel):
    revision: int = Field(description="Bumps whenever new results land.")
    built_at: str | None = Field(description="When this copy was built (ISO 8601 UTC).")
    tables: list[SchemaTable] = Field(description="Every public table.")


class RevisionResponse(BaseModel):
    revision: int = Field(description="Poll this; download again only when it changes.")


# ---- history ---------------------------------------------------------------------------


class HistoryEnvelope(BaseModel):
    revealed: bool = Field(description="True once the organiser reveals bot hashes (end of the workshop).")
    viewer: str = Field(description="Your role.")
    me: str = Field(description="Your team slug (empty for spectator/admin).")


class MatchesResponse(HistoryEnvelope):
    matches: list[dict[str, Any]] = Field(description="Ended matches, each with standings (placement, kills, losses, gathered, pop/army peaks).")


class MatchResponse(HistoryEnvelope):
    match: dict[str, Any] = Field(description="One ended match: results by team, resources by type, army over time, key events.")
    highlights: list[dict[str, Any]] = Field(description="Notable moments.")


class TeamHistoryResponse(HistoryEnvelope):
    team: dict[str, Any] = Field(description="One team across every ended match and round.")


class SeasonResponse(HistoryEnvelope):
    season: dict[str, Any] = Field(description="All ended matches aggregated per team.")


class BriefingResponse(BaseModel):
    model_config = {"extra": "allow"}
    team: str = Field(description="Your team slug.")
    round: int = Field(description="The round this briefing covers.")


class TournamentResponse(BaseModel):
    model_config = {"extra": "allow"}
    empty: bool = Field(description="True before any game has finished.")
    viewer: str = Field(description="Your role.")
    me: str = Field(description="Your team slug.")
    leaderboard: list[dict[str, Any]] = Field(description="Rows of the `leaderboard` table.")
    head_to_head: list[dict[str, Any]] = Field(description="Rows of the `head_to_head` table.")


class ReplayRow(BaseModel):
    match: str = Field(description="Match id.")
    engine: str = Field(description="0 A.D. version that recorded it (open it in the same version).")
    zip: str = Field(description="Download path.")


class ReplaysResponse(BaseModel):
    replays: list[ReplayRow] = Field(description="Replays of ended matches.")


# ---- public -------------------------------------------------------------------------------


class HealthResponse(BaseModel):
    ok: bool = Field(description="Always true if the server answers.")
    has_snap: bool = Field(description="True once a match is running.")
    viewers: int = Field(description="Open live views.")
    match: str | None = Field(description="Match id.")
    status: str | None = Field(description="`running`, `paused` or `ended`.")
    t: float = Field(description="Game time.", json_schema_extra={"unit": "game seconds"})
    map: str = Field(description="Map name.")
    mapSize: float | None = Field(description="Map width.", json_schema_extra={"unit": "game metres"})
