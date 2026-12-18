"""GET /api/game/catalog and /api/game/stats: fixed files served as cached bytes with an ETag."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from web.app import create_app
from web.routes_game import cached_json, civ_code


@pytest.fixture
def client(settings, tmp_path):
    settings.history_db = str(tmp_path / "arena.db")
    settings.public_db = str(tmp_path / "arena_public.db")
    with TestClient(create_app(settings, ingest=False)) as test_client:
        yield test_client


def test_civ_code_takes_a_civ_or_a_team_slug():
    assert civ_code("athen", ("athen",), {}) == "athen" and civ_code(" Athens ", ("athen",), {"athens": "athen"}) == "athen"
    assert civ_code("", (), {}) == "" and civ_code("atlantis", ("athen",), {}) is None
    assert cached_json({"a": 1}).body == b'{"a":1}' and cached_json({"a": 1}).etag == cached_json({"a": 1}).etag


def test_the_catalog_is_public_cached_and_answers_304_to_its_etag(client):
    response = client.get("/api/game/catalog")
    assert response.status_code == 200 and "spearman" in response.json()["units"] and "trainers" in response.json()
    assert response.headers["cache-control"] == "public, max-age=3600"
    again = client.get("/api/game/catalog", headers={"If-None-Match": response.headers["etag"]})
    assert again.status_code == 304 and again.content == b""


def test_stats_narrow_by_civ_or_team_slug_and_kind(client):
    body = client.get("/api/game/stats", params={"civ": "athens", "kind": "spearman"}).json()
    assert list(body["units"]) == ["spearman"] and list(body["units"]["spearman"]) == ["athen"] and body["structures"] == {}
    assert body["units"]["spearman"]["athen"]["cost"]["food"] > 0
    assert "house" in client.get("/api/game/stats").json()["structures"]
    unknown_civ = client.get("/api/game/stats", params={"civ": "atlantis"})
    assert unknown_civ.status_code == 400 and "athens" in unknown_civ.json()["error"]
    assert client.get("/api/game/stats", params={"kind": "dragon"}).status_code == 400


def test_the_game_data_routes_are_in_the_api_docs(client):
    spec = client.get("/openapi.json").json()
    assert {"/api/game/catalog", "/api/game/stats", "/api/join/name"} <= set(spec["paths"])
    assert spec["tags"][0]["name"] == "Game data" and "take it from there" in spec["tags"][0]["description"]
