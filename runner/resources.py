"""Resource nodes (trees, berries, mines, fish): ids, amounts, and fog.

Pure functions over frozen dataclasses. The engine adapters (`HttpGame`,
`FakeGame`) only fetch raw data; everything a team may know is decided here.

Fog rules (Mason):
- A team knows a node only if its tile is explored (engine LOS `fogged` or
  `visible`). Hidden nodes are absent from that team's rows.
- Amount and depletion update only while the node is `visible`. Otherwise
  the row carries the last seen amount and `seen_t` (game seconds).
- A node explored but never seen has `amount` and `seen_t` of `None`.
- The spectator sees every living node, always current.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from typing import Any, Iterable, Mapping, Sequence

VISIBLE = "visible"
FOGGED = "fogged"

_LOS_CODE = {2: VISIBLE, 1: FOGGED}

_KIND_TOKENS: tuple[tuple[str, str], ...] = (
    ("fauna_fish", "fish"),
    ("fish", "fish"),
    ("/tree/", "tree"),
    ("/fruit/", "berry"),
    ("berry", "berry"),
    ("stone", "stone"),
    ("metal", "metal"),
    ("fauna", "game"),
)


@dataclass(frozen=True)
class NodeStatic:
    id: int
    kind: str
    x: float
    z: float


@dataclass(frozen=True)
class NodeSeen:
    """One node as a team (or the spectator) last saw it."""

    id: int
    kind: str
    x: float
    z: float
    amount: float | None
    seen_t: float | None
    visible: bool

    @property
    def depleted(self) -> bool:
        return self.amount is not None and self.amount <= 0

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "k": self.kind,
            "x": round(self.x, 1),
            "z": round(self.z, 1),
            "amount": None if self.amount is None else round(self.amount, 1),
            "seen_t": None if self.seen_t is None else round(self.seen_t, 1),
            "visible": self.visible,
        }


@dataclass(frozen=True)
class NodeObservation:
    """Raw engine answer: amounts of living nodes and per-player LOS."""

    amounts: Mapping[int, float]
    los: Mapping[int, Mapping[int, str]]


@dataclass(frozen=True)
class NodesDelta:
    rows: tuple[NodeSeen, ...] = ()
    removed: tuple[int, ...] = ()

    def is_empty(self) -> bool:
        return not self.rows and not self.removed

    def to_json(self, *, full: bool) -> dict[str, Any]:
        return {
            "full": full,
            "rows": [r.to_json() for r in self.rows],
            "removed": list(self.removed),
        }


def kind_of_template(template: str) -> str | None:
    padded_template = f"/{template.lower().strip('/')}/"
    if "/gaia/" not in padded_template:
        return None
    for token, kind in _KIND_TOKENS:
        if token in padded_template:
            return kind
    return None


def statics_iife() -> str:
    """Runner-only /evaluate: every Gaia entity with a ResourceSupply."""
    return (
        "(function(){"
        "var rm=Engine.QueryInterface(SYSTEM_ENTITY,IID_RangeManager);"
        "var tm=Engine.QueryInterface(SYSTEM_ENTITY,IID_TemplateManager);"
        "var ents=rm.GetEntitiesByPlayer(0);var out=[];"
        "for(var i=0;i<ents.length;i++){"
        "var e=ents[i];"
        "if(!Engine.QueryInterface(e,IID_ResourceSupply))continue;"
        "var pos=Engine.QueryInterface(e,IID_Position);"
        "if(!pos||!pos.IsInWorld())continue;"
        "var p=pos.GetPosition2D();"
        "out.push([e,tm.GetCurrentTemplateName(e),p.x,p.y]);"
        "}return out;})()"
    )


def observation_iife(player_ids: Sequence[int], statics: Iterable[NodeStatic]) -> str:
    """Runner-only /evaluate: amounts plus per-player LOS by node position.

    LOS is read by position so a depleted node's tile still reports explored.
    `var` only: a second `let` in the shared global scope fails silently.
    """
    players = json.dumps([int(p) for p in player_ids], separators=(",", ":"))
    nodes = json.dumps(
        [[s.id, round(s.x, 2), round(s.z, 2)] for s in statics], separators=(",", ":")
    )
    return (
        "(function(){"
        "var rm=Engine.QueryInterface(SYSTEM_ENTITY,IID_RangeManager);"
        f"var nodes={nodes};var players={players};"
        "var a={},v={};"
        "for(var j=0;j<players.length;j++)v[players[j]]={};"
        "for(var i=0;i<nodes.length;i++){"
        "var n=nodes[i];"
        "var s=Engine.QueryInterface(n[0],IID_ResourceSupply);"
        "if(s)a[n[0]]=s.GetCurrentAmount();"
        "for(var j=0;j<players.length;j++){"
        "var l=rm.GetLosVisibilityPosition(n[1],n[2],players[j]);"
        "if(l==='visible')v[players[j]][n[0]]=2;"
        "else if(l==='fogged')v[players[j]][n[0]]=1;"
        "}}return {a:a,v:v};})()"
    )


def parse_statics(raw: Any) -> tuple[NodeStatic, ...]:
    out: list[NodeStatic] = []
    if not isinstance(raw, list):
        return ()
    for row in raw:
        try:
            entity_id, template, x, z = int(row[0]), str(row[1]), float(row[2]), float(row[3])
        except (IndexError, TypeError, ValueError):
            continue
        kind = kind_of_template(template)
        if kind is not None:
            out.append(NodeStatic(entity_id, kind, x, z))
    return tuple(out)


def _los_name(code: Any) -> str | None:
    if isinstance(code, str):
        return code if code in (VISIBLE, FOGGED) else None
    try:
        return _LOS_CODE.get(int(code))
    except (TypeError, ValueError):
        return None


def parse_observation(raw: Any, player_ids: Sequence[int]) -> NodeObservation:
    amounts: dict[int, float] = {}
    los: dict[int, dict[int, str]] = {int(p): {} for p in player_ids}
    if not isinstance(raw, Mapping):
        return NodeObservation(amounts, los)
    for key, value in (raw.get("a") or {}).items():
        try:
            amounts[int(key)] = float(value)
        except (TypeError, ValueError):
            continue
    for pkey, per in (raw.get("v") or {}).items():
        try:
            player = int(pkey)
        except (TypeError, ValueError):
            continue
        bucket = los.setdefault(player, {})
        for ekey, code in (per or {}).items():
            name = _los_name(code)
            if name is None:
                continue
            try:
                bucket[int(ekey)] = name
            except (TypeError, ValueError):
                continue
    return NodeObservation(amounts, los)


def observe_team(
    previous: Mapping[int, NodeSeen],
    statics: Iterable[NodeStatic],
    amounts: Mapping[int, float],
    los: Mapping[int, str],
    t: float,
) -> dict[int, NodeSeen]:
    """Next per-team node memory. Previous in, new mapping out."""
    out: dict[int, NodeSeen] = {}
    for s in statics:
        prev = previous.get(s.id)
        mark = los.get(s.id)
        if mark == VISIBLE:
            amount = amounts.get(s.id)
            if amount is None or amount <= 0:
                continue
            out[s.id] = NodeSeen(s.id, s.kind, s.x, s.z, float(amount), t, True)
        elif prev is not None:
            out[s.id] = prev if not prev.visible else replace(prev, visible=False)
        elif mark == FOGGED:
            out[s.id] = NodeSeen(s.id, s.kind, s.x, s.z, None, None, False)
    return out


def observe_spectator(
    statics: Iterable[NodeStatic], amounts: Mapping[int, float], t: float
) -> dict[int, NodeSeen]:
    return {
        s.id: NodeSeen(s.id, s.kind, s.x, s.z, float(amounts[s.id]), t, True)
        for s in statics
        if amounts.get(s.id, 0) > 0
    }


def _same_for_wire(a: NodeSeen, b: NodeSeen) -> bool:
    if a.amount != b.amount or a.visible != b.visible:
        return False
    return a.visible or a.seen_t == b.seen_t


def diff_nodes(
    previous: Mapping[int, NodeSeen], current: Mapping[int, NodeSeen]
) -> NodesDelta:
    """Only what changed. `seen_t` of a visible node is implicitly "now"."""
    rows = tuple(
        n
        for i, n in current.items()
        if i not in previous or not _same_for_wire(previous[i], n)
    )
    removed = tuple(sorted(i for i in previous if i not in current))
    return NodesDelta(rows=rows, removed=removed)


def full_delta(current: Mapping[int, NodeSeen]) -> NodesDelta:
    return NodesDelta(rows=tuple(current.values()))


def node_rows(nodes: Mapping[int, NodeSeen]) -> list[dict[str, Any]]:
    return [n.to_json() for n in nodes.values()]


def gather_target_problem(
    target: int,
    nodes: Mapping[int, NodeSeen],
    owned: Iterable[int],
) -> str | None:
    """Why a gather-by-id target is not allowed, or None when it is.

    Own entities (fields) are fine. Anything else must be a node the team
    has explored and does not know to be depleted.
    """
    if target in set(owned):
        return None
    node = nodes.get(target)
    if node is None:
        return f"gather target {target} is not an explored resource node"
    if node.depleted:
        return f"gather target {target} is depleted"
    return None
