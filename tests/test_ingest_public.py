from __future__ import annotations

import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from arena.ingest import IngestError, ingest_game, public_revision
from arena.public_db import PUBLIC_TABLES, build_public_db, public_columns
from arena.history_db import load_record
from arena.standings import compute_standings
from tests.headless_support import make_scratch
from tests.support import migrated_db

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def main(tmp_path: Path):
    conn = migrated_db(tmp_path / "main.db")
    yield conn
    conn.close()


def add_version(conn: sqlite3.Connection, slug: str, n: int, sha: str) -> None:
    conn.execute(
        "INSERT INTO strategy_versions (team_slug, version_no, upload_hash, source) VALUES (?, ?, ?, 'linear')",
        (slug, n, sha),
    )
    conn.commit()


def ingest(conn, tmp_path, mid, a, b, **kw):
    ing = {k: kw.pop(k) for k in ("kind", "tournament_id", "job_id", "pairing_id") if k in kw}
    scratch = make_scratch(tmp_path / f"{mid}.db", mid, a, b, **kw)
    return ingest_game(conn, scratch, **ing)


def test_ingest_copies_ended_game_and_derives_history(main, tmp_path) -> None:
    res = ingest(main, tmp_path, "job1", "alpha", "bravo", job_id="job1", pairing_id="p1", tournament_id="ws")
    assert res.ingested and res.public_revision == 1
    row = main.execute("SELECT * FROM matches WHERE id = 'job1'").fetchone()
    assert (row["kind"], row["tournament_id"], row["job_id"], row["pairing_id"]) == ("headless", "ws", "job1", "p1")
    assert row["ingested_at"] and row["ended_by"] == "win"
    rec = load_record(main, "job1")
    assert rec is not None and rec.winner == "alpha" and [r.slug for r in rec.results] == ["alpha", "bravo"]
    assert main.execute("SELECT COUNT(*) FROM teams WHERE match_id = 'job1'").fetchone()[0] == 2
    assert main.execute("SELECT COUNT(*) FROM stats WHERE match_id = 'job1'").fetchone()[0] == 6
    assert main.execute("SELECT COUNT(*) FROM events WHERE match = 'job1'").fetchone()[0] == 1


def test_ingest_is_idempotent_by_match_and_job(main, tmp_path) -> None:
    ingest(main, tmp_path, "job1", "alpha", "bravo", job_id="job1")
    again = ingest(main, tmp_path, "job1", "alpha", "bravo", job_id="job1")
    assert not again.ingested and public_revision(main) == 1
    assert main.execute("SELECT COUNT(*) FROM matches").fetchone()[0] == 1
    other_id_same_job = make_scratch(tmp_path / "dup.db", "job2", "alpha", "bravo")
    assert not ingest_game(main, other_id_same_job, job_id="job1").ingested
    assert main.execute("SELECT COUNT(*) FROM matches").fetchone()[0] == 1


def test_ingest_refuses_games_that_have_not_ended(main, tmp_path) -> None:
    scratch = make_scratch(tmp_path / "live.db", "g1", "alpha", "bravo", status="running")
    with pytest.raises(IngestError):
        ingest_game(main, scratch)
    assert main.execute("SELECT COUNT(*) FROM matches").fetchone()[0] == 0
    assert main.execute("SELECT COUNT(*) FROM teams").fetchone()[0] == 0
    with pytest.raises(IngestError):
        ingest_game(main, tmp_path / "missing.db")


