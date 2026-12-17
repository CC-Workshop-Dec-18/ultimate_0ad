"""Kills and losses per team from the recorded snapshots, for when the engine's counters read 0.

The engine's StatisticsTracker kill and loss counters (enemyUnitsKilled, unitsLost, ...) came back 0 for
every team in the Dec 17 rehearsals, though hundreds of units died. The history database keeps every
team's units and buildings every few game seconds (`snapshots`), so the deaths are there:

- A **loss**: a unit (or building) of a team that is seen in one sample and never again before the
  match's last sample.
- Not a loss: the engine replaces an entity with a new id where it stood when a foundation is finished
  or a soldier is promoted. A new entity of the same team within `SAME_SPOT_M` in the next sample is
  that same thing.
- A **kill**: the loss is credited to the team whose unit stood nearest the victim's last position, in
  the victim's last sample or the next one, within `KILL_RADIUS_M`. With no rival that close (a worker
  lost far from any fight) the loss stays unattributed: kills are a lower bound, losses are exact.

Pure: frozen dataclasses and functions over plain rows; `load_frames` is the only SQL.
"""

from __future__ import annotations

import json
import math
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

KILL_RADIUS_M = 80.0  # an archer's range plus a sample's worth of walking
SAME_SPOT_M = 3.0
HANDED_OVER_MIN = 3  # a defeated team hands over everything left at once; one or two last deaths are kills  # a finished foundation or a promoted soldier comes back as a new entity right here


@dataclass(frozen=True)
class Sighting:
    id: int
    x: float
    z: float
    kind: str = ""  # what it is, for the main metrics: "infantry", "civilian", "civic_centre" or ""


MILITARY_CLASSES = frozenset({"melee", "ranged", "siege", "champion", "cavalry", "hero", "infantry", "ship"})


def victim_kind(entity: Mapping[str, object]) -> str:
    """Which main metric a death counts toward: infantry, civilian (a unit with no military class:
    women, traders) or civic centre; "" for anything else (cavalry, siege, other buildings). Pure."""
    if entity.get("kind") == "civic_centre":
        return "civic_centre"
    classes = {str(name).lower() for name in (entity.get("cls") or ())}  # type: ignore[union-attr]
    if entity.get("kind") not in (None, "unit") and not classes:
        return ""
    if "infantry" in classes:
        return "infantry"
    if entity.get("kind") == "unit" and not classes & MILITARY_CLASSES:
        return "civilian"
    return ""


@dataclass(frozen=True)
class Frame:
    """One sample time: what each team (slot) had."""

    t: float
    by_slot: Mapping[str, tuple[Sighting, ...]]


@dataclass(frozen=True)
class DeathTally:
    killed: Mapping[str, int]
    lost: Mapping[str, int]
    unattributed: int
    killed_by_kind: Mapping[str, Mapping[str, int]] = field(default_factory=dict)  # killer slot -> victim kind -> n
    kill_times: Mapping[str, tuple[float, ...]] = field(default_factory=dict)  # killer slot -> when (first sample without the victim)
    loss_times: Mapping[str, tuple[float, ...]] = field(default_factory=dict)


def sightings(entities: Iterable[Mapping[str, object]] | None) -> tuple[Sighting, ...]:
    """Snapshot units or buildings that still stand (hp above 0, or not given)."""
    out = []
    for entity in entities or ():
        hp = entity.get("hp")
        if hp is not None and float(hp) <= 0:  # type: ignore[arg-type]
            continue
        try:
            out.append(Sighting(int(entity["id"]), float(entity.get("x") or 0.0), float(entity.get("z") or 0.0), victim_kind(entity)))  # type: ignore[arg-type]
        except (KeyError, TypeError, ValueError):
            continue
    return tuple(out)


def nearest_rival(victim_slot: str, at: Sighting, frames: Sequence[Frame], radius_m: float) -> str | None:
    """The slot whose unit stood nearest `at` in these frames, if within `radius_m`."""
    best_slot, best_distance = None, radius_m
    for frame in frames:
        for slot, units in frame.by_slot.items():
            if slot == victim_slot:
                continue
            for unit in units:
                distance = math.hypot(unit.x - at.x, unit.z - at.z)
                if distance <= best_distance:
                    best_slot, best_distance = slot, distance
    return best_slot


def was_replaced(slot: str, entity: Sighting, after: Frame, first_seen: Mapping[tuple[str, int], int], index: int) -> bool:
    """A new entity of the same team, first seen in `after`, standing where `entity` stood."""
    return any(
        first_seen.get((slot, other.id)) == index and math.hypot(other.x - entity.x, other.z - entity.z) <= SAME_SPOT_M
        for other in after.by_slot.get(slot, ())
    )


