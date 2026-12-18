"""The data API's prompts and bots tables (web/public_reveals.py) and the one-file downloads.

Fog: a prompt or bot of a round whose match has not ended (the current match, the next round) must never
appear in a query, a schema count, a CSV/Parquet export or the downloaded database."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from arena.public_db import build_public_db
from tests.support import migrated_db
from web import public_reveals as pr
from web.app import create_app
from web.config import Settings
from web.prompt_store import Generation, Prompt
from web.round_reveal import PinRecord

TOURNAMENT = "T20261218-090000"
SECRET = "UNREVEALED round-3 plan: rush the gaul centre at 04:00"


def prompt(prompt_id: str, team: str, round_no: int, text: str, time: str = "2026-12-18T09:01:00.000+00:00",
           tournament_id: str | None = TOURNAMENT) -> Prompt:
    return Prompt(prompt_id, team, "Ada", tournament_id, round_no, time, text, "sha-" + prompt_id)


# ---- pure ---------------------------------------------------------------------------------------


def test_only_ended_live_matches_reveal_a_round():
    rows = [("live", TOURNAMENT, 1), ("live", TOURNAMENT, 2), ("scrimmage", TOURNAMENT, 3), ("live", None, 4), ("live", TOURNAMENT, None)]
    assert pr.revealed_rounds(rows) == {(TOURNAMENT, 1), (TOURNAMENT, 2)}


def test_prompt_rows_leave_out_unrevealed_rounds_and_other_tournaments():
    prompts = [
        prompt("p1", "rome", 1, "round one"),
        prompt("p1b", "rome", 1, "round one, second try", time="2026-12-18T09:02:00.000+00:00"),
        prompt("p3", "rome", 3, SECRET),
        prompt("old", "rome", 1, "another tournament", tournament_id="T20261201-090000"),
    ]
    generations = [Generation("p1b", "rome", 1, "ready", "2026-12-18T09:03:00Z", upload_id="u1")]
    pins = [pr.RoundPins(TOURNAMENT, 1, (PinRecord("rome", "abc", "/x", "bot", "u1"),)),
            pr.RoundPins(TOURNAMENT, 3, (PinRecord("rome", "def", "/y", "bot", "u3"),))]
    rows = pr.prompt_rows(prompts, generations, pins, frozenset({(TOURNAMENT, 1)}))
    assert [(row[0], row[2], row[7]) for row in rows] == [("p1", 1, 0), ("p1b", 1, 1)]  # only the pinned one played
    assert rows[0][5] == "2026-12-18T09:01:00Z"
    assert SECRET not in json.dumps(rows)


def test_bot_rows_only_for_revealed_rounds():
    pins = [pr.RoundPins(TOURNAMENT, 1, (PinRecord("rome", "abc", "/x", "bot", "u1"), PinRecord("gaul", "", "", "starter"))),
            pr.RoundPins(TOURNAMENT, 2, (PinRecord("rome", "def", "/y", "bot", "u2"),))]
    files = {(TOURNAMENT, 1, "rome"): pr.BotFile("strategy.py", "def act(view): ...", 18)}
    rows = pr.bot_rows(pins, frozenset({(TOURNAMENT, 1)}), files, {(TOURNAMENT, 1): {"rome": "p1"}})
    assert rows == [(TOURNAMENT, 1, "gaul", None, "starter", None, None, None),
                    (TOURNAMENT, 1, "rome", "abc", "prompt", "strategy.py", "def act(view): ...", 18)]


def test_utc_text():
    assert pr.utc_text("2026-12-18T10:12:42.431+01:00") == "2026-12-18T09:12:42Z"
    assert pr.utc_text("2026-12-18T09:00:00") == "2026-12-18T09:00:00Z"
    assert pr.utc_text("yesterday") == "yesterday"


# ---- the data API -------------------------------------------------------------------------------


def write_bot(league: Path, team: str, upload_id: str, text: str, name: str = "strategy.py") -> str:
    directory = league / "submissions" / team / upload_id / "bot"
    directory.mkdir(parents=True)
    (directory / name).write_text(text)
    return str(directory)


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    main = migrated_db(tmp_path / "main.db")
    public = tmp_path / "arena_public.db"
    build_public_db(main, public)
    main.close()
    connection = sqlite3.connect(public)
    # Round 1 and 2 ended (revealed); round 3 is the match in play: not in matches_public.
    connection.executemany("INSERT INTO matches_public (match_id, kind, tournament_id, round, ended_at) VALUES (?, 'live', ?, ?, ?)",
                           [("R1-M1", TOURNAMENT, 1, "2026-12-18T09:10:00Z"), ("R2-M1", TOURNAMENT, 2, "2026-12-18T09:20:00Z")])
    connection.commit()
    connection.close()
    league = tmp_path / "league"
    (league / "prompts").mkdir(parents=True)
    rows = [prompt("p1", "rome", 1, "Boom, then spearmen at 08:00"), prompt("p2", "rome", 2, "Turtle with towers"),
            prompt("p2g", "gaul", 2, "Cavalry raids", time="2026-12-18T09:11:00.000+00:00"),
            prompt("p3", "rome", 3, SECRET, time="2026-12-18T09:21:00.000+00:00")]
    (league / "prompts" / "manifest.jsonl").write_text("".join(json.dumps(row.__dict__) + "\n" for row in rows))
    (league / "prompts" / "generations.jsonl").write_text(
        json.dumps({"prompt_id": "p2", "team": "rome", "round": 2, "status": "ready", "time": "2026-12-18T09:12:00Z", "upload_id": "u2"}) + "\n")
    for round_no, upload_id, code in ((1, "u1", "# round 1 bot"), (2, "u2", "# round 2 bot"), (3, "u3", "# " + SECRET)):
        path = write_bot(league, "rome", upload_id, code, "general.py" if round_no == 1 else "strategy.py")
        (league / "rounds" / str(round_no)).mkdir(parents=True)
        (league / "rounds" / str(round_no) / "pins.json").write_text(json.dumps(
            {"round": round_no, "tournament_id": TOURNAMENT,
             "pins": [{"team": "rome", "sha": f"sha{round_no}", "path": path, "source": "bot", "upload_id": upload_id},
                      {"team": "gaul", "sha": "", "path": "", "source": "starter"}]}))
    s = Settings()
    s.fake_mode = "never"
    s.public_db = str(public)
    s.league_dir = league
    s.history_db = str(tmp_path / "main.db")
    return s


@pytest.fixture()
def client(settings: Settings):
    with TestClient(create_app(settings, ingest=False)) as test_client:
        yield test_client


def query(client: TestClient, sql: str) -> list[list]:
    reply = client.post("/api/data/sql", json={"sql": sql})
    assert reply.status_code == 200, reply.text
    return reply.json()["rows"]


def test_revealed_prompts_and_bots_are_queryable(client):
    assert query(client, "SELECT round, team, author, played, text FROM prompts ORDER BY round, team") == [
        [1, "rome", "Ada", 0, "Boom, then spearmen at 08:00"],
        [2, "gaul", "Ada", 0, "Cavalry raids"],
        [2, "rome", "Ada", 1, "Turtle with towers"],
    ]
    bots = query(client, "SELECT round, team, sha, origin, file, source FROM bots ORDER BY round, team")
    assert [row[:5] for row in bots] == [[1, "gaul", None, "starter", "strategy.py"], [1, "rome", "sha1", "upload", "general.py"],
                                         [2, "gaul", None, "starter", "strategy.py"], [2, "rome", "sha2", "prompt", "strategy.py"]]
    assert bots[1][5] == "# round 1 bot"
    tables = {table["name"]: table["rows"] for table in client.get("/api/data/schema").json()["tables"]}
    assert tables["prompts"] == 3 and tables["bots"] == 4


def test_fog_nothing_from_the_match_in_play_anywhere(client, tmp_path):
    texts = [json.dumps(query(client, "SELECT * FROM prompts")), json.dumps(query(client, "SELECT * FROM bots")),
             client.get("/data/prompts.csv").text, client.get("/data/bots.csv").text,
             client.get("/api/data/export/prompts.csv").text, client.get("/data/index.json").text]
    database = client.get("/data/arena_public.db")
    assert database.status_code == 200 and database.content[:16] == b"SQLite format 3\x00"
    for text in texts:
        assert SECRET not in text and "sha3" not in text
    assert SECRET.encode() not in database.content
    downloaded = tmp_path / "downloaded.db"
    downloaded.write_bytes(database.content)
    connection = sqlite3.connect(downloaded)
    assert connection.execute("SELECT MAX(round) FROM prompts").fetchone()[0] == 2
    assert connection.execute("SELECT COUNT(*) FROM bots WHERE round = 3").fetchone()[0] == 0
    connection.close()


def test_a_round_appears_once_its_match_ends(client, settings):
    assert query(client, "SELECT COUNT(*) FROM prompts WHERE round = 3") == [[0]]
    connection = sqlite3.connect(settings.public_db)
    connection.execute("INSERT INTO matches_public (match_id, kind, tournament_id, round) VALUES ('R3-M1', 'live', ?, 3)", (TOURNAMENT,))
    connection.execute("UPDATE meta SET value = '7' WHERE name = 'public_revision'")
    connection.commit()
    connection.close()
    assert query(client, "SELECT text FROM prompts WHERE round = 3") == [[SECRET]]


def test_downloads_have_a_revision_etag_and_public_cache(client):
    first = client.get("/data/arena_public.db")
    assert first.headers["cache-control"] == "public, max-age=60, stale-while-revalidate=600"
    assert first.headers["etag"].startswith('"rev') and first.headers["x-arena-revision"]
    assert client.get("/data/arena_public.db", headers={"if-none-match": first.headers["etag"]}).status_code == 304
    same = client.get("/api/data/export/arena_public.db")
    assert same.content == first.content and same.headers["etag"] == first.headers["etag"]
    csv_reply = client.get("/data/prompts.csv")
    assert csv_reply.headers["etag"] != first.headers["etag"] and csv_reply.text.startswith("prompt_id,")
    head = client.head("/data/prompts.csv")  # DuckDB asks HEAD for the size first
    assert head.status_code == 200 and head.headers["content-length"] == str(len(csv_reply.content))
    ranged = client.get("/data/prompts.csv", headers={"range": "bytes=0-8"})
    assert ranged.status_code == 206 and ranged.content == b"prompt_id"


def test_exports_are_built_once_per_revision(client, settings):
    client.get("/data/bots.csv")
    built = Path(settings.public_db).parent / "export"
    files = list(built.glob("rev*/bots.csv"))
    assert len(files) == 1
    stamp = files[0].stat().st_mtime_ns
    client.get("/data/bots.csv")
    assert files[0].stat().st_mtime_ns == stamp


def test_parquet_of_the_new_tables(client):
    reply = client.get("/data/prompts.parquet")
    assert reply.status_code in (200, 501)  # 501 without the optional duckdb
    if reply.status_code == 200:
        assert reply.content[:4] == b"PAR1" and reply.headers["content-type"] == "application/vnd.apache.parquet"


def test_index_lists_every_file(client):
    listing = client.get("/data/index.json").json()
    names = {row["name"] for row in listing["files"]}
    assert {"arena_public.db", "prompts.csv", "bots.csv", "prompts.parquet", "leaderboard.csv"} <= names
    assert listing["files"][0]["name"] == "arena_public.db" and listing["files"][0]["bytes"] > 0
    page = client.get("/data/")
    assert page.status_code == 200 and "/data/prompts.csv" in page.text
    assert client.get("/data/somekey").headers["content-type"].startswith("text/html")  # the old data page
    assert client.get("/data/nope.csv").status_code == 404
