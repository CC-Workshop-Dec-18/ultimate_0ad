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

TEAMS = "Teams"
TEAM_VIEW = "Team view"
BOT_UPLOAD = "Bot upload"
ORDERS = "Orders"
DATA_SQL = "Data & SQL"
HISTORY = "History"
TOURNAMENT = "Tournament"
PUBLIC = "Public"
GAME_DATA = "Game data"

PUBLIC_TAGS: tuple[str, ...] = (GAME_DATA, TEAMS, TEAM_VIEW, BOT_UPLOAD, TOURNAMENT, ORDERS, DATA_SQL, HISTORY, PUBLIC)

TAG_DESCRIPTIONS: dict[str, str] = {
    GAME_DATA: (
        "The game's numbers, straight from the 0.28.0 templates: no summaries to go stale. "
        "`GET /api/game/catalog`: every civ, the unit and building kinds it has, and what each building trains "
        "from which phase. `GET /api/game/stats?civ=rome&kind=spearman`: cost, population, build time, health, "
        "armour, attack, speed, vision and gather rates per kind and civ. The map and start positions of a "
        "played round: `GET /api/public/rounds/{round_no}`. Have your agent read this page and take it from there."
    ),
    TEAMS: (
        "The teams are **nations** (Rome, Athens, Sparta, ...): the organiser sets how many play. Each person "
        "joins on `/join` with their name and picks a team that still has room (or lets the game put them on "
        "the smallest one). There are no team keys or PINs: a team is just its slug (`rome`), with its public "
        "page `/team/<slug>`, its Slack channel `#team-<slug>` and its Linear project. Stats count per team (stable "
        "`team_id`). Add `?team=<slug>` to read a team; after each match, `GET /api/rounds/<n>` and `/api/rounds/<n>/bots` reveal every team's stats and code."
    ),
    TEAM_VIEW: (
        "What your team can see **right now** in the live match: your units and buildings, "
        "enemies you can see (fog applied on the server), your feed and your rejected orders. "
        "Add `?team=<slug>` (e.g. `?team=gaul`) for that team's fogged view; without it you get the public full "
        "live map (nothing in a match is secret: uploads only count from the next match). Read-only."
    ),
    BOT_UPLOAD: (
        "Upload `strategy.py` (or a .zip) for your team with `team=<slug>` and your `name`; no key. Anyone on "
        "a team may upload for it. There is no lock-in or confirm step: the **last** accepted upload before "
        "a match starts is the one that plays (`queued_for_round`); an upload during a match or a review plays "
        "in the match after it."
    ),
    TOURNAMENT: (
        "The tournament of rounds. Each round is a **match** (about 10 minutes, about an hour of game time, all 8 nations, fog on) "
        "then a **review** (about 5 minutes) in which **everything** about that match is revealed to every "
        "team: each team's stats, the timeline, a map of the armies and fights, every team's rejected "
        "orders, the replay, and the **source of every bot** that played (`GET /api/rounds/{round_no}/bots`). "
        "The next match starts when the review ends. A round stays hidden (**409**) until its match has ended. "
        "`GET /api/tournament/standings` is the running table: points, wins, kills, resources and more per team."
    ),
    ORDERS: (
        "**Off.** Bots play only by upload (**Bot upload**), so `POST /api/orders` answers **410**."
    ),
    DATA_SQL: "",  # filled from the real schema by web.data_docs at app start
    HISTORY: (
        "Finished matches: results, per-team history, your round briefing, the tournament "
        "leaderboard and replay downloads. Every team sees every *ended* match; never a live one."
    ),
    PUBLIC: "Health check, the participant rules, the starter bot and the upload tool.",
}

