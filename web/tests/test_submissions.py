"""Bot upload: pure validation, rate limit, visibility, and the /api/submit round trip."""

from __future__ import annotations

import io
import os
import stat
import zipfile
from dataclasses import FrozenInstanceError, replace

import pytest
from fastapi.testclient import TestClient

from web.app import create_app
from web.config import Settings
from web.submissions import (
    DEFAULT_POLICY,
    BotFile,
    Submission,
    rate_decision,
    validate_bot_zip,
    visible_submissions,
)

GOOD = b"def act(view):\n    return []\n"


def make_zip(files: dict[str, bytes | str], *, symlink: str | None = None, compress: int = zipfile.ZIP_DEFLATED) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compress) as zf:
        for name, data in files.items():
            zf.writestr(name, data)
        if symlink:
            info = zipfile.ZipInfo(symlink)
            info.create_system = 3
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(info, "/etc/passwd")
    return buf.getvalue()


def test_dataclasses_are_frozen():
    with pytest.raises(FrozenInstanceError):
        DEFAULT_POLICY.max_zip_bytes = 1  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        BotFile("a", b"").path = "b"  # type: ignore[misc]


def test_valid_zip_with_general_py():
    v = validate_bot_zip(make_zip({"general.py": GOOD, "notes.md": "hi", "cfg.json": "{}"}))
    assert v.ok and v.entry == "general.py"
    assert [f.path for f in v.files] == ["cfg.json", "general.py", "notes.md"]


def test_strategy_py_gets_runner_alias():
    v = validate_bot_zip(make_zip({"strategy.py": GOOD, "strategy.md": "x"}))
    assert v.ok and v.entry == "strategy.py"
    paths = {f.path: f.data for f in v.files}
    assert paths["general.py"] == paths["strategy.py"]


def test_zipped_folder_is_unwrapped():
    v = validate_bot_zip(make_zip({"mybot/strategy.py": GOOD, "mybot/a.txt": "x"}))
    assert v.ok and "strategy.py" in [f.path for f in v.files]


def test_macos_junk_ignored():
    v = validate_bot_zip(make_zip({"general.py": GOOD, "__MACOSX/._general.py": "x", ".DS_Store": "x"}))
    assert v.ok


@pytest.mark.parametrize(
    "name",
    ["../evil.py", "a/../../evil.py", "/abs.py", "C:/x.py", "a\\b.py", ".hidden.py", "a//b.py"],
)
def test_path_traversal_and_odd_names_rejected(name):
    v = validate_bot_zip(make_zip({"general.py": GOOD, name: "x = 1\n"}))
    assert not v.ok
    assert v.files == ()


def test_symlink_rejected():
    v = validate_bot_zip(make_zip({"general.py": GOOD}, symlink="link.txt"))
    assert not v.ok and any("symlink" in e for e in v.errors)


def test_disallowed_extension_rejected():
    for name in ("run.sh", "lib.so", "x.pyc", "noext", "a.PY.exe"):
        v = validate_bot_zip(make_zip({"general.py": GOOD, name: "x"}))
        assert not v.ok and any("not allowed" in e for e in v.errors), name


def test_missing_entry_rejected():
    v = validate_bot_zip(make_zip({"other.py": GOOD}))
    assert not v.ok and any("entry file missing" in e for e in v.errors)


def test_syntax_error_rejected_with_line():
    v = validate_bot_zip(make_zip({"general.py": "def act(:\n"}))
    assert not v.ok and v.errors[0].startswith("general.py:1")


def test_size_cap():
    big = make_zip({"general.py": GOOD, "data.txt": os.urandom(3 * 1024 * 1024)}, compress=zipfile.ZIP_STORED)
    v = validate_bot_zip(big)
    assert not v.ok and "too large" in v.errors[0]


def test_zip_bomb_rejected():
    bomb = make_zip({"general.py": GOOD, "zeros.txt": b"\0" * (9 * 1024 * 1024)})
    assert len(bomb) < DEFAULT_POLICY.max_zip_bytes
    v = validate_bot_zip(bomb)
    assert not v.ok


