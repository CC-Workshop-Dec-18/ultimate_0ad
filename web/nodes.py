"""Resource-node state from runner deltas. Frozen dataclass, pure functions.

The runner sends `{"full": bool, "rows": [...], "removed": [ids]}` per team
(`team_nodes`) and for the spectator (`map.nodes`). A full payload replaces the
state; a delta upserts `rows` and drops `removed`. A depleted node is removed,
which is how it disappears from the map. Rows are opaque dicts with an `id`;
teams only ever receive their own fogged rows.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

SPECTATOR = "spectator"


@dataclass(frozen=True)
class NodeBook:
    """Latest known rows per audience: `"spectator"` or a player id string."""

    rows: Mapping[str, Mapping[int, Mapping[str, Any]]] = field(default_factory=dict)


def merge_payload(
    previous: Mapping[int, Mapping[str, Any]], payload: Mapping[str, Any]
) -> dict[int, Mapping[str, Any]]:
    """A full payload replaces the rows; a delta drops `removed` then upserts `rows`."""
    merged: dict[int, Mapping[str, Any]] = {} if payload.get("full") else dict(previous)
    for removed_id in payload.get("removed") or ():
        merged.pop(int(removed_id), None)
    for row in payload.get("rows") or ():
        if isinstance(row, Mapping) and row.get("id") is not None:
            merged[int(row["id"])] = dict(row)
    return merged


def with_payloads(
    book: NodeBook, payloads: Mapping[str, Mapping[str, Any]]
) -> NodeBook:
    rows_by_audience = dict(book.rows)
    for audience, payload in payloads.items():
        rows_by_audience[str(audience)] = merge_payload(rows_by_audience.get(str(audience), {}), payload)
    return NodeBook(rows=rows_by_audience)


def payloads_of(snapshot: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    """Node payloads in a runner snapshot, keyed by audience (player id string or spectator)."""
    payloads: dict[str, Mapping[str, Any]] = {}
    for player, payload in (snapshot.get("team_nodes") or {}).items():
        if isinstance(payload, Mapping):
            payloads[str(player)] = payload
    map_section = snapshot.get("map")
    if isinstance(map_section, Mapping) and isinstance(map_section.get("nodes"), Mapping):
        payloads[SPECTATOR] = map_section["nodes"]
    return payloads


def apply_to_snap(snapshot: dict[str, Any], book: NodeBook) -> dict[str, Any]:
    """Snapshot whose `team_nodes` and `map.scenery` carry the merged rows."""
    merged_snapshot = dict(snapshot)
    team_nodes: dict[str, Any] = {}
    for audience, rows in book.rows.items():
        if audience == SPECTATOR:
            continue
        team_nodes[audience] = {"full": True, "rows": list(rows.values()), "removed": []}
    if team_nodes:
        merged_snapshot["team_nodes"] = team_nodes
    spectator_rows = book.rows.get(SPECTATOR)
    if spectator_rows is not None:
        map_section = dict(merged_snapshot.get("map") or {})
        map_section.pop("nodes", None)
        map_section["scenery"] = list(spectator_rows.values())
        merged_snapshot["map"] = map_section
    return merged_snapshot