API_DESCRIPTION = """\
The Arena API for the Claude Code 0 A.D. workshop. Your team's agent can use every route here.

**No keys.** Nothing here needs a key: add `?team=<slug>` (`rome`, `athens`, `sparta`, `gaul`,
`carthage`, `persia`, `maurya`, `britain`) to read one team, and send `team` and `name` with an
upload. Only the organiser's admin routes (not listed here) need a key.

**Start here:** `GET /bot/AGENTS.md` (the rules for your agent), `GET /bot/starter/strategy.py`
(a bot that works), `POST /api/submit` (upload it), `GET /api/state` (watch it play).

**Game data:** `GET /api/game/catalog` (what each civ trains), `GET /api/game/stats` (costs, health,
attack, speed of every unit and building), `GET /api/public/rounds/{round_no}` (a played round's map). Have
your agent read this page and take it from there.

**Quick start by role** (each round a team rotates Scout, Analyst and Writer; the full rules are
`docs/roles/` in the repo). Set `ARENA_URL=https://arena.gameplan-science.com` first.

*Scout: read your rivals after a match.*
```bash
curl -sS "$ARENA_URL/api/rounds/3/prompts"   # every team's round-3 prompt, who sent it, which bot it became
curl -sS "$ARENA_URL/api/rounds/3/bots"      # every bot's code for round 3
curl -sS "$ARENA_URL/api/rounds/3"           # the whole round: results, fights, timeline (page: /rounds/3#replay)
```

*Analyst: the numbers, locally, with DuckDB on the whole public database.*
```bash
curl -sS -o arena.db "$ARENA_URL/data/arena_public.db"   # re-download only when GET /api/data/revision changes
duckdb -c "ATTACH 'arena.db' AS arena (TYPE sqlite);
  SELECT round, slot, infantry_killed, civilians_killed FROM arena.team_match_results_public
  WHERE kind = 'live' ORDER BY round, infantry_killed DESC"
```
Every table and column: section **Data & SQL** below.

*Writer: send the team's prompt for the next round* (the answer says `queued for round N`).
```bash
curl -sS -F team=rome -F prompt=@prompt.md "$ARENA_URL/api/prompt"
```

**Limits.** Each address has a request budget (a whole room can share one). Over budget you get
**429** with a `Retry-After` header in seconds: wait that long and try again. Uploads: 6 per
minute per team.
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
    400: ("Bad request: the body or a parameter is malformed, or `?team=` is missing.", ErrorResponse, {"error": "which team? add ?team=<slug>, e.g. ?team=rome"}),
    403: ("File uploads need the organiser's admin key: participants send a prompt instead.", RejectedUpload,
          {"id": None, "hash": None, "status": "rejected", "errors": ["file uploads are for the organiser only: send a prompt instead from your team page (/team/<slug>); your prompt becomes your team's bot"]}),
    404: ("Nothing there (no such match, table, or no accepted bot yet).", ErrorResponse, {"error": "no accepted bot yet"}),
    409: ("Conflict with the match state (your team is not in this match).", ErrorResponse, {"error": "team gaul is not in the current match"}),
    410: ("Gone: live orders are off; bots play only by upload.", ErrorResponse, {"error": "live orders are off: bots play only by upload (POST /api/submit)"}),
    413: ("Request body too large.", ErrorResponse, {"error": "request body too large (cap 65536 bytes)"}),
    422: ("The upload was stored but did not pass the checks.", RejectedUpload, {"id": "u7", "hash": "3f2a…", "status": "rejected", "errors": ["strategy.py: no act(view) function"]}),
    429: ("Too many requests from your address (or uploads for your team). Wait `Retry-After` seconds.", RateLimitedResponse, {"error": "rate limit: try again in 2s", "retry_after": 2}),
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
    role: Literal["team"] = Field(description="`team` with `?team=<slug>` (without it: `spectator`, the full live map).")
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
    role: Literal["team", "spectator", "admin"] = Field(description="`team` with `?team=<slug>`, `admin` with the admin key, else `spectator` (public).")
    slug: str = Field(description="Your team slug (empty for spectator/admin).")
    name: str = Field(description="Display name.")


# ---- teams of people -----------------------------------------------------------------


class PublicTeam(BaseModel):
    """The team's stats identity (`workshop_teams` row): one per nation, created when its first person joins."""

    id: int = Field(description="Stable team id: stats follow it.")
    name: str = Field(description="The nation's display name (`Carthage`).")
    members: list[str] = Field(description="The people on the team now (mirrors `people`).")
    slot: str | None = Field(description="The team slug (`carthage`); null while nobody is on it.")
    nation: str | None = Field(description="Nation display name (`Carthage`).")
    civ: str | None = Field(description="0 A.D. civ code of that nation (`cart`).")
    color: str | None = Field(description="Nation colour on the map.")
    created_at: str = Field(description="When its first person joined.", json_schema_extra={"unit": "ISO 8601 UTC"})
    removed: bool = Field(description="True for a retired team (a self-named team from before teams were nations).")


