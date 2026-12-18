"""Before a round: did every team's prompt reach its agent and become a bot? Pure.

The team watcher (tools/team_watcher.py) posts a heartbeat every look (about 10 s): each team's agent
session (herdr status, `missing` = no session), the prompt it is on, when that prompt was delivered to
the session and when the session picked it up. `readiness` joins that with the admin panel's rows
(web.prompt_store.team_panel) for /api/admin/generations: per team the steps prompt sent → delivered →
picked up → writing / ready / failed, whether it is stuck (undelivered or writing for over 3 minutes,
or its agent is offline), and the summary line 'Prompts 6/8 · Bots ready 5/8 · Agents online 8/8'.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import Any

STUCK_S = 180.0  # undelivered or writing this long: the admin may resend
WATCHER_STALE_S = 60.0  # no heartbeat this long: the watcher is down and agent states are unknown
DONE_STATUSES = ("ready", "failed")


def epoch_of(iso_time: Any) -> float | None:
    """ISO time (naive = UTC) → epoch seconds; None if it isn't one."""
    try:
        moment = datetime.fromisoformat(str(iso_time).replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.timestamp()


def is_watcher_online(watcher: Mapping[str, Any] | None, now: float) -> bool:
    return bool(watcher) and now - float((watcher or {}).get("time") or 0) <= WATCHER_STALE_S


def stuck_reason(row: Mapping[str, Any], seen: Mapping[str, Any], agent: str, now: float) -> str | None:
    """Why this team's prompt needs the admin, or None. Only a prompt still on its way can be stuck."""
    if not row.get("prompt_id") or row.get("status") in DONE_STATUSES:
        return None
    if agent == "missing":
        return "its agent's session is offline"
    delivered = epoch_of(seen.get("delivered_at"))
    if delivered is None:
        sent = epoch_of(row.get("sent"))
        if sent is not None and now - sent > STUCK_S:
            return f"not delivered to its agent after {int((now - sent) // 60)} min"
        return None
    if now - delivered > STUCK_S:
        return f"still writing after {int((now - delivered) // 60)} min"
    return None


def readiness(rows: Sequence[Mapping[str, Any]], watcher: Mapping[str, Any] | None, resends: Mapping[str, str], now: float) -> dict[str, Any]:
    """The panel rows with the watcher's view added, and the summary. Pure."""
    is_online = is_watcher_online(watcher, now)
    seen_by_team = (watcher or {}).get("teams") or {}
    team_rows = []
    for row in rows:
        seen = seen_by_team.get(row.get("team")) or {}
        agent = str(seen.get("agent") or "unknown") if is_online else "unknown"
        is_same_prompt = bool(row.get("prompt_id")) and seen.get("prompt_id") == row.get("prompt_id")
        seen_for_prompt = seen if is_same_prompt else {}
        reason = stuck_reason(row, seen_for_prompt, agent, now) if is_online else None
        team_rows.append({**row, "agent": agent, "agent_online": is_online and agent != "missing" and agent != "unknown",
                          "delivered_at": seen_for_prompt.get("delivered_at"), "picked_at": seen_for_prompt.get("picked_at"),
                          "stuck": reason is not None, "stuck_reason": reason, "resend_pending": bool(resends.get(str(row.get("team"))))})
    summary = {
        "teams": len(team_rows),
        "prompts": sum(1 for row in team_rows if row.get("prompt_id")),
        "ready": sum(1 for row in team_rows if row.get("status") == "ready"),
        "agents_online": sum(1 for row in team_rows if row["agent_online"]),
        "watcher_online": is_online,
        "watcher_seen_s": None if not watcher else round(now - float(watcher.get("time") or 0), 1),
    }
    return {"teams": team_rows, "summary": summary}


def kept_rounds(prompts: Sequence[Any], generations: Sequence[Any], tournament_id: str | None, upcoming: int, belongs) -> dict[str, int]:
    """Each team's newest round, before `upcoming`, of this tournament with a ready bot: the bot it keeps playing
    when it has no new ready one (none: the starter bot). `belongs(prompt, tournament_id, prompts)` is
    web.prompt_store.belongs_to. Pure."""
    tournament_prompt_ids = {prompt.id for prompt in prompts if belongs(prompt, tournament_id, prompts)}
    kept: dict[str, int] = {}
    for generation in generations:
        if generation.status == "ready" and generation.prompt_id in tournament_prompt_ids and generation.round < upcoming:
            kept[generation.team] = max(kept.get(generation.team, 0), int(generation.round))
    return kept


def pending_resends(resends: Mapping[str, str], beat_teams: Mapping[str, Any]) -> dict[str, str]:
    """The resend requests the watcher has not handled yet (it reports the newest it handled as resend_seen). Pure."""
    return {team: asked for team, asked in resends.items() if str((beat_teams.get(team) or {}).get("resend_seen") or "") < asked}
