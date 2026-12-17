"""Fake match publisher on 127.0.0.1:8100 when the runner is absent.

Sends full spectator snapshots. The web process subscribes and filters
server-side into SPEC 4.4 team views. Not a GitHub or Linear poller:
feed items of those kinds are invented for UI development.
"""

from __future__ import annotations

import asyncio
import json
import math
import random
from typing import Any

import websockets
from websockets.asyncio.server import ServerConnection, serve

from web.config import TEAM_DEFS, Settings
from web.deaths import soldiers_phrase
from web.rejects import Reject, feed_item_for_reject, reject_to_json
from web.store import ControlBus

KINDS_INF = ["swordsman", "spearman", "skirmisher"]
KINDS_CAV = ["cavalry_spearman", "cavalry_swordsman"]
KINDS_WRK = ["citizen", "citizen"]
BUILDINGS = ["house", "barracks", "farmstead", "storehouse"]


def _cls(kind: str) -> list[str]:
    if kind.startswith("cavalry"):
        return ["cavalry", "melee" if "skirm" not in kind else "ranged"]
    if kind == "citizen":
        return ["worker"]
    if kind == "skirmisher":
        return ["infantry", "ranged"]
    if kind in ("civic_centre", "house", "barracks", "farmstead", "storehouse"):
        return ["building"] if kind != "civic_centre" else ["civic", "building"]
    return ["infantry", "melee"]