class JoinTeam(BaseModel):
    """A team as /join shows it: who is on it and whether it has room."""

    slug: str = Field(description="Team slug: its page `/team/<slug>`, `?team=<slug>` and Slack channel (`carthage`).")
    name: str = Field("", description="Display name (`Carthage`).")
    nation: str = Field(description="Display name (`Carthage`), the older field name.")
    civ: str = Field(description="0 A.D. civ code (`cart`).")
    color: str = Field(description="Nation colour on the map.")
    members: list[str] = Field(default_factory=list, description="Names of the people on it, in join order.")
    people: list[str] = Field(description="Same as `members` (the older field name).")
    room: int = Field(0, description="Places left (`size_max - size`, at least 0).")
    size: int = Field(description="How many people are on it.")
    size_max: int = Field(description="Most people a team can have (`ARENA_TEAM_SIZE_MAX`, default 5).")
    is_full: bool = Field(description="True when `size` reached `size_max`: pick another team.")
    slack_channel: str = Field(description="The team's Slack channel (`#team-carthage`).")
    linear_project: str = Field(description="The team's Linear project name (`Carthage`).")
    slack_url: str = Field(description="Opens the Slack channel.")
    slack_channel_url: str = Field("", description="Opens the Slack channel by its id, in the app or on the web (`…/archives/<id>`); falls back to `slack_url`.")
    linear_url: str = Field(description="Opens the team's own Linear project.")


class RoomZone(BaseModel):
    """One table zone on the room map."""

    index: int = Field(description="The zone's place in `zones` (0 = front left in every grid but the U).")
    label: str = Field(description="Where it is, as the organiser says it (`back left`).")
    row: int = Field(description="Grid row, 1 = the front (nearest the screen).")
    column: int = Field(description="Grid column, 1 = the left as the audience sees it.")
    row_span: int = Field(description="Rows it covers.")
    column_span: int = Field(description="Columns it covers.")
    team: str = Field(description="Slug of the team sitting there; empty for an empty table.")
    name: str = Field(description="The team's display name.")
    color: str = Field(description="The team's colour.")


class RoomLayoutChoice(BaseModel):
    key: str = Field(description="Grid key: `2x4`, `4x2`, `3-3-2` or `u`.")
    title: str = Field(description="How the admin page names it.")


class RoomResponse(BaseModel):
    """Where each team sits in the room, as people facing the screen see it."""

    tournament_id: str | None = Field(description="The tournament this map is for.")
    layout: str = Field(description="The grid in use (default `2x4`: front row and back row of 4).")
    layout_title: str = Field(description="The grid's name.")
    rows: int = Field(description="Grid rows.")
    columns: int = Field(description="Grid columns.")
    zones: list[RoomZone] = Field(description="Every table zone with its team.")
    layouts: list[RoomLayoutChoice] = Field(description="Every grid the organiser can pick.")


class JoinPerson(BaseModel):
    id: int = Field(description="Person id.")
    name: str = Field(description="The name you entered.")
    team: str = Field(description="Slug of your team.")
    joined_at: str = Field(description="When you joined.", json_schema_extra={"unit": "ISO 8601 UTC"})
    moved_at: str | None = Field(description="When the organiser last moved you; null if never.")
    removed: bool = Field(description="True if the organiser removed you.")
    tournament_id: str = Field("", description="The tournament you joined (empty before any tournament existed).")