def test_too_many_files():
    files = {f"f{i}.txt": "x" for i in range(DEFAULT_POLICY.max_files + 1)}
    files["general.py"] = GOOD
    assert not validate_bot_zip(make_zip(files)).ok


def test_not_a_zip_and_empty():
    assert not validate_bot_zip(b"hello").ok
    assert not validate_bot_zip(b"").ok


def test_rate_decision_is_pure_and_recovers():
    p = replace(DEFAULT_POLICY, rate_max=2, rate_window_s=10)
    first = rate_decision((), 0.0, p)
    second = rate_decision(first.history, 1.0, p)
    third = rate_decision(second.history, 2.0, p)
    assert first.allowed and second.allowed and not third.allowed
    assert third.history == second.history
    assert 7.9 < third.retry_after < 8.1
    assert rate_decision(third.history, 10.5, p).allowed


def test_visible_submissions_scoping():
    def row(team, t):
        return Submission(f"{t}-{team}", team, t, "h", 1, ("general.py",), "accepted")

    rows = (row("sparta", "1"), row("gaul", "2"), row("sparta", "3"))
    own = visible_submissions(rows, role="team", slug="sparta")
    assert [r.id for r in own] == ["3-sparta", "1-sparta"]
    assert len(visible_submissions(rows, role="spectator", slug="spectator")) == 3
    assert [r.team for r in visible_submissions(rows, role="admin", slug="admin", team="gaul")] == ["gaul"]


# --- HTTP ---------------------------------------------------------------


@pytest.fixture
def league(tmp_path):
    return tmp_path / "league"


@pytest.fixture
def web(settings: Settings, league, full_snap):
    settings.league_dir = league
    app = create_app(settings, ingest=False)
    app.state.store.apply_snap(full_snap)
    with TestClient(app) as c:
        yield c


def key_of(settings: Settings, slug: str) -> str:
    return next(r.key for r in settings.keys.values() if r.slug == slug)


def post(web, key, data, name="bot.zip"):
    headers = {"X-Team-Key": key} if key is not None else {}
    return web.post("/api/submit", files={"bot": (name, data, "application/zip")}, headers=headers)


def test_submit_requires_team_key(web, settings):
    z = make_zip({"general.py": GOOD})
    assert post(web, None, z).status_code == 403
    assert post(web, "nope-nope-nope-nope-nope", z).status_code == 403
    assert post(web, key_of(settings, "spectator"), z).status_code == 403
    assert web.post("/api/submit", files={"bot": ("b.zip", z)}, params={"key": key_of(settings, "sparta")}).status_code == 403


def test_accept_stores_immutably_and_points_active(web, settings, league):
    key = key_of(settings, "sparta")
    z = make_zip({"strategy.py": GOOD, "strategy.md": "idea"})
    r = post(web, key, z)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "accepted" and body["errors"] == []
    assert len(body["hash"]) == 64
    sub_dir = league / "submissions" / "sparta" / body["id"]
    assert body["id"].endswith(body["hash"])
    assert (sub_dir / "upload.zip").read_bytes() == z
    assert (sub_dir / "bot" / "strategy.py").read_bytes() == GOOD
    assert not os.access(sub_dir / "bot" / "strategy.py", os.W_OK) or os.geteuid() == 0
    active = league / "active" / "sparta"
    assert (active / "general.py").read_bytes() == GOOD
    assert os.path.realpath(active) == str((sub_dir / "bot").resolve())
    manifest = (league / "submissions" / "manifest.jsonl").read_text().splitlines()
    assert len(manifest) == 1 and body["hash"] in manifest[0]


