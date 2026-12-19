"""The tournament pages: every tournament, one tournament's leaderboard, its charts across rounds,
its rounds and the teams that played it (Mason's walkthrough, Dec 17: tournament first).

Pure functions over frozen dataclasses and plain rows; the I/O (read-only SQLite) is at the bottom,
marked. A finished round never changes, so the routes cache what these build (web.routes_tournaments).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

from arena import team_records as tr
from web.config import roster_color

# The stats a round's summary shows, in groups (step by step, no "more columns").
ROUND_STAT_GROUPS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    ("Kills", (
        ("infantry_killed", "Infantry kills"), ("civilians_killed", "Civilian kills"),
        ("civic_centres_destroyed", "Civic centres destroyed"), ("units_killed", "Units killed"),
        ("buildings_destroyed", "Buildings destroyed"),
    )),
    ("Losses", (("units_lost", "Units lost"), ("buildings_lost", "Buildings lost"), ("civic_centres_lost", "Civic centres lost"))),
    ("Army and town", (
        ("units_trained", "Units trained"), ("buildings_built", "Buildings built"), ("peak_population", "Peak population"),
    )),
    ("Gathered", (
        ("food_gathered", "Food"), ("wood_gathered", "Wood"), ("stone_gathered", "Stone"), ("metal_gathered", "Metal"),
    )),
    ("Spent", (("food_spent", "Food"), ("wood_spent", "Wood"), ("stone_spent", "Stone"), ("metal_spent", "Metal"))),
)
# The running totals the charts draw, besides rounds won.
CHART_METRICS: tuple[tuple[str, str], ...] = (
    ("rounds_won", "Rounds won"),
    ("infantry_killed", "Infantry kills"),
    ("civilians_killed", "Civilian kills"),
    ("civic_centres_destroyed", "Civic centres destroyed"),
)
LIVE_STAGES = frozenset({"match", "review"})


@dataclass(frozen=True)
class TournamentFacts:
    """What the history database knows about one tournament, before any page logic."""

    id: str
    name: str
    created_at: str | None
    started_at: str | None
    ended_at: str | None
    rounds_planned: int | None
    rounds_played: int
    last_match_ended_at: str | None


@dataclass(frozen=True)
class TournamentSummary:
    id: str
    name: str
    state: str  # live | setup | finished
    started_at: str | None
    ended_at: str | None
    rounds_played: int
    rounds_planned: int | None
    teams: int
    leader: str | None
    leader_name: str | None
    leader_color: str | None
    href: str
    current_round: int | None = None  # the round being played or reviewed (the running tournament only)
    stage: str | None = None  # the director's stage for the running tournament: idle, match, review


def tournament_href(tournament_id: str) -> str:
    return f"/tournaments/{tournament_id}"


def tournament_name(tournament_id: str, stored_name: str | None) -> str:
    """The stored name when it says more than the id; else 'Tournament' (the page adds the start time). Pure."""
    name = " ".join(str(stored_name or "").replace(tournament_id, "").split())
    return name or "Tournament"


def tournament_state(tournament_id: str, current: Mapping[str, Any]) -> str:
    """live while the director runs it (a match or a review), setup while it waits to start, else finished. Pure."""
    if tournament_id != current.get("id"):
        return "finished"
    stage = str(current.get("stage") or "")
    if stage in LIVE_STAGES:
        return "live"
    return "setup" if stage == "idle" else "finished"


def tournament_summaries(
    facts: Iterable[TournamentFacts],
    standings_by_id: Mapping[str, Sequence[tr.StandingRow]],
    current: Mapping[str, Any],
    colors: Mapping[str, str] | None = None,
) -> list[TournamentSummary]:
    """Every tournament, newest first; the current one first of all. Pure."""
    summaries = []
    for fact in facts:
        rows = standings_by_id.get(fact.id) or ()
        played = [row for row in rows if row.matches > 0]
        leader = played[0] if played else None
        state = tournament_state(fact.id, current)
        summaries.append(
            TournamentSummary(
                id=fact.id, name=tournament_name(fact.id, fact.name), state=state,
                started_at=fact.started_at or fact.created_at,
                ended_at=None if state != "finished" else (fact.ended_at or fact.last_match_ended_at),
                rounds_played=fact.rounds_played,
                rounds_planned=int(current.get("rounds_total") or 0) or fact.rounds_planned if fact.id == current.get("id") else fact.rounds_planned,
                teams=len(played) or len(rows), leader=leader.slot if leader else None, leader_name=leader.name if leader else None,
                leader_color=roster_color(leader.slot, None, *(() if colors is None else (colors,))) if leader else None,
                href=tournament_href(fact.id),
                current_round=int(current.get("round") or 0) or None if state != "finished" else None,
                stage=str(current.get("stage") or "") or None if state != "finished" else None,
            )
        )
    return sorted(summaries, key=lambda summary: (summary.state != "finished", summary.started_at or "", summary.id), reverse=True)


def summary_to_json(summary: TournamentSummary) -> dict[str, Any]:
    return asdict(summary)


# ---- one tournament ------------------------------------------------------------------------------


def leaderboard_row(row: tr.StandingRow, color: str | None, tournament_id: str | None = None) -> dict[str, Any]:
    """One leaderboard line: the ranking columns first, then what a team page links to. Pure."""
    return {
        "rank": row.rank, "slot": row.slot, "name": row.name, "color": color, "members": list(row.members),
        "rounds_won": row.rounds_won, "points": row.points, "infantry_killed": row.infantry_killed,
        "civilians_killed": row.civilians_killed, "civic_centres_destroyed": row.civic_centres_destroyed,
        "matches": row.matches, "placements": [result.placement for result in sorted(row.rounds, key=lambda result: result.round or 0)],
        "team_href": f"/tournaments/{tournament_id}/team/{row.slot}" if tournament_id else f"/team/{row.slot}",
    }


def running_totals(
    rows: Iterable[tr.ResultRow], tournament_id: str, rounds: Sequence[int], kind: str = "live",
) -> dict[str, dict[str, list[int]]]:
    """slot -> metric -> the running total after each round in `rounds` (a round a team sat out adds 0). Pure.

    rounds_won counts wins; the kill metrics sum what was measured (unmeasured counts as 0 on a chart)."""
    per_round: dict[str, dict[int, dict[str, int]]] = {}
    for row in rows:
        if row.kind != kind or row.tournament_id != tournament_id or row.round is None:
            continue
        cell = per_round.setdefault(row.slot, {}).setdefault(int(row.round), {name: 0 for name, _ in CHART_METRICS})
        cell["rounds_won"] += int(tr.is_win(row))
        for name, _ in CHART_METRICS[1:]:
            cell[name] += int(getattr(row, name) or 0)
    totals: dict[str, dict[str, list[int]]] = {}
    for slot, by_round in per_round.items():
        series = {name: [] for name, _ in CHART_METRICS}
        running = {name: 0 for name, _ in CHART_METRICS}
        for round_no in rounds:
            for name in running:
                running[name] += (by_round.get(round_no) or {}).get(name, 0)
                series[name].append(running[name])
        totals[slot] = series
    return totals


@dataclass(frozen=True)
class RoundMatch:
    round: int
    match_id: str
    winner: str | None
    ended_by: str | None
    duration_s: float | None
    started_at: str | None
    ended_at: str | None
    map: str | None


def round_rows(matches: Sequence[RoundMatch], names: Mapping[str, str], revealed_through: int | None) -> list[dict[str, Any]]:
    """One accordion row per ended round, oldest first; a round of the running tournament only once revealed. Pure."""
    rows = []
    for match in sorted(matches, key=lambda match: match.round):
        if revealed_through is not None and match.round > revealed_through:
            continue
        rows.append({
            **asdict(match), "winner_name": names.get(match.winner or "") or (match.winner.title() if match.winner else None),
            "winner_color": roster_color(match.winner, None) if match.winner else None,
            "how": how_it_ended(match.ended_by, match.winner),
        })
    return rows


def how_it_ended(ended_by: str | None, winner: str | None) -> str:
    """Plain words for how a match ended. Pure."""
    if ended_by == "cap":
        return "Time cap: score tiebreak"
    if ended_by in ("conquest", "victory", "win") or (winner and ended_by is None):
        return "Conquest"
    if ended_by == "admin" and winner:
        return "Ended by organiser: score tiebreak"
    if ended_by in ("admin", "stopped", "aborted"):
        return "Stopped by the organiser"
    return (ended_by or "Ended").replace("_", " ").capitalize()


def tournament_payload(
    tournament_id: str,
    summary: TournamentSummary | None,
    standings: Sequence[tr.StandingRow],
    rows: Sequence[tr.ResultRow],
    matches: Sequence[RoundMatch],
    revealed_through: int | None,
) -> dict[str, Any]:
    """GET /api/tournaments/<id>: leaderboard, charts, rounds, teams. Pure."""
    names = {row.slot: row.name for row in standings}
    rounds = round_rows(matches, names, revealed_through)
    round_numbers = [row["round"] for row in rounds]
    shown = set(round_numbers)
    visible_rows = [row for row in rows if row.round in shown]
    # Standings of a running tournament stay what the standings API says (results land when a match ends).
    totals = running_totals(visible_rows, tournament_id, round_numbers)
    leaderboard = [leaderboard_row(row, roster_color(row.slot, None), tournament_id) for row in standings]
    return {
        "id": tournament_id,
        "summary": summary_to_json(summary) if summary else None,
        "ranking_rule": tr.RANKING_RULE,
        "leaderboard": leaderboard,
        "charts": {
            "rounds": round_numbers,
            "metrics": [{"id": name, "label": label} for name, label in CHART_METRICS],
            "teams": [
                {"slot": row["slot"], "name": row["name"], "color": row["color"], "series": totals.get(row["slot"]) or {name: [0] * len(round_numbers) for name, _ in CHART_METRICS}}
                for row in leaderboard
            ],
        },
        "rounds": rounds,
        "teams": [{"slot": row["slot"], "name": row["name"], "color": row["color"], "members": row["members"], "href": row["team_href"]} for row in leaderboard],
    }


# ---- one round's summary -------------------------------------------------------------------------


def round_team_entry(team: Mapping[str, Any], points: int | None, prompt: Mapping[str, Any] | None, bot: Mapping[str, Any] | None, rejects: int) -> dict[str, Any]:
    """One team in one round: its place, the main metrics, the grouped stats, its prompt and bot. Pure."""
    groups = [
        {"title": title, "stats": [{"id": name, "label": label, "value": team.get(name)} for name, label in fields]}
        for title, fields in ROUND_STAT_GROUPS
    ]
    return {
        "slot": team.get("slot"), "name": team.get("nation") or str(team.get("slot") or "").title(), "color": team.get("color"),
        "placement": team.get("placement"), "points": points, "result": team.get("result"), "round_won": team.get("round_won"),
        "eliminated_t": team.get("eliminated_t"),
        "infantry_killed": team.get("infantry_killed"), "civilians_killed": team.get("civilians_killed"),
        "civic_centres_destroyed": team.get("civic_centres_destroyed"),
        "groups": groups, "prompt": dict(prompt) if prompt else None, "bot": dict(bot) if bot else None, "rejects": rejects,
        "team_href": f"/team/{team.get('slot')}",
    }


def bot_summary(bot: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """A bots-API entry cut to what the accordion lists: where it came from, its files' names and sizes, and the
    link that serves their source (fetched only when someone unfolds it). Pure."""
    if not bot:
        return None
    return {
        "source": bot.get("source"), "uploaded_by": bot.get("uploaded_by"), "code_api": bot.get("code_api"),
        "files": [{"path": item.get("path"), "bytes": item.get("bytes"), "note": item.get("note")} for item in bot.get("files") or []],
    }


def round_summary_payload(
    tournament_id: str,
    match: RoundMatch,
    teams: Sequence[Mapping[str, Any]],
    points_by_slot: Mapping[str, int],
    prompts_by_slot: Mapping[str, Mapping[str, Any]],
    bots_by_slot: Mapping[str, Mapping[str, Any]],
    rejects_by_slot: Mapping[str, int],
    is_current: bool,
    bots_note: str | None,
) -> dict[str, Any]:
    """GET /api/tournaments/<id>/rounds/<n>. Pure."""
    entries = [
        round_team_entry(team, points_by_slot.get(str(team.get("slot"))), prompts_by_slot.get(str(team.get("slot"))),
                         bot_summary(bots_by_slot.get(str(team.get("slot")))), rejects_by_slot.get(str(team.get("slot")), 0))
        for team in teams
    ]
    entries = [{**entry, "team_href": f"/tournaments/{tournament_id}/team/{entry['slot']}"} for entry in entries]
    winner = next((entry for entry in entries if entry["slot"] == match.winner), None)
    return {
        "tournament_id": tournament_id, "round": match.round,
        "match": {**asdict(match), "how": how_it_ended(match.ended_by, match.winner),
                  "winner_name": winner["name"] if winner else None, "winner_color": winner["color"] if winner else None},
        "teams": entries,
        "bots_note": bots_note,
        # The round page (replay lane) takes ?tournament=<id> and opens its replay at #replay.
        "links": {"page": f"/rounds/{match.round}?tournament={tournament_id}#replay", "replay": f"/api/replays/{match.match_id}.zip"},
    }


def prompt_entry(prompt: Any | None, played: str) -> dict[str, Any] | None:
    """A prompt row for the accordion (text, who sent it, when). Pure."""
    if prompt is None:
        return {"text": None, "by": None, "sent": None, "played": played}
    return {"text": prompt.text, "by": prompt.name, "sent": prompt.time, "played": played}


# ---- I/O: the history database, read-only ------------------------------------------------------------


def hidden_tournament_ids(connection: sqlite3.Connection) -> set[str]:
    """Tournaments the admin archived (hidden_at set, migration 013, in either table): they leave /tournaments."""
    hidden: set[str] = set()
    for table in ("tournaments", "tournament_plans"):
        if tr.has_table(connection, table) and "hidden_at" in tr.present_columns(connection, table):
            hidden.update(str(row[0]) for row in connection.execute(f"SELECT id FROM {table} WHERE hidden_at IS NOT NULL"))
    return hidden


def load_tournament_facts(connection: sqlite3.Connection, include_hidden: bool = False) -> list[TournamentFacts]:
    """Every tournament the database knows: the tournaments table, the saved plans and the matches.
    Archived (hidden) ones are left out unless asked for: a direct link to one still opens."""
    found: dict[str, dict[str, Any]] = {}
    hidden = set() if include_hidden else hidden_tournament_ids(connection)

    def note(tournament_id: str | None, **values: Any) -> None:
        if not tournament_id:
            return
        entry = found.setdefault(str(tournament_id), {})
        for key, value in values.items():
            if value is not None and entry.get(key) is None:
                entry[key] = value

    if tr.has_table(connection, "tournaments"):
        for row in connection.execute("SELECT id, name, created_at, started_at, ended_at, settings_json FROM tournaments"):
            note(row[0], name=row[1], created_at=row[2], started_at=row[3], ended_at=row[4])
    if tr.has_table(connection, "tournament_plans"):
        columns = tr.present_columns(connection, "tournament_plans")
        finished = "finished_at" if "finished_at" in columns else "NULL"
        plan_name = "name" if "name" in columns else "NULL"  # the admin lane's tournament name, set at creation
        for row in connection.execute(f"SELECT id, created_at, started_at, {finished}, rounds, {plan_name} FROM tournament_plans"):
            note(row[0], created_at=row[1], started_at=row[2], ended_at=row[3], rounds_planned=row[4], name=row[5] or None)
    played: dict[str, tuple[int, str | None, str | None]] = {}
    if tr.has_table(connection, "matches") and "tournament_id" in tr.present_columns(connection, "matches"):
        for row in connection.execute(
            "SELECT tournament_id, COUNT(DISTINCT round), MIN(started_at), MAX(ended_at) FROM matches "
            "WHERE kind = 'live' AND status = 'ended' AND tournament_id IS NOT NULL GROUP BY tournament_id"
        ):
            note(row[0], started_at=row[2])
            played[str(row[0])] = (int(row[1] or 0), row[2], row[3])
    return [
        TournamentFacts(
            id=tournament_id, name=str(entry.get("name") or ""), created_at=entry.get("created_at"),
            started_at=entry.get("started_at"), ended_at=entry.get("ended_at"),
            rounds_planned=int(entry["rounds_planned"]) if entry.get("rounds_planned") else None,
            rounds_played=played.get(tournament_id, (0, None, None))[0], last_match_ended_at=played.get(tournament_id, (0, None, None))[2],
        )
        for tournament_id, entry in found.items()
        if tournament_id not in hidden
    ]


ORGANISER_END_TEXT = "ended by the organiser"  # runner/service.py writes this runner event on End match


def organiser_ended_matches(connection: sqlite3.Connection, tournament_id: str) -> set[str]:
    """Matches of this tournament the organiser ended (End match). matches.ended_by stores 'cap' for them (its CHECK
    allows only 'win' and 'cap'; both are the score tiebreak); their runner event tells them apart."""
    if not tr.has_table(connection, "events"):
        return set()
    return {str(row[0]) for row in connection.execute(
        "SELECT DISTINCT e.match FROM events e JOIN matches m ON m.id = e.match "
        "WHERE m.tournament_id = ? AND e.kind = 'runner' AND e.text LIKE ?", (tournament_id, ORGANISER_END_TEXT + ":%"))}


def load_round_matches(connection: sqlite3.Connection, tournament_id: str) -> list[RoundMatch]:
    """Each round's main match of this tournament (the newest ended `live` match of the round). Only this tournament."""
    if not tr.has_table(connection, "matches"):
        return []
    newest: dict[int, RoundMatch] = {}
    organiser_ended = organiser_ended_matches(connection, tournament_id)
    for row in connection.execute(
        "SELECT id, round, winner_team, ended_by, duration_s, started_at, ended_at, map FROM matches "
        "WHERE tournament_id = ? AND kind = 'live' AND status = 'ended' AND round IS NOT NULL ORDER BY ended_at, id",
        (tournament_id,),
    ):
        newest[int(row[1])] = RoundMatch(
            round=int(row[1]), match_id=str(row[0]), winner=row[2],
            ended_by="admin" if row[3] == "cap" and str(row[0]) in organiser_ended else row[3],
            duration_s=float(row[4]) if row[4] is not None else None, started_at=row[5], ended_at=row[6], map=row[7],
        )
    return list(newest.values())


