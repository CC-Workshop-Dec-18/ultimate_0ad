"""In-process fan-out from the runner pub/sub to browser sockets."""

from __future__ import annotations

import json
from collections import deque
from typing import Any

from fastapi import WebSocket

from arena.codec import to_jsonable
from arena.models import MatchConfig, parsed_event, parsed_team_state


class Hub:
    def __init__(self, match: MatchConfig) -> None:
        self.match = match
        self.latest: dict[str, dict[str, Any]] = {}
        self.scenery: dict[str, Any] | None = None
        self.hello: dict[str, Any] | None = None
        self.feed: deque[dict[str, Any]] = deque(maxlen=200)
        self.browsers: dict[WebSocket, str] = {}  # websocket -> team slug or "spectator"
        self.keys: dict[str, str] = {}
        if match.spectator_key:
            self.keys[match.spectator_key] = "spectator"
        for team in match.teams:
            if team.key:
                self.keys[team.key] = team.slug
        self.team_meta = [
            {
                "slug": t.slug,
                "name": t.name,
                "civ": t.civ,
                "player_id": t.player_id,
                "color": t.color,
            }
            for t in match.teams
        ]

    def lookup(self, key: str | None) -> str | None:
        if not key:
            return None
        return self.keys.get(key)

    def handle_runner(self, message: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
        """Apply a runner message. Returns (audience, payload) pairs to send.

        audience is a team slug, ``spectator``, or ``*`` (everyone, already filtered).
        """
        kind = message.get("type")
        outbound: list[tuple[str, dict[str, Any]]] = []
        if kind == "hello":
            self.hello = message
            if message.get("teams"):
                self.team_meta = list(message["teams"])
            outbound.append(("*", {**message, "teams": self.team_meta}))
        elif kind == "scenery":
            self.scenery = message
            outbound.append(("*", message))
        elif kind == "snap":
            states = message.get("states") or {}
            for slug, raw in states.items():
                state = parsed_team_state(raw)
                self.latest[slug] = to_jsonable(state)
            outbound.append(("*", None))  # sentinel: fan out per client
        elif kind == "event":
            event = parsed_event(message["event"])
            dumped = to_jsonable(event)
            self.feed.appendleft(dumped)
            outbound.append(("*", {"type": "event", "event": dumped}))
        return outbound

    def team_snap(self, slug: str) -> dict[str, Any] | None:
        state = self.latest.get(slug)
        if state is None:
            return None
        return {"type": "snap", **state}

    def spectator_snap(self) -> dict[str, Any] | None:
        if not self.latest:
            return None
        any_state = next(iter(self.latest.values()))
        factions = {}
        for meta in self.team_meta:
            slug = meta["slug"]
            state = self.latest.get(slug)
            if not state:
                continue
            factions[slug] = {
                **meta,
                "me": state["me"],
                "units": state["units"],
                "buildings": state["buildings"],
                "stats": state["stats"],
                "diplomacy": state["diplomacy"],
            }
        return {
            "type": "snap",
            "spectator": True,
            "match": any_state["match"],
            "t": any_state["t"],
            "step": any_state["step"],
            "factions": factions,
            "feed": list(self.feed)[:80],
        }

    def hello_for(self, who: str) -> dict[str, Any]:
        return {
            "type": "hello",
            "you": who,
            "spectator": who == "spectator",
            "teams": self.team_meta,
            "match": self.match.id,
        }

    def filter_event(self, event: dict[str, Any], who: str) -> dict[str, Any] | None:
        if who == "spectator":
            return {"type": "event", "event": event}
        if event.get("team") in {who, None, ""}:
            return {"type": "event", "event": event}
        return None

    async def broadcast(self, outbound: list[tuple[str, dict[str, Any] | None]]) -> None:
        dead: list[WebSocket] = []
        for ws, who in list(self.browsers.items()):
            try:
                for audience, payload in outbound:
                    if payload is None:
                        msg = (
                            self.spectator_snap()
                            if who == "spectator"
                            else self.team_snap(who)
                        )
                        if msg:
                            await ws.send_text(json.dumps(msg))
                        continue
                    if audience not in {"*", who}:
                        continue
                    if payload.get("type") == "event":
                        filtered = self.filter_event(payload["event"], who)
                        if filtered:
                            await ws.send_text(json.dumps(filtered))
                        continue
                    await ws.send_text(json.dumps(payload))
            except Exception:  # noqa: BLE001 — drop dead sockets
                dead.append(ws)
        for ws in dead:
            self.browsers.pop(ws, None)

    async def send_catch_up(self, ws: WebSocket, who: str) -> None:
        await ws.send_text(json.dumps(self.hello_for(who)))
        if self.scenery:
            await ws.send_text(json.dumps(self.scenery))
        snap = self.spectator_snap() if who == "spectator" else self.team_snap(who)
        if snap:
            await ws.send_text(json.dumps(snap))
        for event in reversed(list(self.feed)):
            filtered = self.filter_event(event, who)
            if filtered:
                await ws.send_text(json.dumps(filtered))
