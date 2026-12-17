import json
import zipfile
import io

from fastapi.testclient import TestClient

from web.app import create_app
from web.config import Settings, mint_keys


def _client(tmp_path, monkeypatch):
    folder = tmp_path / "rp"
    folder.mkdir()
    (folder / "commands.txt").write_text("start {}\nturn 0 200\nend\n")
    idx = tmp_path / "index.json"
    idx.write_text(json.dumps({"R1-M1": {"dir": str(folder), "ended": True}, "R1-M2": {"dir": str(folder), "ended": False}}))
    monkeypatch.setenv("ARENA_REPLAY_INDEX", str(idx))
    keys = mint_keys()
    s = Settings(keys=keys, league_dir=tmp_path / "league", fake_mode="never")
    team = next(k for k, r in keys.items() if r.role == "team")
    return TestClient(create_app(s, ingest=False)), team


def test_replay_zip_for_ended_match(tmp_path, monkeypatch):
    c, key = _client(tmp_path, monkeypatch)
    r = c.get("/api/replays/R1-M1.zip", headers={"X-Team-Key": key})
    assert r.status_code == 200
    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    assert names == ["arena-R1-M1/commands.txt"]
    assert c.get("/api/replays", headers={"X-Team-Key": key}).json()["replays"][0]["match"] == "R1-M1"


def test_replay_guards(tmp_path, monkeypatch):
    c, key = _client(tmp_path, monkeypatch)
    assert c.get("/api/replays/R1-M1.zip").status_code == 200  # public: an ended match has no secrets
    assert c.get("/api/replays/R1-M2.zip", headers={"X-Team-Key": key}).status_code == 409
    assert c.get("/api/replays/..%2Fetc.zip", headers={"X-Team-Key": key}).status_code == 404
    assert c.get("/api/replays/nope.zip", headers={"X-Team-Key": key}).status_code == 404
