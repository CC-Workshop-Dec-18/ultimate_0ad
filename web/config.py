"""Ports, demo keys, and env. No production secrets live here."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Literal


WEB_HOST = os.environ.get("ARENA_WEB_HOST", "127.0.0.1")
WEB_PORT = int(os.environ.get("ARENA_WEB_PORT", "8000"))
RUNNER_WS = os.environ.get("ARENA_RUNNER_WS", "ws://127.0.0.1:8100")
RUNNER_HOST = os.environ.get("ARENA_RUNNER_HOST", "127.0.0.1")
RUNNER_PORT = int(os.environ.get("ARENA_RUNNER_PORT", "8100"))

# auto: start a fake publisher on :8100 if nothing is listening.
# always: always start the fake (fails if the port is taken by a real runner).
# never: only subscribe; wait for the runner.
FAKE_MODE = os.environ.get("ARENA_FAKE", "auto")


Role = Literal["team", "spectator", "admin"]


@dataclass(frozen=True)
class KeyRecord:
    key: str
    role: Role
    slug: str
    name: str
    color: str
    civ: str = ""
    player: int | None = None


# Workshop demo keys. Obvious fakes, not production tokens.
# Override later from match.json / the DB once WS0 lands.
DEMO_TEAMS: tuple[KeyRecord, ...] = (
    KeyRecord("demo-sparta", "team", "sparta", "Sparta", "#D9561F", "spart", 1),
    KeyRecord("demo-gaul", "team", "gaul", "Gaul", "#2F6FDE", "gaul", 2),
    KeyRecord("demo-rome", "team", "rome", "Rome", "#C41E3A", "rome", 3),
    KeyRecord("demo-carthage", "team", "carthage", "Carthage", "#7B2D8E", "cart", 4),
    KeyRecord("demo-persia", "team", "persia", "Persia", "#D4A017", "pers", 5),
    KeyRecord("demo-athens", "team", "athens", "Athens", "#1AA6A6", "athen", 6),
    KeyRecord("demo-britons", "team", "britons", "Britons", "#3B7A3B", "brit", 7),
    KeyRecord("demo-mauryas", "team", "mauryas", "Mauryas", "#C44B8A", "maur", 8),
)

SPECTATOR_KEY = KeyRecord("demo-spectator", "spectator", "spectator", "Spectator", "#F5F5F5")
ADMIN_KEY = KeyRecord("demo-admin", "admin", "admin", "Admin", "#D9561F")


def default_keys() -> dict[str, KeyRecord]:
    records = [*DEMO_TEAMS, SPECTATOR_KEY, ADMIN_KEY]
    extra = os.environ.get("ARENA_EXTRA_KEYS", "")
    # Format: role:key:slug:name:color:civ:player, ...
    for chunk in extra.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        parts = chunk.split(":")
        if len(parts) < 5:
            continue
        player = int(parts[6]) if len(parts) > 6 and parts[6] else None
        records.append(
            KeyRecord(
                key=parts[1],
                role=parts[0],  # type: ignore[arg-type]
                slug=parts[2],
                name=parts[3],
                color=parts[4],
                civ=parts[5] if len(parts) > 5 else "",
                player=player,
            )
        )
    return {r.key: r for r in records}


@dataclass
class Settings:
    web_host: str = WEB_HOST
    web_port: int = WEB_PORT
    runner_ws: str = RUNNER_WS
    runner_host: str = RUNNER_HOST
    runner_port: int = RUNNER_PORT
    fake_mode: str = FAKE_MODE
    keys: dict[str, KeyRecord] = field(default_factory=default_keys)
    match_id: str = os.environ.get("ARENA_MATCH", "A")