class JoinRequest(BaseModel):
    name: str = Field(description="Your first name or handle: up to 24 characters, letters, digits, spaces and . ' - ( ) (a leading @ is fine). No emails. Unique among people.")
    team: str = Field("anywhere", description="Slug of a team with room (`rome`, `athens`, ...), or `anywhere`: the team with the fewest people.")
    tournament: str | None = Field(None, description="On `POST /api/join`: the tournament id to join (default: the current one).")


class JoinResult(BaseModel):
    ok: bool = Field(description="True: you joined.")
    tournament_id: str = Field("", description="The tournament you joined.")
    person: JoinPerson = Field(description="You.")
    team: JoinTeam = Field(description="Your team, with you on it.")
    nation: str = Field(description="Your team's nation (`Carthage`).")
    team_page: str = Field(description="Path of your team's page in that tournament (`/tournaments/<id>/team/<slug>`).")
    team_url: str = Field(description="Full URL of your team page.")
    slack_channel: str = Field(description="Your team's Slack channel (`#team-carthage`).")
    linear_project: str = Field(description="Your team's Linear project name.")
    slack_url: str = Field(description="Opens the Slack channel.")
    linear_url: str = Field(description="Opens the team's own Linear project.")
    prompt: str = Field(description="Copy-paste prompt for Claude Code, with your team and name filled in.")


class JoinRefusal(BaseModel):
    ok: bool = Field(description="Always false.")
    code: Literal["invalid", "unknown_team", "name_taken", "team_full", "all_full", "rate_limited", "unknown_tournament", "closed", "conflict"] = Field(description="Why.")
    error: str = Field(description="The first problem, in plain words.")
    problems: list[str] = Field(default_factory=list, description="Every problem.")
    teams: list[JoinTeam] | None = Field(None, description="On `team_full`, `all_full` and `unknown_team`: the teams now, so you can pick again.")


class NameCheckReply(BaseModel):
    ok: bool = Field(description="True when this name can join (step 2: pick a team).")
    code: Literal["ok", "invalid", "name_taken", "rate_limited", "unavailable"] = Field(description="`ok`, a name the rules refuse (`invalid`), one already on a team (`name_taken`), too many checks (`rate_limited`, 429) or the list of people unreadable just now (`unavailable`, 503).")
    name: str = Field("", description="The name as it will be saved (spaces tidied).")
    error: str | None = Field(None, description="The first problem, in plain words (null when ok).")
    problems: list[str] = Field(default_factory=list, description="Every problem.")
    team: str | None = Field(None, description="On `name_taken`: the team that name is already on.")
    suggestion: str | None = Field(None, description="On `name_taken`: a free example with a last initial, e.g. `Ana B.`.")


class JoinTournament(BaseModel):
    id: str = Field(description="Tournament id (`T20261218-101500`).")
    state: Literal["setup", "live", "finished"] = Field(description="Not started, playing, or over.")
    is_joinable: bool = Field(description="True until it finishes.")
    created_at: str | None = Field(None, description="When the organiser made it.", json_schema_extra={"unit": "ISO 8601 UTC"})
    started_at: str | None = Field(None, description="When its first match started.")
    rounds: int | None = Field(None, description="Rounds planned.")
    team_count: int = Field(description="Teams that play.")
    people: int = Field(description="People who joined it.")
    open_teams: int = Field(description="Teams with room.")


class JoinStatus(BaseModel):
    tournament_id: str = Field("", description="The tournament `teams` belong to (`?tournament=`, default: the current one).")
    tournaments: list[JoinTournament] = Field(default_factory=list, description="Tournaments you can join (setup or live), newest first.")
    team_count: int = Field(description="How many teams play (`ARENA_TEAM_COUNT`, default 8: the first N of rome athens sparta gaul carthage persia maurya britain).")
    size_max: int = Field(description="Most people per team.")
    is_all_full: bool = Field(description="True when every team is full.")
    teams: list[JoinTeam] = Field(description="Every playing team, in order, with the people on it.")


