"""Deterministic demo league for tests and screenshots (fixture data, not live matches).

`seed_demo_league(connection)` writes 8 teams x 3 rounds x 2 matches of 8 bots through the
same tables the runner fills, records history, and leaves one live match in round 4
so the visibility rules have something to hide.
"""

from __future__ import annotations

import json
import random
import sqlite3
from dataclasses import dataclass

from arena.history_db import record_match

SAMPLE_EVERY_S = 30.0
MATCH_SECONDS = 600.0


@dataclass(frozen=True)
class Profile:
    """A demo team's temperament: economy and aggression multipliers, resource mix."""

    slug: str
    name: str
    color: str
    civ: str
    economy: float
    aggression: float
    resource_mix: tuple[float, float, float, float]  # food, wood, stone, metal
    stalls: bool


PROFILES: tuple[Profile, ...] = (
    Profile("sparta", "Sparta", "#D9561F", "spart", 0.9, 1.5, (0.3, 0.55, 0.05, 0.1), False),
    Profile("gaul", "Gaul", "#2F6FDE", "gaul", 1.1, 0.9, (0.35, 0.35, 0.15, 0.15), False),
    Profile("rome", "Rome", "#C41E3A", "rome", 1.0, 1.2, (0.5, 0.5, 0.0, 0.0), False),
    Profile("carthage", "Carthage", "#7B2D8E", "cart", 1.3, 0.5, (0.3, 0.3, 0.2, 0.2), True),
    Profile("persia", "Persia", "#D4A017", "pers", 1.2, 0.8, (0.4, 0.3, 0.1, 0.2), False),
    Profile("athens", "Athens", "#1AA6A6", "athen", 0.8, 0.7, (0.7, 0.2, 0.05, 0.05), True),
    Profile("britons", "Britons", "#3B7A3B", "brit", 1.0, 1.0, (0.4, 0.4, 0.1, 0.1), False),
    Profile("mauryas", "Mauryas", "#C44B8A", "maur", 1.15, 1.1, (0.3, 0.35, 0.15, 0.2), False),
)

ROUNDS = (1, 2, 3)
MATCHES_PER_ROUND = 2
MAPS = ("Mainland 256", "Mainland 256")
RESOURCES = ("food", "wood", "stone", "metal")


def _iso(minute: int) -> str:
    return f"2026-12-18T{18 + minute // 60:02d}:{minute % 60:02d}:00Z"


def _team_curve(profile: Profile, round_number: int, rng: random.Random) -> dict[str, float]:
    growth = 1.0 + 0.12 * (round_number - 1)
    return {
        "economy": profile.economy * growth * rng.uniform(0.85, 1.15),
        "aggression": profile.aggression * (1.0 + 0.1 * (round_number - 1)) * rng.uniform(0.7, 1.3),
    }


