"""The room map (Mason, Dec 18): where each team sits in the room, as people facing the screen see it.

/setup puts everyone on a team (random among the emptiest), then Mason reads the projector page /admin/roster out:
"Team Persia, back left". The map shows each team's position and name only: never people's names or counts. The map is a grid of 8 table zones under a "SCREEN (front of the room)" bar; row 1 is the
front, left and right are the audience's. We haven't seen the room's tables yet, so the admin picks the grid (2×4,
4×2, 3+3+2, or a U around the screen) and drags teams between zones; it is saved per tournament. The default: 2×4
in team order. Each person sees the same map, small, with their own team marked ('After the break, your team sits together: back left'), on
/setup's "You're on Persia" box and on their team page.

Pure layouts here; RoomMapStore keeps the saved maps in a small JSON file next to the teams' database."""

from __future__ import annotations

import json
import logging
import os
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger("arena.room")


@dataclass(frozen=True)
class Zone:
    """One table zone: its place on the grid (1-based, spans for the wide ones) and how Mason says it."""
    label: str
    row: int
    column: int
    row_span: int = 1
    column_span: int = 1


@dataclass(frozen=True)
class Layout:
    key: str
    title: str
    rows: int
    columns: int
    zones: tuple[Zone, ...]


def _rows_of(labels: Sequence[Sequence[str]], columns: int) -> tuple[Zone, ...]:
    """Zones row by row, each row's zones sharing the grid's columns evenly. Pure."""
    zones = []
    for row_index, row in enumerate(labels, start=1):
        span = columns // len(row)
        zones += [Zone(label, row_index, column_index * span + 1, 1, span) for column_index, label in enumerate(row)]
    return tuple(zones)


LAYOUTS: dict[str, Layout] = {
    "2x4": Layout("2x4", "2 rows of 4", 2, 4, _rows_of((
        ("front left", "front centre-left", "front centre-right", "front right"),
        ("back left", "back centre-left", "back centre-right", "back right")), 4)),
    "4x2": Layout("4x2", "4 rows of 2", 4, 2, _rows_of((
        ("front left", "front right"), ("row 2 left", "row 2 right"),
        ("row 3 left", "row 3 right"), ("back left", "back right")), 2)),
    "3-3-2": Layout("3-3-2", "3 + 3 + 2", 3, 6, _rows_of((
        ("front left", "front centre", "front right"), ("middle left", "middle centre", "middle right"),
        ("back left", "back right")), 6)),
    # A U open toward the screen: 3 tables down each side, 2 across the back. Listed around the U from front left.
    "u": Layout("u", "U around the screen", 3, 4, (
        Zone("left side, front", 1, 1), Zone("left side, middle", 2, 1), Zone("left side, back", 3, 1),
        Zone("back, left", 3, 2), Zone("back, right", 3, 3),
        Zone("right side, back", 3, 4), Zone("right side, middle", 2, 4), Zone("right side, front", 1, 4))),
}
DEFAULT_LAYOUT = "2x4"


@dataclass(frozen=True)
class RoomMap:
    """A layout and the team in each of its zones ("" for an empty zone), zone by zone."""
    layout: str
    seats: tuple[str, ...]


def default_map(teams: Sequence[str], layout: str = DEFAULT_LAYOUT) -> RoomMap:
    """Teams in team order, zone by zone (front row left to right, then the next row). Pure."""
    zones = LAYOUTS[layout].zones
    return RoomMap(layout, tuple(list(teams[:len(zones)]) + [""] * (len(zones) - min(len(teams), len(zones)))))


def fit_map(saved: RoomMap | None, teams: Sequence[str]) -> RoomMap:
    """The saved map made to fit the tournament's teams: unknown or repeated teams leave their zones, and any team
    not placed takes the first empty zone. No saved map: the default. Pure."""
    if saved is None or saved.layout not in LAYOUTS:
        return default_map(teams, saved.layout if saved is not None and saved.layout in LAYOUTS else DEFAULT_LAYOUT)
    zone_count = len(LAYOUTS[saved.layout].zones)
    seats: list[str] = []
    for team in list(saved.seats[:zone_count]) + [""] * (zone_count - len(saved.seats[:zone_count])):
        seats.append(team if team in teams and team not in seats else "")
    for team in teams:
        if team not in seats and "" in seats:
            seats[seats.index("")] = team
    return RoomMap(saved.layout, tuple(seats))


def parse_map(raw: Any, teams: Sequence[str]) -> tuple[RoomMap | None, str]:
    """The admin's PUT body {layout, seats: [slug or "", …]} → a map that fits, or an error. Pure."""
    if not isinstance(raw, dict):
        return None, "send {layout, seats}"
    layout = str(raw.get("layout") or "")
    if layout not in LAYOUTS:
        return None, f"layout must be one of: {', '.join(LAYOUTS)}"
    seats = raw.get("seats")
    if not isinstance(seats, list) or not all(isinstance(seat, str) for seat in seats):
        return None, "seats must be a list of team slugs (\"\" for an empty zone)"
    cleaned = [seat.strip().lower() for seat in seats]
    unknown = sorted({seat for seat in cleaned if seat and seat not in teams})
    if unknown:
        return None, f"not in this tournament: {', '.join(unknown)}"
    return fit_map(RoomMap(layout, tuple(cleaned)), teams), ""


def zone_of(room: RoomMap, team: str) -> str:
    """'back left': where a team sits, as Mason says it; "" if not on the map. Pure."""
    zones = LAYOUTS[room.layout].zones
    return next((zone.label for zone, seat in zip(zones, room.seats) if seat == team), "")


def room_json(room: RoomMap, teams: Sequence[dict[str, Any]], tournament_id: str | None) -> dict[str, Any]:
    """GET /api/room: the grid, each zone with its team's name and colour. No people's names (Mason): the map shows
    where each team sits, nothing else. Pure."""
    layout = LAYOUTS[room.layout]
    by_slug = {team["slug"]: team for team in teams}
    zones = []
    for index, (zone, seat) in enumerate(zip(layout.zones, room.seats)):
        team = by_slug.get(seat) or {}
        zones.append({"index": index, "label": zone.label, "row": zone.row, "column": zone.column,
                      "row_span": zone.row_span, "column_span": zone.column_span,
                      "team": seat, "name": team.get("name", ""), "color": team.get("color", "")})
    return {"tournament_id": tournament_id, "layout": layout.key, "layout_title": layout.title,
            "rows": layout.rows, "columns": layout.columns, "zones": zones,
            "layouts": [{"key": key, "title": value.title} for key, value in LAYOUTS.items()]}


class RoomMapStore:
    """Saved maps by tournament id, in one small JSON file (atomic replace, one lock). Fails soft: an unreadable
    file means no saved maps (the default shows)."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    def _read(self) -> dict[str, Any]:
        try:
            data = json.loads(self.path.read_text())
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as error:
            log.warning("room maps unreadable (%s): the default shows", error)
            return {}
        return data if isinstance(data, dict) else {}

    def get(self, tournament_id: str) -> RoomMap | None:
        raw = self._read().get(tournament_id)
        if not isinstance(raw, dict) or raw.get("layout") not in LAYOUTS or not isinstance(raw.get("seats"), list):
            return None
        return RoomMap(raw["layout"], tuple(str(seat) for seat in raw["seats"]))

    def put(self, tournament_id: str, room: RoomMap) -> None:
        with self._lock:
            data = self._read()
            data[tournament_id] = {"layout": room.layout, "seats": list(room.seats)}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps(data, indent=1))
            os.replace(temporary, self.path)
