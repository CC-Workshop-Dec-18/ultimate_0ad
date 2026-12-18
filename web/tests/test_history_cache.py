"""Regression (soak, Dec 17): /api/history/matches rebuilt every match record on every poll, on the event
loop. With ~30 people polling it, its p95 grew ~10 ms per finished match and dragged /api/state with it.
The listing is now built once per change of the history tables, in a worker thread."""

from __future__ import annotations

import asyncio
import threading

import pytest
from fastapi.testclient import TestClient

from arena.db import connect, migrate
from arena.history_db import set_revealed
from arena.history_demo import seed_demo_league
from web import history
from web.app import create_app
from web.config import Settings


@pytest.fixture(autouse=True)
def without_response_cache(monkeypatch):
    """These test HistoryCache's own stamp. The shared response cache in front of it (web/response_cache.py)
    adds at most its 2 s TTL, and nothing when the tournament state changes (web/tests/test_response_cache.py)."""
    monkeypatch.setenv("ARENA_RESPONSE_CACHE", "off")


@pytest.fixture()
def settings(tmp_path):
    db = tmp_path / "arena.db"
    connection = connect(db)
    migrate(connection)
    seed_demo_league(connection)
    connection.close()
    settings = Settings()
    settings.fake_mode = "never"
    settings.history_db = str(db)
    return settings


@pytest.fixture()
def builds(monkeypatch):
    """Counts listing builds and the threads they ran on."""
    seen: list[str] = []
    real_build = history.build_match_listing

    def counting_build(connection):
        seen.append(threading.current_thread().name)
        return real_build(connection)

    monkeypatch.setattr(history, "build_match_listing", counting_build)
    return seen


def team_key(settings: Settings, slug: str = "rome") -> str:
    return next(k for k, r in settings.keys.items() if r.role == "team" and r.slug == slug)


def add_ended_match(settings: Settings, match_id: str) -> None:
    connection = connect(settings.history_db)
    connection.execute(
        "INSERT INTO matches (id, status, map, started_at, ended_at, round, kind) VALUES (?, 'ended', 'arcadia', ?, ?, 9, 'live')",
        (match_id, "2026-12-18T10:00:00Z", "2026-12-18T10:12:00Z"),
    )
    connection.commit()
    connection.close()


def test_is_reusable_needs_same_stamp_and_young_entry():
    policy = history.HistoryCachePolicy(max_age_s=60.0)
    entry = history.CachedBuild(stamp=(1,), built_at_s=100.0, value="v")
    assert history.is_reusable(entry, (1,), 159.0, policy)
    assert not history.is_reusable(entry, (2,), 101.0, policy)
    assert not history.is_reusable(entry, (1,), 160.0, policy)
    assert not history.is_reusable(entry, (1,), 99.0, policy)  # clock went backwards
    assert not history.is_reusable(None, (1,), 100.0, policy)


def test_many_polls_build_once_and_a_new_match_shows_at_once(settings, builds):
    with TestClient(create_app(settings, ingest=False)) as client:
        key = team_key(settings)
        first = [client.get("/api/history/matches", headers={"X-Team-Key": key}).json() for _ in range(5)]
        assert len(builds) == 1
        assert all(reply == first[0] for reply in first)
        add_ended_match(settings, "R9-M1")
        ids = {m["id"] for m in client.get("/api/history/matches", headers={"X-Team-Key": key}).json()["matches"]}
        assert "R9-M1" in ids and len(builds) == 2


def test_viewer_filter_still_applies_to_the_shared_listing(settings, builds):
    with TestClient(create_app(settings, ingest=False)) as client:
        spectator = next(k for k, r in settings.keys.items() if r.role == "spectator")
        team_ids = {m["id"] for m in client.get("/api/history/matches", headers={"X-Team-Key": team_key(settings)}).json()["matches"]}
        all_ids = {m["id"] for m in client.get("/api/history/matches", headers={"X-Team-Key": spectator}).json()["matches"]}
        assert "R4A" in all_ids and "R4A" not in team_ids  # a live match: spectators only
        assert len(builds) == 1


def test_reveal_changes_the_stamp(settings, builds):
    with TestClient(create_app(settings, ingest=False)) as client:
        key = team_key(settings)
        assert client.get("/api/history/matches", headers={"X-Team-Key": key}).json()["revealed"] is False
        connection = connect(settings.history_db)
        set_revealed(connection)
        connection.commit()
        connection.close()
        assert client.get("/api/history/matches", headers={"X-Team-Key": key}).json()["revealed"] is True
        assert len(builds) == 2


def test_old_entry_is_rebuilt_after_max_age(settings, builds):
    now = [1000.0]
    cache = history.HistoryCache(settings, history.HistoryCachePolicy(max_age_s=60.0), clock=lambda: now[0])
    asyncio.run(cache.match_listing())
    asyncio.run(cache.match_listing())
    now[0] += 61.0
    asyncio.run(cache.match_listing())
    assert len(builds) == 2


def test_listing_is_built_off_the_event_loop_thread(settings, builds):
    cache = history.HistoryCache(settings)
    loop_thread = []

    async def call():
        loop_thread.append(threading.current_thread().name)
        return await cache.match_listing()

    listing = asyncio.run(call())
    assert listing.entries and builds and builds[0] != loop_thread[0]


def test_no_history_db_is_an_empty_listing(tmp_path):
    settings = Settings()
    settings.history_db = str(tmp_path / "missing.db")
    listing = asyncio.run(history.HistoryCache(settings).match_listing())
    assert listing == history.MatchListing(False, ())
