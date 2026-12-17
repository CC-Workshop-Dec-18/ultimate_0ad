"""Cumulative killed / lost from real unit deaths.

Runner stats are often left at 0. Spectator standings count units that vanish
(or drop to hp 0) between snapshots, and take a lower bound from the kill log.
Killers come from the engine or runner. Vanished units are held briefly and
merged with a runner kill line when it arrives; otherwise the feed says
"N soldiers lost", never "unknown killed". Frozen dataclasses; pure `with_snapshot`.
"""

from __future__ import annotations

import re
import uuid
from collections import Counter
from dataclasses import dataclass, field, is_dataclass, replace
from typing import Any, Mapping

_COUNT_RE = re.compile(r"(\d+)")
_BLANK_FILL_TEXT = re.compile(r"^.+?\s+killed\s+\d+\s+soldiers?\s*$", re.I)
_KILL_CREDIT = re.compile(r"\b(killed|wiped|razed)\b", re.I)
_CREDIT_HEAD = re.compile(r"^(?P<who>.+?)\s+(?P<verb>killed|wiped|razed)\s+(?P<rest>.*)$", re.I)
_BLANK_REST = re.compile(r"^\d+\s+soldiers?\s*$", re.I)
_OUR_EVENT_ID = re.compile(r".+-\d+-kill$")
_SOLDIER_TEAM = re.compile(r"(\d+)\s+(\S+)\s+soldier\(s\)", re.I)
_SOLDIER_BARE = re.compile(r"(\d+)\s+soldier\(s\)", re.I)
_UNKNOWN_KILL = re.compile(r"^\s*unknown\s+killed\s+(.+?)\s*$", re.I)
_LOST_LINE = re.compile(r"^(\d+)\s+(?:(.+?)\s+)?soldiers?\s+lost\s*$", re.I)
_KILLED_VICTIM = re.compile(r"killed\s+(\d+)\s+(?:(.+?)\s+)?soldiers?\s*$", re.I)
_MINTED_HEX = re.compile(r"^[0-9a-f]{8,14}$", re.I)
STEP_SECONDS = 0.2
HOLD_SNAPS = 1
HOLD_SECONDS = 1.5
PLACEHOLDER_MATCH = frozenset({"", "a", "match", "default", "none"})


def is_placeholder_match(match: str | None) -> bool:
    return str(match or "").strip().lower() in PLACEHOLDER_MATCH


def runner_run_id(snap: Mapping[str, Any] | None) -> str:
    """Id the runner named. Minted hex fragments and placeholder 'A' are not shown."""
    snap = snap or {}
    for key in ("match_id", "run_id", "game_id", "session", "matchId", "runId"):
        v = str(snap.get(key) or "").strip()
        if v and not is_placeholder_match(v) and not _MINTED_HEX.match(v):
            return v
    return ""


def match_id_of(snap: Mapping[str, Any] | None) -> str:
    """Identity for DeathBook reset. Hex run ids count; placeholders do not.

    Display still hides minted hex via `runner_run_id`. A real engine id that
    happens to look like hex must still start a new book.
    """
    snap = snap or {}
    for key in ("match_id", "run_id", "game_id", "session", "matchId", "runId"):
        v = str(snap.get(key) or "").strip()
        if v and not is_placeholder_match(v):
            return v
    v = str(snap.get("match") or "").strip()
    if v and not is_placeholder_match(v):
        return v
    return ""


def fresh_match_id(raw: str | None = None) -> str:
    v = str(raw or "").strip()
    if v and not is_placeholder_match(v):
        return v
    return uuid.uuid4().hex[:12]


def title_team(who: str) -> str:
    """Display casing for a team slug ('beta' → 'Beta'). Leaves 'Gaul' alone."""
    s = str(who or "").strip()
    if not s or s.lower() in ("a soldier", "soldier", "soldiers", "someone", "unknown"):
        return ""
    if s.islower():
        return s[:1].upper() + s[1:]
    return s


def display_team_name(teams: list[Mapping[str, Any]] | None, raw: str) -> str:
    needle = str(raw or "").strip()
    if not needle or needle.lower() in ("unknown", "someone", "a soldier"):
        return ""
    low = needle.lower()
    for team in teams or []:
        for key in (team.get("name"), team.get("team"), team.get("slug"), team.get("civ")):
            if str(key or "").strip().lower() == low:
                return str(team.get("name") or team.get("team") or key)
    return title_team(needle) or needle


def recase_team_names(text: str, teams: list[Mapping[str, Any]] | None = None) -> str:
    s = str(text or "")
    rows = sorted(
        teams or [],
        key=lambda t: len(str(t.get("name") or t.get("team") or "")),
        reverse=True,
    )
    for team in rows:
        name = str(team.get("name") or "").strip()
        slug = str(team.get("team") or "").strip()
        if not name:
            continue
        for token in dict.fromkeys([slug, name]):
            if not token:
                continue
            s = re.sub(rf"\b{re.escape(token)}\b", name, s, flags=re.I)
    m = _LOST_LINE.match(s)
    if m and m.group(2) and m.group(2).islower():
        s = f"{m.group(1)} {title_team(m.group(2))} {('soldier' if int(m.group(1)) == 1 else 'soldiers')} lost"
    return s


def soldiers_phrase(n: int, who: str = "") -> str:
    n = int(n)
    unit = "soldier" if n == 1 else "soldiers"
    who = title_team(str(who or "").strip())
    if not who or who.lower() in ("a soldier", "soldier", "soldiers", "someone"):
        return f"{n} {unit}"
    return f"{n} {who} {unit}"


def rewrite_unknown_kill(text: str) -> str:
    """Turn leftover 'unknown killed 1 Gaul soldier' into '1 Gaul soldier lost'."""
    s = str(text or "")
    m = _UNKNOWN_KILL.match(s)
    if not m:
        return s
    rest = m.group(1).strip()
    if rest.lower().endswith(" lost"):
        rest = rest[: -len(" lost")].strip()
    lost = _LOST_LINE.match(rest + " lost") or _LOST_LINE.match(rest)
    if lost:
        n = lost.group(1)
        who = title_team(lost.group(2) or "")
        unit = "soldier" if int(n) == 1 else "soldiers"
        return f"{n} {who} {unit} lost" if who else f"{n} {unit} lost"
    who_m = re.match(r"^(\d+)\s+(.+?)\s+(soldiers?)$", rest, re.I)
    if who_m:
        who = title_team(who_m.group(2))
        return f"{who_m.group(1)} {who} {who_m.group(3)} lost" if who else f"{who_m.group(1)} {who_m.group(3)} lost"
    return f"{rest} lost"