class TeamRecordRow(BaseModel):
    workshop_team_id: int = Field(description="Team id.")
    name: str = Field(description="Team name (the nation).")
    members: list[str] = Field(description="People on the team.")
    kind: str = Field(description="`live` (main game) or `scrimmage` (practice lane).")
    games: int = Field(description="Games counted.")
    wins: int = Field(description="Games won.")
    losses: int = Field(description="Games not won.")
    average_score: float = Field(description="Mean share of rivals outlasted.", json_schema_extra={"unit": "fraction 0..1"})
    average_placement: float = Field(description="Mean finishing place.")
    best_placement: int = Field(description="Best finishing place.")
    nations: list[str] = Field(description="Nations played.")
    last_played_at: str | None = Field(description="When the latest counted game ended.")


class VersionRecordRow(BaseModel):
    workshop_team_id: int = Field(description="Team id.")
    name: str = Field(description="Team name.")
    kind: str = Field(description="`live` or `scrimmage`.")
    version_no: int = Field(description="Bot version: 1, 2, ... by first appearance; 0 = house starter bot.")
    games: int = Field(description="Games counted.")
    wins: int = Field(description="Games won.")
    losses: int = Field(description="Games not won.")
    average_score: float = Field(description="Mean share of rivals outlasted.", json_schema_extra={"unit": "fraction 0..1"})
    first_played_at: str | None = Field(description="First counted game end.")
    last_played_at: str | None = Field(description="Latest counted game end.")


class OwnTeamResponse(BaseModel):
    slot: str = Field(description="Your team slug (`carthage`).")
    nation: str = Field(description="Nation display name.")
    civ: str = Field(description="0 A.D. civ code.")
    color: str = Field(description="Nation colour.")
    people: list[str] = Field(description="Names of the people on your team.")
    slack_channel: str = Field(description="Your team's Slack channel (`#team-carthage`).")
    linear_project: str = Field(description="Your team's Linear project name.")
    slack_url: str = Field(description="Opens the Slack channel.")
    linear_url: str = Field(description="Opens the team's own Linear project.")
    team: PublicTeam | None = Field(description="Your team's stats identity; null until its first person joins.")
    join_url: str = Field(description="Where people join (`/join`).")
    records: list[TeamRecordRow] = Field(description="Your record, main game and practice lane separately.")
    versions: list[VersionRecordRow] = Field(description="Your record per bot version and kind.")


class ScrimmageError(BaseModel):
    t: float = Field(description="Game time.", json_schema_extra={"unit": "game seconds"})
    text: str = Field(description="The reject or bot error.")
    is_reject: bool = Field(description="True for a rejected order, false for a bot error.")


class ScrimmageGameRow(BaseModel):
    match_id: str = Field(description="Match id (also in `/api/history` and the replays).")
    ended_at: str | None = Field(description="When it ended.")
    slot: str = Field(description="Nation you played.")
    civ: str | None = Field(description="0 A.D. civ code.")
    version_no: int = Field(description="Your bot version that played (0 = house starter bot).")
    bot_hash: str | None = Field(description="Hash of the upload that played, as `/api/submit` and `/api/bot` show it (null = starter bot).")
    placement: int = Field(description="Finishing place, 1 = winner.")
    teams_in_match: int = Field(description="Teams in that game.")
    result: str = Field(description="`win`, `loss` or `eliminated`.")
    score: float = Field(description="Share of rivals outlasted.", json_schema_extra={"unit": "fraction 0..1"})
    eliminated_t: float | None = Field(description="When you were eliminated.", json_schema_extra={"unit": "game seconds"})
    duration_s: float | None = Field(description="Game length.", json_schema_extra={"unit": "game seconds"})
    ended_by: str | None = Field(description="`win` or `cap` (time limit, or ended by the organiser: both decided by the score tiebreak).")
    reject_count: int = Field(description="Your rejected orders in that game.")
    error_count: int = Field(description="Your other bot errors in that game.")
    errors: list[ScrimmageError] = Field(description="Your first 20 rejects and errors, oldest first.")


