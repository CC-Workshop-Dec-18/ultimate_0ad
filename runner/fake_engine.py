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
        cfg = self.config
        teams = list(cfg.teams) if cfg else []
        if not teams:
            from runner.config import TeamConfig

            teams = [
                TeamConfig("p1", "P1", "spart", 1),
                TeamConfig("p2", "P2", "gaul", 2),
            ]
        size = int(cfg.size) if cfg else 256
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
        n = max(1, len(teams))
        for i, team in enumerate(teams):
            ang = (2 * math.pi * i) / n
            cx = size * 0.5 + math.cos(ang) * size * 0.28
            cz = size * 0.5 + math.sin(ang) * size * 0.28
            cc_id = self._alloc()
            entities[str(cc_id)] = _ent(
                cc_id, f"structures/{team.civ}/civil_centre", team.player_id, cx, cz
            )
            for k in range(4):
                uid = self._alloc()
                entities[str(uid)] = _ent(
                    uid,
                    f"units/{team.civ}/infantry_spearman_b",
                    team.player_id,
                    cx + 8 + k * 3,
                    cz + 4,
                )
            others = [t.player_id for t in teams]
            is_enemy = [False]
            is_ally = [True]
            for t in teams:
                is_enemy.append(t.player_id != team.player_id)
                is_ally.append(t.player_id == team.player_id)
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
                    "teamsLocked": bool(cfg.teams_locked) if cfg else True,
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
        n = int(size // step)
        for i in range(n):
            for j in range(n):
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
        for pid in player_ids:
            mine = [
                e["position"]
                for e in self.state["entities"].values()
                if e["owner"] == pid
            ]
            seen_now = {
                s.id
                for s in statics
                if any(math.hypot(s.x - px, s.z - pz) <= sight for px, pz in mine)
            }
            explored = self._explored.setdefault(pid, set()) | seen_now
            self._explored[pid] = explored
            los[pid] = {
                s.id: ("visible" if s.id in seen_now else "fogged")
                for s in statics
                if s.id in explored
            }
        return NodeObservation({i: n["amount"] for i, n in self.nodes.items()}, los)

    def step(self, commands: list[tuple[int, dict[str, Any]]]) -> dict[str, Any]:
        for player, cmd in commands:
            self._apply(player, cmd)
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

    def _apply(self, player: int, cmd: dict[str, Any]) -> None:
        kind = cmd.get("type")
        ids = [int(i) for i in cmd.get("entities") or []]
        owned = [
            i
            for i in ids
            if str(i) in self.state["entities"]
            and self.state["entities"][str(i)]["owner"] == player
        ]
        if kind in {"walk", "attack-walk"} and owned:
            x, z = float(cmd["x"]), float(cmd["z"])
            for eid in owned:
                self._dest[eid] = (x, z)
        elif kind == "stop":
            for eid in owned:
                self._dest.pop(eid, None)
                self._gathering.pop(eid, None)
        elif kind == "gather" and owned:
            target = int(cmd.get("target") or 0)
            node = self.nodes.get(target)
            if node is not None:
                for eid in owned:
                    self._gathering[eid] = target
                    self._dest[eid] = (node["x"], node["z"])
        elif kind == "train" and owned:
            building = self.state["entities"][str(owned[0])]
            tmpl = str(cmd.get("template") or "units/athen/infantry_spearman_b")
            count = int(cmd.get("count") or 1)
            px, pz = building["position"]
            for i in range(max(1, min(count, 8))):
                uid = self._alloc()
                self.state["entities"][str(uid)] = _ent(
                    uid, tmpl, player, px + 6 + i, pz + 6
                )

    def _move(self) -> None:
        speed = 9.0 * (_STEP_MS / 1000.0)
        done: list[int] = []
        for eid, (tx, tz) in self._dest.items():
            ent = self.state["entities"].get(str(eid))
            if not ent:
                done.append(eid)
                continue
            x, z = ent["position"]
            dx, dz = tx - x, tz - z
            dist = math.hypot(dx, dz)
            if dist <= speed or dist == 0:
                ent["position"] = [tx, tz]
                done.append(eid)
            else:
                ent["position"] = [x + dx / dist * speed, z + dz / dist * speed]
        for eid in done:
            self._dest.pop(eid, None)

    def _gather(self) -> None:
        for eid, target in list(self._gathering.items()):
            ent = self.state["entities"].get(str(eid))
            node = self.nodes.get(target)
            if ent is None or node is None:
                self._gathering.pop(eid, None)
                continue
            x, z = ent["position"]
            if math.hypot(node["x"] - x, node["z"] - z) > 8.0:
                continue
            node["amount"] -= 10.0
            if node["amount"] <= 0:
                del self.nodes[target]

    def _refresh_pop(self) -> None:
        counts: dict[int, int] = {}
        for ent in self.state["entities"].values():
            if "units/" in ent["template"]:
                counts[ent["owner"]] = counts.get(ent["owner"], 0) + 1
        for pid, pop in counts.items():
            if pid < len(self.state["players"]):
                self.state["players"][pid]["popCount"] = pop


def _ent(eid: int, template: str, owner: int, x: float, z: float) -> dict[str, Any]:
    return {
        "id": eid,
        "template": template,
        "position": [float(x), float(z)],
        "angle": 0.0,
        "owner": owner,
        "hitpoints": 100,
    }