class FakeMatch:
    def __init__(self, settings: Settings, control: ControlBus, seed: int = 28) -> None:
        self.settings = settings
        self.control = control
        self.rng = random.Random(seed)
        self.match = settings.match_id
        self.size = 320.0
        self.t = 104.0
        self.step = int(self.t / 0.2)
        self.eid = 1000
        self.teams: list[dict[str, Any]] = []
        self.feed: list[dict[str, Any]] = []
        self.rejects: list[dict[str, Any]] = []
        self.kills: list[dict[str, Any]] = []
        self._victories: set[str] = set()
        self.scenery = self._scenery()
        self._explored: dict[int, set[int]] = {}
        self._boot_teams()
        for t in self.teams:
            for u in t["units"]:
                self._walk(t, u, 0.0)
        self._backfill_feed()
        if not control.members:
            from web.models import Member

            control.members[1] = [Member(name="Alex", github_login="alex-sparta")]
            control.members[2] = [Member(name="Gwen", github_login="gwen-gaul")]

    def _nid(self) -> int:
        self.eid += 1
        return self.eid

    def _scenery(self) -> list[dict[str, Any]]:
        """Groves, berry patches, and ore — clustered like a 0 A.D. map, not a grid."""
        out: list[dict[str, Any]] = []
        size = self.size

        def scatter(kind: str, cx: float, cz: float, n: int, spread: float) -> None:
            for _ in range(n):
                out.append(
                    {
                        "x": round(min(size - 4, max(4, cx + self.rng.uniform(-spread, spread))), 1),
                        "z": round(min(size - 4, max(4, cz + self.rng.uniform(-spread, spread))), 1),
                        "k": kind,
                    }
                )

        for _ in range(10):
            scatter("tree", self.rng.uniform(20, size - 20), self.rng.uniform(20, size - 20), 18, 22)
        for _ in range(14):
            scatter("rock", self.rng.uniform(8, size - 8), self.rng.uniform(8, size - 8), 2, 6)
        for _ in range(6):
            scatter("food", self.rng.uniform(30, size - 30), self.rng.uniform(30, size - 30), 7, 10)
        for _ in range(5):
            scatter("stone", self.rng.uniform(24, size - 24), self.rng.uniform(24, size - 24), 5, 8)
        for _ in range(4):
            scatter("metal", self.rng.uniform(40, size - 40), self.rng.uniform(40, size - 40), 4, 7)
        for i, row in enumerate(out):
            row["id"] = 50000 + i
        return out

    def _team_nodes(self) -> dict[str, dict[str, Any]]:
        """Per-team explored scenery, like the runner's fogged `team_nodes`."""
        out: dict[str, dict[str, Any]] = {}
        for team in self.teams:
            sources = [(u["x"], u["z"]) for u in team["units"]] + [(b["x"], b["z"]) for b in team["buildings"]]
            explored = self._explored.setdefault(team["player"], set())
            for node in self.scenery:
                if any(math.hypot(node["x"] - sx, node["z"] - sz) < 60 for sx, sz in sources):
                    explored.add(node["id"])
            out[str(team["player"])] = {
                "full": True,
                "rows": [dict(n) for n in self.scenery if n["id"] in explored],
                "removed": [],
            }
        return out

    def _boot_teams(self) -> None:
        n = len(TEAM_DEFS)
        for i, team_def in enumerate(TEAM_DEFS):
            ang = (i / n) * math.tau - math.pi / 2
            cx = self.size * 0.5 + math.cos(ang) * self.size * 0.32
            cz = self.size * 0.5 + math.sin(ang) * self.size * 0.32
            buildings = [
                {"id": self._nid(), "kind": "civic_centre", "x": round(cx, 1), "z": round(cz, 1), "hp": 1.0, "cls": _cls("civic_centre")}
            ]
            for k, kind in enumerate(BUILDINGS):
                jitter = 18 + k * 8
                buildings.append(
                    {
                        "id": self._nid(),
                        "kind": kind,
                        "x": round(cx + math.cos(k) * jitter, 1),
                        "z": round(cz + math.sin(k * 1.3) * jitter, 1),
                        "hp": round(0.7 + self.rng.random() * 0.3, 2),
                        "cls": _cls(kind),
                    }
                )
            units = []
            for kind, count, spread in (
                (KINDS_INF[i % len(KINDS_INF)], 10 + i % 5, 22),
                (KINDS_CAV[i % len(KINDS_CAV)], 3 + i % 3, 16),
                ("citizen", 6, 28),
            ):
                for _ in range(count):
                    units.append(
                        {
                            "id": self._nid(),
                            "kind": kind,
                            "cls": _cls(kind),
                            "x": round(cx + self.rng.uniform(-spread, spread), 1),
                            "z": round(cz + self.rng.uniform(-spread, spread), 1),
                            "hp": round(0.35 + self.rng.random() * 0.65, 2),
                            "vx": self.rng.uniform(-4, 4),
                            "vz": self.rng.uniform(-4, 4),
                        }
                    )
            ally = TEAM_DEFS[(i + 1) % n].player if i % 4 == 0 else None
            diplomacy = {}
            for other in TEAM_DEFS:
                if other.player == team_def.player:
                    continue
                if ally and other.player == ally:
                    diplomacy[str(other.player)] = "ally"
                elif i % 5 == other.player % 5:
                    diplomacy[str(other.player)] = "neutral"
                else:
                    diplomacy[str(other.player)] = "enemy"
            self.teams.append(
                {
                    "player": team_def.player,
                    "team": team_def.slug,
                    "name": team_def.name,
                    "civ": team_def.civ,
                    "color": team_def.color,
                    "res": {
                        "food": 180 + i * 40,
                        "wood": 420 + i * 25,
                        "stone": 40 + i * 10,
                        "metal": 90 + i * 15,
                    },
                    "pop": len(units),
                    "popLimit": 50 + (i % 3) * 10,
                    "phase": ["village", "town", "city"][min(i // 3, 2)],
                    "diplomacy": diplomacy,
                    "units": units,
                    "buildings": buildings,
                    "stats": {
                        "enemyUnitsKilled": 4 + i * 3,
                        "unitsLost": 2 + i * 2,
                        "percentMapControlled": 8 + i * 2.4,
                    },
                    "state": "active",
                    "sharedLos": False,
                    "bot": {
                        "sha": f"{team_def.slug[:3]}{self.rng.randrange(16**6):06x}"[:7],
                        "status": "live",
                        "loaded_at": self.t - 40 - i,
                        "error": None,
                        "budget_ms": 12 + i * 3,
                        "budget_limit_ms": 150,
                        "crashes": 0,
                    },
                    "_cx": cx,
                    "_cz": cz,
                }
            )
        # One benched bot for the admin panel to show.
        self.teams[-1]["bot"]["status"] = "live"

    def _say(self, kind: str, text: str, player: int | None = None, team: str | None = None) -> None:
        ev = {"t": round(self.t, 1), "kind": kind, "text": text, "player": player, "team": team}
        self.feed.insert(0, ev)
        self.feed = self.feed[:120]

    def _unit_speed(self, u: dict[str, Any]) -> float:
        cls = u.get("cls") or []
        if "worker" in cls:
            return 4.8
        if "cavalry" in cls:
            return 11.5
        return 7.2

    def _pick_dest(self, team: dict[str, Any], u: dict[str, Any]) -> None:
        size = self.size
        cx, cz = team["_cx"], team["_cz"]
        cls = u.get("cls") or []
        if "worker" in cls:
            grove = self.rng.choice(self.scenery) if self.scenery else {"x": cx, "z": cz}
            u["_tx"] = max(8, min(size - 8, grove["x"] + self.rng.uniform(-6, 6)))
            u["_tz"] = max(8, min(size - 8, grove["z"] + self.rng.uniform(-6, 6)))
            return
        if "cavalry" in cls:
            other = self.rng.choice(self.teams)
            u["_tx"] = max(8, min(size - 8, other["_cx"] + self.rng.uniform(-28, 28)))
            u["_tz"] = max(8, min(size - 8, other["_cz"] + self.rng.uniform(-28, 28)))
            return
        if u.get("_raid"):
            u["_tx"], u["_tz"] = cx + self.rng.uniform(-16, 16), cz + self.rng.uniform(-16, 16)
            u["_raid"] = False
        else:
            u["_tx"] = cx + (size * 0.5 - cx) * 0.55 + self.rng.uniform(-18, 18)
            u["_tz"] = cz + (size * 0.5 - cz) * 0.55 + self.rng.uniform(-18, 18)
            u["_raid"] = True
        u["_tx"] = max(8, min(size - 8, u["_tx"]))
        u["_tz"] = max(8, min(size - 8, u["_tz"]))

    def _walk(self, team: dict[str, Any], u: dict[str, Any], dt: float) -> None:
        tx, tz = u.get("_tx"), u.get("_tz")
        if tx is None or math.hypot(u["x"] - tx, u["z"] - tz) < 5:
            self._pick_dest(team, u)
            tx, tz = u["_tx"], u["_tz"]
        dx, dz = tx - u["x"], tz - u["z"]
        dist = math.hypot(dx, dz) or 1.0
        spd = self._unit_speed(u)
        u["vx"] = dx / dist * spd
        u["vz"] = dz / dist * spd
        u["x"] = max(6, min(self.size - 6, u["x"] + u["vx"] * dt))
        u["z"] = max(6, min(self.size - 6, u["z"] + u["vz"] * dt))

    def _reject(self, source: str, error: str, player: int, team: str, sha: str | None = None) -> None:
        item = Reject(
            t=round(self.t, 1),
            source=source,  # type: ignore[arg-type]
            error=error,
            team=team,
            player=player,
            sha=sha,
            step=self.step,
        )
        self.rejects.insert(0, reject_to_json(item))
        self.rejects = self.rejects[:80]
        self.feed.insert(0, feed_item_for_reject(item))
        self.feed = self.feed[:120]

    def _kill(self, killer: str, victim: str, text: str, player: int | None = None) -> None:
        self.kills.insert(0, {"t": round(self.t, 1), "killer": killer, "victim": victim, "text": text})
        self.kills = self.kills[:40]
        self._say("kill", text, player, killer)

    def _backfill_feed(self) -> None:
        samples = [
            (2, "gaul", "github", "PR #4 merged: hold the river ford"),
            (3, "rome", "victory", "Rome is victorious over a Britain raid"),
            (6, "athens", "github", "checks green on #7 (starter_rush)"),
        ]
        t0 = self.t
        for i, (player, team, kind, text) in enumerate(reversed(samples)):
            self.t = t0 - (len(samples) - i) * 4
            self._say(kind, text, player or None, team)
        self.t = t0
        gaul = next(t for t in self.teams if t["team"] == "gaul")
        gaul["bot"]["status"] = "rejected"
        gaul["bot"]["error"] = "import socket is not allowed"
        gaul["bot"]["crashes"] = 1
        gaul["bot"]["loaded_at"] = self.t
        self._reject("bot", "import socket is not allowed", 2, "gaul", gaul["bot"]["sha"])
        self._reject("order", "command 'evaluate' is not allow-listed", 1, "sparta")
        self._reject("order", "entity 5120 is not owned by this player", 3, "rome")
        self._kill("sparta", "gaul", "Sparta killed 6 Gaul swordsmen", 1)
        self._kill("rome", "britain", "Rome razed a Britain house", 3)
        self._kill("persia", "athens", "Persia wiped an Athenian pack", 5)

    def _visibility(self) -> dict[str, dict[str, str]]:
        vis: dict[str, dict[str, str]] = {}
        for observer in self.teams:
            seen: dict[str, str] = {}
            sources = [(u["x"], u["z"], 78 if "cavalry" not in u.get("cls", []) else 88) for u in observer["units"]]
            sources += [(b["x"], b["z"], 95 if b["kind"] == "civic_centre" else 42) for b in observer["buildings"]]
            ally_ids = {int(pid) for pid, st in observer["diplomacy"].items() if st == "ally" and observer.get("sharedLos")}
            for other in self.teams:
                if other["player"] == observer["player"]:
                    continue
                if other["player"] in ally_ids:
                    continue
                for e in other["units"] + other["buildings"]:
                    best = "hidden"
                    for sx, sz, rad in sources:
                        d = math.hypot(e["x"] - sx, e["z"] - sz)
                        if d < rad * 0.62:
                            best = "visible"
                            break
                        if d < rad and best != "visible":
                            best = "fogged"
                    if best != "hidden":
                        seen[str(e["id"])] = best
            vis[str(observer["player"])] = seen
        return vis

    def tick(self) -> None:
        if self.control.paused or self.control.status in ("ended", "lobby"):
            return
        dt = 0.5 * max(self.control.speed, 0.25)
        self.t = round(self.t + dt, 2)
        self.step += max(1, int(dt / 0.2))
        for t in self.teams:
            if t["player"] in self.control.benched:
                t["bot"]["status"] = "benched"
                t["bot"]["error"] = "benched from admin"
                continue
            if t["bot"]["status"] == "benched" and t["player"] not in self.control.benched:
                t["bot"]["status"] = "live"
                t["bot"]["error"] = None
                t["bot"]["loaded_at"] = self.t
                t["bot"]["sha"] = f"{t['team'][:3]}{self.rng.randrange(16**6):06x}"[:7]
            for u in t["units"]:
                self._walk(t, u, dt)
            t["res"]["food"] = round(t["res"]["food"] + self.rng.uniform(0.4, 1.6) * self.control.speed, 1)
            t["res"]["wood"] = round(t["res"]["wood"] + self.rng.uniform(0.3, 1.2) * self.control.speed, 1)
            t["pop"] = len(t["units"])
            t["bot"]["budget_ms"] = round(8 + self.rng.random() * 40, 1)
            t["stats"]["percentMapControlled"] = round(
                min(42, max(4, t["stats"]["percentMapControlled"] + self.rng.uniform(-0.05, 0.12))), 1
            )
        # Rare events only — walking is on the map, not a new feed line.
        if self.step % 96 == 0:
            a, b = self.rng.sample(self.teams, 2)
            lost = self.rng.randint(1, 3)
            a["stats"]["enemyUnitsKilled"] = int(a["stats"]["enemyUnitsKilled"]) + lost
            b["stats"]["unitsLost"] = int(b["stats"]["unitsLost"]) + lost
            if b["units"]:
                for _ in range(min(lost, 2)):
                    if b["units"]:
                        b["units"].pop()
            text = f"{a['name']} killed {soldiers_phrase(lost, b['name'])}"
            self._kill(a["team"], b["team"], text, a["player"])
            if not b["units"] and a["team"] not in self._victories:
                self._victories.add(a["team"])
                self._say("victory", f"{a['name']} is victorious over {b['name']}", a["player"], a["team"])
        if self.step % 180 == 0:
            t = self.rng.choice(self.teams)
            self._say("github", f"PR #{self.rng.randint(2, 18)} opened on {t['team']}", t["player"], t["team"])
        if self.step % 150 == 0:
            t = self.rng.choice(self.teams)
            self._reject(
                "order",
                f"at most 50 orders per decision tick (got {50 + self.rng.randint(1, 12)})",
                t["player"],
                t["team"],
                t["bot"].get("sha"),
            )
        if self.step % 110 == 0:
            t = self.rng.choice(self.teams)
            kind = self.rng.choice(KINDS_INF)
            t["units"].append(
                {
                    "id": self._nid(),
                    "kind": kind,
                    "cls": _cls(kind),
                    "x": t["buildings"][0]["x"],
                    "z": t["buildings"][0]["z"],
                    "hp": 1.0,
                    "vx": 0.0,
                    "vz": 0.0,
                }
            )
            t["pop"] = len(t["units"])
        if self.step % 240 == 0:
            a, b = self.rng.sample(self.teams, 2)
            a["diplomacy"][str(b["player"])] = "neutral"

    def snapshot(self) -> dict[str, Any]:
        teams = []
        for t in self.teams:
            row = {k: v for k, v in t.items() if not k.startswith("_")}
            units = []
            for u in row["units"]:
                units.append({k: v for k, v in u.items() if not str(k).startswith("_")})
            row["units"] = units
            teams.append(row)
        status = self.control.status
        if self.control.paused:
            status = "paused"
        return {
            "type": "snap",
            "match": self.match,
            "t": round(self.t, 1),
            "step": self.step,
            "status": status,
            "map": {"size": self.size, "name": "fake-valley", "scenery": self.scenery},
            "teams": teams,
            "feed": list(self.feed),
            "rejects": list(self.rejects),
            "errors": list(self.rejects),
            "kills": list(self.kills),
            "visibility": self._visibility(),
            "team_nodes": self._team_nodes(),
        }


class FakePublisher:
    def __init__(self, settings: Settings, control: ControlBus) -> None:
        self.settings = settings
        self.control = control
        self.match = FakeMatch(settings, control)
        self.clients: set[ServerConnection] = set()
        self.ready = asyncio.Event()
        self._stop = asyncio.Event()

    async def _handler(self, ws: ServerConnection) -> None:
        self.clients.add(ws)
        try:
            await ws.send(json.dumps(self.match.snapshot()))
            await ws.wait_closed()
        finally:
            self.clients.discard(ws)

    async def _loop(self) -> None:
        while not self._stop.is_set():
            self.match.tick()
            payload = json.dumps(self.match.snapshot())
            dead = []
            for ws in list(self.clients):
                try:
                    await ws.send(payload)
                except Exception:
                    dead.append(ws)
            for ws in dead:
                self.clients.discard(ws)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=0.5)
            except TimeoutError:
                pass

    async def run(self) -> None:
        async with serve(self._handler, self.settings.runner_host, self.settings.runner_port, reuse_address=True):
            self.ready.set()
            loop = asyncio.create_task(self._loop())
            try:
                await self._stop.wait()
            finally:
                loop.cancel()

    def stop(self) -> None:
        self._stop.set()


async def port_open(host: str, port: int) -> bool:
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=0.25)
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
        return True
    except Exception:
        return False