def is_loss_line(text: str) -> bool:
    s = str(text or "").strip().lower()
    return s.endswith(" lost") and "killed" not in s


def is_kill_credit_line(text: str) -> bool:
    """True for killed / wiped / razed credit lines, never for 'N soldiers lost'."""
    s = str(text or "")
    if not s or is_loss_line(s):
        return False
    return bool(_KILL_CREDIT.search(s))


def victim_key_from_text(text: str) -> str:
    s = str(text or "").strip()
    m = _LOST_LINE.match(s)
    if m:
        return str(m.group(2) or "").strip().lower()
    m = _KILLED_VICTIM.search(s)
    if m:
        return str(m.group(2) or "").strip().lower()
    return ""


def _row_text(row: Any) -> str:
    if isinstance(row, Mapping):
        return str(row.get("text") or "")
    return str(getattr(row, "text", "") or "")


def _row_data(row: Any) -> dict[str, Any]:
    if isinstance(row, Mapping):
        data = row.get("data")
        if isinstance(data, Mapping):
            return dict(data)
        return {}
    data = getattr(row, "data", ()) or ()
    return dict(data) if not isinstance(data, Mapping) else dict(data)


def _row_victim(row: Any) -> str:
    if isinstance(row, Mapping):
        vic = str(row.get("victim") or "")
        if vic:
            return vic
        return str(_row_data(row).get("victim") or "")
    return str(_row_data(row).get("victim") or "")


def _row_t(row: Any) -> float:
    if isinstance(row, Mapping):
        return parse_t(row.get("t"))
    return parse_t(getattr(row, "t", 0))


def _row_killer(row: Any) -> str:
    if isinstance(row, Mapping):
        killer = str(row.get("killer") or row.get("team") or "").lower()
        if killer:
            return killer
        return str(_row_data(row).get("killer") or "").lower()
    return str(_row_data(row).get("killer") or getattr(row, "team", None) or "").lower()


def _row_eid(row: Any) -> str:
    if isinstance(row, Mapping):
        raw = row.get("id") or row.get("event_id") or row.get("kill_id")
        if raw in (None, ""):
            raw = _row_data(row).get("id") or _row_data(row).get("seq")
    else:
        raw = getattr(row, "id", None)
    s = str(raw or "").strip()
    if not s or _OUR_EVENT_ID.match(s) or s.startswith("fill:") or s.startswith("kill:"):
        return ""
    return s


def _team_aliases(teams: list[Mapping[str, Any]] | None) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    for team in teams or []:
        slug = str(team.get("team") or "").strip()
        name = str(team.get("name") or slug).strip()
        civ = str(team.get("civ") or "").strip()
        canon = (slug or name).lower()
        if not canon:
            continue
        aliases: list[str] = []
        for raw in (name, slug, civ):
            if raw:
                aliases.append(raw.lower())
        stem = name.lower()[:-1] if name.lower().endswith("s") and len(name) > 3 else name.lower()
        aliases.append(stem)
        aliases.append(stem + "ian")
        aliases.append(name.lower() + "ian")
        aliases.append(name.lower() + "ish")
        for alias in dict.fromkeys(a for a in aliases if a):
            rows.append((alias, canon))
    rows.sort(key=lambda x: len(x[0]), reverse=True)
    return rows


def _actors_from_text(text: str, teams: list[Mapping[str, Any]] | None) -> tuple[str, str]:
    """Killer and victim slugs from a credit line when the runner omitted fields."""
    m = _CREDIT_HEAD.match(str(text or "").strip())
    if not m:
        return "", ""
    who = m.group("who").strip()
    rest = m.group("rest").strip()
    aliases = _team_aliases(teams)
    killer = ""
    who_l = who.lower()
    for alias, canon in aliases:
        if who_l == alias or re.search(rf"\b{re.escape(alias)}\b", who_l):
            killer = canon
            break
    if not killer:
        killer = who_l
    if _BLANK_REST.match(rest):
        return killer, ""
    victim = ""
    rest_l = rest.lower()
    for alias, canon in aliases:
        if canon == killer:
            continue
        if re.search(rf"\b{re.escape(alias)}\b", rest_l):
            victim = canon
            break
    if not victim:
        who_m = re.match(r"^\d+\s+(\S+)", rest)
        token = (who_m.group(1) if who_m else "").lower()
        if token and token not in ("soldiers", "soldier", "an", "a"):
            victim = token
    return killer, victim


def _named_victim(row: Any) -> str:
    return str(_row_victim(row) or victim_key_from_text(_row_text(row)) or "").strip().lower()


def _is_blank_fill_row(row: Any) -> bool:
    """True for gap fills ('X killed N soldiers') with no verifiable victim."""
    text = _row_text(row).strip()
    if not text or is_loss_line(text) or not _BLANK_FILL_TEXT.match(text):
        return False
    return not _named_victim(row)


def _with_text(row: Any, text: str) -> Any:
    if isinstance(row, Mapping):
        out = dict(row)
        out["text"] = text
        return out
    if is_dataclass(row) and not isinstance(row, type):
        return replace(row, text=text)
    return row


def _blank_fill_text(row: Any, n: int) -> str:
    text = _row_text(row)
    m = re.match(r"^(.+?)\s+killed\s+\d+\s+soldiers?\s*$", text, re.I)
    if m:
        return f"{m.group(1)} killed {soldiers_phrase(n)}"
    return re.sub(r"(killed\s+)\d+", rf"\g<1>{n}", text, count=1, flags=re.I)


def _row_player(row: Any) -> int | None:
    if isinstance(row, Mapping):
        raw = row.get("player")
    else:
        raw = getattr(row, "player", None)
    if raw is None or raw == "":
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _killer_pid(row: Any, idx: Mapping[str, int]) -> int | None:
    killer = _row_killer(row)
    if killer and killer in idx:
        return idx[killer]
    return _row_player(row)


def _kill_verb(text: str) -> str:
    m = _KILL_CREDIT.search(text or "")
    return (m.group(1).lower() if m else "killed")


def _team_names(teams: list[Mapping[str, Any]]) -> dict[int, tuple[str, str]]:
    names: dict[int, tuple[str, str]] = {}
    for team in teams:
        try:
            pid = int(team["player"])
        except (KeyError, TypeError, ValueError):
            continue
        names[pid] = (str(team.get("team") or ""), str(team.get("name") or team.get("team") or "Unknown"))
    return names


