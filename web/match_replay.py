"""A finished match as a replay for the round page's map: every unit's path, buildings, scenery, feed, fights.

The runner's history sink writes one `snapshots` row per team every 5 game-seconds (own units and
buildings, with positions) and, since the replay lane, one spectator row (`team_id` NULL) with the
map's resource nodes at the start and every SCENERY_EVERY_S after. This module turns those rows into one
compact JSON the browser plays in the same map as /live (web/static/js/replay.js draws it with
minimap.js), with the clock, kill feed and fights in step with a game-time slider.

The format (`version` 1) is columnar so it stays small (about 100-200 kB gzipped for a 40-minute,
8-team match, from ~6 MB of snapshot rows):

- `times`: the game second of every frame (index = frame number).
- `types`: `[kind, [classes]]` per unit or building type, so the browser picks the same sprite as /live.
- `units`: one track per stretch of frames a unit was seen: `[team, type, first_frame, x0, z0, dx1, dz1, ...]`,
  positions in whole metres, each after the first as a step from the one before (gzip likes small numbers).
  A unit that vanishes (garrisoned, killed) ends its track; one that comes back starts a new one.
- `buildings`: `[team, type, first_frame, last_frame, x, z]`.
- `scenery`: `{kinds, nodes: [[kind, x, z, gone_frame or -1], ...]}`: trees, berries, mines; gone when depleted.
- `feed`: the match's kills, wins, first blood and diplomacy, `{t, kind, team, text}`, oldest first.
- `fights`: where units vanished, binned per FIGHT_CELL_M cell and FIGHT_WINDOW_S of game time.

Pure (frozen dataclasses, plain rows in): `build_replay`. I/O at the bottom reads the database read-only.
"""

from __future__ import annotations

import gzip
import json
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from web.config import roster_color

REPLAY_VERSION = 1
SCENERY_EVERY_S = 120.0


@dataclass(frozen=True)
class ReplayPolicy:
    fight_cell_m: float = 48.0
    fight_window_s: float = 30.0
    max_fights: int = 400
    max_feed: int = 2000
    max_frames: int = 1200  # thinned evenly above this (a 2-hour match at 5 s a frame)


DEFAULT_REPLAY_POLICY = ReplayPolicy()


@dataclass(frozen=True)
class SnapshotRow:
    """One `snapshots` row: a team's own units and buildings at one game time (slot None: spectator)."""

    t_game: float
    slot: str | None
    payload: Mapping[str, Any]


@dataclass(frozen=True)
class Slot:
    slot: str
    name: str
    color: str
    player: int
    civ: str = ""


@dataclass(frozen=True)
class EventRow:
    t_game: float
    team: str | None
    kind: str
    text: str


@dataclass
class _Track:
    """Builder state for one unit track (mutable while building; never leaves this module)."""

    team: int
    type_index: int
    first_frame: int
    last_frame: int
    points: list[tuple[int, int]] = field(default_factory=list)


def thin_times(times: Sequence[float], max_frames: int) -> tuple[float, ...]:
    """At most `max_frames` of the sampled times, evenly spread, first and last kept. Pure."""
    if len(times) <= max_frames or max_frames < 2:
        return tuple(times)
    step = (len(times) - 1) / (max_frames - 1)
    return tuple(times[round(index * step)] for index in range(max_frames))


def world_size(declared: float | None, furthest_m: float) -> float:
    """The map's width in metres. `matches.size` is in tiles (4 m each) when the positions run past it."""
    size = float(declared or 0)
    if size <= 0:
        return float(max(256.0, round(furthest_m * 1.05)))
    return size * 4.0 if furthest_m > size * 1.02 else size


def type_key(entity: Mapping[str, Any]) -> tuple[str, tuple[str, ...]]:
    return str(entity.get("kind") or "unit"), tuple(str(name) for name in entity.get("cls") or ())


def has_position(entity: Any) -> bool:
    return isinstance(entity, Mapping) and entity.get("id") is not None and entity.get("x") is not None and entity.get("z") is not None


def is_feed_event(event: EventRow) -> bool:
    """What the replay's kill feed shows: kills, wins, first blood and diplomacy; never rejects or chatter."""
    text = event.text.lower()
    if event.kind == "diplomacy" or event.kind == "derived":
        return True
    if event.kind != "game":
        return False
    return " killed" in text or " won" in text or "standing" in text or "destroyed" in text or " lost" in text


def feed_kind(event: EventRow) -> str:
    text = event.text.lower()
    if event.kind == "game" and (" won" in text or "standing" in text):
        return "victory"
    if event.kind == "diplomacy":
        return "diplomacy"
    if event.kind == "derived":
        return "milestone"
    return "kill"