def tally_deaths(
    frames: Sequence[Frame],
    rivals: Sequence[Frame] | None = None,
    radius_m: float = KILL_RADIUS_M,
    handed_over: frozenset[tuple[int, str]] = frozenset(),
) -> DeathTally:
    """Losses and credited kills per slot. `frames` hold what can die (units, or buildings); `rivals`
    hold who can kill (units; default: the same frames). `handed_over` lists (frame index, slot) where
    a defeated team's last entities went to Gaia: lost, but nobody killed them."""
    rivals = frames if rivals is None else rivals
    last_seen: dict[tuple[str, int], tuple[int, Sighting]] = {}
    for index, frame in enumerate(frames):
        for slot, entities in frame.by_slot.items():
            for entity in entities:
                last_seen[(slot, entity.id)] = (index, entity)
    final = len(frames) - 1
    first_seen: dict[tuple[str, int], int] = {}
    for index, frame in enumerate(frames):
        for slot, entities in frame.by_slot.items():
            for entity in entities:
                first_seen.setdefault((slot, entity.id), index)
    killed: dict[str, int] = {}
    by_kind: dict[str, dict[str, int]] = {}
    kill_times: dict[str, list[float]] = {}
    loss_times: dict[str, list[float]] = {}
    lost: dict[str, int] = {}
    unattributed = 0
    for (slot, _entity_id), (index, entity) in last_seen.items():
        if index >= final:
            continue  # still standing when the match ended
        if was_replaced(slot, entity, frames[index + 1], first_seen, index + 1):
            continue
        lost[slot] = lost.get(slot, 0) + 1
        loss_times.setdefault(slot, []).append(frames[index + 1].t)
        killer = None if (index + 1, slot) in handed_over else nearest_rival(slot, entity, rivals[index:index + 2], radius_m)
        if killer is None:
            unattributed += 1
        else:
            killed[killer] = killed.get(killer, 0) + 1
            kill_times.setdefault(killer, []).append(frames[index + 1].t)
            if entity.kind:
                kinds = by_kind.setdefault(killer, {})
                kinds[entity.kind] = kinds.get(entity.kind, 0) + 1
    return DeathTally(
        killed, lost, unattributed, by_kind,
        {slot: tuple(sorted(times)) for slot, times in kill_times.items()},
        {slot: tuple(sorted(times)) for slot, times in loss_times.items()},
    )


def count_by(times: Sequence[float], t: float) -> int:
    """How many of the (sorted) times are at or before t. Pure."""
    return sum(1 for moment in times if moment <= t)


def handed_over_at(units: Sequence[Frame], buildings: Sequence[Frame]) -> frozenset[tuple[int, str]]:
    """(frame index, slot) where a team that still had `HANDED_OVER_MIN` or more entities in the sample
    before has nothing at all (no unit, no building): it was defeated and the engine gave what was
    left to Gaia. Pure."""
    out = set()
    for index in range(1, min(len(units), len(buildings))):
        for slot in set(units[index - 1].by_slot) | set(buildings[index - 1].by_slot):
            had = len(units[index - 1].by_slot.get(slot, ())) + len(buildings[index - 1].by_slot.get(slot, ()))
            has = len(units[index].by_slot.get(slot, ())) + len(buildings[index].by_slot.get(slot, ()))
            if had >= HANDED_OVER_MIN and not has:
                out.add((index, slot))
    return frozenset(out)


@dataclass(frozen=True)
class MatchDeaths:
    units: DeathTally
    buildings: DeathTally
    seen_slots: frozenset[str] = frozenset()

    def columns(self, slot: str) -> dict[str, int]:
        """team_match_results columns for one slot; none for a slot no snapshot saw (not measured)."""
        if slot not in self.seen_slots:
            return {}
        return {
            "units_killed": self.units.killed.get(slot, 0),
            "units_lost": self.units.lost.get(slot, 0),
            "buildings_destroyed": self.buildings.killed.get(slot, 0),
            "buildings_lost": self.buildings.lost.get(slot, 0),
            "infantry_killed": self.units.killed_by_kind.get(slot, {}).get("infantry", 0),
            "civilians_killed": self.units.killed_by_kind.get(slot, {}).get("civilian", 0),
            "civic_centres_destroyed": self.buildings.killed_by_kind.get(slot, {}).get("civic_centre", 0),
        }


def frames_from_rows(rows: Iterable[tuple[float, str, str]], key: str) -> tuple[Frame, ...]:
    """(t_game, slot, snapshot json) rows, ordered by time, to one Frame per sample time."""
    grouped: dict[float, dict[str, tuple[Sighting, ...]]] = {}
    for t_game, slot, raw in rows:
        try:
            snapshot = json.loads(raw)
        except (TypeError, ValueError):
            continue
        grouped.setdefault(float(t_game), {})[slot] = sightings(snapshot.get(key) if isinstance(snapshot, dict) else None)
    return tuple(Frame(t, by_slot) for t, by_slot in sorted(grouped.items()))


def match_deaths(rows: Sequence[tuple[float, str, str]]) -> MatchDeaths:
    units = frames_from_rows(rows, "units")
    buildings = frames_from_rows(rows, "buildings")
    # One sample cannot show a death: with fewer than two, nothing is measured (the columns stay NULL).
    seen = frozenset(slot for frame in units for slot in frame.by_slot) if len(units) >= 2 else frozenset()
    handed_over = handed_over_at(units, buildings)
    return MatchDeaths(
        units=tally_deaths(units, handed_over=handed_over),
        buildings=tally_deaths(buildings, rivals=units, handed_over=handed_over),
        seen_slots=seen,
    )


def load_frames(connection: sqlite3.Connection, match_id: str) -> tuple[tuple[float, str, str], ...]:
    """The match's snapshot rows as (t_game, slot, json)."""
    return tuple(
        (float(row[0]), str(row[1]), str(row[2]))
        for row in connection.execute(
            "SELECT s.t_game, t.slug, s.json FROM snapshots s JOIN teams t ON t.id = s.team_id "
            "WHERE s.match_id = ? ORDER BY s.t_game",
            (match_id,),
        )
    )
