"""Build orders the engine would drop silently: check them first, move them, or reject them with the reason.

Live 1v1 (Dec 17): Rome's bot sent 12 barracks orders on a 34 m ring around its civic centre; the engine
dropped 10 of them with no trace. 0 A.D.'s `TryConstructBuilding` checks the placement, the building
limit and the cost, and on a failure only pushes a GUI notification (nobody sees one in a headless
match) and returns. So the runner asks the engine the same questions first, in one batched /evaluate
per decision tick, on a *local* preview entity (as the GUI's placement preview does: local entities are
outside the synced simulation, so replays are untouched):

- a blocked spot is moved to the nearest valid spot within `MAX_SHIFT_M` (rings of 8 around it);
- with no valid spot, not enough resources, the building limit reached or a phase or technology
  still missing, the order is rejected
  with the engine's own reason, onto the team's rejects feed.

If the engine cannot answer (fake engine, old build, error), every order goes through unchanged.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

RING_STEP_M = 8.0
RINGS = 5
MAX_SHIFT_M = RING_STEP_M * RINGS


@dataclass(frozen=True)
class Placement:
    """The engine's answer for one construct order."""

    is_ok: bool
    spot: tuple[float, float] | None = None
    reason: str = ""


@dataclass(frozen=True)
class Outcome:
    commands: tuple[tuple[int, dict[str, Any]], ...]
    rejects: tuple[tuple[int, str], ...] = ()  # (player id, reason)
    moved: tuple[tuple[int, str], ...] = ()  # (player id, note)


def candidate_spots(x: float, z: float, step: float = RING_STEP_M, rings: int = RINGS) -> list[tuple[float, float]]:
    """The asked spot, then rings of 8 around it, nearest first. Pure."""
    spots = [(x, z)]
    for ring in range(1, rings + 1):
        radius = step * ring
        offset = (ring % 2) * math.pi / 8  # stagger the rings
        spots.extend(
            (round(x + radius * math.cos(offset + k * math.pi / 4), 2), round(z + radius * math.sin(offset + k * math.pi / 4), 2))
            for k in range(8)
        )
    return spots


def structure_name(template: str) -> str:
    """`structures/rome/barracks` -> `barracks`. Pure."""
    return template.rsplit("/", 1)[-1].replace("_", " ") or template


def placement_js(checks: Sequence[dict[str, Any]]) -> str:
    """One IIFE answering every check: [{ok, spot, reason}] in order (SPEC §1: `var`, no globals)."""
    return (
        "(function(){var checks=" + json.dumps(list(checks)) + ";var out=[];var stock={};"
        "var tm=Engine.QueryInterface(SYSTEM_ENTITY,IID_TemplateManager);"
        "function fmt(r){var m=String(r.message||'invalid placement');var p=r.parameters||{};"
        "return m.replace(/%\\((\\w+)\\)s/g,function(_,k){var v=p[k];if(v==null)return k;"
        "if(typeof v=='object')return v._string||(v.list?v.list.join(', '):JSON.stringify(v));return String(v);});}"
        "for(var i=0;i<checks.length;i++){var c=checks[i];"
        "var cp=QueryPlayerIDInterface(c.player,IID_Player);"
        "if(cp&&!stock[c.player]){stock[c.player]={};var rc=cp.GetResourceCounts();for(var k in rc)stock[c.player][k]=rc[k];}"
        "var t=tm.GetTemplate(c.template);"
        "if(!t){out.push({ok:false,reason:'no building template '+c.template});continue;}"
        "var tech=QueryPlayerIDInterface(c.player,IID_TechnologyManager);"
        "if(tech&&!tech.CanProduce(c.template)){out.push({ok:false,reason:'not available yet: its technology or phase "
        "requirements are not met'});continue;}"
        "var cost={};if(t.Cost&&t.Cost.Resources)for(var k in t.Cost.Resources){var v=+t.Cost.Resources[k];"
        "try{v=ApplyValueModificationsToTemplate('Cost/Resources/'+k,v,c.player,t);}catch(e){}if(v>0)cost[k]=v;}"
        "var short=[];for(var k in cost)if(stock[c.player]&&stock[c.player][k]!=null&&stock[c.player][k]<cost[k])"
        "short.push(k+' '+Math.ceil(cost[k]-stock[c.player][k]));"
        "if(short.length){out.push({ok:false,reason:'not enough resources (need '+short.join(', ')+' more)'});continue;}"
        "var ent=Engine.AddLocalEntity('preview|'+c.template);"
        "if(ent==INVALID_ENTITY){out.push({ok:false,reason:'cannot place '+c.template});continue;}"
        "var pos=Engine.QueryInterface(ent,IID_Position),own=Engine.QueryInterface(ent,IID_Ownership),"
        "br=Engine.QueryInterface(ent,IID_BuildRestrictions);if(own)own.SetOwner(c.player);"
        "var found=null,first='';"
        "if(!pos||!br){found=c.spots[0];}else{for(var j=0;j<c.spots.length;j++){"
        "pos.JumpTo(c.spots[j][0],c.spots[j][1]);pos.SetYRotation(c.angle);var r=br.CheckPlacement();"
        "if(r.success){found=c.spots[j];break;}if(j==0)first=fmt(r);}}"
        "var lim=QueryPlayerIDInterface(c.player,IID_EntityLimits);"
        "var capped=!!(lim&&br&&!lim.AllowedToBuild(br.GetCategory()));"
        "if(pos)pos.MoveOutOfWorld();Engine.DestroyEntity(ent);"
        "if(capped){out.push({ok:false,reason:'building limit reached for '+br.GetCategory()});continue;}"
        "if(!found){out.push({ok:false,reason:first||'no valid spot'});continue;}"
        "for(var k in cost)if(stock[c.player])stock[c.player][k]-=cost[k];"
        "out.push({ok:true,spot:found,reason:first});}"
        "return out;})()"
    )