@dataclass(frozen=True)
class KillLine:
    """One append-only kill-credit row: a named line or a blank remainder fill."""

    t: float
    killer: str
    victim: str
    player: int | None
    n: int
    text: str
    verb: str
    blank: bool
    step: int | None = None
    id: str = ""

    def as_kill(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "t": self.t,
            "killer": self.killer,
            "victim": self.victim,
            "player": self.player,
            "kind": "kill",
            "text": self.text,
            "team": self.killer,
            "step": self.step,
        }

    def as_feed(self) -> dict[str, Any]:
        row = self.as_kill()
        row["kind"] = "kill"
        return row

    def as_event(self, *, match: str = "", seq: int = 0) -> dict[str, Any]:
        return {
            "id": self.id or f"{match}-{seq}-kill",
            "match": match,
            "t": self.t,
            "kind": "kill",
            "text": self.text,
            "team": self.killer or None,
            "player": self.player,
            "data": {"killer": self.killer, "victim": self.victim, "verb": self.verb, "n": str(self.n)},
            "step": self.step,
            "rejected": False,
        }


@dataclass(frozen=True)
class KillLedger:
    """Append-only per-killer credit log. Named lines; unmatched blanks keep their first t."""

    lines: tuple[KillLine, ...] = ()

    def kills(self) -> list[dict[str, Any]]:
        return [ln.as_kill() for ln in self.lines]

    def feed_kills(self) -> list[dict[str, Any]]:
        return [ln.as_feed() for ln in self.lines]

    def event_kills(self, *, match: str = "") -> list[dict[str, Any]]:
        return [ln.as_event(match=match, seq=i + 1) for i, ln in enumerate(self.lines)]


def _line_pid(line: KillLine, idx: Mapping[str, int]) -> int | None:
    if line.player is not None:
        return line.player
    if line.killer and line.killer in idx:
        return idx[line.killer]
    return None


def _event_key(line: KillLine) -> tuple[Any, ...]:
    if line.id and not line.id.startswith("fill:") and not line.id.startswith("kill:"):
        return ("id", line.id)
    if line.blank:
        return ("fill", line.killer, round(float(line.t), 3))
    return ("kill", line.killer, round(float(line.t), 3), int(line.n), line.text)


def _better_line(prev: KillLine, line: KillLine) -> KillLine:
    if prev.blank and not line.blank:
        return line
    if line.blank and not prev.blank:
        return prev
    if prev.blank and line.blank:
        return line if line.n < prev.n else prev
    if not prev.victim and line.victim:
        return line
    if not prev.id and line.id:
        return replace(prev, id=line.id)
    return prev


def _line_from_row(row: Any, teams: list[Mapping[str, Any]]) -> KillLine | None:
    text = recase_team_names(
        fix_soldier_plural(rewrite_unknown_kill(_row_text(row))),
        teams,
    )
    if not is_kill_credit_line(text):
        return None
    idx = _player_index(teams)
    killer = _row_killer(row)
    victim = _named_victim(row)
    parsed_k, parsed_v = _actors_from_text(text, teams)
    if not killer:
        killer = parsed_k
    if not victim:
        victim = parsed_v
    player = idx.get(killer) if killer and killer in idx else _row_player(row)
    step_raw = None
    if isinstance(row, Mapping):
        step_raw = row.get("step")
    else:
        step_raw = getattr(row, "step", None)
    try:
        step = int(step_raw) if step_raw is not None and step_raw != "" else None
    except (TypeError, ValueError):
        step = None
    blank = _is_blank_fill_row(row) or (not victim and bool(_BLANK_FILL_TEXT.match(text.strip())))
    if blank:
        victim = ""
    t = _row_t(row)
    n = _count_in_text(text)
    eid = _row_eid(row)
    if not eid:
        eid = (
            f"fill:{player if player is not None else killer}:{t:.3f}"
            if blank
            else f"kill:{killer}:{victim}:{t:.3f}:{n}"
        )
    return KillLine(
        t=t,
        killer=killer,
        victim=victim,
        player=player,
        n=n,
        text=text,
        verb=_kill_verb(text),
        blank=blank,
        step=step,
        id=eid,
    )


def _shrink_blank(line: KillLine, n: int, names: Mapping[int, tuple[str, str]]) -> KillLine:
    n = int(n)
    if line.player is not None and line.player in names:
        kn = names[line.player][1]
    else:
        kn = title_team(line.killer) or "Someone"
    return replace(line, n=n, text=f"{kn} killed {soldiers_phrase(n)}", blank=True, victim="")


def _trim_blank_units(
    stack: list[KillLine],
    take: int,
    names: Mapping[int, tuple[str, str]],
) -> list[KillLine]:
    take = int(take)
    while take > 0 and stack:
        b = stack[-1]
        if b.n <= take:
            take -= b.n
            stack.pop()
        else:
            stack[-1] = _shrink_blank(b, b.n - take, names)
            take = 0
    return stack


def _cap_named_to_engine(
    named: list[KillLine],
    engine_kills: Mapping[int, int],
    player_index: Mapping[str, int],
) -> list[KillLine]:
    """Drop later copies of the same killer/victim/n when they would exceed engine."""
    lines_in_order = sorted(named, key=lambda line: (line.t, line.step or 0))
    kept: list[KillLine] = []
    totals: dict[int, int] = {}
    seen_kill_keys: set[tuple[str, str, int]] = set()
    for line in lines_in_order:
        player = _line_pid(line, player_index)
        kill_key = (line.killer, line.victim, int(line.n))
        if player is not None:
            engine_total = int(engine_kills.get(player, 0))
            counted = totals.get(player, 0)
            if engine_total > 0 and counted + line.n > engine_total and kill_key in seen_kill_keys:
                continue
            if engine_total > 0 and counted >= engine_total:
                continue
            totals[player] = counted + line.n
        seen_kill_keys.add(kill_key)
        kept.append(line)
    return kept