def scenery_rows(payload: Mapping[str, Any]) -> list[tuple[int, str, float, float]]:
    """`(id, kind, x, z)` of the resource nodes in a spectator row (`{"scenery": [[id, kind, x, z], ...]}`)."""
    out = []
    for row in payload.get("scenery") or ():
        if isinstance(row, (list, tuple)) and len(row) >= 4:
            node_id, kind, x, z = row[:4]
        elif isinstance(row, Mapping):
            node_id, kind, x, z = row.get("id"), row.get("k"), row.get("x"), row.get("z")
        else:
            continue
        if node_id is None or kind is None or x is None or z is None:
            continue
        out.append((int(node_id), str(kind), float(x), float(z)))
    return out


def build_scenery(samples: Sequence[tuple[float, Sequence[tuple[int, str, float, float]]]], times: Sequence[float]) -> dict[str, Any]:
    """Every node seen in the first sample, with the frame it was gone by (or -1). Pure."""
    if not samples:
        return {"kinds": [], "nodes": []}
    samples = sorted(samples, key=lambda sample: sample[0])
    first_t, first_rows = samples[0]
    kinds: list[str] = []
    kind_index: dict[str, int] = {}
    nodes: dict[int, list[Any]] = {}
    for node_id, kind, x, z in first_rows:
        if kind not in kind_index:
            kind_index[kind] = len(kinds)
            kinds.append(kind)
        nodes[node_id] = [kind_index[kind], round(x), round(z), -1]
    for t_game, rows in samples[1:]:
        alive = {row[0] for row in rows}
        gone_frame = frame_at(times, t_game)
        for node_id, node in nodes.items():
            if node[3] < 0 and node_id not in alive:
                node[3] = gone_frame
    return {"kinds": kinds, "nodes": [nodes[node_id] for node_id in sorted(nodes)], "from_t": first_t}


def frame_at(times: Sequence[float], t_game: float) -> int:
    """The index of the first frame at or after `t_game` (the last frame when past the end). Pure."""
    low, high = 0, len(times)
    while low < high:
        middle = (low + high) // 2
        if times[middle] < t_game:
            low = middle + 1
        else:
            high = middle
    return min(low, max(0, len(times) - 1))