class ScrimmagesResponse(BaseModel):
    slot: str = Field(description="Your nation slot.")
    team_id: int | None = Field(description="Your team id (null if nobody joined as this nation).")
    team_name: str | None = Field(description="Your team name.")
    record: TeamRecordRow | None = Field(description="Your practice-lane record so far.")
    scrimmages: list[ScrimmageGameRow] = Field(description="Your latest practice games, newest first.")


# ---- bot upload -----------------------------------------------------------------


class UploadResult(BaseModel):
    id: str | None = Field(description="Upload id (`u1`, `u2`, ...).")
    hash: str | None = Field(description="Content hash of the stored bot.")
    status: Literal["accepted", "rejected"] = Field(description="`accepted`: it passed the checks and is your newest bot.")
    errors: list[str] = Field(description="Why it was rejected (empty when accepted).")
    files: list[str] = Field(description="Files stored for this upload.")
    team: str = Field(description="The team it is for (`rome`).")
    uploaded_by: str = Field(description="Who uploaded it (the `name` sent; empty if none).")
    queued_for_round: int | None = Field(None, description="The round this bot plays unless someone on the team submits again before it starts.")
    note: str | None = Field(None, description="Plain words: `Submitted by Ada at 12:41. This is your team's bot for round 3 unless someone on your team submits again before it starts.`")


class SubmissionRow(BaseModel):
    id: str = Field(description="Upload id.")
    team: str = Field(description="Team slug.")
    time: float = Field(description="Upload time.", json_schema_extra={"unit": "unix seconds"})
    hash: str = Field(description="Content hash (empty if refused before storing).")
    size: int = Field(description="Upload size.", json_schema_extra={"unit": "bytes"})
    files: list[str] = Field(description="Files in the upload.")
    status: str = Field(description="`accepted` or `rejected`.")
    errors: list[str] = Field(description="Why it was rejected.")
    entry: str = Field(description="Entry file the runner loads (`strategy.py`).")
    uploaded_by: str = Field(description="Who uploaded it (empty if no name was sent).")


class SubmissionsResponse(BaseModel):
    scope: Literal["own", "all"] = Field(description="`own` with `?team=<slug>`: that team's uploads; `all` without.")
    submissions: list[SubmissionRow] = Field(description="Newest first.")


class BotVersion(BaseModel):
    id: str = Field(description="Upload id of the live bot.")
    hash: str = Field(description="Its content hash.")
    time: float = Field(description="When it was uploaded.", json_schema_extra={"unit": "unix seconds"})
    files: list[str] = Field(description="Its files.")
    entry: str = Field(description="Entry file (`strategy.py`).")
    uploaded_by: str = Field(description="Who uploaded it.")


class BotHistoryRow(BaseModel):
    id: str = Field(description="Upload id.")
    hash: str | None = Field(description="Content hash (null if refused before storing).")
    status: str = Field(description="`accepted` or `rejected`.")
    errors: list[str] = Field(description="Why it was rejected.")
    time: float = Field(description="Upload time.", json_schema_extra={"unit": "unix seconds"})
    uploaded_by: str = Field(description="Who uploaded it.")


class BotResponse(BaseModel):
    team: str = Field(description="Your team slug.")
    uploads_open: bool = Field(description="Always true: uploads during a live round are queued for the next round.")
    round: int = Field(description="Current round number.")
    queued_for_round: int | None = Field(None, description="The round your newest accepted upload will first play in.")
    current: BotVersion | None = Field(description="The team's newest accepted upload: it plays the next match. Null before the first accepted upload.")
    current_note: str | None = Field(None, description="Who submitted it and when, in Mason's words (same as the upload's `note`).")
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


class DataFile(BaseModel):
    name: str = Field(description="`arena_public.db`, or `<table>.csv` / `<table>.parquet`.")
    url: str = Field(description="Its short URL, `/data/<name>` (the same file as `/api/data/export/<name>`).")
    bytes: int | None = Field(description="Size in bytes; null when it cannot be built here (Parquet needs DuckDB on the server).")