def build_kill_ledger(
    rows: list[Any] | tuple[Any, ...] | None,
    teams: list[Mapping[str, Any]] | None,
    t: float,
    *,
    engine: Mapping[int, int] | None = None,
    fill_gaps: bool = True,
) -> KillLedger:
    """Append-only log: named lines, then unmatched blanks at the t they first appeared.

    Engine growth emits a new blank for just that delta. Named lines absorb from
    the killer's most recent unmatched blanks. Deduped by event id, or by
    killer/victim/t/units — never by text within a hold window.
    """
    roster = list(teams or [])
    player_index = _player_index(roster)
    engine_kills = {int(player): int(n) for player, n in (engine or engine_kill_stats(roster)).items()}
    names = _team_names(roster)
    by_key: dict[tuple[Any, ...], KillLine] = {}
    order: list[tuple[Any, ...]] = []
    for row in rows or []:
        line = _line_from_row(row, roster)
        if line is None:
            continue
        key = _event_key(line)
        prev = by_key.get(key)
        if prev is None:
            by_key[key] = line
            order.append(key)
        else:
            by_key[key] = _better_line(prev, line)
    unique = [by_key[k] for k in order]
    named = _cap_named_to_engine([line for line in unique if not line.blank], engine_kills, player_index)
    blanks_by_pid: dict[int, list[KillLine]] = {}
    for line in unique:
        if not line.blank:
            continue
        player = _line_pid(line, player_index)
        if player is None:
            continue
        blanks_by_pid.setdefault(player, []).append(line)
    for player, stack in blanks_by_pid.items():
        stack.sort(key=lambda line: (line.t, line.step or 0))
    named_n: dict[int, int] = {}
    for line in named:
        player = _line_pid(line, player_index)
        if player is None:
            continue
        named_n[player] = named_n.get(player, 0) + line.n
    leftover: list[KillLine] = []
    for player, stack in blanks_by_pid.items():
        target = max(0, int(engine_kills.get(player, 0)) - int(named_n.get(player, 0)))
        have = sum(blank_line.n for blank_line in stack)
        if have > target:
            _trim_blank_units(stack, have - target, names)
        leftover.extend(stack)
    leftover_n: dict[int, int] = {}
    for blank_line in leftover:
        player = _line_pid(blank_line, player_index)
        if player is None:
            continue
        leftover_n[player] = leftover_n.get(player, 0) + blank_line.n
    extra: list[KillLine] = []
    if fill_gaps:
        for player, n in sorted(engine_kills.items()):
            have = int(named_n.get(player, 0)) + int(leftover_n.get(player, 0))
            gap = int(n) - have
            if gap <= 0:
                continue
            ks, kn = names.get(player, ("", "Someone"))
            extra.append(
                KillLine(
                    t=float(t),
                    killer=ks,
                    victim="",
                    player=player,
                    n=gap,
                    text=f"{kn} killed {soldiers_phrase(gap)}",
                    verb="killed",
                    blank=True,
                    id=f"fill:{player}:{float(t):.3f}",
                )
            )
    lines = named + leftover + extra
    lines.sort(key=lambda line: (line.t, line.step or 0, 0 if line.blank else 1), reverse=True)
    return KillLedger(lines=tuple(lines))


