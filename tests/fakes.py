"""In-memory game snapshots for fog tests. No 0 A.D. process required."""

from __future__ import annotations

from typing import Any

from runner.fog import FogState, FoggedTeamView, normalize_visibility
from runner.teamstate import TeamMeta, build_spectator_state, build_team_state


def flags(*true_ids: int, size: int = 5) -> list[bool]:
    row = [False] * size
    for i in true_ids:
        if 0 <= i < size:
            row[i] = True
    return row


def player(
    *,
    civ: str = "spart",
    food: int = 200,
    wood: int = 200,
    stone: int = 0,
    metal: int = 100,
    pop: int = 10,
    pop_limit: int = 50,
    phase: str = "village",
    shared_los: bool = False,
    ally: tuple[int, ...] = (),
    enemy: tuple[int, ...] = (),
    size: int = 5,
) -> dict[str, Any]:
    allies = flags(*ally, size=size)
    enemies = flags(*enemy, size=size)
    neutrals = [not allies[i] and not enemies[i] for i in range(size)]
    return {
        "civ": civ,
        "resourceCounts": {"food": food, "wood": wood, "stone": stone, "metal": metal},
        "popCount": pop,
        "popLimit": pop_limit,
        "phase": phase,
        "sharedLos": shared_los,
        "isAlly": allies,
        "isMutualAlly": list(allies),
        "isEnemy": enemies,
        "isNeutral": neutrals,
        "state": "active",
    }


def entity(
    template: str,
    owner: int,
    x: float,
    z: float,
    hp: float | None = 1.0,
) -> dict[str, Any]:
    ent: dict[str, Any] = {
        "template": template,
        "position": [x, z],
        "angle": 0,
        "owner": owner,
    }
    if hp is not None:
        ent["hp"] = hp
    return ent


def spearman(owner: int, x: float, z: float, hp: float | None = 1.0) -> dict[str, Any]:
    return entity("units/spart_infantry_spearman", owner, x, z, hp)


def civic(owner: int, x: float, z: float, hp: float | None = 1.0) -> dict[str, Any]:
    return entity("structures/spart_civil_centre", owner, x, z, hp)


class FakeEvaluator:
    """Records the IIFE and returns a canned visibility map (string keys, as JS would)."""

    def __init__(self, vis: dict[Any, dict[Any, str]]) -> None:
        self.vis = vis
        self.calls: list[str] = []

    def __call__(self, script: str) -> Any:
        self.calls.append(script)
        return self.vis


def snapshot_two_players(**kwargs: Any) -> dict[str, Any]:
    size = 3
    entities = kwargs.get(
        "entities",
        {
            100: spearman(1, 10, 10),
            101: civic(1, 12, 12),
            200: spearman(2, 80, 80),
            201: civic(2, 82, 82),
        },
    )
    players = kwargs.get(
        "players",
        {
            0: {"resourceCounts": {}},
            1: player(civ="spart", enemy=(2,), size=size),
            2: player(civ="gaul", enemy=(1,), size=size),
        },
    )
    vis = kwargs.get("vis", {1: {}, 2: {}})
    return {
        "match": kwargs.get("match", "A"),
        "t": kwargs.get("t", 12.4),
        "step": kwargs.get("step", 62),
        "entities": entities,
        "players": players,
        "vis": vis,
        "metas": kwargs.get(
            "metas",
            {
                1: TeamMeta(player=1, slug="sparta", civ="spart", name="Sparta"),
                2: TeamMeta(player=2, slug="gaul", civ="gaul", name="Gaul"),
            },
        ),
        "feed": kwargs.get("feed", []),
        "stats": kwargs.get("stats", {}),
    }


def team_tick(
    snap: dict[str, Any],
    observer: int,
    fog: FogState | None = None,
) -> FoggedTeamView:
    player_ids = [p for p in snap["players"] if p != 0]
    vis = normalize_visibility(snap["vis"], player_ids)
    return build_team_state(
        match=snap["match"],
        t=snap["t"],
        step=snap["step"],
        observer=observer,
        entities=snap["entities"],
        players=snap["players"],
        vis=vis,
        fog=fog or FogState(),
        meta=snap["metas"].get(observer),
        stats=snap.get("stats", {}).get(observer) if isinstance(snap.get("stats"), dict) else snap.get("stats"),
        feed=snap.get("feed"),
    )


def team_view(snap: dict[str, Any], observer: int, fog: FogState | None = None) -> dict[str, Any]:
    return team_tick(snap, observer, fog).payload


def spectator_view(snap: dict[str, Any]) -> dict[str, Any]:
    return build_spectator_state(
        match=snap["match"],
        t=snap["t"],
        step=snap["step"],
        entities=snap["entities"],
        players=snap["players"],
        metas=snap["metas"],
        stats_by_player=snap.get("stats") if isinstance(snap.get("stats"), dict) else {},
        feed=snap.get("feed"),
    )


def ids_in_view(payload: dict[str, Any]) -> set[int]:
    found: set[int] = set()
    for key in ("units", "buildings", "visible_enemies"):
        for item in payload.get(key) or ():
            found.add(int(item["id"]))
    if payload.get("spectator"):
        for view in (payload.get("players") or {}).values():
            found |= ids_in_view(view)
    return found
