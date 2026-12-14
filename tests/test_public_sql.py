from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import pytest

from arena.ingest import ingest_game
from arena.public_db import PUBLIC_TABLES, build_public_db
from arena.public_export import duckdb_available, table_csv, table_parquet
from arena.public_sql import (
    QueryLimits,
    QueryRejected,
    allow_query,
    revision,
    run_query,
    schema,
    to_csv,
    to_json,
)
from tests.headless_support import make_scratch
from tests.support import migrated_db


@pytest.fixture()
def public(tmp_path: Path) -> Path:
    main = migrated_db(tmp_path / "main.db")
    main.execute(
        "INSERT INTO strategy_versions (team_slug, version_no, upload_hash, source) VALUES ('alpha', 1, 'SECRETHASH', 'zip')"
    )
    main.commit()
    for i in range(2):
        ingest_game(main, make_scratch(tmp_path / f"g{i}.db", f"g{i}", "alpha", "bravo", a_sha="SECRETHASH"))
    live = make_scratch(tmp_path / "r.db", "run1", "alpha", "bravo", status="running")
    main.execute("ATTACH DATABASE ? AS s", (str(live),))
    main.execute("INSERT INTO matches (id, status, kind) SELECT id, status, 'headless' FROM s.matches")
    main.commit()
    main.execute("DETACH DATABASE s")
    out = tmp_path / "arena_public.db"
    build_public_db(main, out)
    main.close()
    return out


def test_select_works_and_formats(public: Path) -> None:
    res = run_query(public, "SELECT slug, kills FROM team_results WHERE match_id = 'g0' ORDER BY slug")
    assert res.columns == ("slug", "kills") and len(res.rows) == 2 and not res.truncated
    assert to_csv(res).splitlines()[0] == "slug,kills"
    assert to_json(res)["row_count"] == 2
    assert run_query(public, "WITH x AS (SELECT 1 AS n) SELECT n FROM x;").rows == ((1,),)
    assert run_query(public, "select count(*) from matches_public").rows == ((2,),)


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM team_results",
        "DROP TABLE leaderboard",
        "INSERT INTO meta VALUES ('x', 'y')",
        "UPDATE meta SET value = '9'",
        "ATTACH DATABASE '/etc/passwd' AS x",
        "PRAGMA table_info(meta)",
        "SELECT * FROM sqlite_master",
        "SELECT * FROM sqlite_schema",
        "SELECT load_extension('x')",
        "SELECT readfile('/etc/passwd')",
        "SELECT zeroblob(2000000000)",
        "CREATE TABLE evil (a)",
        "CREATE TEMP TABLE evil AS SELECT 1",
        "VACUUM",
        "SELECT 1; DROP TABLE meta",
        "SELECT * FROM main.sqlite_master",
        "SELECT * FROM does_not_exist",
        "",
        "   ;  ",
    ],
)
def test_everything_but_select_on_public_tables_is_rejected(public: Path, sql: str) -> None:
    with pytest.raises(QueryRejected):
        run_query(public, sql)
    assert run_query(public, "SELECT COUNT(*) FROM meta").rows[0][0] >= 3


def test_database_is_unchanged_after_attacks(public: Path) -> None:
    before = public.read_bytes()
    for sql in ("DELETE FROM meta", "DROP TABLE meta", "SELECT * FROM meta"):
        try:
            run_query(public, sql)
        except QueryRejected:
            pass
    assert public.read_bytes() == before


def test_public_data_has_no_live_matches_or_secrets(public: Path) -> None:
    ids = {r[0] for r in run_query(public, "SELECT match_id FROM matches_public").rows}
    assert ids == {"g0", "g1"}
    blob = ""
    for t in PUBLIC_TABLES:
        blob += to_csv(run_query(public, f"SELECT * FROM {t}"))
    for secret in ("SECRETHASH", "sha256:secret", "rush with hoplites", "run1"):
        assert secret not in blob


def test_row_cap_and_timeout_and_length(public: Path) -> None:
    res = run_query(public, "SELECT * FROM team_series", QueryLimits(max_rows=3))
    assert len(res.rows) == 3 and res.truncated
    slow = (
        "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c) SELECT COUNT(*) FROM c"
    )
    t0 = time.monotonic()
    with pytest.raises(QueryRejected, match="longer than"):
        run_query(public, slow, QueryLimits(timeout_s=0.3))
    assert time.monotonic() - t0 < 5
    with pytest.raises(QueryRejected, match="characters"):
        run_query(public, "SELECT '" + "x" * 5000 + "'")


def test_cannot_write_even_if_authorizer_were_open(public: Path) -> None:
    ro = sqlite3.connect(f"file:{public}?mode=ro", uri=True)
    with pytest.raises(sqlite3.OperationalError):
        ro.execute("DELETE FROM meta")
    ro.close()


def test_schema_and_revision(public: Path) -> None:
    s = schema(public)
    assert {t["name"] for t in s["tables"]} == set(PUBLIC_TABLES)
    assert s["revision"] == revision(public) == 2


def test_rate_limit_window() -> None:
    hist: tuple[float, ...] = ()
    for i in range(3):
        ok, hist = allow_query(hist, float(i), limit=3, window_s=10)
        assert ok
    ok, hist = allow_query(hist, 5.0, limit=3, window_s=10)
    assert not ok
    ok, hist = allow_query(hist, 11.0, limit=3, window_s=10)
    assert ok


def test_csv_and_parquet_exports(public: Path, tmp_path: Path) -> None:
    csv_text = table_csv(public, "leaderboard")
    assert csv_text.splitlines()[0].startswith("tournament_id,rank,slug")
    with pytest.raises(KeyError):
        table_csv(public, "sqlite_master")
    if not duckdb_available():
        with pytest.raises(RuntimeError):
            table_parquet(public, "leaderboard", tmp_path / "x.parquet")
        return
    out = table_parquet(public, "team_results", tmp_path / "out" / "team_results.parquet")
    import duckdb

    n = duckdb.connect().execute(f"SELECT COUNT(*) FROM read_parquet('{out}')").fetchone()[0]
    assert n == 4


def test_starter_notebook_queries_run(public: Path) -> None:
    import json

    nb = json.loads((Path(__file__).resolve().parents[1] / "notebooks" / "arena_starter.ipynb").read_text())
    source = next("".join(c["source"]) for c in nb["cells"] if "QUERIES = {" in "".join(c["source"]))
    scope: dict = {}
    exec(source, scope)  # noqa: S102 - our own notebook cell, a dict literal
    assert len(scope["QUERIES"]) >= 4
    for name, sql in scope["QUERIES"].items():
        run_query(public, sql)
