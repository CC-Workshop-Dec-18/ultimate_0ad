"""Load and validate `match/*.json` (SPEC WS2 / section 3)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# 0 A.D. C++ MAX_NUM_PLAYERS. Used only when validating match JSON (SPEC §2).
_ENGINE_PLAYER_CAP_DEFAULT = 8

_STARTING_RESOURCES = {
    "very low": 100,
    "low": 200,
    "medium": 300,
    "high": 500,
    "very high": 1000,
    "deathmatch": 50000,
}

_VICTORY_SCRIPTS = {
    "conquest": [
        "scripts/TriggerHelper.js",
        "scripts/ConquestCommon.js",
        "scripts/Conquest.js",
    ],
    # Ours (ops/0ad-mod/user/maps/scripts): defeated with no military units AND no civic centre.
    # The stock ConquestUnits.js defeats at the last unit of any kind, even with a civic centre up.
    "conquest_units": [
        "scripts/TriggerHelper.js",
        "scripts/ConquestCommon.js",
        "scripts/ArenaConquestUnits.js",
    ],
    "conquest_civiccentres": [
        "scripts/TriggerHelper.js",
        "scripts/ConquestCommon.js",
        "scripts/ConquestCivicCentres.js",
    ],
    "wonder": ["scripts/TriggerHelper.js", "scripts/WonderVictory.js"],
}


@dataclass(frozen=True)
class TeamConfig:
    slug: str
    name: str
    civ: str
    player_id: int
    color: str = "#888888"
    team: int | None = None
    bot: str = "idle"
    faction_dir: str | None = None
    repo_url: str | None = None


@dataclass(frozen=True)
class MatchConfig:
    id: str
    map: str
    map_type: str = "scenario"
    biome: str = "generic/temperate"  # random maps only (maps/random/rmbiome/...)
    player_placement: str = "circle"  # random maps only: circle | river | groupedLines | stronghold | randomGroup
    circular_map: bool = True  # random maps only
    size: int = 256
    seed: int = 0
    speed: float = 1.0
    decision_interval_steps: int = 5
    # Teams are unlocked so bots can ally and break alliances (AGENTS.md: "Alliances OK; last standing team wins").
    teams_locked: bool = False
    # Last man standing: allied victory off, so allies never share a win (0 A.D. Setup.js:
    # SetAlliedVictory(LockTeams || !LastManStanding)). A round ends when one player is left, or at the cap.
    last_man_standing: bool = True
    victory: list[str] = field(default_factory=lambda: ["conquest"])
    starting_resources: str | int = "medium"
    ceasefire: int = 0
    save_replay: bool = False
    game_host: str = "127.0.0.1"
    game_port: int = 6000
    publish_port: int = 8100
    engine_player_cap: int = _ENGINE_PLAYER_CAP_DEFAULT
    snapshot_interval_steps: int = 50  # 10 s of game time at 200 ms/step
    stats_interval_steps: int = 50
    max_catchup_steps: int = 5
    bot_budget_ms: int = 150
    bench_seconds: float = 30.0
    crash_limit: int = 3
    teams: list[TeamConfig] = field(default_factory=list)
    source_path: Path | None = None

    @property
    def starting_resources_value(self) -> int:
        if isinstance(self.starting_resources, int):
            return self.starting_resources
        key = str(self.starting_resources).strip().lower()
        if key not in _STARTING_RESOURCES:
            raise ValueError(f"unknown starting_resources {self.starting_resources!r}")
        return _STARTING_RESOURCES[key]

    def team_by_slug(self, slug: str) -> TeamConfig:
        for team in self.teams:
            if team.slug == slug:
                return team
        raise KeyError(slug)

    def team_by_player(self, player_id: int) -> TeamConfig:
        for team in self.teams:
            if team.player_id == player_id:
                return team
        raise KeyError(player_id)

    def to_scenario_json(self) -> str:
        """Build the 0 A.D. `/reset` body from this match config."""
        scripts: list[str] = []
        for cond in self.victory:
            for script in _VICTORY_SCRIPTS.get(cond, []):
                if script not in scripts:
                    scripts.append(script)
        player_data = []
        for team in sorted(self.teams, key=lambda t: t.player_id):
            r, g, b = _parse_color(team.color)
            alliance = team.team if team.team is not None else -1
            player_data.append(
                {
                    "Name": team.name,
                    "Civ": team.civ,
                    "Color": {"r": r, "g": g, "b": b},
                    "AI": "",
                    "AIDiff": 3,
                    "AIBehavior": "random",
                    "Team": alliance,
                }
            )
        settings: dict[str, Any] = {
            "Name": self.id,
            "mapType": self.map_type,
            "Size": self.size,
            "Seed": self.seed,
            "AISeed": self.seed,
            "CheatsEnabled": False,
            "Ceasefire": self.ceasefire,
            "StartingResources": self.starting_resources_value,
            "LockTeams": self.teams_locked,
            "LastManStanding": self.last_man_standing,
            "VictoryConditions": list(self.victory),
            "TriggerScripts": scripts,
            "PlayerData": player_data,
        }
        if self.map_type == "random":
            # The game-setup GUI fills these from maps/random/<name>.json; the RL /reset does not.
            # Without attribs.script the engine aborts with 'Importing file "" is disallowed'.
            settings["Script"] = Path(self.map).name + ".js"
            settings["Biome"] = self.biome
            settings["PlayerPlacement"] = self.player_placement
            settings["CircularMap"] = self.circular_map
        payload = {
            "settings": settings,
            "mapType": self.map_type,
            "map": self.map,
            "gameSpeed": 1,
        }
        if self.map_type == "random":
            payload["script"] = settings["Script"]  # CGame reads attribs.script for random maps
        return json.dumps(payload)


def load_match(path: str | Path) -> MatchConfig:
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    return match_from_dict(data, source_path=path)


def match_from_dict(data: dict[str, Any], source_path: Path | None = None) -> MatchConfig:
    if not isinstance(data, dict):
        raise ValueError("match config must be a JSON object")
    teams_raw = data.get("teams")
    if not isinstance(teams_raw, list) or not teams_raw:
        raise ValueError("match config needs a non-empty teams list")

    cap = int(data.get("engine_player_cap", _ENGINE_PLAYER_CAP_DEFAULT))
    if cap < 1:
        raise ValueError("engine_player_cap must be >= 1")
    if len(teams_raw) > cap:
        raise ValueError(
            f"match.json has {len(teams_raw)} teams; engine_player_cap is {cap}"
        )

    teams: list[TeamConfig] = []
    seen_players: set[int] = set()
    seen_slugs: set[str] = set()
    for raw in teams_raw:
        team = _team_from_dict(raw)
        if team.player_id in seen_players:
            raise ValueError(f"duplicate player_id {team.player_id}")
        if team.slug in seen_slugs:
            raise ValueError(f"duplicate team slug {team.slug!r}")
        if team.player_id < 1:
            raise ValueError("player_id must be >= 1 (0 is Gaia)")
        seen_players.add(team.player_id)
        seen_slugs.add(team.slug)
        teams.append(team)

    speed = float(data.get("speed", 1.0))
    if speed <= 0:
        raise ValueError("speed must be > 0")
    interval = int(data.get("decision_interval_steps", 5))
    if interval < 1:
        raise ValueError("decision_interval_steps must be >= 1")

    config = MatchConfig(
        id=str(data.get("id") or "match"),
        map=str(data.get("map") or "maps/scenarios/arcadia"),
        map_type=str(data.get("map_type") or data.get("mapType") or "scenario"),
        biome=str(data.get("biome") or "generic/temperate"),
        player_placement=str(data.get("player_placement") or "circle"),
        circular_map=bool(data.get("circular_map", True)),
        size=int(data.get("size", 256)),
        seed=int(data.get("seed", 0)),
        speed=speed,
        decision_interval_steps=interval,
        teams_locked=bool(data.get("teams_locked", data.get("teamsLocked", False))),
        last_man_standing=bool(data.get("last_man_standing", data.get("lastManStanding", True))),
        victory=_as_str_list(data.get("victory") or ["conquest"]),
        starting_resources=_starting(data.get("starting_resources", "medium")),
        ceasefire=int(data.get("ceasefire", 0)),
        save_replay=bool(data.get("save_replay", False)),
        game_host=str(data.get("game_host", "127.0.0.1")),
        game_port=int(data.get("game_port", 6000)),
        publish_port=int(data.get("publish_port", 8100)),
        engine_player_cap=cap,
        snapshot_interval_steps=int(data.get("snapshot_interval_steps", 50)),
        stats_interval_steps=int(data.get("stats_interval_steps", 50)),
        max_catchup_steps=int(data.get("max_catchup_steps", 5)),
        bot_budget_ms=int(data.get("bot_budget_ms", 150)),
        bench_seconds=float(data.get("bench_seconds", 30.0)),
        crash_limit=int(data.get("crash_limit", 3)),
        teams=teams,
        source_path=source_path,
    )
    config.starting_resources_value  # validate mapping
    return config


def _team_from_dict(raw: dict[str, Any]) -> TeamConfig:
    if not isinstance(raw, dict):
        raise ValueError("team entry must be an object")
    slug = str(raw.get("slug") or "").strip()
    if not slug:
        raise ValueError("team is missing slug")
    return TeamConfig(
        slug=slug,
        name=str(raw.get("name") or slug),
        civ=str(raw.get("civ") or "athen"),
        player_id=int(raw["player_id"]) if "player_id" in raw else int(raw["player"]),
        color=str(raw.get("color") or "#888888"),
        team=int(raw["team"]) if raw.get("team") is not None else None,
        bot=str(raw.get("bot") or "idle"),
        faction_dir=raw.get("faction_dir"),
        repo_url=raw.get("repo_url"),
    )


def _as_str_list(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    return [str(v) for v in value]


def _starting(value: Any) -> str | int:
    if isinstance(value, bool) or value is None:
        raise ValueError("starting_resources required")
    if isinstance(value, int):
        return value
    return str(value)


def _parse_color(color: str) -> tuple[int, int, int]:
    text = color.strip()
    if text.startswith("#"):
        text = text[1:]
    if len(text) == 6:
        return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)
    return 136, 136, 136
