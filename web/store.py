"""In-memory latest snapshot, browser clients, and admin control stubs."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import WebSocket

from web.config import KeyRecord, Settings
from web.deaths import DeathBook, overlay_stats, with_snapshot
from web.filter import admin_state, dump_admin, dump_spectator, dump_team, spectator_state, team_state
from web.keys import admin_record, spectator_record
from web.models import Member


class ControlBus:
    """Admin stubs share this with the in-process fake publisher."""

    def __init__(self) -> None:
        self.paused = False
        self.speed = 1.0
        self.benched: set[int] = set()
        self.status = "running"
        self.members: dict[int, list[Member]] = {}
        self.events: list[dict[str, Any]] = []

    def note(self, kind: str, text: str, t: float = 0, player: int | None = None, team: str | None = None) -> dict[str, Any]:
        ev = {"t": t, "kind": kind, "text": text, "player": player, "team": team}
        self.events.append(ev)
        self.events = self.events[-80:]
        return ev


class Store:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.full: dict[str, Any] | None = None
        self.control = ControlBus()
        self.clients: dict[WebSocket, KeyRecord] = {}
        self.lock = asyncio.Lock()
        self.deaths = DeathBook()

    def player_keys(self) -> dict[int, str]:
        return {r.player: r.key for r in self.settings.keys.values() if r.role == "team" and r.player is not None}

    def apply_snap(self, msg: dict[str, Any]) -> dict[str, Any]:
        """Accept a full spectator snap (`teams` or WS2 `factions`) or a SPEC 4.4 object (`me`)."""
        msg = _normalize_runner_snap(msg)
        if msg.get("me") and not msg.get("teams"):
            # Per-team push from WS4: stash under teams[player] and rebuild a full snap.
            me = msg["me"]
            player = int(me["player"])
            full = dict(self.full or {"match": msg.get("match", "A"), "t": 0, "step": 0, "teams": [], "feed": [], "kills": [], "visibility": {}, "map": {}})
            teams = [t for t in full.get("teams") or [] if int(t["player"]) != player]
            teams.append(
                {
                    "player": player,
                    "team": me.get("team"),
                    "name": me.get("team"),
                    "civ": me.get("civ"),
                    "color": "#888",
                    "res": me.get("res") or {},
                    "pop": me.get("pop") or 0,
                    "popLimit": me.get("popLimit") or 0,
                    "phase": me.get("phase") or "village",
                    "diplomacy": msg.get("diplomacy") or {},
                    "units": msg.get("units") or [],
                    "buildings": msg.get("buildings") or [],
                    "stats": msg.get("stats") or {},
                    "state": "active",
                    "bot": msg.get("bot"),
                }
            )
            full.update({"t": msg.get("t", full.get("t")), "step": msg.get("step", full.get("step")), "match": msg.get("match", full.get("match")), "teams": teams})
            if msg.get("feed"):
                full["feed"] = msg["feed"]
            if msg.get("rejects"):
                kept = [r for r in (full.get("rejects") or []) if r.get("player") != player]
                kept.extend(list(msg["rejects"]))
                full["rejects"] = kept[-80:]
            vis = dict(full.get("visibility") or {})
            vis[str(player)] = {
                str(e["id"]): ("fogged" if e.get("fogged") else "visible") for e in msg.get("visible_enemies") or []
            }
            full["visibility"] = vis
            self.full = self._fold_deaths(full)
            return self.full
        snap = dict(msg)
        snap.pop("type", None)
        if self.control.events:
            feed = list(snap.get("feed") or [])
            for ev in self.control.events:
                if ev not in feed:
                    feed.insert(0, ev)
            snap["feed"] = feed[:120]
        if self.control.paused:
            snap["status"] = "paused"
        elif self.control.status:
            snap.setdefault("status", self.control.status)
        self.full = self._fold_deaths(snap)
        return self.full

    def _fold_deaths(self, snap: dict[str, Any]) -> dict[str, Any]:
        """Standings killed/lost come from vanished units, not leftover 0 stats."""
        teams = list(snap.get("teams") or [])
        if not teams:
            return snap
        self.deaths = with_snapshot(self.deaths, teams, str(snap.get("match") or ""))
        out = dict(snap)
        out["teams"] = overlay_stats(
            teams, self.deaths, kills=out.get("kills"), feed=out.get("feed")
        )
        return out

    def view_for(self, rec: KeyRecord) -> dict[str, Any] | None:
        full = self.full
        if not full:
            return None
        if rec.role == "spectator":
            return {"type": "snap", "role": "spectator", **dump_spectator(spectator_state(full))}
        if rec.role == "admin":
            spec = spectator_record(self.settings)
            return {
                "type": "snap",
                "role": "admin",
                **dump_admin(
                    admin_state(
                        full,
                        keys=self.player_keys(),
                        spectator_key=spec.key if spec else "",
                        members=self.control.members,
                        benched=self.control.benched,
                        paused=self.control.paused,
                        speed=self.control.speed,
                    )
                ),
            }
        if rec.role == "team" and rec.player is not None:
            return {"type": "snap", "role": "team", **dump_team(team_state(full, rec.player))}
        return None

    async def register(self, ws: WebSocket, rec: KeyRecord) -> None:
        self.clients[ws] = rec
        view = self.view_for(rec)
        if view:
            await ws.send_json(view)

    def drop(self, ws: WebSocket) -> None:
        self.clients.pop(ws, None)

    async def broadcast(self) -> None:
        dead: list[WebSocket] = []
        for ws, rec in list(self.clients.items()):
            view = self.view_for(rec)
            if view is None:
                continue
            try:
                await ws.send_json(view)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.pop(ws, None)


def _normalize_runner_snap(msg: dict[str, Any]) -> dict[str, Any]:
    """WS2 publishes spectator envelopes with `factions` + `mapSize`."""
    out = dict(msg)
    out.pop("type", None)
    if out.get("factions") and not out.get("teams"):
        teams = []
        for f in out["factions"]:
            me = f.get("me") or {}
            teams.append(
                {
                    "player": f.get("player") or me.get("player"),
                    "team": f.get("slug") or f.get("team") or me.get("team"),
                    "name": f.get("name") or f.get("slug") or me.get("team"),
                    "civ": f.get("civ") or me.get("civ") or "",
                    "color": f.get("color") or "#888888",
                    "res": me.get("res") or f.get("res") or {},
                    "pop": me.get("pop") or f.get("pop") or 0,
                    "popLimit": me.get("popLimit") or f.get("popLimit") or 0,
                    "phase": me.get("phase") or f.get("phase") or "village",
                    "diplomacy": f.get("diplomacy") or {},
                    "units": f.get("units") or [],
                    "buildings": f.get("buildings") or [],
                    "stats": f.get("stats") or {},
                    "state": f.get("state") or "active",
                    "bot": f.get("bot"),
                    "rejects": f.get("rejects") or [],
                }
            )
        out["teams"] = teams
        if "map" not in out:
            out["map"] = {
                "size": out.get("mapSize") or 320,
                "name": "",
                "scenery": out.get("scenery") or [],
            }
    return out
