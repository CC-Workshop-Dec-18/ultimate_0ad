"""Diplomacy and tribute against the live game: checks the engine would fail silently, and event text.

0 A.D. drops a `diplomacy` command during the ceasefire or when teams are locked, ignores stances
toward a defeated player, and drops a `tribute` the sender cannot pay, all without a word. The runner
checks these first so a bot sees the reason on its rejects feed. Stances are one-way in 0 A.D.: my
stance toward you and yours toward me are separate. Everything here is pure.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from arena.stances import RESOURCES, STANCES, stance_text, tribute_text

__all__ = ["RESOURCES", "STANCES", "GameRules", "Refusal", "StanceChange", "check_commands", "is_out",
           "player_rows", "stance_changes", "stance_matrix", "stance_of", "stance_text", "tribute_text"]


@dataclass(frozen=True)
class GameRules:
    """What the match allows right now: the ceasefire length (game seconds) and team locking."""

    ceasefire_s: float = 0.0
    teams_locked: bool = False


@dataclass(frozen=True)
class Refusal:
    command: dict[str, Any]
    reason: str


def _flag(row: Mapping[str, Any], key: str, other: int) -> bool:
    flags = row.get(key) or []
    return isinstance(flags, Sequence) and 0 <= other < len(flags) and bool(flags[other])


def stance_of(row: Mapping[str, Any], other: int) -> str:
    """The stance the player in `row` holds toward player `other`: ally, neutral or enemy."""
    if _flag(row, "isEnemy", other):
        return "enemy"
    if _flag(row, "isAlly", other):
        return "ally"
    return "neutral"


def player_rows(raw: Mapping[str, Any]) -> dict[int, Mapping[str, Any]]:
    """`raw["players"]` (a list indexed by player id, or a dict) as `{player id: row}`."""
    players = raw.get("players") or []
    if isinstance(players, Mapping):
        return {int(k): v for k, v in players.items() if str(k).lstrip("-").isdigit() and isinstance(v, Mapping)}
    return {i: row for i, row in enumerate(players) if isinstance(row, Mapping)}


def is_out(row: Mapping[str, Any] | None) -> bool:
    return str((row or {}).get("state") or "active") == "defeated"


def stance_matrix(rows: Mapping[int, Mapping[str, Any]], player_ids: Sequence[int]) -> dict[tuple[int, int], str]:
    """`{(a, b): stance of a toward b}` for every pair of match players."""
    return {(a, b): stance_of(rows.get(a) or {}, b) for a in player_ids for b in player_ids if a != b}


@dataclass(frozen=True)
class StanceChange:
    actor: int
    other: int
    before: str
    after: str
    text: str


def stance_changes(
    before: Mapping[tuple[int, int], str], after: Mapping[tuple[int, int], str], names: Mapping[int, str]
) -> list[StanceChange]:
    """Every one-way stance that changed between two ticks, with its sentence."""
    changes = []
    for pair, stance in sorted(after.items()):
        old = before.get(pair)
        if old is None or old == stance:
            continue
        actor, other = pair
        text = stance_text(names.get(actor, f"player {actor}"), names.get(other, f"player {other}"), old, stance)
        changes.append(StanceChange(actor, other, old, stance, text))
    return changes


def _clock(seconds: float) -> str:
    seconds = max(0, int(round(seconds)))
    return f"{seconds // 60}:{seconds % 60:02d}"


def check_commands(
    commands: Sequence[dict[str, Any]],
    *,
    player_id: int,
    rows: Mapping[int, Mapping[str, Any]],
    t_game: float,
    rules: GameRules,
    names: Mapping[int, str],
) -> tuple[list[dict[str, Any]], list[Refusal]]:
    """Keep the commands the engine will carry out; refuse the diplomacy and tribute ones it would drop.

    Tribute is checked against what the sender holds, after the tributes earlier in the same batch.
    """
    me = rows.get(player_id) or {}
    left = {k: float((me.get("resourceCounts") or {}).get(k) or 0) for k in RESOURCES}
    kept: list[dict[str, Any]] = []
    refused: list[Refusal] = []
    for command in commands:
        kind = command.get("type")
        if kind not in ("diplomacy", "tribute"):
            kept.append(command)
            continue
        target = int(command["player"])
        name = names.get(target, f"player {target}")
        if is_out(rows.get(target)):
            refused.append(Refusal(command, f"{kind} to {name}: they are defeated"))
            continue
        if kind == "diplomacy":
            if rules.teams_locked:
                refused.append(Refusal(command, "diplomacy: teams are locked in this match"))
            elif t_game < rules.ceasefire_s:
                refused.append(Refusal(command, f"diplomacy: no changes during the ceasefire (until {_clock(rules.ceasefire_s)})"))
            else:
                kept.append(command)
            continue
        amounts = command.get("amounts") or {}
        short = [f"{int(v)} {k} (you have {int(left.get(k, 0))})" for k, v in amounts.items() if float(v) > left.get(k, 0)]
        if short:
            refused.append(Refusal(command, f"tribute to {name}: not enough " + ", ".join(short)))
            continue
        for k, v in amounts.items():
            left[k] = left.get(k, 0) - float(v)
        kept.append(command)
    return kept, refused