class DataFilesResponse(BaseModel):
    revision: int = Field(description="The data revision these files are built from (`GET /api/data/revision`).")
    cache: str = Field(description="The Cache-Control every file is sent with.")
    files: list[DataFile]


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


class TournamentTotalsResponse(HistoryEnvelope):
    tournament: dict[str, Any] = Field(description="Every ended match of the tournament, totalled per team.")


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


# ---- tournament of rounds ------------------------------------------------------------------


class TournamentStatus(BaseModel):
    id: str | None = Field(description="Tournament id (null before one starts).")
    stage: Literal["idle", "match", "review", "finished"] = Field(description="`match`: fog on, a match is running. `review`: the last match is revealed; uploads go to the next match.")
    round: int = Field(description="Round of the current (or last) match.")
    rounds_total: int = Field(description="Rounds in this tournament.")
    review_left_s: float | None = Field(description="Seconds until the next match starts (during the review).", json_schema_extra={"unit": "seconds"})
    is_paused: bool = Field(description="True while the organiser has paused the tournament.")
    revealed_through: int = Field(description="Last round whose match has ended (its reveal is open).")
    next_match_round: int | None = Field(description="Round number of the next match, if there is one.")
    match_id: str | None = Field(description="Id of the current (or last) main match.")


class RoundRow(BaseModel):
    round: int = Field(description="Round number.")
    is_revealed: bool = Field(description="True once the round's match has ended.")
    match_id: str | None = Field(description="The round's main match (once revealed).")
    ended_at: str | None = Field(description="When it ended (ISO 8601 UTC).")
    ended_by: str | None = Field(description="`win` (conquest), `cap` (time cap, score tiebreak) or `admin` (ended by the organiser, score tiebreak).")
    winner: str | None = Field(description="Winning nation slot.")
    api: str | None = Field(description="Path of the post-match view.")
    bots_api: str | None = Field(description="Path of the bots' source.")


class RoundsResponse(BaseModel):
    tournament: TournamentStatus = Field(description="Where the tournament is now.")
    revealed_through: int = Field(description="Last revealed round.")
    rounds: list[RoundRow] = Field(description="Every round played or playing.")
    practice_lane: dict[str, Any] = Field(description="`enabled`: is the practice lane on (null if the runner does not say).")


class RoundTeam(BaseModel):
    model_config = {"extra": "allow"}
    slot: str = Field(description="Nation slot played (`rome`, `gaul`, ...).")
    team: dict[str, Any] | None = Field(description="The team of people (`id`, `name`, `members`); null for the house bot.")
    version_no: int = Field(description="Which of the team's bots played (0 = house starter bot).")
    placement: int | None = Field(description="Finishing place, 1 = winner.")
    points: int | None = Field(description="Placement points earned.")
    units_killed: int | None = Field(description="Enemy units killed (engine statistics; null if not measured).")


class RoundViewResponse(BaseModel):
    round: int = Field(description="Round number.")
    tournament: TournamentStatus = Field(description="Where the tournament is now.")
    match: dict[str, Any] = Field(description="The match: id, map, size, duration_s, ended_by, winner, ...")
    teams: list[RoundTeam] = Field(description="Every slot that played, by placement, with its stats: points, kills and losses (units and buildings), resources gathered and spent by type, units trained, buildings built, peak population, elimination time.")
    timeline: list[dict[str, Any]] = Field(description="Key events in game order (`t` game seconds, `team`, `kind`, `text`).")
    series_columns: list[str] = Field(description="Column names of each `series` point.")
    series: dict[str, list[list[float]]] = Field(description="Per slot: points over time (`t, pop, army, kills, losses, stock`).")
    map: dict[str, Any] = Field(description="`size` (metres), `frames` (army positions per team at sampled times: `army` [[x, z]...], `workers`, `centres`), `fights` (where units fell: x, z, deaths, t_first, t_last, losses_by_team).")
    rejects: dict[str, dict[str, Any]] = Field(description="Per slot: `count` and the first rejected orders (`t`, `text`).")
    replay: str = Field(description="Replay download path (open it in 0 A.D. 0.28.0).")