def parse_answers(raw: Any, count: int) -> list[Placement] | None:
    """The engine's list, or None if it is unusable (then nothing is checked). Pure."""
    if not isinstance(raw, list) or len(raw) != count:
        return None
    answers = []
    for row in raw:
        if not isinstance(row, dict):
            return None
        spot = row.get("spot")
        answers.append(
            Placement(
                is_ok=bool(row.get("ok")),
                spot=(float(spot[0]), float(spot[1])) if isinstance(spot, (list, tuple)) and len(spot) == 2 else None,
                reason=str(row.get("reason") or ""),
            )
        )
    return answers


def apply_answers(commands: Sequence[tuple[int, dict[str, Any]]], answers: Sequence[Placement]) -> Outcome:
    """Move, keep or drop each construct command by its answer (in order); other commands pass. Pure."""
    kept: list[tuple[int, dict[str, Any]]] = []
    rejects: list[tuple[int, str]] = []
    moved: list[tuple[int, str]] = []
    pending = iter(answers)
    for player, command in commands:
        if command.get("type") != "construct":
            kept.append((player, command))
            continue
        answer = next(pending)
        name = structure_name(str(command.get("template") or ""))
        x, z = float(command.get("x", 0.0)), float(command.get("z", 0.0))
        if not answer.is_ok:
            rejects.append((player, f"build {name} at ({x:.0f}, {z:.0f}): {answer.reason}"))
            continue
        if answer.spot is not None and (abs(answer.spot[0] - x) > 0.01 or abs(answer.spot[1] - z) > 0.01):
            shift = math.hypot(answer.spot[0] - x, answer.spot[1] - z)
            command = {**command, "x": answer.spot[0], "z": answer.spot[1]}
            moved.append((player, f"build {name}: ({x:.0f}, {z:.0f}) was blocked ({answer.reason}); "
                                  f"placed {shift:.0f} m away at ({answer.spot[0]:.0f}, {answer.spot[1]:.0f})"))
        kept.append((player, command))
    return Outcome(tuple(kept), tuple(rejects), tuple(moved))


def check_constructs(
    evaluate: Callable[[str], Any] | None, commands: Sequence[tuple[int, dict[str, Any]]]
) -> Outcome:
    """Ask the engine about every construct command this tick; unchanged if it cannot answer."""
    checks = [
        {
            "player": int(player),
            "template": str(command.get("template") or ""),
            "angle": float(command.get("angle") or 0.0),
            "spots": candidate_spots(float(command.get("x", 0.0)), float(command.get("z", 0.0))),
        }
        for player, command in commands
        if command.get("type") == "construct"
    ]
    if not checks or evaluate is None:
        return Outcome(tuple(commands))
    try:
        answers = parse_answers(evaluate(placement_js(checks)), len(checks))
    except Exception:  # noqa: BLE001 - never stop a match over a check
        answers = None
    if answers is None:
        return Outcome(tuple(commands))
    return apply_answers(commands, answers)
