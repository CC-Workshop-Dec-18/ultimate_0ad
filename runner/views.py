"""Team / spectator state from raw engine JSON.

WS4 (`runner/fog.py`) owns fog of war. This fallback never includes enemy
entities, so a missing fog module cannot leak hidden units. When fog.py
appears, the loop imports `team_state` / `spectator_state` / `query_visibility`
from it and does not use these helpers.
"""

from __future__ import annotations

from typing import Any

from runner.config import MatchConfig, TeamConfig


def kind_of(template: str) -> str:
    t = template.lower()
    for token in (
        "civil_centre",
        "civic_centre",
        "spearman",
        "swordsman",
        "pikeman",
        "archer",
        "javelin",
        "cavalry",
        "siege",
        "ship",
        "female",
        "infantry",
        "house",
        "farmstead",
        "storehouse",
        "barracks",
        "tower",
        "wall",
        "temple",
        "market",
        "forge",
        "field",
    ):
        if token in t:
            return token
    if "structures/" in t:
        return "building"
    if "units/" in t:
        return "unit"
    return "other"


def classes_of(template: str) -> list[str]:
    t = template.lower()
    cls: list[str] = []
    if "units/" in t:
        if any(x in t for x in ("female", "citizen", "support")):
            cls.append("worker")
        if "infantry" in t:
            cls.append("infantry")
        if "cavalry" in t:
            cls.append("cavalry")
        if any(x in t for x in ("archer", "javelin", "sling")):
            cls.append("ranged")
        if any(x in t for x in ("spear", "sword", "pike", "melee", "infantry", "cavalry")):
            if "ranged" not in cls:
                cls.append("melee")
        if "siege" in t:
            cls.append("siege")
        if "ship" in t:
            cls.append("ship")
    if "civil_centre" in t or "civic_centre" in t:
        cls.append("civic")
    return cls


def _hp(ent: dict[str, Any]) -> float:
    hp = ent.get("hitpoints")
    if hp is None:
        return 1.0
    try:
        val = float(hp)
    except (TypeError, ValueError):
        return 1.0
    if val <= 1.0:
        return val
    return min(1.0, val / 100.0)


def _pos(ent: dict[str, Any]) -> tuple[float, float]:
    pos = ent.get("position") or [0, 0]
    return float(pos[0]), float(pos[1] if len(pos) > 1 else 0)


def diplomacy_for(player_row: dict[str, Any], teams: list[TeamConfig]) -> dict[str, str]:
    out: dict[str, str] = {}
    allies = player_row.get("isAlly") or []
    enemies = player_row.get("isEnemy") or []
    for team in teams:
        pid = team.player_id
        rel = "neutral"
        if pid < len(enemies) and enemies[pid]:
            rel = "enemy"
        if pid < len(allies) and allies[pid]:
            rel = "ally"
        out[str(pid)] = rel
    return out


def owned_entity_ids(raw: dict[str, Any], player_id: int) -> set[int]:
    ids: set[int] = set()
    for ent in (raw.get("entities") or {}).values():
        if int(ent.get("owner") or 0) == player_id:
            ids.add(int(ent["id"]))
    return ids


def team_state(
    raw: dict[str, Any],
    team: TeamConfig,
    match: MatchConfig,
    step: int,
    vis: dict[str, str] | None = None,
    feed: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """SPEC 4.4 team view. Without fog, `visible_enemies` is empty."""
    players = raw.get("players") or []
    row = players[team.player_id] if team.player_id < len(players) else {}
    t_game = float(raw.get("timeElapsed") or 0) / 1000.0
    units: list[dict[str, Any]] = []
    buildings: list[dict[str, Any]] = []
    for ent in (raw.get("entities") or {}).values():
        if int(ent.get("owner") or 0) != team.player_id:
            continue
        tmpl = str(ent.get("template") or "")
        x, z = _pos(ent)
        item = {
            "id": int(ent["id"]),
            "kind": kind_of(tmpl),
            "cls": classes_of(tmpl),
            "x": round(x, 1),
            "z": round(z, 1),
            "hp": round(_hp(ent), 3),
        }
        if tmpl.startswith("structures/") or "civil_centre" in tmpl:
            buildings.append(item)
        else:
            # AIProxy gives unitAIState like "INDIVIDUAL.IDLE"; without it view.idle_workers() is always empty.
            item["idle"] = bool(ent["idle"]) if "idle" in ent else str(ent.get("unitAIState") or "").upper().endswith("IDLE")
            units.append(item)

    visible_enemies: list[dict[str, Any]] = []
    if vis:
        for ent in (raw.get("entities") or {}).values():
            owner = int(ent.get("owner") or 0)
            if owner in (0, team.player_id):
                continue
            mark = vis.get(str(ent["id"])) or vis.get(int(ent["id"]))  # type: ignore[arg-type]
            if mark not in {"visible", "fogged"}:
                continue
            tmpl = str(ent.get("template") or "")
            x, z = _pos(ent)
            visible_enemies.append(
                {
                    "id": int(ent["id"]),
                    "owner": owner,
                    "kind": kind_of(tmpl),
                    "x": round(x, 1),
                    "z": round(z, 1),
                    "fogged": mark == "fogged",
                }
            )

    res = row.get("resourceCounts") or {}
    return {
        "match": match.id,
        "t": round(t_game, 3),
        "step": step,
        "me": {
            "player": team.player_id,
            "team": team.slug,
            "civ": row.get("civ") or team.civ,
            "res": {k: round(float(v)) for k, v in res.items()},
            "pop": row.get("popCount"),
            "popLimit": row.get("popLimit"),
            "phase": row.get("phase"),
        },
        "diplomacy": diplomacy_for(row, match.teams),
        "units": units,
        "buildings": buildings,
        "visible_enemies": visible_enemies,
        "stats": {},
        "feed": list(feed or []),
    }


def spectator_state(
    raw: dict[str, Any],
    match: MatchConfig,
    step: int,
) -> dict[str, Any]:
    t_game = float(raw.get("timeElapsed") or 0) / 1000.0
    factions = []
    for team in match.teams:
        view = team_state(raw, team, match, step, vis=None)
        # Spectator: include every team's own units/buildings (not hidden enemies).
        factions.append(
            {
                "slug": team.slug,
                "player": team.player_id,
                "name": team.name,
                "civ": team.civ,
                "color": team.color,
                "units": view["units"],
                "buildings": view["buildings"],
                "me": view["me"],
            }
        )
    return {
        "match": match.id,
        "t": round(t_game, 3),
        "step": step,
        "factions": factions,
        "mapSize": raw.get("mapSize"),
    }


def visible_target_ids(view: dict[str, Any]) -> set[int]:
    ids: set[int] = set()
    for key in ("units", "buildings"):
        for ent in view.get(key) or []:
            ids.add(int(ent["id"]))
    for ent in view.get("visible_enemies") or []:
        if not ent.get("fogged"):
            ids.add(int(ent["id"]))
    return ids


def load_fog_module():
    """Return WS4's `runner.fog` if it has been merged, else None."""
    try:
        import runner.fog as fog  # type: ignore
    except ImportError:
        return None
    return fog