class RevealedFile(BaseModel):
    path: str = Field(description="Path inside the bot (strategy.py first).")
    bytes: int = Field(description="File size.", json_schema_extra={"unit": "bytes"})
    text: str | None = Field(description="The file's text (null if binary or too big).")
    note: str = Field(description="Why the text is not shown, if it is not.")


class RevealedBot(BaseModel):
    slot: str = Field(description="Nation slot (`rome`, ...).")
    nation: str | None = Field(description="Nation name.")
    civ: str | None = Field(description="0 A.D. civ code.")
    color: str | None = Field(description="Team colour.")
    team: dict[str, Any] | None = Field(description="The team of people that played it (`id`, `name`, `members`); null for the house bot.")
    source: Literal["bot", "starter", "idle"] = Field(description="`bot`: an upload; `starter`: the house starter bot; `idle`: the slot sat out.")
    sha: str | None = Field(description="Upload hash (sha256) of the pinned bot.")
    upload_id: str | None = Field(description="Upload id.")
    strategy_py: str | None = Field(description="The source of strategy.py (an old upload's general.py).")
    general_py: str | None = Field(description="The same source as `strategy_py`, under the bot file's old name; kept for clients that read it.")
    files: list[RevealedFile] = Field(description="Every file of the bot.")


class RoundBotsResponse(BaseModel):
    round: int = Field(description="Round number.")
    match_id: str | None = Field(description="The round's main match.")
    bots: list[RevealedBot] = Field(description="Every bot pinned for that round.")
    tournament: TournamentStatus = Field(description="Where the tournament is now.")


class StandingRowDoc(BaseModel):
    model_config = {"extra": "allow"}
    rank: int = Field(description="Place in the standings.")
    slot: str = Field(description="The team: its nation slot (`rome`, `gaul`, ...). Every slot that plays is a team, people on it or not.")
    team_id: int | None = Field(description="The team of people on this nation now; null if nobody joined it (the house bot plays).")
    name: str = Field(description="The nation (`Rome`).")
    members: list[str] = Field(description="The people on the team now (extra information; empty if nobody joined).")
    infantry_killed: int | None = Field(description="Main metric 1: enemy infantry this team killed (by its units, towers or civic centre's arrows), summed over the matches (null = not measured).")
    civilians_killed: int | None = Field(description="Main metric 2: enemy civilians killed (women, traders: any unit that is not infantry, cavalry, siege or a ship).")
    civic_centres_destroyed: int | None = Field(description="Main metric 3: enemy civic centres destroyed. One a defeated team hands to Gaia counts for nobody.")
    rounds_won: int = Field(description="Main metric 4: rounds won.")
    matches: int = Field(description="Matches played.")
    wins: int = Field(description="Matches won.")
    points: int = Field(description="Placement points summed (8 for first of 8 ... 1 for last): the tiebreak after the main metrics.")
    versions: list[int] = Field(description="Bot versions that played (0 = house starter bot).")
    rounds: list[dict[str, Any]] = Field(description="Per match: round, placement, points, result, ended_by, version_no.")


class StandingsResponse(BaseModel):
    tournament_id: str | None = Field(description="The tournament shown.")
    tournament: TournamentStatus = Field(description="Where the tournament is now.")
    kind: str = Field(description="`live`: the main matches.")
    standings: list[StandingRowDoc] = Field(description="One row per nation slot, ranked by rounds won, then points, then infantry killed, civilians killed, civic centres destroyed. Also: losses and kills of units and buildings, resources gathered by type and spent, units trained, buildings built, peak population, eliminations, average elimination time.")
    scrimmage: list[StandingRowDoc] = Field(description="The practice lane, kept apart (usually empty: the lane is off).")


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
