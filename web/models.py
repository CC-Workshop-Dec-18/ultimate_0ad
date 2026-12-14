"""Pydantic models for SPEC 4.4 team state plus spectator/admin envelopes."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Resources(BaseModel):
    model_config = ConfigDict(extra="allow")
    food: float = 0
    wood: float = 0
    stone: float = 0
    metal: float = 0


class Me(BaseModel):
    model_config = ConfigDict(extra="allow")
    player: int
    team: str
    civ: str
    res: Resources
    pop: int
    popLimit: int
    phase: str


class Unit(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: int
    kind: str
    cls: list[str] = Field(default_factory=list)
    x: float
    z: float
    hp: float = 1.0
    vx: float = 0.0
    vz: float = 0.0


class Building(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: int
    kind: str
    x: float
    z: float
    hp: float = 1.0


class VisibleEnemy(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: int
    owner: int
    kind: str
    x: float
    z: float
    fogged: bool = False
    cls: list[str] = Field(default_factory=list)
    hp: float | None = None
    vx: float = 0.0
    vz: float = 0.0
    last_seen_t: float | None = None


class FeedItem(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: str | None = None
    t: float
    kind: str
    text: str
    team: str | None = None
    player: int | None = None
    source: str | None = None
    rejected: bool = False
    error: str | None = None
    sha: str | None = None
    step: int | None = None


class BotStatus(BaseModel):
    model_config = ConfigDict(extra="allow")
    sha: str = ""
    status: Literal["live", "benched", "rejected"] = "live"
    loaded_at: float = 0
    error: str | None = None
    budget_ms: float = 0
    budget_limit_ms: float = 150
    crashes: int = 0


class ScoreboardRow(BaseModel):
    """Numbers are omitted (None) for rival teams on a team page."""

    model_config = ConfigDict(extra="allow")
    player: int
    team: str
    name: str
    color: str
    hidden: bool = False
    pop: int | None = None
    military: int | None = None
    phase: str | None = None
    state: str | None = None


class MapInfo(BaseModel):
    model_config = ConfigDict(extra="allow")
    size: float = 320
    name: str = ""
    scenery: list[dict[str, Any]] = Field(default_factory=list)


class KillEvent(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: str | None = None
    t: float
    killer: str
    victim: str
    text: str


class TeamState(BaseModel):
    """GET /api/state and WebSocket `snap` for a team key. SPEC 4.4 plus UI extras."""

    model_config = ConfigDict(extra="allow")
    match: str
    t: float
    step: int
    me: Me
    diplomacy: dict[str, str]
    units: list[Unit]
    buildings: list[Building]
    visible_enemies: list[VisibleEnemy]
    stats: dict[str, float | int]
    feed: list[FeedItem]
    rejects: list[dict[str, Any]] = Field(default_factory=list)
    errors: list[dict[str, Any]] = Field(default_factory=list)
    events: list[dict[str, Any]] = Field(default_factory=list)
    kills: list[KillEvent] = Field(default_factory=list)
    bot: BotStatus | None = None
    scoreboard: list[ScoreboardRow] = Field(default_factory=list)
    map: MapInfo | None = None
    status: str = "running"
    force: dict[str, int] = Field(default_factory=dict)
    seen: dict[str, int] = Field(default_factory=dict)
    fogged: int = 0
    legend: list[dict[str, str]] = Field(default_factory=list)
    resource_labels: list[dict[str, str]] = Field(default_factory=list)
    hq_badges: list[dict[str, Any]] = Field(default_factory=list)


class SpectatorTeam(BaseModel):
    model_config = ConfigDict(extra="allow")
    player: int
    team: str
    name: str
    civ: str
    color: str
    res: Resources
    pop: int
    popLimit: int
    phase: str
    diplomacy: dict[str, str] = Field(default_factory=dict)
    units: list[Unit] = Field(default_factory=list)
    buildings: list[Building] = Field(default_factory=list)
    stats: dict[str, float | int] = Field(default_factory=dict)
    state: str = "active"
    bot: BotStatus | None = None
    sharedLos: bool = False
    force: dict[str, int] = Field(default_factory=dict)


class Standing(BaseModel):
    model_config = ConfigDict(extra="allow")
    rank: int
    player: int
    team: str
    name: str
    color: str
    percentMapControlled: float = 0
    enemyUnitsKilled: int = 0
    unitsLost: int = 0
    pop: int = 0
    phase: str = ""
    state: str = "active"


class SpectatorState(BaseModel):
    model_config = ConfigDict(extra="allow")
    match: str
    run_id: str = ""
    t: float
    step: int
    status: str = "running"
    teams: list[SpectatorTeam]
    standings: list[Standing]
    feed: list[FeedItem]
    rejects: list[dict[str, Any]] = Field(default_factory=list)
    errors: list[dict[str, Any]] = Field(default_factory=list)
    events: list[dict[str, Any]] = Field(default_factory=list)
    kills: list[KillEvent] = Field(default_factory=list)
    map: MapInfo | None = None
    legend: list[dict[str, str]] = Field(default_factory=list)
    resource_labels: list[dict[str, str]] = Field(default_factory=list)
    hq_badges: list[dict[str, Any]] = Field(default_factory=list)


class Member(BaseModel):
    model_config = ConfigDict(extra="allow")
    name: str
    github_login: str = ""


class AdminTeam(BaseModel):
    model_config = ConfigDict(extra="allow")
    player: int
    team: str
    name: str
    civ: str
    color: str
    key: str
    members: list[Member] = Field(default_factory=list)
    bot: BotStatus | None = None
    state: str = "active"
    benched: bool = False
    units: list[Unit] = Field(default_factory=list)
    buildings: list[Building] = Field(default_factory=list)


class AdminState(BaseModel):
    model_config = ConfigDict(extra="allow")
    match: str
    t: float
    step: int
    status: str = "lobby"
    speed: float = 1.0
    paused: bool = False
    teams: list[AdminTeam]
    spectator_key: str
    spectator_path: str = ""
    feed: list[FeedItem] = Field(default_factory=list)
    rejects: list[dict[str, Any]] = Field(default_factory=list)
    errors: list[dict[str, Any]] = Field(default_factory=list)
    events: list[dict[str, Any]] = Field(default_factory=list)
    map: MapInfo | None = None