def _insert_match(
    connection: sqlite3.Connection,
    match_id: str,
    round_number: int,
    status: str,
    minute: int,
    seed: int,
) -> dict[str, int]:
    connection.execute(
        """
        INSERT INTO matches (id, status, map, size, seed, speed, started_at, ended_at, round)
        VALUES (?, ?, ?, 256, ?, 8.0, ?, ?, ?)
        """,
        (
            match_id, status, MAPS[0], seed, _iso(minute),
            _iso(minute + 12) if status == "ended" else None, round_number,
        ),
    )
    team_ids: dict[str, int] = {}
    for player_id, profile in enumerate(PROFILES, start=1):
        cursor = connection.execute(
            """
            INSERT INTO teams (slug, name, color, civ, match_id, player_id, key_hash)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                profile.slug, profile.name, profile.color, profile.civ, match_id, player_id,
                f"sha256:{profile.slug}",
            ),
        )
        team_ids[profile.slug] = cursor.lastrowid
        connection.execute(
            "INSERT INTO bot_versions (team_id, git_sha, loaded_at, status) VALUES (?, ?, ?, 'live')",
            (
                cursor.lastrowid,
                f"{profile.slug[:3]}{round_number}{match_id[-1]}{seed % 97:02d}ab",
                _iso(minute),
            ),
        )
    return team_ids


def _units(pop: int, army: int) -> list[dict]:
    units = [
        {"id": 1000 + i, "kind": "swordsman", "cls": ["infantry", "melee"], "x": 100 + i, "z": 100, "hp": 1.0}
        for i in range(army)
    ]
    units += [
        {"id": 5000 + i, "kind": "female_citizen", "cls": ["worker"], "x": 90, "z": 90 + i, "hp": 1.0}
        for i in range(max(0, pop - army))
    ]
    return units


def _seed_ended(
    connection: sqlite3.Connection, match_id: str, round_number: int, minute: int, seed: int
) -> None:
    rng = random.Random(seed)
    team_ids = _insert_match(connection, match_id, round_number, "ended", minute, seed)
    curves = {profile.slug: _team_curve(profile, round_number, rng) for profile in PROFILES}
    score = {
        profile.slug: curves[profile.slug]["aggression"] * 10 + curves[profile.slug]["economy"] * 4
        for profile in PROFILES
    }
    order = sorted(score, key=lambda slug: -score[slug])
    winner, victims = order[0], order[-2:]
    capital_lost_at_s = {
        victim: MATCH_SECONDS - 90 - 40 * index for index, victim in enumerate(victims)
    }
    sample_count = int(MATCH_SECONDS / SAMPLE_EVERY_S) + 1
    for sample_index in range(sample_count):
        game_seconds = sample_index * SAMPLE_EVERY_S
        fraction = game_seconds / MATCH_SECONDS
        for profile in PROFILES:
            curve = curves[profile.slug]
            ramp = min(1.0, game_seconds / 150.0)
            late = 0.35 if profile.stalls and fraction > 0.65 else 1.0
            gathered = curve["economy"] * 2200 * (fraction ** 1.15) * (ramp ** 0.3) * (1 if late == 1.0 else 0.8 + 0.2 * (0.65 / fraction))
            if profile.stalls and fraction > 0.65:
                gathered = curve["economy"] * 2200 * (0.65 ** 1.15) * (1 + 0.25 * (fraction - 0.65))
            kills = int(curve["aggression"] * 22 * (fraction ** 1.6))
            losses = int((2.2 - min(curve["aggression"], 1.8)) * 9 * (fraction ** 1.5)) + int(game_seconds // 200)
            pop = int(min(15 + curve["economy"] * 80 * (fraction ** 0.8), 150))
            army = int(pop * min(0.55, 0.08 + 0.3 * curve["aggression"] * fraction * 0.8))
            buildings = 3 + int(curve["economy"] * 14 * fraction)
            is_dead = profile.slug in victims and game_seconds >= capital_lost_at_s[profile.slug] + 30
            if is_dead:
                pop = army = 0
            resources_gathered = {
                resource: int(gathered * share)
                for resource, share in zip(RESOURCES, profile.resource_mix)
            }
            stats = {
                "enemyUnitsKilled": kills,
                "unitsLost": losses,
                "percentMapControlled": 5 + int(40 * fraction * curve["economy"] / 1.3),
                "resourcesGathered": resources_gathered,
            }
            team_id = team_ids[profile.slug]
            connection.execute(
                "INSERT INTO stats (match_id, t_game, team_id, json) VALUES (?, ?, ?, ?)",
                (match_id, game_seconds, team_id, json.dumps(stats)),
            )
            snapshot = {
                "match": match_id, "t": game_seconds,
                "me": {"player": 0, "team": profile.slug, "pop": pop, "res": {"food": 100, "wood": 100, "stone": 0, "metal": 0}},
                "units": _units(pop, army),
                "buildings": [{"id": 1, "kind": "civic_centre", "x": 0, "z": 0, "hp": 1.0}] * buildings,
            }
            connection.execute(
                "INSERT INTO snapshots (match_id, t_game, team_id, json) VALUES (?, ?, ?, ?)",
                (match_id, game_seconds, team_id, json.dumps(snapshot)),
            )
    events = [
        (0.0, None, "runner", "match started", {}),
        (0.0, "sparta", "bot", "sparta: rush_v3 loaded (strategy: early zerg rush)", {}),
        (40.0, "gaul", "github", "PR 14 merged: switch to boom economy", {}),
        (200.0, "rome", "diplomacy", "rome declared enemy on gaul", {"stance": "enemy"}),
        (260.0, "carthage", "diplomacy", "carthage proposed an alliance to persia", {"stance": "ally"}),
    ]
    for victim in victims:
        events.append(
            (
                capital_lost_at_s[victim], victim, "game", f"{victim} capital destroyed",
                {"building": "civic_centre", "by": winner},
            )
        )
    events.append((MATCH_SECONDS, None, "admin", "match ended", {"winner_team": winner}))
    for event_seconds, team, kind, text, data in events:
        connection.execute(
            "INSERT INTO events (match, t_game, t_wall, team, kind, text, data_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (match_id, event_seconds, _iso(minute), team, kind, text, json.dumps(data)),
        )
    connection.execute("UPDATE matches SET winner_team = ? WHERE id = ?", (winner, match_id))
    connection.commit()
    record_match(connection, match_id, round_n=round_number)


def seed_demo_league(connection: sqlite3.Connection, *, with_live: bool = True) -> tuple[str, ...]:
    """Fill the database with the demo league; returns the match ids written."""
    match_ids: list[str] = []
    minute = 0
    for round_number in ROUNDS:
        for match_index in range(MATCHES_PER_ROUND):
            match_id = f"R{round_number}{'AB'[match_index]}"
            _seed_ended(
                connection, match_id, round_number, minute, seed=round_number * 100 + match_index
            )
            match_ids.append(match_id)
            minute += 15
    if with_live:
        _insert_match(connection, "R4A", 4, "running", minute, 999)
        connection.execute(
            "INSERT INTO events (match, t_game, t_wall, team, kind, text, data_json) "
            "VALUES ('R4A', 5.0, ?, 'sparta', 'game', 'secret live opening', '{}')",
            (_iso(minute),),
        )
        connection.commit()
        match_ids.append("R4A")
    return tuple(match_ids)
