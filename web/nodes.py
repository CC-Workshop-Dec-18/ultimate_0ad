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
    base: dict[int, Mapping[str, Any]] = {} if payload.get("full") else dict(previous)
    for gone in payload.get("removed") or ():
        base.pop(int(gone), None)
    for row in payload.get("rows") or ():
        if isinstance(row, Mapping) and row.get("id") is not None:
            base[int(row["id"])] = dict(row)
    return base


def with_payloads(
    book: NodeBook, payloads: Mapping[str, Mapping[str, Any]]
) -> NodeBook:
    rows = dict(book.rows)
    for audience, payload in payloads.items():
        rows[str(audience)] = merge_payload(rows.get(str(audience), {}), payload)
    return NodeBook(rows=rows)


def payloads_of(snap: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    out: dict[str, Mapping[str, Any]] = {}
    for player, payload in (snap.get("team_nodes") or {}).items():
        if isinstance(payload, Mapping):
            out[str(player)] = payload
    m = snap.get("map")
    if isinstance(m, Mapping) and isinstance(m.get("nodes"), Mapping):
        out[SPECTATOR] = m["nodes"]
    return out


def apply_to_snap(snap: dict[str, Any], book: NodeBook) -> dict[str, Any]:
    """Snapshot whose `team_nodes` and `map.scenery` carry the merged rows."""
    out = dict(snap)
    team: dict[str, Any] = {}
    for audience, rows in book.rows.items():
        if audience == SPECTATOR:
            continue
        team[audience] = {"full": True, "rows": list(rows.values()), "removed": []}
    if team:
        out["team_nodes"] = team
    spectator = book.rows.get(SPECTATOR)
    if spectator is not None:
        m = dict(out.get("map") or {})
        m.pop("nodes", None)
        m["scenery"] = list(spectator.values())
        out["map"] = m
    return out