def find_fight_windows(
    deaths: Iterable[tuple[float, str, float, float]], policy: ReplayPolicy = DEFAULT_REPLAY_POLICY
) -> list[dict[str, Any]]:
    """Deaths `(t, slot, x, z)` binned by map cell and time window: `{t, t_last, x, z, deaths, losses}`. Pure."""
    cells: dict[tuple[int, int, int], dict[str, Any]] = {}
    for t_game, slot, x, z in deaths:
        key = (int(x // policy.fight_cell_m), int(z // policy.fight_cell_m), int(t_game // policy.fight_window_s))
        entry = cells.setdefault(key, {"t": t_game, "t_last": t_game, "x": 0.0, "z": 0.0, "deaths": 0, "losses": {}})
        entry["t"] = min(entry["t"], t_game)
        entry["t_last"] = max(entry["t_last"], t_game)
        entry["x"] += x
        entry["z"] += z
        entry["deaths"] += 1
        entry["losses"][slot] = entry["losses"].get(slot, 0) + 1
    fights = [
        {"t": entry["t"], "t_last": entry["t_last"], "x": round(entry["x"] / entry["deaths"]), "z": round(entry["z"] / entry["deaths"]),
         "deaths": entry["deaths"], "losses": dict(sorted(entry["losses"].items()))}
        for entry in cells.values()
        if entry["deaths"] >= 2
    ]
    biggest = sorted(fights, key=lambda fight: -fight["deaths"])[: policy.max_fights]
    return sorted(biggest, key=lambda fight: (fight["t"], -fight["deaths"]))


def build_replay(
    match: Mapping[str, Any],
    slots: Sequence[Slot],
    rows: Sequence[SnapshotRow],
    events: Sequence[EventRow],
    scenery_samples: Sequence[tuple[float, Sequence[tuple[int, str, float, float]]]] = (),
    policy: ReplayPolicy = DEFAULT_REPLAY_POLICY,
) -> dict[str, Any]:
    """The replay JSON (see the module doc) from plain rows. Pure."""
    team_index = {slot.slot: index for index, slot in enumerate(slots)}
    by_time: dict[float, dict[str, Mapping[str, Any]]] = {}
    for row in rows:
        if row.slot in team_index and isinstance(row.payload, Mapping):
            by_time.setdefault(float(row.t_game), {})[row.slot] = row.payload
    times = thin_times(sorted(by_time), policy.max_frames)

    types: list[list[Any]] = []
    type_index: dict[tuple[str, tuple[str, ...]], int] = {}

    def type_of(entity: Mapping[str, Any]) -> int:
        key = type_key(entity)
        if key not in type_index:
            type_index[key] = len(types)
            types.append([key[0], list(key[1])])
        return type_index[key]

    open_tracks: dict[int, _Track] = {}
    tracks: list[_Track] = []
    buildings: dict[int, list[Any]] = {}
    last_seen: dict[int, tuple[float, str, float, float]] = {}
    deaths: list[tuple[float, str, float, float]] = []
    furthest = 0.0
    for frame, t_game in enumerate(times):
        seen_units: set[int] = set()
        for slot, payload in by_time[t_game].items():
            team = team_index[slot]
            for unit in payload.get("units") or ():
                if not has_position(unit):
                    continue
                unit_id, x, z = int(unit["id"]), round(float(unit["x"])), round(float(unit["z"]))
                furthest = max(furthest, x, z)
                seen_units.add(unit_id)
                last_seen[unit_id] = (t_game, slot, float(unit["x"]), float(unit["z"]))
                track = open_tracks.get(unit_id)
                if track is None or track.last_frame != frame - 1 or track.team != team:
                    track = _Track(team, type_of(unit), frame, frame)
                    open_tracks[unit_id] = track
                    tracks.append(track)
                track.last_frame = frame
                track.points.append((x, z))
            for building in payload.get("buildings") or ():
                if not has_position(building):
                    continue
                building_id = int(building["id"])
                entry = buildings.get(building_id)
                if entry is None or entry[0] != team:
                    buildings[building_id] = [team, type_of(building), frame, frame, round(float(building["x"])), round(float(building["z"]))]
                else:
                    entry[3] = frame
        # Units seen in the frame before and not in this one vanished here: killed (or garrisoned).
        if frame:
            for unit_id, track in list(open_tracks.items()):
                if track.last_frame == frame - 1 and unit_id not in seen_units:
                    seen_t, slot, x, z = last_seen[unit_id]
                    deaths.append((t_game, slot, x, z))
                    del open_tracks[unit_id]

    def encoded(track: _Track) -> list[int]:
        out = [track.team, track.type_index, track.first_frame, *track.points[0]]
        for (x0, z0), (x1, z1) in zip(track.points, track.points[1:]):
            out.extend((x1 - x0, z1 - z0))
        return out

    feed = [
        {"t": round(event.t_game, 1), "kind": feed_kind(event), "team": event.team, "text": event.text}
        for event in sorted(events, key=lambda event: event.t_game)
        if is_feed_event(event)
    ][: policy.max_feed]
    return {
        "version": REPLAY_VERSION,
        "match": str(match.get("id") or ""),
        "round": match.get("round"),
        "size": world_size(match.get("size"), furthest),
        "duration_s": match.get("duration_s") or (times[-1] if times else 0),
        "ended_by": match.get("ended_by"),
        "winner": match.get("winner_team"),
        "teams": [{"slot": slot.slot, "name": slot.name, "color": slot.color, "player": slot.player, "civ": slot.civ} for slot in slots],
        "times": [round(t_game, 1) for t_game in times],
        "types": types,
        "units": [encoded(track) for track in tracks],
        "buildings": sorted(buildings.values(), key=lambda entry: (entry[2], entry[0])),
        "scenery": build_scenery(scenery_samples, times),
        "feed": feed,
        "fights": find_fight_windows(deaths, policy),
    }


def gzip_json(payload: Mapping[str, Any]) -> bytes:
    """Compact JSON, gzipped (level 6: most of level 9's gain at a fraction of the CPU)."""
    return gzip.compress(json.dumps(payload, separators=(",", ":")).encode("utf-8"), compresslevel=6, mtime=0)


# ---- I/O: the full database, read-only ----------------------------------------------------------


def load_slots(connection: sqlite3.Connection, match_id: str) -> tuple[tuple[Slot, ...], dict[int, str]]:
    """The match's slots in player order, and team row id -> slot."""
    slots, slot_of_id = [], {}
    for row in connection.execute("SELECT id, slug, name, color, civ, player_id FROM teams WHERE match_id = ? ORDER BY player_id", (match_id,)):
        slug = str(row["slug"])
        slot_of_id[int(row["id"])] = slug
        slots.append(Slot(slug, str(row["name"] or slug), roster_color(slug, row["color"]), int(row["player_id"] or 0), str(row["civ"] or "")))
    return tuple(slots), slot_of_id


def load_scenery_samples(connection: sqlite3.Connection, match: Mapping[str, Any]) -> list[tuple[float, list[tuple[int, str, float, float]]]]:
    """This match's scenery rows; for a match played before they were recorded, the newest match on the same
    map and seed that has them (every round is played on the same map), from its start only."""
    def samples_of(match_id: str) -> list[tuple[float, list[tuple[int, str, float, float]]]]:
        out = []
        for row in connection.execute("SELECT t_game, json FROM snapshots WHERE match_id = ? AND team_id IS NULL ORDER BY t_game", (match_id,)):
            try:
                payload = json.loads(row["json"])
            except (TypeError, json.JSONDecodeError):
                continue
            if isinstance(payload, Mapping) and payload.get("scenery"):
                out.append((float(row["t_game"]), scenery_rows(payload)))
        return out

    own = samples_of(str(match["id"]))
    if own or not match.get("map"):
        return own
    for other in connection.execute(
        "SELECT DISTINCT s.match_id FROM snapshots s JOIN matches m ON m.id = s.match_id "
        "WHERE s.team_id IS NULL AND m.map = ? AND m.seed IS ? AND m.id != ? ORDER BY m.started_at DESC LIMIT 5",
        (match.get("map"), match.get("seed"), match["id"]),
    ):
        samples = samples_of(str(other["match_id"]))
        if samples:
            return samples[:1]
    return []


def load_replay(connection: sqlite3.Connection, match: Mapping[str, Any], policy: ReplayPolicy = DEFAULT_REPLAY_POLICY) -> dict[str, Any]:
    """I/O: read one ended match's rows and build its replay."""
    match_id = str(match["id"])
    slots, slot_of_id = load_slots(connection, match_id)
    rows = []
    for row in connection.execute("SELECT t_game, team_id, json FROM snapshots WHERE match_id = ? AND team_id IS NOT NULL ORDER BY t_game", (match_id,)):
        slot = slot_of_id.get(int(row["team_id"]))
        try:
            payload = json.loads(row["json"])
        except (TypeError, json.JSONDecodeError):
            continue
        rows.append(SnapshotRow(float(row["t_game"]), slot, payload))
    events = [
        EventRow(float(row["t_game"]), row["team"], str(row["kind"]), str(row["text"]))
        for row in connection.execute(
            "SELECT t_game, team, kind, text FROM events WHERE match = ? AND kind IN ('game', 'diplomacy') ORDER BY t_game, id", (match_id,)
        )
    ]
    events += [
        EventRow(float(row["t_game"]), row["team"], "derived", str(row["text"]))
        for row in connection.execute("SELECT t_game, team, text FROM history_events WHERE match_id = ? AND kind = 'derived' ORDER BY t_game, id", (match_id,))
    ]
    return build_replay(match, slots, rows, events, load_scenery_samples(connection, match), policy)


# ---- the response (pure: bytes and headers in, a Response out) ------------------------------------


@dataclass(frozen=True)
class CachedReplay:
    """A built replay, gzipped once and kept: a finished match never changes."""

    gzipped: bytes
    etag: str


def cached_replay(payload: Mapping[str, Any]) -> CachedReplay:
    import hashlib

    gzipped = gzip_json(payload)
    return CachedReplay(gzipped, '"' + hashlib.sha256(gzipped).hexdigest()[:32] + '"')


IMMUTABLE_HEADERS = {"Cache-Control": "public, max-age=31536000, immutable", "Vary": "Accept-Encoding"}


def is_safe_tournament_id(tournament_id: str) -> bool:
    return 0 < len(tournament_id) <= 64 and all(character.isalnum() or character in "-_." for character in tournament_id)


def accepts_gzip(accept_encoding: str | None) -> bool:
    return "gzip" in (accept_encoding or "").lower()


def is_etag_match(if_none_match: str | None, etag: str) -> bool:
    return bool(if_none_match) and (if_none_match.strip() == "*" or etag in [tag.strip().removeprefix("W/") for tag in if_none_match.split(",")])


def replay_response(cached: CachedReplay, if_none_match: str | None, accept_encoding: str | None):
    """304 when the browser has it; gzipped bytes as they are; unzipped only for a client that can't gunzip."""
    from fastapi.responses import Response

    headers = {**IMMUTABLE_HEADERS, "ETag": cached.etag}
    if is_etag_match(if_none_match, cached.etag):
        return Response(status_code=304, headers=headers)
    if accepts_gzip(accept_encoding):
        return Response(cached.gzipped, media_type="application/json", headers={**headers, "Content-Encoding": "gzip"})
    return Response(gzip.decompress(cached.gzipped), media_type="application/json", headers=headers)