def load_rejects_count(connection: sqlite3.Connection, match_id: str) -> dict[str, int]:
    """slot -> how many orders the runner rejected in that match."""
    if not tr.has_table(connection, "events"):
        return {}
    return {
        str(row[0]): int(row[1])
        for row in connection.execute(
            "SELECT team, COUNT(*) FROM events WHERE match = ? AND kind = 'bot' AND team IS NOT NULL "
            "AND lower(text) LIKE 'order rejected:%' GROUP BY team", (match_id,),
        )
    }


def data_stamp(connection: sqlite3.Connection) -> tuple[int, str | None]:
    """Changes whenever a match ends: (ended matches, newest end). The cache key for tournament payloads."""
    if not tr.has_table(connection, "matches"):
        return (0, None)
    row = connection.execute("SELECT COUNT(*), MAX(ended_at) FROM matches WHERE status = 'ended'").fetchone()
    return (int(row[0] or 0), row[1])


def listing_stamp(connection: sqlite3.Connection) -> tuple[Any, ...]:
    """Changes whenever a match ends, a tournament is archived or one is made or renamed: the cache key for the list
    and the tournament payloads. A finished tournament's list is cached until this changes, so an archive must show."""
    names: tuple[tuple[str, str], ...] = ()
    for table in ("tournaments", "tournament_plans"):
        if tr.has_table(connection, table) and "name" in tr.present_columns(connection, table):
            names += tuple((str(row[0]), str(row[1] or "")) for row in connection.execute(f"SELECT id, name FROM {table} ORDER BY id"))
    return (data_stamp(connection), tuple(sorted(hidden_tournament_ids(connection))), names)