def test_public_db_has_only_ended_stats_no_secrets(main, tmp_path) -> None:
    add_version(main, "alpha", 1, "hash-alpha-1")
    add_version(main, "bravo", 1, "hash-bravo-1")
    ingest(main, tmp_path, "g1", "alpha", "bravo", a_sha="hash-alpha-1", b_sha="hash-bravo-1")
    running = make_scratch(tmp_path / "r.db", "g2", "alpha", "bravo", status="running")
    main.execute("ATTACH DATABASE ? AS s", (str(running),))
    main.execute("INSERT INTO matches (id, status, kind) SELECT id, status, 'headless' FROM s.matches")
    main.commit()
    main.execute("DETACH DATABASE s")

    out = tmp_path / "public.db"
    build = build_public_db(main, out)
    assert set(build.counts) == set(PUBLIC_TABLES) and build.revision == 1
    pub = sqlite3.connect(out)
    ids = {r[0] for r in pub.execute("SELECT match_id FROM matches_public")}
    assert ids == {"g1"}
    cols = {c.lower() for cs in public_columns().values() for c in cs}
    for banned in ("sha", "hash", "key", "code", "prompt", "strategy", "text", "issue", "order", "reject", "data", "json"):
        assert not any(banned in c for c in cols), banned
    blob = " ".join(str(v) for t in PUBLIC_TABLES for row in pub.execute(f"SELECT * FROM {t}") for v in row)
    for secret in ("hash-alpha-1", "hash-bravo-1", "sha256:secret", "rush with hoplites"):
        assert secret not in blob
    rows = pub.execute("SELECT slug, version_no FROM team_results ORDER BY slug").fetchall()
    assert rows == [("alpha", 1), ("bravo", 1)]
    names = {r[0] for r in pub.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert names == set(PUBLIC_TABLES)


def test_live_matches_visible_but_not_in_leaderboard(main, tmp_path) -> None:
    for i in range(4):
        ingest(main, tmp_path, f"h{i}", "alpha" if i % 2 == 0 else "bravo", "bravo" if i % 2 == 0 else "alpha", winner="alpha")
    ingest(main, tmp_path, "live1", "bravo", "alpha", kind="live", winner="bravo")
    pub = sqlite3.connect(build_public_db(main, tmp_path / "p.db").path)
    kinds = dict(pub.execute("SELECT match_id, kind FROM matches_public"))
    assert kinds["live1"] == "live" and kinds["h0"] == "headless"
    assert pub.execute("SELECT COUNT(*) FROM team_results WHERE match_id = 'live1'").fetchone()[0] == 2
    board = {r[0]: r for r in pub.execute("SELECT slug, score, games, provisional FROM leaderboard")}
    assert board["alpha"][2] == 4 and board["alpha"][1] > 0.5 > board["bravo"][1]
    assert not board["alpha"][3] and not board["bravo"][3]


def test_leaderboard_is_stable_under_rebuild_and_matches_pure_function(main, tmp_path) -> None:
    add_version(main, "alpha", 1, "a1")
    add_version(main, "bravo", 1, "b1")
    add_version(main, "bravo", 2, "b2")
    for i in range(4):
        ingest(main, tmp_path, f"g{i}", "alpha", "bravo", a_sha="a1", b_sha="b1", winner="alpha")
    for i in range(4):
        ingest(main, tmp_path, f"n{i}", "alpha", "bravo", a_sha="a1", b_sha="b2", winner="bravo")
    first = build_public_db(main, tmp_path / "p.db")
    second = build_public_db(main, tmp_path / "p.db")
    assert first.counts == second.counts
    pub = sqlite3.connect(tmp_path / "p.db")
    rows = pub.execute("SELECT slug, version, score FROM leaderboard ORDER BY rank").fetchall()
    assert rows[0][0] == "bravo" and rows[0][1] == 2
    assert [r[0] for r in pub.execute("SELECT slug FROM version_summary WHERE slug = 'bravo' ORDER BY version")] == ["bravo", "bravo"]
    h2h = pub.execute("SELECT games, wins FROM head_to_head WHERE slug = 'bravo'").fetchone()
    assert h2h == (4, 4)


def test_cli_ingest_and_public_build(tmp_path: Path) -> None:
    scratch = make_scratch(tmp_path / "s.db", "job9", "alpha", "bravo")
    db = tmp_path / "main.db"
    out = tmp_path / "pub.db"
    env = {"PYTHONPATH": str(ROOT), "PATH": "/usr/bin:/bin"}
    cmd = [sys.executable, "-m", "arena", "ingest", "--db", str(db), "--scratch", str(scratch),
           "--job", "job9", "--tournament", "ws", "--public", str(out)]
    for _ in range(2):
        subprocess.check_call(cmd, cwd=ROOT, env=env)
    pub = sqlite3.connect(out)
    assert pub.execute("SELECT tournament_id, kind FROM matches_public").fetchall() == [("ws", "headless")]
    assert compute_standings([]).rows == ()