def test_newest_valid_wins_and_reject_keeps_active(web, settings, league):
    key = key_of(settings, "sparta")
    first = post(web, key, make_zip({"general.py": b"# v1\ndef act(v): return []\n"})).json()
    second = post(web, key, make_zip({"general.py": b"# v2\ndef act(v): return []\n"})).json()
    bad = post(web, key, make_zip({"run.sh": "x"}))
    assert bad.status_code == 422 and bad.json()["status"] == "rejected" and bad.json()["errors"]
    assert first["id"] != second["id"]
    assert os.path.realpath(league / "active" / "sparta").endswith(f"{second['id']}/bot")
    assert (league / "submissions" / "sparta" / first["id"] / "bot" / "general.py").exists()
    rejected_dir = league / "submissions" / "sparta" / bad.json()["id"]
    assert (rejected_dir / "upload.zip").exists() and not (rejected_dir / "bot").exists()


def test_oversize_upload_413_and_logged(web, settings, league):
    key = key_of(settings, "sparta")
    big = make_zip({"general.py": GOOD, "x.txt": os.urandom(3 * 1024 * 1024)}, compress=zipfile.ZIP_STORED)
    r = post(web, key, big)
    assert r.status_code == 413 and r.json()["status"] == "rejected"
    rows = web.get("/api/submissions", headers={"X-Team-Key": key}).json()["submissions"]
    assert rows[0]["status"] == "rejected"
    assert not (league / "active").exists()


def test_missing_field_400(web, settings):
    key = key_of(settings, "sparta")
    r = web.post("/api/submit", files={"other": ("b.zip", b"x")}, headers={"X-Team-Key": key})
    assert r.status_code == 400


def test_rate_limit_per_team(settings, league, full_snap):
    settings.league_dir = league
    settings.submit_policy = replace(DEFAULT_POLICY, rate_max=2, rate_window_s=60)
    app = create_app(settings, ingest=False)
    with TestClient(app) as c:
        z = make_zip({"general.py": GOOD})
        sparta, gaul = key_of(settings, "sparta"), key_of(settings, "gaul")
        assert post(c, sparta, z).status_code == 200
        assert post(c, sparta, z).status_code == 200
        r = post(c, sparta, z)
        assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1
        assert post(c, gaul, z).status_code == 200


def test_list_scoping(web, settings):
    z = make_zip({"general.py": GOOD})
    post(web, key_of(settings, "sparta"), z)
    post(web, key_of(settings, "gaul"), z)
    own = web.get("/api/submissions", headers={"X-Team-Key": key_of(settings, "sparta")}).json()
    assert own["scope"] == "own" and {r["team"] for r in own["submissions"]} == {"sparta"}
    everything = web.get("/api/submissions", headers={"X-Team-Key": key_of(settings, "spectator")}).json()
    assert everything["scope"] == "all" and {r["team"] for r in everything["submissions"]} == {"sparta", "gaul"}
    admin = web.get("/api/submissions", params={"key": key_of(settings, "admin"), "team": "gaul"}).json()
    assert {r["team"] for r in admin["submissions"]} == {"gaul"}
    assert web.get("/api/submissions").status_code == 403
    assert web.get("/api/submissions", headers={"X-Team-Key": "bad"}).status_code == 403


def test_results_reach_team_rejects_and_feed_privately(web, settings):
    sparta, gaul = key_of(settings, "sparta"), key_of(settings, "gaul")
    post(web, sparta, make_zip({"run.sh": "x"}))
    post(web, sparta, make_zip({"general.py": GOOD}))
    mine = web.get("/api/rejects", params={"key": sparta}).json()["rejects"]
    assert any(r["source"] == "bot" and "not allowed" in r["error"] for r in mine)
    theirs = web.get("/api/rejects", params={"key": gaul}).json()["rejects"]
    assert not any("not allowed" in r["error"] and r["team"] == "sparta" for r in theirs)
    feed = web.get("/api/logs", params={"key": sparta}).json()["feed"]
    assert any("bot upload accepted" in (e.get("text") or "") for e in feed)
    gfeed = web.get("/api/logs", params={"key": gaul}).json()["feed"]
    assert not any("bot upload accepted" in (e.get("text") or "") for e in gfeed)