def load_round_teams(connection: sqlite3.Connection, match_id: str, all_rows: Sequence[tr.ResultRow]) -> list[dict[str, Any]]:
    """Every team that played one match, with the engine's stats and ours (web.round_reveal's merge), ranked."""
    from web import round_reveal as rv

    slot_columns = rv.has_columns(connection, "teams")
    team_column = ", workshop_team_id" if "workshop_team_id" in slot_columns else ""
    slots = [dict(row) for row in connection.execute(f"SELECT slug, name, color, civ, player_id{team_column} FROM teams WHERE match_id = ? ORDER BY player_id", (match_id,))]
    for slot in slots:
        slot["color"] = roster_color(slot["slug"], slot.get("color"))
    history_rows = (
        {str(row["slug"]): dict(row) for row in connection.execute("SELECT * FROM history_results WHERE match_id = ?", (match_id,))}
        if tr.has_table(connection, "history_results") else {}
    )
    result_rows = {row.slot: asdict(row) for row in all_rows if row.match_id == match_id}
    return rv.merge_team_stats(slots, history_rows, result_rows, rv.load_people(connection), tr.version_numbers(all_rows))


# ---- a team's prompts in one tournament (the team view) ------------------------------------------------


def prompt_submission(prompt: Any, generation: Any | None, is_revealed: bool, is_played: bool) -> dict[str, Any]:
    """One submission: who, when, what (once its round is revealed), whether it played, what the agent made. Pure."""
    built = None
    if generation is not None:
        built = {
            "status": generation.status, "reason": generation.reason, "sha": generation.sha, "time": generation.time,
            "seconds": generation.seconds, "usd": generation.usd, "attempts": generation.attempts,
        }
    is_code_shown = is_revealed and generation is not None and generation.status == "ready" and bool(generation.upload_id)
    return {
        "id": prompt.id, "round": prompt.round, "name": prompt.name, "sent": prompt.time,
        "text": prompt.text if is_revealed else None,
        "hidden": None if is_revealed else f"shown to everyone when match {prompt.round} ends",
        "played": is_played, "generation": built,
        "code_api": f"/api/prompts/code?team={prompt.team}&prompt_id={prompt.id}" if is_code_shown else None,
    }


