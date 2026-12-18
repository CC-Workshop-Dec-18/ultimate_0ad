from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from arena.ingest import ingest_game
from arena.public_db import build_public_db
from tests.headless_support import make_scratch
from tests.support import migrated_db
from web.app import create_app
from web.config import KeyRecord, Settings


@pytest.fixture()
def ds(tmp_path: Path) -> Settings:
    main = migrated_db(tmp_path / "main.db")
    for i in range(2):
        ingest_game(main, make_scratch(tmp_path / f"g{i}.db", f"g{i}", "alpha", "bravo"))
    build_public_db(main, tmp_path / "arena_public.db")
    main.close()
    s = Settings()
    s.fake_mode = "never"
    s.public_db = str(tmp_path / "arena_public.db")
    return s


@pytest.fixture()
def dc(ds: Settings):
    with TestClient(create_app(ds, ingest=False)) as c:
        yield c


def key_of(s: Settings, role: str, slug: str = "") -> str:
    return next(k for k, r in s.keys.items() if r.role == role and (role != "team" or r.slug == slug))


def bearer(k: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {k}"}


def test_data_is_public(dc, ds) -> None:
    body = {"sql": "SELECT 1"}
    assert dc.post("/api/data/sql", json=body).status_code == 200
    assert dc.post("/api/data/sql", json=body, headers=bearer("nope")).status_code == 200
    assert dc.get("/api/data/schema").status_code == 200
    assert dc.get("/api/data/export/leaderboard.csv").status_code == 200
    assert dc.get("/data/rome").status_code == 200
    assert dc.get(f"/data/{key_of(ds, 'team', 'rome')}").status_code == 200


def test_sql_budget_is_per_team_or_per_address() -> None:
    from web.data import query_quota_id
    from web.keys import PUBLIC_VIEWER

    rome = KeyRecord("k", "team", "rome", "Rome", "#fff", "rome", 1)
    assert query_quota_id(rome, "1.2.3.4") == "team:rome"
    assert query_quota_id(PUBLIC_VIEWER, "1.2.3.4") == "ip:1.2.3.4"


def test_team_spectator_and_admin_keys_can_query(dc, ds) -> None:
    for k in (key_of(ds, "team", "rome"), key_of(ds, "spectator"), key_of(ds, "admin")):
        r = dc.post("/api/data/sql", json={"sql": "SELECT COUNT(*) AS n FROM matches_public"}, headers=bearer(k))
        assert r.status_code == 200 and r.json()["rows"] == [[2]]
    k = key_of(ds, "team", "rome")
    r = dc.get(f"/api/data/query?key={k}&format=csv&q=SELECT slug FROM leaderboard ORDER BY slug")
    assert r.status_code == 200 and r.text.splitlines()[:2] == ["slug", "alpha"]


def test_bad_sql_is_a_400_and_does_not_change_data(dc, ds) -> None:
    k = key_of(ds, "team", "rome")
    for sql in ("DELETE FROM matches_public", "SELECT * FROM sqlite_master", "ATTACH 'x' AS y", "nonsense"):
        r = dc.post("/api/data/sql", json={"sql": sql}, headers=bearer(k))
        assert r.status_code == 400 and "error" in r.json()
    r = dc.post("/api/data/sql", json={"sql": "SELECT COUNT(*) FROM matches_public"}, headers=bearer(k))
    assert r.json()["rows"] == [[2]]


def test_rate_limit(dc, ds) -> None:
    k = key_of(ds, "team", "gaul")
    codes = [
        dc.post("/api/data/sql", json={"sql": "SELECT 1"}, headers=bearer(k)).status_code for _ in range(32)
    ]
    assert codes[:30] == [200] * 30 and codes[30] == 429
    other = key_of(ds, "team", "rome")
    assert dc.post("/api/data/sql", json={"sql": "SELECT 1"}, headers=bearer(other)).status_code == 200


def test_schema_revision_and_exports(dc, ds) -> None:
    k = key_of(ds, "team", "rome")
    s = dc.get("/api/data/schema", headers=bearer(k)).json()
    assert {t["name"] for t in s["tables"]} >= {"leaderboard", "team_results", "head_to_head"}
    assert dc.get("/api/data/revision", headers=bearer(k)).json()["revision"] == s["revision"] == 2
    assert dc.get(f"/api/data/export/team_results.csv?key={k}").text.startswith("match_id,")
    assert dc.get(f"/api/data/export/sqlite_master.csv?key={k}").status_code == 404
    assert dc.get(f"/api/data/export/..%2Fmain.db?key={k}").status_code == 404
    pq = dc.get(f"/api/data/export/leaderboard.parquet?key={k}")
    assert pq.status_code in (200, 501)
    if pq.status_code == 200:
        assert pq.content[:4] == b"PAR1"


def test_no_data_yet(tmp_path: Path) -> None:
    s = Settings()
    s.fake_mode = "never"
    s.public_db = str(tmp_path / "missing.db")
    with TestClient(create_app(s, ingest=False)) as c:
        k = key_of(s, "team", "rome")
        assert c.post("/api/data/sql", json={"sql": "SELECT 1"}, headers=bearer(k)).status_code == 503


def test_data_guards_are_pure() -> None:
    from web.config import KeyRecord
    from web.data import ExportRequest, data_access_refusal, parse_export_name

    gaul = KeyRecord("k", "team", "gaul", "Gaul", "#fff", "gaul", 2)
    assert data_access_refusal(None, True).http_status == 403
    assert data_access_refusal(gaul, False).http_status == 503
    assert data_access_refusal(gaul, True) is None
    is_public = {"team_series", "leaderboard"}.__contains__
    assert parse_export_name("team_series.parquet", is_public) == ExportRequest("team_series", "parquet")
    assert parse_export_name("leaderboard.csv", is_public) == ExportRequest("leaderboard", "csv")
    assert parse_export_name("secrets.csv", is_public) is None
    assert parse_export_name("team_series.json", is_public) is None


def test_default_query_runs(dc) -> None:
    """The query the /data page opens with is the one ranking table (tournament standings), and it runs."""
    import html
    import re

    page = dc.get("/data/rome").text
    sql = html.unescape(re.search(r'<textarea id="sql"[^>]*>(.*?)</textarea>', page, re.S).group(1))
    assert "FROM tournament_standings" in sql and "leaderboard" not in sql
    assert dc.post("/api/data/sql", json={"sql": sql}).status_code == 200
