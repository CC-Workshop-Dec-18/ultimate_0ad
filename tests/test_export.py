from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from arena.db import SCHEMA_TABLES
from arena.export import export_jsonl, export_parquet
from tests.support import migrated_db, seed_match_a

ROOT = Path(__file__).resolve().parents[1]

duckdb = pytest.importorskip("duckdb")


def test_export_jsonl_and_parquet(tmp_path: Path) -> None:
    db_path = tmp_path / "arena.db"
    conn = migrated_db(db_path)
    seed_match_a(conn)
    out = tmp_path / "export"
    counts = export_jsonl(conn, out)
    assert counts["matches"] == 1
    assert counts["snapshots"] == 9
    assert counts["events"] == 9
    assert counts["stats"] == 6
    events = [
        json.loads(line)
        for line in (out / "events.jsonl").read_text().splitlines()
        if line
    ]
    assert events[0]["kind"] == "runner"
    files = export_parquet(db_path, out)
    assert set(files) == set(SCHEMA_TABLES)
    con = duckdb.connect()
    n = con.execute(
        f"SELECT COUNT(*) FROM read_parquet('{files['snapshots']}')"
    ).fetchone()[0]
    assert n == 9
    winner = con.execute(
        f"SELECT winner_team FROM read_parquet('{files['matches']}')"
    ).fetchone()[0]
    assert winner == "rome"
    conn.close()


def test_export_match_filter(tmp_path: Path) -> None:
    db_path = tmp_path / "arena.db"
    conn = migrated_db(db_path)
    seed_match_a(conn)
    conn.execute("INSERT INTO matches (id, status) VALUES ('B', 'lobby')")
    conn.commit()
    out = tmp_path / "A"
    counts = export_jsonl(conn, out, match_id="A")
    assert counts["matches"] == 1
    files = export_parquet(db_path, out, match_id="A")
    ids = duckdb.connect().execute(
        f"SELECT id FROM read_parquet('{files['matches']}')"
    ).fetchall()
    assert ids == [("A",)]
    conn.close()


def test_cli_export_duckdb(tmp_path: Path) -> None:
    db_path = tmp_path / "arena.db"
    out = tmp_path / "export"
    conn = migrated_db(db_path)
    seed_match_a(conn)
    conn.close()
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    subprocess.check_call(
        [
            sys.executable,
            "-m",
            "arena",
            "export",
            "--duckdb",
            "--db",
            str(db_path),
            "--out",
            str(out),
        ],
        cwd=ROOT,
        env=env,
    )
    assert (out / "events.parquet").is_file()
    assert (out / "events.jsonl").is_file()


def test_export_includes_history_tables(tmp_path: Path) -> None:
    from arena.history_demo import seed_demo_league

    conn = migrated_db(tmp_path / "h.db")
    seed_demo_league(conn, with_live=False)
    out = tmp_path / "export"
    counts = export_jsonl(conn, out, match_id="R1A")
    assert counts["history_results"] == 8 and counts["history_series"] == 8 * 21
    assert counts["history_events"] > 0
    files = export_parquet(tmp_path / "h.db", out)
    n = duckdb.connect().execute(
        f"SELECT COUNT(*) FROM read_parquet('{files['history_results']}')"
    ).fetchone()[0]
    assert n == 48
