"""In-memory RL HTTP stand-in (`reset`/`step`/`evaluate`/`templates`/`close`).

WS0 owns ``runner.fakegame`` (recording replay to the web pub/sub). This
module is the lockstep engine stub the match loop uses when pyrogenesis
is not attached. Do not put snapshot-replay code here.
"""

from __future__ import annotations

import math
from typing import Any

from runner.config import MatchConfig
from runner.resources import NodeObservation, NodeStatic, kind_of_template

_STEP_MS = 200


class FakeGame:
    """In-memory lockstep game with civic centres and infantry that can walk."""

    def __init__(self, config: MatchConfig | None = None):
        self.config = config
        self.state: dict[str, Any] = {}
        self._dest: dict[int, tuple[float, float]] = {}
        self._next_id = 1000
        self.nodes: dict[int, dict[str, Any]] = {}
        self._explored: dict[int, set[int]] = {}
        self._visible_now: dict[int, set[int]] = {}
        self._gathering: dict[int, int] = {}

    def reset(self, scenario_json: str = "", save_replay: bool = False) -> dict[str, Any]:
        del scenario_json, save_replay
        config = self.config
        teams = list(config.teams) if config else []
        if not teams:
            from runner.config import TeamConfig

            teams = [
                TeamConfig("p1", "P1", "spart", 1),
                TeamConfig("p2", "P2", "gaul", 2),
            ]
        size = int(config.size) if config else 256
        players: list[dict[str, Any]] = [
            {
                "name": "Gaia",
                "civ": "gaia",
                "state": "active",
                "resourceCounts": {"food": 0, "wood": 0, "stone": 0, "metal": 0},
                "popCount": 0,
                "popLimit": 0,
                "popMax": 0,
                "phase": "",
                "team": -1,
                "isAlly": [],
                "isEnemy": [],
                "isNeutral": [],
                "isMutualAlly": [],
                "teamsLocked": True,
                "sharedLos": False,
                "typeCountsByClass": {},
                "barterPrices": {},
                "researchedTechs": [],
            }
        ]
        entities: dict[str, Any] = {}
        team_count = max(1, len(teams))
        for i, team in enumerate(teams):
            ang = (2 * math.pi * i) / team_count
            cx = size * 0.5 + math.cos(ang) * size * 0.28
            cz = size * 0.5 + math.sin(ang) * size * 0.28
            cc_id = self._alloc()
            entities[str(cc_id)] = _ent(
                cc_id, f"structures/{team.civ}/civil_centre", team.player_id, cx, cz
            )
            for k in range(4):
                unit_id = self._alloc()
                entities[str(unit_id)] = _ent(
                    unit_id,
                    f"units/{team.civ}/infantry_spearman_b",
                    team.player_id,
                    cx + 8 + k * 3,
                    cz + 4,
                )
            others = [team_config.player_id for team_config in teams]
            is_enemy = [False]
            is_ally = [True]
            for team_config in teams:
                is_enemy.append(team_config.player_id != team.player_id)
                is_ally.append(team_config.player_id == team.player_id)
            players.append(
                {
                    "name": team.name,
                    "civ": team.civ,
                    "state": "active",
                    "resourceCounts": {
                        "food": 300,
                        "wood": 300,
                        "stone": 300,
                        "metal": 300,
                    },
                    "popCount": 4,
                    "popLimit": 20,
                    "popMax": 200,
                    "phase": "village",
                    "team": team.team if team.team is not None else -1,
                    "isAlly": is_ally,
                    "isEnemy": is_enemy,
                    "isNeutral": [False] * (1 + len(others)),
                    "isMutualAlly": list(is_ally),
                    "teamsLocked": bool(config.teams_locked) if config else False,
                    "sharedLos": False,
                    "typeCountsByClass": {"Infantry": 4, "Structure": 1},
                    "barterPrices": {},
                    "researchedTechs": [],
                }
            )
        self._dest = {}
        self._gathering = {}
        self._explored = {}
        self._visible_now = {}
        self.nodes = self._place_nodes(size)
        self.state = {
            "entities": entities,
            "players": players,
            "timeElapsed": 0,
            "events": [],
            "mapSize": size,
        }
        return self.state

    def _place_nodes(self, size: int) -> dict[int, dict[str, Any]]:
        kinds = (
            ("gaia/tree/oak", 200.0),
            ("gaia/fruit/berry_01", 200.0),
            ("gaia/mineral/stone_small", 500.0),
            ("gaia/mineral/metal_small", 500.0),
            ("gaia/fauna_fish_tilapia", 300.0),
        )
        nodes: dict[int, dict[str, Any]] = {}
        step = max(16.0, size / 12)
        cells_per_side = int(size // step)
        for i in range(cells_per_side):
            for j in range(cells_per_side):
                template, amount = kinds[(i * 7 + j * 3) % len(kinds)]
                nid = self._alloc()
                nodes[nid] = {
                    "id": nid,
                    "template": template,
                    "x": step * (i + 0.5),
                    "z": step * (j + 0.5),
                    "amount": amount,
                }
        return nodes

    def resource_nodes(self) -> tuple[NodeStatic, ...]:
        return tuple(
            NodeStatic(n["id"], kind_of_template(n["template"]) or "tree", n["x"], n["z"])
            for n in self.nodes.values()
        )

    def resource_observation(
        self, player_ids: list[int], statics: tuple[NodeStatic, ...]
    ) -> NodeObservation:
        sight = 45.0
        los: dict[int, dict[int, str]] = {}
        for player_id in player_ids:
            mine = [
                e["position"]
                for e in self.state["entities"].values()
                if e["owner"] == player_id
            ]
            seen_now = {
                s.id
                for s in statics
                if any(math.hypot(s.x - px, s.z - pz) <= sight for px, pz in mine)
            }
            explored = self._explored.setdefault(player_id, set()) | seen_now
            self._explored[player_id] = explored
            los[player_id] = {
                s.id: ("visible" if s.id in seen_now else "fogged")
                for s in statics
                if s.id in explored
            }
        return NodeObservation({i: n["amount"] for i, n in self.nodes.items()}, los)

    def step(self, commands: list[tuple[int, dict[str, Any]]]) -> dict[str, Any]:
        for player, command in commands:
            self._apply(player, command)
        self._move()
        self._gather()
        self.state["timeElapsed"] = int(self.state.get("timeElapsed") or 0) + _STEP_MS
        self.state["events"] = []
        self._refresh_pop()
        return self.state

    def evaluate(self, code: str) -> Any:
        # Present so WS4 can call the same method; FakeGame has no JS sim.
        del code
        return {}

    def templates(self, names: list[str]) -> dict[str, str]:
        return {name: "<Template/>" for name in names}

    def close(self) -> None:
        return None

    def _alloc(self) -> int:
        self._next_id += 1
        return self._next_id

    def _apply(self, player: int, command: dict[str, Any]) -> None:
        kind = command.get("type")
        ids = [int(i) for i in command.get("entities") or []]
        owned = [
            i
            for i in ids
            if str(i) in self.state["entities"]
            and self.state["entities"][str(i)]["owner"] == player
        ]
        if kind in {"walk", "attack-walk"} and owned:
            x, z = float(command["x"]), float(command["z"])
            for entity_id in owned:
                self._dest[entity_id] = (x, z)
        elif kind == "stop":
            for entity_id in owned:
                self._dest.pop(entity_id, None)
                self._gathering.pop(entity_id, None)
        elif kind == "gather" and owned:
            target = int(command.get("target") or 0)
            node = self.nodes.get(target)
            if node is not None:
                for entity_id in owned:
                    self._gathering[entity_id] = target
                    self._dest[entity_id] = (node["x"], node["z"])
        elif kind == "train" and owned:
            building = self.state["entities"][str(owned[0])]
            template = str(command.get("template") or "units/athen/infantry_spearman_b")
            count = int(command.get("count") or 1)
            px, pz = building["position"]
            for i in range(max(1, min(count, 8))):
                unit_id = self._alloc()
                self.state["entities"][str(unit_id)] = _ent(
                    unit_id, template, player, px + 6 + i, pz + 6
                )

    def _move(self) -> None:
        speed = 9.0 * (_STEP_MS / 1000.0)
        done: list[int] = []
        for entity_id, (tx, tz) in self._dest.items():
            entity = self.state["entities"].get(str(entity_id))
            if not entity:
                done.append(entity_id)
                continue
            x, z = entity["position"]
            dx, dz = tx - x, tz - z
            dist = math.hypot(dx, dz)
            if dist <= speed or dist == 0:
                entity["position"] = [tx, tz]
                done.append(entity_id)
            else:
                entity["position"] = [x + dx / dist * speed, z + dz / dist * speed]
        for entity_id in done:
            self._dest.pop(entity_id, None)

    def _gather(self) -> None:
        for entity_id, target in list(self._gathering.items()):
            entity = self.state["entities"].get(str(entity_id))
            node = self.nodes.get(target)
            if entity is None or node is None:
                self._gathering.pop(entity_id, None)
                continue
            x, z = entity["position"]
            if math.hypot(node["x"] - x, node["z"] - z) > 8.0:
                continue
            node["amount"] -= 10.0
            if node["amount"] <= 0:
                del self.nodes[target]

    def _refresh_pop(self) -> None:
        counts: dict[int, int] = {}
        for entity in self.state["entities"].values():
            if "units/" in entity["template"]:
                counts[entity["owner"]] = counts.get(entity["owner"], 0) + 1
        for player_id, pop in counts.items():
            if player_id < len(self.state["players"]):
                self.state["players"][player_id]["popCount"] = pop


def _ent(entity_id: int, template: str, owner: int, x: float, z: float) -> dict[str, Any]:
    return {
        "id": entity_id,
        "template": template,
        "position": [float(x), float(z)],
        "angle": 0.0,
        "owner": owner,
        "hitpoints": 100,
    }