def played_prompt_id(
    round_prompts: Sequence[Any], pin_upload_id: str | None, generations: Sequence[Any], is_round_over: bool,
    pin_source: str | None = None,
) -> str | None:
    """Which submission played a round: the one whose bot was pinned; without a pin record, the last one the
    agent built before the round ended (else the last one sent). None before the round is over, and when the
    pin says the starter played (a prompt whose bot was ready only after the start did not play). Pure."""
    if not is_round_over or not round_prompts or (pin_source and pin_source != "bot"):
        return None
    ids = {prompt.id for prompt in round_prompts}
    if pin_upload_id:
        for generation in reversed(list(generations)):
            if generation.status == "ready" and generation.upload_id == pin_upload_id and generation.prompt_id in ids:
                return generation.prompt_id
        return None
    ready = {generation.prompt_id for generation in generations if generation.status == "ready" and generation.prompt_id in ids}
    ordered = sorted(round_prompts, key=lambda prompt: prompt.time)
    built = [prompt for prompt in ordered if prompt.id in ready]
    return (built or ordered)[-1].id


def team_prompts_payload(
    tournament_id: str,
    team: str,
    prompts: Sequence[Any],
    generations: Sequence[Any],
    pins_by_round: Mapping[int, Mapping[str, Any]],
    results_by_round: Mapping[int, Mapping[str, Any]],
    revealed_through: int | None,
    rounds_over: Iterable[int],
) -> dict[str, Any]:
    """GET /api/tournaments/<id>/prompts?team=: every submission of one team, grouped by round, newest round first. Pure.

    `revealed_through` None means the whole tournament is over (every text shows)."""
    from web.prompt_store import bot_prompt_round, latest_generations

    newest = latest_generations(generations)
    over = set(rounds_over)
    by_round: dict[int, list[Any]] = {}
    for prompt in prompts:
        by_round.setdefault(int(prompt.round), []).append(prompt)
    rounds = []
    for round_no in sorted(set(by_round) | set(results_by_round), reverse=True):
        round_prompts = sorted(by_round.get(round_no, []), key=lambda prompt: prompt.time, reverse=True)
        is_revealed = revealed_through is None or round_no <= revealed_through
        pin = pins_by_round.get(round_no) or {}
        played = played_prompt_id(round_prompts, pin.get("upload_id"), generations, round_no in over, pin.get("source"))
        rounds.append({
            "round": round_no,
            "is_revealed": is_revealed,
            "result": dict(results_by_round[round_no]) if round_no in results_by_round else None,
            "played_source": pin.get("source"),
            "played_bot_round": bot_prompt_round(pin, prompts, generations),  # 'the round 1 bot played again'
            "submissions": [prompt_submission(prompt, newest.get(prompt.id), is_revealed, prompt.id == played) for prompt in round_prompts],
        })
    return {"tournament_id": tournament_id, "team": team, "rounds": rounds}
