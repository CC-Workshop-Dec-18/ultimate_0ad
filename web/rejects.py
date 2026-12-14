"""Rejected bot code and orders: frozen dataclasses, pure extractors.

Linear notify is out of scope. A team never receives a rival's rejects.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Literal, Mapping

RejectSource = Literal["bot", "order"]
REJECT_SOURCES = frozenset({"bot", "order"})
REJECT_TEXT_PREFIXES = (
    "bot code rejected",
    "bot rejected",
    "order rejected",
    "orders rejected",
    "dropped orders",
    "orders dropped",
)


@dataclass(frozen=True)
class Reject:
    """One dropped bot load or invalid-order batch (SPEC 4.1 / 4.3)."""

    t: float
    source: RejectSource
    error: str
    team: str
    player: int
    sha: str | None = None
    step: int | None = None


@dataclass(frozen=True)
class TeamRejects:
    """GET /api/rejects payload for one team (or all, when player is None)."""

    match: str
    team: str | None
    player: int | None
    rejects: tuple[Reject, ...] = ()


def is_reject_source(value: object) -> bool:
    return value in REJECT_SOURCES


def _same_reject(left: Reject, right: Reject) -> bool:
    if left.source != right.source or left.error != right.error or left.player != right.player:
        return False
    if left.source == "bot":
        if left.sha and right.sha:
            return left.sha == right.sha
        return True
    if left.step is not None and right.step is not None:
        return left.step == right.step
    return left.t == right.t


def with_reject(previous: TeamRejects, item: Reject) -> TeamRejects:
    """Last reject list in, same list with one more error at the front."""
    if any(_same_reject(r, item) for r in previous.rejects):
        return previous
    return replace(previous, rejects=(item,) + previous.rejects[:79])


def inferred_source(data: Mapping[str, Any]) -> RejectSource | None:
    source = data.get("source")
    if source in REJECT_SOURCES:
        return source  # type: ignore[return-value]
    text = str(data.get("text") or data.get("error") or "").strip().lower()
    if any(text.startswith(p) for p in REJECT_TEXT_PREFIXES if p.startswith("bot")):
        return "bot"
    if any(text.startswith(p) for p in REJECT_TEXT_PREFIXES if p.startswith(("order", "dropped"))):
        return "order"
    kind = str(data.get("kind") or "").lower()
    if kind in ("reject", "rejected"):
        if "order" in text:
            return "order"
        if "bot" in text:
            return "bot"
    return None


def is_reject_feed_item(data: Mapping[str, Any]) -> bool:
    if data.get("rejected") is True:
        return inferred_source(data) is not None or bool(data.get("error") or data.get("text"))
    if inferred_source(data) is not None:
        return True
    kind = str(data.get("kind") or "").lower()
    return kind in ("reject", "rejected")


def _error_text(data: Mapping[str, Any]) -> str:
    if data.get("error"):
        return str(data["error"]).strip()
    text = str(data.get("text") or "").strip()
    low = text.lower()
    for prefix in REJECT_TEXT_PREFIXES:
        if low.startswith(prefix):
            rest = text[len(prefix) :].lstrip(" :.—-")
            return rest or text
    return text


def parsed_reject(data: Mapping[str, Any], *, default_t: float = 0, default_step: int | None = None) -> Reject:
    source = inferred_source(data)
    if source is None and data.get("rejected") is True:
        source = "order"
    if source is None:
        raise ValueError("reject needs source 'bot' or 'order'")
    error = _error_text(data)
    if not error:
        raise ValueError("reject needs an error")
    player = data.get("player")
    if player is None:
        raise ValueError("reject needs a player")
    team = str(data.get("team") or "")
    sha = data.get("sha")
    step = data.get("step")
    return Reject(
        t=float(data.get("t") if data.get("t") is not None else default_t),
        source=source,
        error=error,
        team=team,
        player=int(player),
        sha=str(sha) if sha else None,
        step=int(step) if step is not None else default_step,
    )


def reject_from_bot_status(team: Mapping[str, Any], *, t: float, step: int) -> Reject | None:
    bot = team.get("bot") or {}
    if bot.get("status") != "rejected":
        return None
    error = bot.get("error")
    if not error:
        return None
    player = team.get("player")
    if player is None:
        return None
    return Reject(
        t=float(bot.get("loaded_at") if bot.get("loaded_at") is not None else t),
        source="bot",
        error=str(error),
        team=str(team.get("team") or team.get("slug") or ""),
        player=int(player),
        sha=str(bot["sha"]) if bot.get("sha") else None,
        step=step,
    )


def feed_item_for_reject(item: Reject) -> dict[str, Any]:
    label = "bot code rejected" if item.source == "bot" else "order rejected"
    return {
        "t": item.t,
        "kind": "runner",
        "text": f"{label}: {item.error}",
        "player": item.player,
        "team": item.team,
        "source": item.source,
        "rejected": True,
        "error": item.error,
        "sha": item.sha,
        "step": item.step,
    }


def reject_to_json(item: Reject) -> dict[str, Any]:
    return {
        "t": item.t,
        "source": item.source,
        "error": item.error,
        "team": item.team,
        "player": item.player,
        "sha": item.sha,
        "step": item.step,
    }


def team_rejects_to_json(state: TeamRejects) -> dict[str, Any]:
    return {
        "match": state.match,
        "team": state.team,
        "player": state.player,
        "rejects": [reject_to_json(r) for r in state.rejects],
        "errors": [reject_to_json(r) for r in state.rejects],
    }


def _try_parse(raw: Mapping[str, Any], *, default_t: float, default_step: int | None) -> Reject | None:
    try:
        return parsed_reject(raw, default_t=default_t, default_step=default_step)
    except (TypeError, ValueError, KeyError):
        return None


def collected_rejects(full: Mapping[str, Any]) -> tuple[Reject, ...]:
    """Every reject in a spectator snap. Order: newest first. Pure."""
    t = float(full.get("t") or 0)
    step = int(full.get("step") or 0)
    acc = TeamRejects(match=str(full.get("match") or "A"), team=None, player=None)
    for key in ("rejects", "errors"):
        for raw in full.get(key) or []:
            if isinstance(raw, Mapping):
                item = _try_parse(raw, default_t=t, default_step=step)
                if item:
                    acc = with_reject(acc, item)
    for team in full.get("teams") or []:
        if not isinstance(team, Mapping):
            continue
        for key in ("rejects", "errors"):
            for raw in team.get(key) or []:
                if not isinstance(raw, Mapping):
                    continue
                payload = dict(raw)
                payload.setdefault("player", team.get("player"))
                payload.setdefault("team", team.get("team") or team.get("slug"))
                item = _try_parse(payload, default_t=t, default_step=step)
                if item:
                    acc = with_reject(acc, item)
        bot_item = reject_from_bot_status(team, t=t, step=step)
        if bot_item:
            acc = with_reject(acc, bot_item)
    for raw in full.get("feed") or []:
        if not isinstance(raw, Mapping) or not is_reject_feed_item(raw):
            continue
        item = _try_parse(raw, default_t=t, default_step=step)
        if item:
            acc = with_reject(acc, item)
    ordered = tuple(sorted(acc.rejects, key=lambda r: (r.t, r.step or 0), reverse=True))
    return ordered[:80]


def rejects_for_player(full: Mapping[str, Any], player: int) -> tuple[Reject, ...]:
    return tuple(r for r in collected_rejects(full) if r.player == player)


def team_rejects(full: Mapping[str, Any], player: int, team: str) -> TeamRejects:
    return TeamRejects(
        match=str(full.get("match") or "A"),
        team=team,
        player=player,
        rejects=rejects_for_player(full, player),
    )


def all_rejects(full: Mapping[str, Any]) -> TeamRejects:
    return TeamRejects(
        match=str(full.get("match") or "A"),
        team=None,
        player=None,
        rejects=collected_rejects(full),
    )