def project_kill_ledger(
    feed: list[Any] | None,
    kills: list[Any] | None,
    events: list[Any] | None,
    teams: list[Mapping[str, Any]] | None,
    t: float | None = None,
    *,
    match: str = "",
    engine: Mapping[int, int] | None = None,
    fill_gaps: bool = True,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Replace kill-credit rows on feed, kills, and events with one ledger."""
    feed_l = [dict(r) if isinstance(r, Mapping) else r for r in (feed or [])]
    kills_l = [dict(r) if isinstance(r, Mapping) else r for r in (kills or [])]
    events_l = [dict(r) if isinstance(r, Mapping) else r for r in (events or [])]
    collected: list[Any] = []
    for src in (kills_l, feed_l, events_l):
        collected.extend(src)
    clock = float(t) if t is not None else 0.0
    if clock <= 0:
        clock = max((_row_t(r) for r in collected), default=0.0)
    ledger = build_kill_ledger(collected, teams, clock, engine=engine, fill_gaps=fill_gaps)
    kill_rows = ledger.kills()
    feed_kills = ledger.feed_kills()
    event_kills = ledger.event_kills(match=match)

    def _keep_non_credit(row: Any) -> bool:
        text = _row_text(row)
        if is_loss_line(text):
            return True
        if is_kill_credit_line(text) or _is_blank_fill_row(row):
            return False
        kind = ""
        if isinstance(row, Mapping):
            kind = str(row.get("kind") or "")
        else:
            kind = str(getattr(row, "kind", "") or "")
        return kind != "kill"

    feed_out = feed_kills + [r for r in feed_l if isinstance(r, Mapping) and _keep_non_credit(r)]
    kills_out = kill_rows + [r for r in kills_l if isinstance(r, Mapping) and _keep_non_credit(r)]
    events_out = event_kills + [r for r in events_l if isinstance(r, Mapping) and _keep_non_credit(r)]
    return (
        drop_superseded_losses(feed_out),
        drop_superseded_losses(kills_out),
        drop_superseded_losses(events_out),
    )


def absorb_blank_fills(
    rows: list[Any] | tuple[Any, ...] | None,
    teams: list[Mapping[str, Any]] | None = None,
    *,
    engine: Mapping[int, int] | None = None,
    window: float = HOLD_SECONDS,
    peers: list[Any] | tuple[Any, ...] | None = None,
) -> list[Any]:
    """Drop or shrink blank fills so named + fill for a killer never exceeds engine.

    A named row arriving within the hold window of a blank fill consumes that
    fill first. Remainder fills (engine still ahead of the named count) stay.
    `peers` (kills/events/feed from the other surfaces) count toward logged and
    named times but are not themselves filtered — so a blank that only lives on
    the feed still yields to a named row that only lives on kills.
    """
    items = list(rows or [])
    if not teams and not engine:
        return items
    idx = _player_index(teams or [])
    eng = {int(pid): int(n) for pid, n in (engine or engine_kill_stats(teams or [])).items()}
    named_at: dict[int, list[float]] = {}
    logged: dict[int, int] = {}
    universe = items + [r for r in (peers or []) if r is not None]
    seen_keys: set[tuple[float, str]] = set()
    for row in universe:
        text = _row_text(row)
        if is_loss_line(text) or "killed" not in text.lower():
            continue
        key = (_row_t(row), fix_soldier_plural(text))
        if key in seen_keys:
            continue
        seen_keys.add(key)
        pid = _killer_pid(row, idx)
        if pid is None:
            continue
        n = _count_in_text(text)
        logged[pid] = logged.get(pid, 0) + n
        if not _is_blank_fill_row(row):
            named_at.setdefault(pid, []).append(_row_t(row))
    excess = {pid: int(logged.get(pid, 0)) - int(eng.get(pid, 0)) for pid in set(logged) | set(eng)}
    out: list[Any] = []
    for row in items:
        text = _row_text(row)
        pid = _killer_pid(row, idx)
        blank = pid is not None and _is_blank_fill_row(row)
        if not blank:
            out.append(row)
            continue
        extra = excess.get(pid, 0)
        if extra <= 0:
            out.append(row)
            continue
        times = named_at.get(pid) or []
        t = _row_t(row)
        near = any(abs(nt - t) <= window + 1e-6 for nt in times) if times else True
        if times and not near:
            out.append(row)
            continue
        n = _count_in_text(text)
        take = min(n, extra)
        n -= take
        excess[pid] = extra - take
        if n <= 0:
            continue
        out.append(_with_text(row, _blank_fill_text(row, n)))
    return out


def absorb_kill_surfaces(
    feed: list[Any] | None,
    kills: list[Any] | None,
    events: list[Any] | None,
    teams: list[Mapping[str, Any]] | None,
    t: float | None = None,
    *,
    match: str = "",
    engine: Mapping[int, int] | None = None,
    fill_gaps: bool = True,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Derive feed, kills, and events kill lines from one ledger."""
    return project_kill_ledger(
        feed, kills, events, teams, t, match=match, engine=engine, fill_gaps=fill_gaps
    )


def drop_superseded_losses(rows: list[Any] | tuple[Any, ...] | None) -> list[Any]:
    """Drop 'N X soldiers lost' once a named kill for X has arrived."""
    items = list(rows or [])
    named: set[str] = set()
    for row in items:
        text = _row_text(row)
        if "killed" in text.lower() and not is_loss_line(text):
            vic = victim_key_from_text(text) or _row_victim(row)
            if vic:
                named.add(vic.lower())
    if not named:
        return items
    out: list[Any] = []
    for row in items:
        text = _row_text(row)
        if is_loss_line(text):
            vic = victim_key_from_text(text) or _row_victim(row)
            if vic.lower() in named:
                continue
        out.append(row)
    return out


def fix_soldier_plural(text: str) -> str:
    """Turn leftover '1 Mauryas soldier(s)' into '1 Mauryas soldier'."""

    def team(m: re.Match[str]) -> str:
        n = int(m.group(1))
        return f"{m.group(1)} {m.group(2)} {'soldier' if n == 1 else 'soldiers'}"

    def bare(m: re.Match[str]) -> str:
        n = int(m.group(1))
        return f"{m.group(1)} {'soldier' if n == 1 else 'soldiers'}"

    s = rewrite_unknown_kill(str(text or ""))
    s = _SOLDIER_TEAM.sub(team, s)
    return _SOLDIER_BARE.sub(bare, s)


def parse_t(raw: Any) -> float:
    if raw is None or raw == "":
        return 0.0
    try:
        return float(raw)
    except (TypeError, ValueError):
        return 0.0


def snap_t(msg: Mapping[str, Any] | None) -> float:
    """Sim seconds from this frame's clock fields. 0 means unknown, not a restart."""
    msg = msg or {}
    for key in ("t", "t_game", "gameTime", "elapsed"):
        n = parse_t(msg.get(key))
        if n > 0:
            return n
    step = parse_t(msg.get("step"))
    if step > 0:
        return step * STEP_SECONDS
    return 0.0


def sim_t(msg: Mapping[str, Any] | None, *, fallback: float = 0.0) -> float:
    """Game time for the match clock: snap t, else step, else latest event t."""
    n = snap_t(msg)
    if n > 0:
        return n
    best = 0.0
    for key in ("feed", "kills", "events"):
        for e in (msg or {}).get(key) or []:
            if isinstance(e, Mapping):
                best = max(best, parse_t(e.get("t") or e.get("t_game")))
    if best > 0:
        return best
    return float(fallback or 0)


@dataclass(frozen=True)
class DeathCounts:
    killed: int = 0
    lost: int = 0


@dataclass(frozen=True)
class DeathEvent:
    """One unit death this snapshot. `killer` is None unless the engine named one."""

    victim: int
    killer: int | None


@dataclass(frozen=True)
class DeathBook:
    """Per-match tally. `living` is the last seen living unit id/owner/x/z."""

    match: str = ""
    t: float = 0.0
    step: float = 0.0
    counts: tuple[tuple[int, DeathCounts], ...] = ()
    living: tuple[tuple[int, int, float, float], ...] = ()
    dead_ids: frozenset[int] = field(default_factory=frozenset)
    last_events: tuple[DeathEvent, ...] = ()
    pending: tuple[tuple[int, int, float, int], ...] = ()
    engine_kills: tuple[tuple[int, int], ...] = ()


def new_sim(
    book_match: str,
    book_t: float,
    match: str,
    t: float,
    *,
    from_disk: bool = False,
    book_step: float = 0.0,
    step: float | None = None,
) -> bool:
    """True on a new match id, a clock/step rewind, or a persisted log that is not this run.

    Bare 'A' is a placeholder and does not identify a match. A frame that omits t
    and omits step is unknown time, not a restart. Explicit step 0 or a clock
    going backwards is a new match. A file loaded from disk whose clock jumped
    forward (old match t=174, new match t=500) is a new match.
    """
    incoming_id = str(match or "")
    stored = str(book_match or "")
    if incoming_id and stored and not is_placeholder_match(incoming_id) and incoming_id != stored:
        return True
    if stored and not is_placeholder_match(stored) and incoming_id and not is_placeholder_match(incoming_id) and incoming_id != stored:
        return True
    previous = parse_t(book_t)
    incoming = parse_t(t)
    prev_step = parse_t(book_step)
    if incoming > 0 and previous > 0 and incoming + 0.05 < previous:
        return True
    if step is not None:
        incoming_step = parse_t(step)
        if prev_step > 0 and incoming_step > 0 and incoming_step + 0.05 < prev_step:
            return True
        if (previous > 0 or prev_step > 0) and incoming_step <= 0 and incoming <= 0:
            return True
    if from_disk and previous > 0:
        if incoming <= 1:
            return True
        if incoming > previous + 8:
            return True
    return False


def counts_of(book: DeathBook, player: int) -> DeathCounts:
    for pid, c in book.counts:
        if pid == player:
            return c
    return DeathCounts()


def living_units(teams: list[Mapping[str, Any]]) -> tuple[tuple[int, int, float, float], ...]:
    """(unit_id, owner, x, z) for units that still have hp."""
    out: list[tuple[int, int, float, float]] = []
    for t in teams:
        try:
            pid = int(t["player"])
        except (KeyError, TypeError, ValueError):
            continue
        for u in t.get("units") or []:
            hp = u.get("hp")
            if hp is not None and float(hp) <= 0:
                continue
            try:
                uid = int(u["id"])
            except (KeyError, TypeError, ValueError):
                continue
            out.append((uid, pid, float(u.get("x") or 0), float(u.get("z") or 0)))
    return tuple(out)


def _bump(acc: dict[int, DeathCounts], player: int, *, killed: int = 0, lost: int = 0) -> None:
    cur = acc.get(player, DeathCounts())
    acc[player] = DeathCounts(killed=cur.killed + killed, lost=cur.lost + lost)


def _count_in_text(text: str) -> int:
    m = _COUNT_RE.search(text or "")
    if not m:
        return 1
    n = int(m.group(1))
    return n if n > 0 else 1


def _player_index(teams: list[Mapping[str, Any]]) -> dict[str, int]:
    idx: dict[str, int] = {}
    for t in teams:
        try:
            pid = int(t["player"])
        except (KeyError, TypeError, ValueError):
            continue
        for key in (t.get("team"), t.get("slug"), t.get("name")):
            if key:
                idx[str(key).lower()] = pid
    return idx


def kill_log_counts(
    teams: list[Mapping[str, Any]],
    kills: list[Mapping[str, Any]] | None,
    feed: list[Mapping[str, Any]] | None,
) -> dict[int, DeathCounts]:
    """Lower bound from the kill list, or kill feed lines if that list is empty."""
    idx = _player_index(teams)
    acc: dict[int, DeathCounts] = {}
    events: list[Mapping[str, Any]]
    if kills:
        events = list(kills)
        source = "kills"
    else:
        events = [e for e in (feed or []) if str(e.get("kind") or "") == "kill"]
        source = "feed"
    for k in events:
        n = _count_in_text(str(k.get("text") or ""))
        killer = idx.get(str(k.get("killer") or k.get("team") or "").lower())
        victim = idx.get(str(k.get("victim") or "").lower())
        if victim is None and source == "feed":
            text = str(k.get("text") or "").lower()
            for name, pid in idx.items():
                if name and name in text and pid != killer:
                    victim = pid
                    break
        if killer is not None:
            _bump(acc, killer, killed=n)
        if victim is not None:
            _bump(acc, victim, lost=n)
    return acc


def _stat_int(stats: Mapping[str, Any], *keys: str) -> int:
    for k in keys:
        if k in stats and stats[k] is not None:
            try:
                return int(stats[k])
            except (TypeError, ValueError):
                continue
    return 0


def engine_kill_stats(teams: list[Mapping[str, Any]]) -> dict[int, int]:
    """Per-player enemyUnitsKilled as the engine reported it this snap."""
    out: dict[int, int] = {}
    for team in teams:
        try:
            pid = int(team["player"])
        except (KeyError, TypeError, ValueError):
            continue
        stats = team.get("stats") or {}
        out[pid] = _stat_int(stats, "enemyUnitsKilled", "unitsKilled", "killed")
    return out


def living_player_ids(
    teams: list[Mapping[str, Any]],
    living: tuple[tuple[int, int, float, float], ...] | list[tuple[int, int, float, float]] | None = None,
) -> set[int]:
    """Players who still have (or just had) living units. Defeated sides drop out."""
    pids = {owner for _uid, owner, _x, _z in (living or ())}
    for team in teams:
        try:
            pid = int(team["player"])
        except (KeyError, TypeError, ValueError):
            continue
        for u in team.get("units") or []:
            hp = u.get("hp")
            if hp is None or float(hp) > 0:
                pids.add(pid)
                break
    return pids


def infer_killer_pid(
    victim: int,
    living_ids: set[int] | list[int],
    deltas: Mapping[int, int] | None = None,
    *,
    loss_n: int = 1,
) -> int | None:
    """Killer only when exactly one rival's engine kill stat rose by `loss_n`."""
    del living_ids
    n = int(loss_n)
    cands = [p for p, d in (deltas or {}).items() if p != victim and int(d) == n and n > 0]
    if len(cands) == 1:
        return cands[0]
    return None


def resolve_killer_name(
    teams: list[Mapping[str, Any]],
    *,
    killer: str = "",
    victim: str = "",
    team: str = "",
    player: int | None = None,
) -> str:
    """Display name of the killer, or empty when it cannot be attributed."""
    raw = str(killer or "").strip()
    if raw.lower() not in ("", "unknown", "someone"):
        return display_team_name(teams, raw)
    del victim, team, player, teams
    return ""


def _name_of(teams: list[Mapping[str, Any]], pid: int) -> str:
    for team in teams:
        try:
            if int(team["player"]) == pid:
                return str(team.get("name") or team.get("team") or "")
        except (KeyError, TypeError, ValueError):
            continue
    return ""


def _kill_victim_pids(
    kills: list[Mapping[str, Any]] | None,
    teams: list[Mapping[str, Any]],
    *,
    since_t: float = 0.0,
) -> set[int]:
    """Player ids named as victims on recent runner kill lines."""
    names: dict[str, int] = {}
    for team in teams:
        try:
            pid = int(team["player"])
        except (KeyError, TypeError, ValueError):
            continue
        for key in (team.get("team"), team.get("name"), team.get("slug")):
            if key:
                names[str(key).lower()] = pid
    out: set[int] = set()
    for k in kills or []:
        if not isinstance(k, Mapping):
            continue
        if parse_t(k.get("t")) + 0.05 < since_t:
            continue
        vic = str(k.get("victim") or "").strip().lower()
        if vic in names:
            out.add(names[vic])
        text = str(k.get("text") or "").lower()
        cut = text.find("killed")
        blob = text[cut:] if cut >= 0 else text
        for name, pid in names.items():
            if name and name in blob:
                out.add(pid)
    return out


def with_snapshot(
    book: DeathBook,
    teams: list[Mapping[str, Any]],
    match: str = "",
    t: float = 0.0,
    *,
    from_disk: bool = False,
    step: float | None = None,
    kills: list[Mapping[str, Any]] | None = None,
) -> DeathBook:
    """Fold this snapshot's living units into the book. First sighting is not a death."""
    incoming = str(match or "")
    incoming_t = parse_t(t)
    incoming_step = parse_t(step) if step is not None else 0.0
    reset = new_sim(
        book.match,
        book.t,
        incoming,
        incoming_t,
        from_disk=from_disk,
        book_step=book.step,
        step=step,
    )
    if reset:
        book = DeathBook(match=fresh_match_id(incoming), t=incoming_t, step=incoming_step)
    elif not book.match:
        book = DeathBook(match=fresh_match_id(incoming), t=incoming_t, step=incoming_step)
    t = incoming_t if incoming_t > 0 else parse_t(book.t)
    step_n = incoming_step if incoming_step > 0 else parse_t(book.step)
    match = book.match
    if not teams:
        return book
    curr = living_units(list(teams))
    curr_ids = {uid for uid, _o, _x, _z in curr}
    acc = {pid: c for pid, c in book.counts}
    dead = set(book.dead_ids)
    events: list[DeathEvent] = []
    skip_t = parse_t(book.t)
    victims = _kill_victim_pids(kills, teams, since_t=max(0.0, t - 0.05) if t > 0 else 0.0)
    jumped = skip_t > 0 and t > 0 and (t - skip_t) >= HOLD_SECONDS
    pending_ids = {row[0] for row in book.pending}
    still: list[tuple[int, int, float, int]] = []
    prev_engine = dict(book.engine_kills)
    curr_engine = engine_kill_stats(teams)
    deltas: dict[int, int] = {
        pid: max(0, curr_engine.get(pid, 0) - prev_engine.get(pid, 0))
        for pid in set(curr_engine) | set(prev_engine)
    }
    living_ids = living_player_ids(teams, book.living)
    queued: list[tuple[int, int, bool]] = []

    def queue_confirm(uid: int, owner: int, *, emit: bool) -> None:
        dead.add(uid)
        queued.append((uid, owner, emit))

    for uid, owner, vt, snaps in book.pending:
        if uid in curr_ids:
            continue
        if uid in dead:
            continue
        if owner in victims:
            queue_confirm(uid, owner, emit=False)
            continue
        age = (t - vt) if t > 0 and vt > 0 else 0.0
        if snaps + 1 >= HOLD_SNAPS or age >= HOLD_SECONDS or jumped:
            queue_confirm(uid, owner, emit=True)
            continue
        still.append((uid, owner, vt, snaps + 1))

    def consider(uid: int, owner: int) -> None:
        if uid in curr_ids or uid in dead or uid in pending_ids or any(p[0] == uid for p in still):
            return
        if owner in victims or jumped:
            queue_confirm(uid, owner, emit=not (owner in victims))
            return
        still.append((uid, owner, t, 0))
        pending_ids.add(uid)

    for uid, owner, _x, _z in book.living:
        consider(uid, owner)
    for team in teams:
        try:
            pid = int(team["player"])
        except (KeyError, TypeError, ValueError):
            continue
        for u in team.get("units") or []:
            hp = u.get("hp")
            if hp is None or float(hp) > 0:
                continue
            try:
                uid = int(u["id"])
            except (KeyError, TypeError, ValueError):
                continue
            consider(uid, pid)

    loss_n: dict[int, int] = {}
    for _uid, owner, _emit in queued:
        loss_n[owner] = loss_n.get(owner, 0) + 1
    remaining = dict(deltas)
    assigned: dict[int, int | None] = {}
    for owner, n in loss_n.items():
        killer = infer_killer_pid(owner, living_ids, remaining, loss_n=n)
        assigned[owner] = killer
        if killer is not None:
            remaining[killer] = 0
    for _uid, owner, emit in queued:
        killer = assigned.get(owner)
        _bump(acc, owner, lost=1)
        if killer is not None:
            _bump(acc, killer, killed=1)
        if emit:
            events.append(DeathEvent(victim=owner, killer=killer))

    ranked = tuple(sorted(acc.items()))
    engine_out = book.engine_kills if still else tuple(sorted(curr_engine.items()))
    return DeathBook(
        match=match,
        t=t,
        step=step_n,
        counts=ranked,
        living=curr,
        dead_ids=frozenset(dead),
        last_events=tuple(events),
        pending=tuple(still),
        engine_kills=engine_out,
    )


def overlay_stats(
    teams: list[dict[str, Any]],
    book: DeathBook,
    *,
    kills: list[Mapping[str, Any]] | None = None,
    feed: list[Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Write the best known killed/lost onto each team's stats (never shrink)."""
    logged = kill_log_counts(teams, kills, feed)
    out: list[dict[str, Any]] = []
    for t in teams:
        row = dict(t)
        try:
            pid = int(t["player"])
        except (KeyError, TypeError, ValueError):
            out.append(row)
            continue
        stats = dict(t.get("stats") or {})
        d = counts_of(book, pid)
        log = logged.get(pid, DeathCounts())
        stats["enemyUnitsKilled"] = max(
            _stat_int(stats, "enemyUnitsKilled", "unitsKilled", "killed"),
            d.killed,
            log.killed,
        )
        stats["unitsLost"] = max(
            _stat_int(stats, "unitsLost", "units_lost", "lost"),
            d.lost,
            log.lost,
        )
        row["stats"] = stats
        out.append(row)
    return out


def kills_from_events(
    events: tuple[DeathEvent, ...] | list[DeathEvent],
    teams: list[Mapping[str, Any]],
    t: float,
) -> list[dict[str, Any]]:
    """Ticker lines for deaths this tick, coalesced by killer → victim."""
    names: dict[int, tuple[str, str]] = {}
    for team in teams:
        try:
            pid = int(team["player"])
        except (KeyError, TypeError, ValueError):
            continue
        names[pid] = (str(team.get("team") or ""), str(team.get("name") or team.get("team") or "Unknown"))
    grouped = Counter((e.killer, e.victim) for e in events)
    out: list[dict[str, Any]] = []
    for (killer, victim), n in grouped.items():
        vs, vn = names.get(victim, ("", "a soldier"))
        named = killer is not None and killer in names
        if not named:
            out.append(
                {
                    "t": t,
                    "killer": "",
                    "victim": vs,
                    "text": f"{soldiers_phrase(n, vn)} lost",
                }
            )
            continue
        ks, kn = names[killer]
        out.append(
            {
                "t": t,
                "killer": ks,
                "victim": vs,
                "text": f"{kn} killed {soldiers_phrase(n, vn)}",
            }
        )
    return out


def kills_from_counts(
    book: DeathBook,
    teams: list[Mapping[str, Any]],
    t: float,
) -> list[dict[str, Any]]:
    """Feed lines from the tally when the kill log was empty (late join / missed snaps)."""
    names: dict[int, tuple[str, str]] = {}
    for team in teams:
        try:
            pid = int(team["player"])
        except (KeyError, TypeError, ValueError):
            continue
        names[pid] = (str(team.get("team") or ""), str(team.get("name") or team.get("team") or "Unknown"))
    out: list[dict[str, Any]] = []
    for pid, c in book.counts:
        if c.killed <= 0:
            continue
        ks, kn = names.get(pid, ("", "Someone"))
        out.append(
            {
                "t": t,
                "killer": ks,
                "victim": "",
                "text": f"{kn} killed {soldiers_phrase(c.killed)}",
            }
        )
    return out


def _kill_pair(row: Mapping[str, Any]) -> tuple[str, str]:
    return (str(row.get("killer") or "").lower(), str(row.get("victim") or "").lower())


def near_kill_row(
    existing: list[Mapping[str, Any]] | None,
    row: Mapping[str, Any],
    *,
    window: float = HOLD_SECONDS,
) -> Mapping[str, Any] | None:
    """A named kill of the same killer/victim in an adjacent tick, if any."""
    if is_loss_line(str(row.get("text") or "")):
        return None
    pair = _kill_pair(row)
    if not pair[0] and not pair[1]:
        return None
    t = parse_t(row.get("t"))
    n = _count_in_text(str(row.get("text") or ""))
    for k in existing or []:
        if is_loss_line(str(k.get("text") or "")):
            continue
        if _kill_pair(k) != pair:
            continue
        if abs(parse_t(k.get("t")) - t) > window + 1e-6:
            continue
        if n > _count_in_text(str(k.get("text") or "")):
            continue
        return k
    return None


def union_kills(
    base: list[Mapping[str, Any]] | None,
    extra: list[Mapping[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Keep persisted fill/derived rows when the runner sends its own kills list."""
    out = [dict(k) for k in (base or [])]
    seen = {(k.get("text"), parse_t(k.get("t"))) for k in out}
    for k in extra or []:
        row = dict(k)
        key = (row.get("text"), parse_t(row.get("t")))
        if key in seen:
            continue
        seen.add(key)
        out.append(row)
    return out


def merge_kills(
    existing: list[Mapping[str, Any]] | None,
    events: tuple[DeathEvent, ...] | list[DeathEvent],
    teams: list[Mapping[str, Any]],
    t: float,
) -> list[dict[str, Any]]:
    extra = kills_from_events(events, teams, t)
    def _row(k: Mapping[str, Any]) -> dict[str, Any]:
        row = dict(k)
        if row.get("text"):
            row["text"] = recase_team_names(
                fix_soldier_plural(rewrite_unknown_kill(str(row["text"]))),
                teams,
            )
        if str(row.get("killer") or "").lower() in ("unknown", "someone"):
            row["killer"] = ""
        return row

    kept = [_row(k) for k in (existing or [])]
    seen = {(k.get("text"), parse_t(k.get("t"))) for k in kept}
    out = list(kept)
    for k in extra:
        row = _row(k)
        key = (row.get("text"), parse_t(row.get("t")))
        if key in seen:
            continue
        if near_kill_row(out, row):
            continue
        seen.add(key)
        out.insert(0, row)
    return drop_superseded_losses(out)


def fill_kill_gaps(
    kills: list[Mapping[str, Any]] | None,
    teams: list[Mapping[str, Any]],
    t: float,
    *,
    covered: Mapping[int, int] | None = None,
    derived: Mapping[int, int] | None = None,
) -> tuple[list[dict[str, Any]], dict[int, int]]:
    """Remainder fills come from the kill ledger: engine minus named credit."""
    _ = (covered, derived)
    engine = engine_kill_stats(teams)
    ledger = build_kill_ledger(kills, teams, t, engine=engine)
    out = ledger.kills()
    logged = kill_log_counts(teams, out, None)
    nxt = {int(pid): int(n) for pid, n in engine.items()}
    for pid, c in logged.items():
        nxt[pid] = max(int(nxt.get(pid, 0)), int(c.killed))
    return out, nxt


def book_to_json(book: DeathBook) -> dict[str, Any]:
    return {
        "match": book.match,
        "t": book.t,
        "step": book.step,
        "counts": [[pid, {"killed": c.killed, "lost": c.lost}] for pid, c in book.counts],
        "living": [list(row) for row in book.living],
        "dead_ids": sorted(book.dead_ids),
        "pending": [list(row) for row in book.pending],
        "engine_kills": [list(row) for row in book.engine_kills],
    }


def book_from_json(raw: Mapping[str, Any] | None) -> DeathBook:
    if not raw:
        return DeathBook()
    counts: list[tuple[int, DeathCounts]] = []
    for pid, c in raw.get("counts") or []:
        blob = c if isinstance(c, Mapping) else {}
        counts.append(
            (int(pid), DeathCounts(int(blob.get("killed") or 0), int(blob.get("lost") or 0)))
        )
    living: list[tuple[int, int, float, float]] = []
    for row in raw.get("living") or []:
        if len(row) < 4:
            continue
        living.append((int(row[0]), int(row[1]), float(row[2]), float(row[3])))
    dead = frozenset(int(x) for x in (raw.get("dead_ids") or []))
    pending: list[tuple[int, int, float, int]] = []
    for row in raw.get("pending") or []:
        if not isinstance(row, (list, tuple)) or len(row) < 3:
            continue
        snaps = int(row[3]) if len(row) > 3 else 0
        pending.append((int(row[0]), int(row[1]), float(row[2]), snaps))
    engine: list[tuple[int, int]] = []
    for row in raw.get("engine_kills") or []:
        if not isinstance(row, (list, tuple)) or len(row) < 2:
            continue
        engine.append((int(row[0]), int(row[1])))
    return DeathBook(
        match=str(raw.get("match") or ""),
        t=float(raw.get("t") or 0),
        step=float(raw.get("step") or 0),
        counts=tuple(counts),
        living=tuple(living),
        dead_ids=dead,
        pending=tuple(pending),
        engine_kills=tuple(engine),
    )
