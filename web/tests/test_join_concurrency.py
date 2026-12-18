"""Even split under a rush (Mason, Dec 18): 40 people press Join on /setup at the same moment and the site puts each
on one of the emptiest teams. The pick and the insert are one transaction (TeamRegistry._write_people: a process
lock and BEGIN IMMEDIATE, the people read inside it), so no two joins can both see the same team as emptiest.
Checked three ways: threads on one registry, separate processes (only SQLite's lock between them), and HTTP."""

from __future__ import annotations

import multiprocessing
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from web.team_registry import TeamRegistry
from web.tests.test_routes_teams import admin_headers, app_client  # noqa: F401 - the shared fixture
from web.tests.test_team_registry import NATIONS

TEAMS = 8


def sizes_of(registry: TeamRegistry) -> list[int]:
    counts = Counter(person.team for person in registry.people())
    return sorted(counts.get(nation.slug, 0) for nation in NATIONS[:TEAMS])


def join_all(registry: TeamRegistry, names: list[str]) -> list[str]:
    """Every name presses Join at once (a barrier), 'anywhere'; returns the outcomes."""
    barrier = threading.Barrier(len(names))

    def press(name: str) -> str:
        barrier.wait()
        decision, _ = registry.join_person(name, "anywhere")
        return decision.outcome

    with ThreadPoolExecutor(max_workers=len(names)) as pool:
        return list(pool.map(press, names))


def test_forty_simultaneous_joins_leave_eight_teams_of_five(tmp_path):
    registry = TeamRegistry(tmp_path / "arena.db", NATIONS, default_team_count=TEAMS, team_size_max=6)
    outcomes = join_all(registry, [f"Person {index}" for index in range(40)])
    assert outcomes == ["joined"] * 40
    assert sizes_of(registry) == [5] * 8


def test_any_rush_leaves_teams_at_most_one_apart_and_never_over_full(tmp_path):
    registry = TeamRegistry(tmp_path / "arena.db", NATIONS, default_team_count=TEAMS, team_size_max=3)
    registry.join_person("Early", "rome")  # someone picked a team by hand first
    outcomes = join_all(registry, [f"Person {index}" for index in range(26)])
    sizes = sizes_of(registry)
    assert Counter(outcomes) == {"joined": 23, "all_full": 3}  # 24 places in all; nobody lands on a full team
    assert sizes == [3] * 8
    second = TeamRegistry(tmp_path / "other.db", NATIONS, default_team_count=TEAMS, team_size_max=9)
    join_all(second, [f"P{index}" for index in range(37)])
    assert max(sizes_of(second)) - min(sizes_of(second)) <= 1 and sum(sizes_of(second)) == 37


def join_in_another_process(database: str, names: list[str], start_at: float) -> list[str]:
    """A separate process with its own registry: only SQLite's write lock stands between it and the others."""
    registry = TeamRegistry(Path(database), NATIONS, default_team_count=TEAMS, team_size_max=6)
    time.sleep(max(0.0, start_at - time.time()))
    return [registry.join_person(name, "anywhere")[0].outcome for name in names]


def test_forty_joins_across_processes_split_evenly(tmp_path):
    database = tmp_path / "arena.db"
    TeamRegistry(database, NATIONS, default_team_count=TEAMS, team_size_max=6).join_person("Setup", "rome")
    TeamRegistry(database, NATIONS, default_team_count=TEAMS, team_size_max=6).remove_person(1)  # tables exist
    start_at = time.time() + 2.0
    batches = [[f"W{worker} P{index}" for index in range(5)] for worker in range(8)]
    with multiprocessing.get_context("spawn").Pool(8) as pool:
        results = pool.starmap(join_in_another_process, [(str(database), batch, start_at) for batch in batches])
    assert [outcome for batch in results for outcome in batch] == ["joined"] * 40
    assert sizes_of(TeamRegistry(database, NATIONS, default_team_count=TEAMS, team_size_max=6)) == [5] * 8


def test_forty_simultaneous_http_joins_split_evenly(app_client, settings):
    assert app_client.post("/api/admin/team-size", json={"size": 5}, headers=admin_headers(settings)).status_code == 200
    barrier = threading.Barrier(40)

    def press(index: int) -> tuple[int, str]:
        barrier.wait()
        reply = app_client.post("/api/join", json={"name": f"Guest {index}", "team": "anywhere"})
        return reply.status_code, reply.json()["team"]["slug"] if reply.status_code == 200 else reply.text

    with ThreadPoolExecutor(max_workers=40) as pool:
        replies = list(pool.map(press, range(40)))
    assert all(status == 200 for status, _ in replies), replies
    assert sorted(Counter(slug for _, slug in replies).values()) == [5] * 8
    teams = app_client.get("/api/join").json()["teams"]
    assert sorted(team["size"] for team in teams) == [5] * 8 and all(team["is_full"] for team in teams)
    refused = app_client.post("/api/join", json={"name": "Late", "team": "anywhere"})
    assert refused.status_code == 409 and refused.json()["code"] == "all_full"  # never onto a full team
