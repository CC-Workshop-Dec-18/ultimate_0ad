"""API docs for the prompt routes (web/routes_prompts.py), merged into web.api_docs.ROUTE_DOCS."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from web import api_models as models
from web.api_models import BOT_UPLOAD, TOURNAMENT, error_responses


class PromptRequest(BaseModel):
    team: str
    prompt: str
    name: str = ""  # required: the name you joined THIS team with (/join), any case; anyone else gets 403
    tournament: str = ""  # optional: the tournament it is for; another one than the one taking prompts is refused (409)


class PromptAccepted(BaseModel):
    status: str
    id: str
    team: str
    name: str
    tournament_id: str | None = None
    round: int
    queued_for_round: int
    time: str
    note: str


class TeamPromptsResponse(BaseModel):
    team: str
    next_prompt_round: int
    upcoming_round: int
    current: dict[str, Any] | None = None
    prompts: list[dict[str, Any]]


class UnplayedPromptBot(BaseModel):
    status: str
    ready_at: str | None = None
    reason: str | None = None


class RoundPromptRow(BaseModel):
    team: str
    played: str
    sha: str | None = None
    bot_round: int | None = None
    prompt_bot: UnplayedPromptBot | None = None
    prompt: str | None = None
    by: str | None = None
    sent: str | None = None
    prompt_id: str | None = None
    code: str
    code_api: str


class RoundPromptsResponse(BaseModel):
    round: int
    teams: list[RoundPromptRow]


PROMPT_EXAMPLE = "Boom economy for 10 minutes: 40 workers, two barracks, then attack the nearest enemy civic centre with everything."
ACCEPTED_EXAMPLE = {
    "status": "accepted", "id": "20261218T150201123456Z-rome-3f2a9c1b0d4e", "team": "rome", "name": "Ada", "tournament_id": "T-1218",
    "round": 3, "queued_for_round": 3,
    "time": "2026-12-18T15:02:01.123+00:00", "note": "Prompt from Ada at 15:02, for round 3. Your team's agent turns your team's newest prompt for that round into its bot; ...",
}


def prompt_route_docs(route_doc: Any, json_body: Any, text: Any, not_revealed: Any) -> dict[tuple[str, str], Any]:
    return {
        ("POST", "/api/prompt"): route_doc(
            BOT_UPLOAD, "Send your team's prompt (your strategy in plain words)",
            "No key needed. Your team's agent (a Claude Code session) turns your team's **newest prompt for a round** into "
            "its `strategy.py`, tests it and plays it in that round's match. A prompt sent during a match, or in the first "
            "`ARENA_PROMPT_CUTOFF_S` (120 s) of a review, is for the next match; later ones wait for the one after. The last "
            "prompt sent wins. **Only people on the team may send its prompt:** `name` must be the name someone joined **that** "
            "team with on `/join` in the current tournament (trimmed, any case), else **403** `not_on_team` with a link to "
            "`/join?team=<slug>`. An agent sending with curl uses its person's joined name. The organiser (the admin key, or "
            "the admin host) may send for any team. `tournament`, when given, must be the tournament taking "
            "prompts (**409** otherwise). `POST /api/submit` with the same fields does the same.\n\n"
            "```bash\ncurl -F team=rome -F name=Ada -F prompt=@strategy.md https://arena.gameplan-science.com/api/submit\n```",
            {**models.ok(PromptAccepted, "Stored for that round.", ACCEPTED_EXAMPLE), **error_responses(400, 403, 409, 422, 429)},
            request_body=json_body(PromptRequest, {"team": "rome", "tournament": "T20261218-140000", "prompt": PROMPT_EXAMPLE, "name": "Ada"}, "Team, prompt and the name you joined the team with; tournament optional."),
        ),
        ("GET", "/api/prompts"): route_doc(
            BOT_UPLOAD, "Your team's prompts and what became of each",
            "Newest first: each prompt, who sent it and when, the round it is for, and its generation (`queued`, `writing`, "
            "`checking`, `ready` with the bot's hash, or `failed` with the reason; a failed prompt leaves your last good bot "
            "playing). A prompt's **text** shows once its round's match has ended (`text` is null before: teams have no "
            "secret, so this page cannot tell your team from another); the team page keeps the text you sent in your browser.",
            models.ok(TeamPromptsResponse, "Your prompts.") | error_responses(404, 429),
            takes_team=True,
        ),
        ("GET", "/api/prompts/code"): route_doc(
            BOT_UPLOAD, "The strategy.py one of your prompts became",
            "`prompt_id` from `GET /api/prompts`. **404** until that prompt's bot is ready, **409** until its round's match has ended.",
            {**text("text/x-python", "strategy.py", "# Strategy (from the team's prompt): ...\nimport arena\n..."), **error_responses(404, 409, 429)},
            takes_team=True,
        ),
        ("GET", "/api/rounds/{round_no}/prompts"): route_doc(
            TOURNAMENT, "Every team's prompt for a finished round",
            "No key needed. For each team: its prompt for that round (the one behind the bot it played, else its newest), who sent "
            "it and when, how the bot was made (`prompt`, `earlier prompt`, `organiser upload`, `starter`, `idle`) and a link to the code. "
            "`bot_round`: the round whose prompt made the bot that played (`earlier prompt` with `prompt` null: nothing new was sent, "
            "the round 1 bot played again). `prompt_bot`, when that round's prompt did not play: its bot's `status` and `ready_at` "
            "(ready only after the match started, so the previous bot played) or the failure `reason`. "
            "**409** until that round's match has ended: until then each team sees only its own prompts.",
            models.ok(RoundPromptsResponse, "The prompts.", {"round": 2, "teams": [{
                "team": "rome", "played": "prompt", "sha": "3f2a…", "bot_round": 2, "prompt_bot": None, "prompt": PROMPT_EXAMPLE, "by": "Ada", "sent": "2026-12-18T15:02:01.123+00:00",
                "prompt_id": "20261218T150201123456Z-rome-3f2a9c1b0d4e", "code": "/rounds/2#bot-rome", "code_api": "/api/rounds/2/bots"}]})
            | not_revealed | error_responses(404, 429),
        ),
    }
