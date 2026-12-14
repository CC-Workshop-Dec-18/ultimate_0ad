"""Deterministic demo league for tests and screenshots (fixture data, not live matches).

`seed_demo_league(conn)` writes 8 teams x 3 rounds x 2 matches of 8 bots through the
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
    slug: str
    name: str
    color: str
    civ: str
    eco: float
    aggression: float
    mix: tuple[float, float, float, float]  # food, wood, stone, metal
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


def _iso(minute: int) -> str:
    return f"2026-12-18T{18 + minute // 60:02d}:{minute % 60:02d}:00Z"


def _team_curve(p: Profile, rnd: int, rng: random.Random) -> dict[str, float]:
    growth = 1.0 + 0.12 * (rnd - 1)
    return {
        "eco": p.eco * growth * rng.uniform(0.85, 1.15),
        "aggr": p.aggression * (1.0 + 0.1 * (rnd - 1)) * rng.uniform(0.7, 1.3),
    }


def _insert_match(
    conn: sqlite3.Connection, match_id: str, rnd: int, status: str, minute: int, seed: int
) -> dict[str, int]:
    conn.execute(
        """
        INSERT INTO matches (id, status, map, size, seed, speed, started_at, ended_at, round)
        VALUES (?, ?, ?, 256, ?, 8.0, ?, ?, ?)
        """,
        (
            match_id, status, MAPS[0], seed, _iso(minute),
            _iso(minute + 12) if status == "ended" else None, rnd,
        ),
    )
    ids: dict[str, int] = {}
    for i, p in enumerate(PROFILES, start=1):
        cur = conn.execute(
            """
            INSERT INTO teams (slug, name, color, civ, match_id, player_id, key_hash)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (p.slug, p.name, p.color, p.civ, match_id, i, f"sha256:{p.slug}"),
        )
        ids[p.slug] = cur.lastrowid
        conn.execute(
            "INSERT INTO bot_versions (team_id, git_sha, loaded_at, status) VALUES (?, ?, ?, 'live')",
            (cur.lastrowid, f"{p.slug[:3]}{rnd}{match_id[-1]}{seed % 97:02d}ab", _iso(minute)),
        )
    return ids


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


def _seed_ended(conn: sqlite3.Connection, match_id: str, rnd: int, minute: int, seed: int) -> None:
    rng = random.Random(seed)
    ids = _insert_match(conn, match_id, rnd, "ended", minute, seed)
    curves = {p.slug: _team_curve(p, rnd, rng) for p in PROFILES}
    score = {p.slug: curves[p.slug]["aggr"] * 10 + curves[p.slug]["eco"] * 4 for p in PROFILES}
    order = sorted(score, key=lambda s: -score[s])
    winner, victims = order[0], order[-2:]
    cc_time = {v: MATCH_SECONDS - 90 - 40 * i for i, v in enumerate(victims)}
    samples = int(MATCH_SECONDS / SAMPLE_EVERY_S) + 1
    for k in range(samples):
        t = k * SAMPLE_EVERY_S
        frac = t / MATCH_SECONDS
        for p in PROFILES:
            c = curves[p.slug]
            ramp = min(1.0, t / 150.0)
            late = 0.35 if p.stalls and frac > 0.65 else 1.0
            gathered = c["eco"] * 2200 * (frac ** 1.15) * (ramp ** 0.3) * (1 if late == 1.0 else 0.8 + 0.2 * (0.65 / frac))
            if p.stalls and frac > 0.65:
                gathered = c["eco"] * 2200 * (0.65 ** 1.15) * (1 + 0.25 * (frac - 0.65))
            kills = int(c["aggr"] * 22 * (frac ** 1.6))
            losses = int((2.2 - min(c["aggr"], 1.8)) * 9 * (frac ** 1.5)) + int(t // 200)
            pop = int(min(15 + c["eco"] * 80 * (frac ** 0.8), 150))
            army = int(pop * min(0.55, 0.08 + 0.3 * c["aggr"] * frac * 0.8))
            buildings = 3 + int(c["eco"] * 14 * frac)
            dead = p.slug in victims and t >= cc_time[p.slug] + 30
            if dead:
                pop = army = 0
            res = {r: int(gathered * w) for r, w in zip(("food", "wood", "stone", "metal"), p.mix)}
            stats = {
                "enemyUnitsKilled": kills,
                "unitsLost": losses,
                "percentMapControlled": 5 + int(40 * frac * c["eco"] / 1.3),
                "resourcesGathered": res,
            }
            tid = ids[p.slug]
            conn.execute(
                "INSERT INTO stats (match_id, t_game, team_id, json) VALUES (?, ?, ?, ?)",
                (match_id, t, tid, json.dumps(stats)),
            )
            snap = {
                "match": match_id, "t": t,
                "me": {"player": 0, "team": p.slug, "pop": pop, "res": {"food": 100, "wood": 100, "stone": 0, "metal": 0}},
                "units": _units(pop, army),
                "buildings": [{"id": 1, "kind": "civic_centre", "x": 0, "z": 0, "hp": 1.0}] * buildings,
            }
            conn.execute(
                "INSERT INTO snapshots (match_id, t_game, team_id, json) VALUES (?, ?, ?, ?)",
                (match_id, t, tid, json.dumps(snap)),
            )
    ev = [
        (0.0, None, "runner", "match started", {}),
        (0.0, "sparta", "bot", "sparta: rush_v3 loaded (strategy: early zerg rush)", {}),
        (40.0, "gaul", "github", "PR 14 merged: switch to boom economy", {}),
        (200.0, "rome", "diplomacy", "rome declared enemy on gaul", {"stance": "enemy"}),
        (260.0, "carthage", "diplomacy", "carthage proposed an alliance to persia", {"stance": "ally"}),
    ]
    for v in victims:
        ev.append((cc_time[v], v, "game", f"{v} capital destroyed", {"building": "civic_centre", "by": winner}))
    ev.append((MATCH_SECONDS, None, "admin", "match ended", {"winner_team": winner}))
    for t, team, kind, text, data in ev:
        conn.execute(
            "INSERT INTO events (match, t_game, t_wall, team, kind, text, data_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (match_id, t, _iso(minute), team, kind, text, json.dumps(data)),
        )
    conn.execute("UPDATE matches SET winner_team = ? WHERE id = ?", (winner, match_id))
    conn.commit()
    record_match(conn, match_id, round_n=rnd)


def seed_demo_league(conn: sqlite3.Connection, *, with_live: bool = True) -> tuple[str, ...]:
    ids: list[str] = []
    minute = 0
    for rnd in ROUNDS:
        for m in range(MATCHES_PER_ROUND):
            match_id = f"R{rnd}{'AB'[m]}"
            _seed_ended(conn, match_id, rnd, minute, seed=rnd * 100 + m)
            ids.append(match_id)
            minute += 15
    if with_live:
        _insert_match(conn, "R4A", 4, "running", minute, 999)
        conn.execute(
            "INSERT INTO events (match, t_game, t_wall, team, kind, text, data_json) "
            "VALUES ('R4A', 5.0, ?, 'sparta', 'game', 'secret live opening', '{}')",
            (_iso(minute),),
        )
        conn.commit()
        ids.append("R4A")
    return tuple(ids)
