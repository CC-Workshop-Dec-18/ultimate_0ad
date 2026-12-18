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
from web.tests.conftest import admin_upload
from web.config import Settings
from web import rounds
from web.submissions import (
    DEFAULT_POLICY,
    BotFile,
    Submission,
    looks_like_zip,
    rate_decision,
    validate_bot_py,
    validate_bot_zip,
    visible_submissions,
    wrap_bot_py,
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


def test_valid_zip_with_strategy_py():
    v = validate_bot_zip(make_zip({"strategy.py": GOOD, "notes.md": "hi", "cfg.json": "{}"}))
    assert v.ok and v.entry == "strategy.py"
    assert [f.path for f in v.files] == ["cfg.json", "notes.md", "strategy.py"]


def test_an_old_general_py_zip_is_accepted_and_stored_as_strategy_py():
    v = validate_bot_zip(make_zip({"general.py": GOOD, "notes.md": "x"}))
    assert v.ok and v.entry == "strategy.py"
    assert [(f.path, f.data) for f in v.files] == [("notes.md", b"x"), ("strategy.py", GOOD)]


def test_a_general_py_beside_strategy_py_is_a_helper_and_strategy_py_is_the_entry():
    v = validate_bot_zip(make_zip({"strategy.py": GOOD, "general.py": "x = 1\n"}))
    assert v.ok and v.entry == "strategy.py"
    assert {f.path: f.data for f in v.files} == {"general.py": b"x = 1\n", "strategy.py": GOOD}


def test_a_zip_with_neither_name_says_strategy_py():
    v = validate_bot_zip(make_zip({"bot.py": GOOD}))
    assert not v.ok and "strategy.py" in v.errors[0]


def test_zipped_folder_is_unwrapped():
    v = validate_bot_zip(make_zip({"mybot/strategy.py": GOOD, "mybot/a.txt": "x"}))
    assert v.ok and "strategy.py" in [f.path for f in v.files]


def test_macos_junk_ignored():
    v = validate_bot_zip(make_zip({"strategy.py": GOOD, "__MACOSX/._strategy.py": "x", ".DS_Store": "x"}))
    assert v.ok


@pytest.mark.parametrize(
    "name",
    ["../evil.py", "a/../../evil.py", "/abs.py", "C:/x.py", "a\\b.py", ".hidden.py", "a//b.py"],
)
def test_path_traversal_and_odd_names_rejected(name):
    v = validate_bot_zip(make_zip({"strategy.py": GOOD, name: "x = 1\n"}))
    assert not v.ok
    assert v.files == ()


def test_symlink_rejected():
    v = validate_bot_zip(make_zip({"strategy.py": GOOD}, symlink="link.txt"))
    assert not v.ok and any("symlink" in e for e in v.errors)


def test_disallowed_extension_rejected():
    for name in ("run.sh", "lib.so", "x.pyc", "noext", "a.PY.exe"):
        v = validate_bot_zip(make_zip({"strategy.py": GOOD, name: "x"}))
        assert not v.ok and any("not allowed" in e for e in v.errors), name


def test_missing_entry_rejected():
    v = validate_bot_zip(make_zip({"other.py": GOOD}))
    assert not v.ok and any("entry file missing" in e for e in v.errors)


def test_syntax_error_rejected_with_line():
    v = validate_bot_zip(make_zip({"strategy.py": "def act(:\n"}))
    assert not v.ok and v.errors[0].startswith("strategy.py:1")


def test_size_cap():
    big = make_zip({"strategy.py": GOOD, "data.txt": os.urandom(3 * 1024 * 1024)}, compress=zipfile.ZIP_STORED)
    v = validate_bot_zip(big)
    assert not v.ok and "too large" in v.errors[0]


def test_zip_bomb_rejected():
    bomb = make_zip({"strategy.py": GOOD, "zeros.txt": b"\0" * (9 * 1024 * 1024)})
    assert len(bomb) < DEFAULT_POLICY.max_zip_bytes
    v = validate_bot_zip(bomb)
    assert not v.ok


def test_too_many_files():
    files = {f"f{i}.txt": "x" for i in range(DEFAULT_POLICY.max_files + 1)}
    files["strategy.py"] = GOOD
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
        return Submission(f"{t}-{team}", team, t, "h", 1, ("strategy.py",), "accepted")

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
    """Upload a file for the team of `key` (as the organiser: file uploads take the admin key)."""
    return web.post("/api/submit", files={"bot": (name, data, "application/zip")}, **admin_upload(web.app.state.settings, key))


def test_a_file_upload_needs_the_admin_key(web, settings):
    z = make_zip({"strategy.py": GOOD})
    for headers in ({}, {"X-Team-Key": "nope-nope-nope-nope-nope"}, {"X-Team-Key": key_of(settings, "spectator")}, {"X-Team-Key": key_of(settings, "sparta")}):
        refused = web.post("/api/submit", files={"bot": ("b.zip", z)}, data={"team": "sparta"}, headers=headers)
        assert refused.status_code == 403 and "send a prompt instead" in refused.text
    assert web.post("/api/submit", files={"bot": ("b.zip", z)}, params={"team": "sparta", "key": key_of(settings, "admin")}).status_code == 403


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
    assert (active / "strategy.py").read_bytes() == GOOD
    assert os.path.realpath(active) == str((sub_dir / "bot").resolve())
    manifest = (league / "submissions" / "manifest.jsonl").read_text().splitlines()
    assert len(manifest) == 1 and body["hash"] in manifest[0]


def test_newest_valid_wins_and_reject_keeps_active(web, settings, league):
    key = key_of(settings, "sparta")
    first = post(web, key, make_zip({"strategy.py": b"# v1\ndef act(v): return []\n"})).json()
    second = post(web, key, make_zip({"strategy.py": b"# v2\ndef act(v): return []\n"})).json()
    bad = post(web, key, make_zip({"run.sh": "x"}))
    assert bad.status_code == 422 and bad.json()["status"] == "rejected" and bad.json()["errors"]
    assert first["id"] != second["id"]
    assert os.path.realpath(league / "active" / "sparta").endswith(f"{second['id']}/bot")
    assert (league / "submissions" / "sparta" / first["id"] / "bot" / "strategy.py").exists()
    rejected_dir = league / "submissions" / "sparta" / bad.json()["id"]
    assert (rejected_dir / "upload.zip").exists() and not (rejected_dir / "bot").exists()


def test_oversize_upload_413_and_logged(web, settings, league):
    key = key_of(settings, "sparta")
    big = make_zip({"strategy.py": GOOD, "x.txt": os.urandom(3 * 1024 * 1024)}, compress=zipfile.ZIP_STORED)
    r = post(web, key, big)
    assert r.status_code == 413 and r.json()["status"] == "rejected"
    rows = web.get("/api/submissions", headers={"X-Team-Key": key}).json()["submissions"]
    assert rows[0]["status"] == "rejected"
    assert not (league / "active").exists()


def test_missing_field_400(web, settings):
    key = key_of(settings, "sparta")
    r = web.post("/api/submit", files={"other": ("b.zip", b"x")}, **admin_upload(web.app.state.settings, key))
    assert r.status_code == 400


def test_rate_limit_per_team(settings, league, full_snap):
    settings.league_dir = league
    settings.submit_policy = replace(DEFAULT_POLICY, rate_max=2, rate_window_s=60)
    app = create_app(settings, ingest=False)
    with TestClient(app) as c:
        z = make_zip({"strategy.py": GOOD})
        sparta, gaul = key_of(settings, "sparta"), key_of(settings, "gaul")
        assert post(c, sparta, z).status_code == 200
        assert post(c, sparta, z).status_code == 200
        r = post(c, sparta, z)
        assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1
        assert post(c, gaul, z).status_code == 200


def test_list_scoping(web, settings):
    z = make_zip({"strategy.py": GOOD})
    post(web, key_of(settings, "sparta"), z)
    post(web, key_of(settings, "gaul"), z)
    own = web.get("/api/submissions", headers={"X-Team-Key": key_of(settings, "sparta")}).json()
    assert own["scope"] == "own" and {r["team"] for r in own["submissions"]} == {"sparta"}
    everything = web.get("/api/submissions", headers={"X-Team-Key": key_of(settings, "spectator")}).json()
    assert everything["scope"] == "all" and {r["team"] for r in everything["submissions"]} == {"sparta", "gaul"}
    admin = web.get("/api/submissions", params={"key": key_of(settings, "admin"), "team": "gaul"}).json()
    assert {r["team"] for r in admin["submissions"]} == {"gaul"}
    assert web.get("/api/submissions").json()["scope"] == "all"
    assert {r["team"] for r in web.get("/api/submissions", params={"team": "gaul"}).json()["submissions"]} == {"gaul"}


def test_results_reach_team_rejects_and_feed_privately(web, settings):
    sparta, gaul = key_of(settings, "sparta"), key_of(settings, "gaul")
    post(web, sparta, make_zip({"run.sh": "x"}))
    post(web, sparta, make_zip({"strategy.py": GOOD}))
    mine = web.get("/api/rejects", params={"key": sparta}).json()["rejects"]
    assert any(r["source"] == "bot" and "not allowed" in r["error"] for r in mine)
    theirs = web.get("/api/rejects", params={"key": gaul}).json()["rejects"]
    assert not any("not allowed" in r["error"] and r["team"] == "sparta" for r in theirs)
    feed = web.get("/api/logs", params={"key": sparta}).json()["feed"]
    assert any("bot upload accepted" in (e.get("text") or "") for e in feed)
    gfeed = web.get("/api/logs", params={"key": gaul}).json()["feed"]
    assert not any("bot upload accepted" in (e.get("text") or "") for e in gfeed)


# --- single strategy.py --------------------------------------------------


def test_validate_bot_py_accepts_and_names_it_strategy():
    v = validate_bot_py(GOOD)
    assert v.ok and v.entry == "strategy.py"
    assert [(f.path, f.data) for f in v.files] == [("strategy.py", GOOD)]


def test_wrap_bot_py_is_deterministic():
    assert wrap_bot_py(GOOD) == wrap_bot_py(GOOD)
    assert wrap_bot_py(GOOD) != wrap_bot_py(GOOD + b"# x\n")
    assert looks_like_zip(wrap_bot_py(GOOD))


@pytest.mark.parametrize(
    ("source", "needle"),
    [
        (b"", "empty upload"),
        (b"  \n", "empty upload"),
        (b"def act(:\n", "strategy.py:1"),
        (b"\xff\xfe junk", "not valid UTF-8"),
        (b"x = 1\0\n", "null bytes"),
        (b"def helper(view):\n    return []\n", "no top-level act"),
        (b"if True:\n    def act(view):\n        return []\n", "no top-level act"),
    ],
)
def test_validate_bot_py_rejects(source, needle):
    v = validate_bot_py(source)
    assert not v.ok and any(needle in e for e in v.errors), v.errors


def test_validate_bot_py_size_cap():
    v = validate_bot_py(b"#" * (DEFAULT_POLICY.max_file_bytes + 1))
    assert not v.ok and "too large" in v.errors[0]


@pytest.mark.parametrize(
    "source",
    [
        b"\xef\xbb\xbfdef act(view):\n    return []\n",
        b"def act(view):\r\n    return []\r\n",
        b"from helpers import act\n",
        b"act = lambda view: []\n",
        b"async def act(view):\n    return []\n",
    ],
)
def test_validate_bot_py_tolerates(source):
    assert validate_bot_py(source).ok


def test_zip_entry_must_define_act():
    v = validate_bot_zip(make_zip({"strategy.py": "x = 1\n"}))
    assert not v.ok and "act" in v.errors[0]


def test_looks_like_zip():
    assert looks_like_zip(make_zip({"strategy.py": GOOD}))
    assert looks_like_zip(b"garbage", "bot.ZIP")
    assert not looks_like_zip(GOOD, "strategy.py")
    assert not looks_like_zip(GOOD)


def test_submit_py_as_file_field(web, settings, league):
    key = key_of(settings, "sparta")
    r = web.post("/api/submit", files={"bot": ("strategy.py", GOOD, "text/x-python")}, **admin_upload(web.app.state.settings, key))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "accepted" and body["files"] == ["strategy.py"]
    sub_dir = league / "submissions" / "sparta" / body["id"]
    assert (sub_dir / "upload.zip").read_bytes() == wrap_bot_py(GOOD)
    assert (league / "active" / "sparta" / "strategy.py").read_bytes() == GOOD


@pytest.mark.parametrize("ctype", ["text/x-python", "text/plain", "application/x-www-form-urlencoded", None])
def test_submit_py_as_raw_body(web, settings, league, ctype):
    upload = admin_upload(web.app.state.settings, key_of(settings, "sparta"))
    headers = dict(upload["headers"])
    if ctype:
        headers["Content-Type"] = ctype
    r = web.post("/api/submit", content=GOOD, params=upload["params"], headers=headers)
    assert r.status_code == 200, r.text
    assert (league / "active" / "sparta" / "strategy.py").read_bytes() == GOOD


def test_submit_py_as_text_field(web, settings, league):
    r = web.post("/api/submit", data={"bot": GOOD.decode()}, files={"x": ("x", b"")}, **admin_upload(web.app.state.settings, key_of(settings, "sparta")))
    assert r.status_code == 200, r.text


def test_submit_zip_as_raw_body(web, settings, league):
    z = make_zip({"strategy.py": GOOD, "notes.md": "x"})
    upload = admin_upload(web.app.state.settings, key_of(settings, "sparta"))
    r = web.post("/api/submit", content=z, params=upload["params"], headers={**upload["headers"], "Content-Type": "application/zip"})
    assert r.status_code == 200 and sorted(r.json()["files"]) == ["notes.md", "strategy.py"]


def test_submit_broken_py_422_keeps_previous(web, settings, league):
    key = key_of(settings, "sparta")
    good = web.post("/api/submit", content=GOOD, **admin_upload(web.app.state.settings, key)).json()
    bad = web.post("/api/submit", content=b"def act(view)\n    return []\n", **admin_upload(web.app.state.settings, key))
    assert bad.status_code == 422
    assert bad.json()["status"] == "rejected" and bad.json()["errors"][0].startswith("strategy.py:1:")
    assert os.path.realpath(league / "active" / "sparta").endswith(f"{good['id']}/bot")


def test_submit_raw_py_oversize_413(web, settings):
    big = b"#" * (DEFAULT_POLICY.max_zip_bytes + 10)
    r = web.post("/api/submit", content=big, **admin_upload(web.app.state.settings, key_of(settings, "sparta")))
    assert r.status_code == 413 and r.json()["status"] == "rejected"


def test_submit_strategy_py_over_its_1_mb_cap_is_413_as_the_rules_say(web, settings):
    """Regression: a 1-2 MB strategy.py got 422; AGENTS.md promises 413 (1 MB for strategy.py)."""
    big = b"def act(view):\n    return []\n" + b"#" * DEFAULT_POLICY.max_file_bytes + b"\n"
    assert len(big) < DEFAULT_POLICY.max_zip_bytes
    r = web.post("/api/submit", content=big, **admin_upload(web.app.state.settings, key_of(settings, "sparta")))
    assert r.status_code == 413 and r.json()["status"] == "rejected"
    assert "strategy.py too large" in r.json()["errors"][0]


@pytest.mark.parametrize(
    ("source", "module"),
    [
        (b"import socket\n\ndef act(view):\n    return []\n", "socket"),
        (b"from urllib import request\n\ndef act(view):\n    return []\n", "urllib.request"),
        (b"def act(view):\n    import subprocess\n    return []\n", "subprocess"),
        (b"import http.client as c\n\ndef act(view):\n    return []\n", "http.client"),
    ],
)
def test_blocked_import_is_rejected_at_upload(source, module):
    """Regression: `import socket` passed upload and only failed in the sandbox at match start."""
    verdict = validate_bot_py(source)
    assert not verdict.ok and any(f"import of {module!r} is not allowed" in error for error in verdict.errors), verdict.errors


def test_allowed_imports_still_pass():
    assert validate_bot_py(b"import json, math, urllib.parse\nimport numpy as np\nimport arena\nfrom arena import orders\n\ndef act(view):\n    return []\n").ok


def test_submit_blocked_import_422(web, settings):
    r = web.post("/api/submit", content=b"import socket\n\ndef act(view):\n    return []\n", **admin_upload(web.app.state.settings, key_of(settings, "sparta")))
    assert r.status_code == 422 and "socket" in r.json()["errors"][0]


def test_submit_during_live_round_is_queued_for_the_next_round(web, settings, monkeypatch):
    director = web.app.state.director
    monkeypatch.setattr(type(director), "locked", property(lambda self: True))
    live = director.state.round_no  # the live round has pinned its bots: the round is counted from those pins
    director.write_pins(live, (rounds.Pin(team="rome", sha="ab", path="p", source="starter", upload_id="u-rome"),))
    r = web.post("/api/submit", content=GOOD, **admin_upload(web.app.state.settings, key_of(settings, "sparta")))
    body = r.json()
    assert r.status_code == 200 and body["status"] == "accepted"
    assert body["queued_for_round"] == live + 1
    assert f"This is your team's bot for round {live + 1} unless someone on your team submits again" in body["note"]


def test_submit_raw_py_rate_limited(settings, league, full_snap):
    settings.league_dir = league
    settings.submit_policy = replace(DEFAULT_POLICY, rate_max=1, rate_window_s=60)
    with TestClient(create_app(settings, ingest=False)) as c:
        upload = admin_upload(settings, key_of(settings, "sparta"))
        assert c.post("/api/submit", content=GOOD, **upload).status_code == 200
        assert c.post("/api/submit", content=GOOD, **upload).status_code == 429


# --- GET /api/bot -------------------------------------------------------


def test_api_bot_current_and_history(web, settings):
    key = key_of(settings, "sparta")
    h = {"X-Team-Key": key}
    upload = admin_upload(web.app.state.settings, key, "Bo")
    empty = web.get("/api/bot", headers=h).json()
    assert empty["current"] is None and empty["history"] == [] and empty["uploads_open"] is True
    assert web.get("/api/bot/source", headers=h).status_code == 404
    ok = web.post("/api/submit", content=GOOD, **upload).json()
    web.post("/api/submit", content=b"oops(\n", **upload)
    body = web.get("/api/bot", headers=h).json()
    assert body["team"] == "sparta"
    assert body["current"]["id"] == ok["id"] and body["current"]["hash"] == ok["hash"]
    assert [r["status"] for r in body["history"]] == ["rejected", "accepted"]
    assert set(body["history"][0]) == {"id", "hash", "status", "errors", "time", "uploaded_by"}
    assert body["current"]["uploaded_by"] == "Bo" and body["current_note"].startswith("Submitted by Bo at ")
    assert web.get("/api/bot", params={"team": "sparta"}).json()["current"]["id"] == ok["id"]
    assert body["history"][0]["errors"]
    assert web.get("/api/bot/source", params={"key": key}).status_code == 409  # hidden until a revealed round plays it
    assert web.get("/api/bot", params={"limit": 1}, headers=h).json()["history"][0]["status"] == "rejected"


def test_api_bot_reads_one_team(web, settings):
    web.post("/api/submit", content=GOOD, **admin_upload(web.app.state.settings, key_of(settings, "sparta")))
    assert web.get("/api/bot").status_code == 400  # which team?
    assert web.get("/api/bot", headers={"X-Team-Key": key_of(settings, "spectator")}).status_code == 400
    assert web.get("/api/bot/source", params={"team": "sparta"}).status_code == 409
    gaul = web.get("/api/bot", headers={"X-Team-Key": key_of(settings, "gaul")}).json()
    assert gaul["current"] is None and gaul["history"] == []


# --- public participant files -------------------------------------------


def test_public_rules_and_starter(web):
    rules = web.get("/bot/AGENTS.md", headers={"X-Forwarded-Proto": "https", "Host": "arena.example.org"})
    assert rules.status_code == 200 and rules.headers["content-type"].startswith("text/markdown")
    assert "{{ARENA_URL}}" not in rules.text
    assert "https://arena.example.org/bot/starter/strategy.py" in rules.text
    assert "Tell Claude Code:" in rules.text and "X-Team-Key" not in rules.text
    starter = web.get("/bot/starter/strategy.py")
    assert starter.status_code == 200 and validate_bot_py(starter.content).ok
    assert web.get("/bot/starter/general.py").text == starter.text  # the old link still works
    tool = web.get("/bot/submit.py")
    assert tool.status_code == 200 and "def main" in tool.text


def test_team_and_home_pages_link_participant_files(web, settings):
    home = web.get("/about").text
    team = web.get("/team/sparta").text
    for page in (home, team):
        assert "/bot/AGENTS.md" in page and "/bot/starter/strategy.py" in page
    assert 'id="upload"' in team


def test_read_endpoints_take_header_key(web, settings):
    key = key_of(settings, "sparta")
    for path in ("/api/state", "/api/errors", "/api/rejects", "/api/logs"):
        assert web.get(path, headers={"X-Team-Key": key}).status_code == 200, path
        assert web.get(path, params={"key": key}).status_code == 200, path
        assert web.get(path, params={"team": "sparta"}).status_code == 200, path
        assert web.get(path).status_code == 200, path  # the public view


def test_vault_uses_injected_clock(tmp_path):
    from datetime import datetime, timezone

    from web.submissions import validate_bot_py
    from web.submit_store import SubmitVault

    moment = datetime(2026, 12, 18, 9, 30, tzinfo=timezone.utc)
    vault = SubmitVault(tmp_path / "league", clock=lambda: moment)
    row = vault.record("rome", wrap_bot_py(GOOD), validate_bot_py(GOOD))
    assert row.time == "2026-12-18T09:30:00.000+00:00" and row.id.startswith("20261218T093000000000Z-")
    assert vault.record_oversize("rome", 10, ("too big",)).time == row.time


# --- the old name: general.py -------------------------------------------


def test_an_old_general_py_upload_is_stored_and_activated_as_strategy_py(web, settings, league):
    r = web.post("/api/submit", files={"bot": ("general.py", GOOD, "text/x-python")}, **admin_upload(web.app.state.settings, key_of(settings, "sparta")))
    assert r.status_code == 200 and r.json()["files"] == ["strategy.py"], r.text
    zipped = post(web, key_of(settings, "athens"), make_zip({"general.py": GOOD}))
    assert zipped.status_code == 200 and zipped.json()["files"] == ["strategy.py"], zipped.text
    assert (league / "active" / "sparta" / "strategy.py").read_bytes() == GOOD
    assert (league / "active" / "athens" / "strategy.py").read_bytes() == GOOD
    assert not (league / "active" / "sparta" / "general.py").exists()


def test_an_archived_general_py_upload_still_serves_its_source(web, settings, league):
    body = post(web, key_of(settings, "sparta"), make_zip({"strategy.py": GOOD})).json()
    bot = league / "submissions" / "sparta" / body["id"] / "bot"
    bot.chmod(0o755)  # the store keeps uploads read-only
    (bot / "strategy.py").rename(bot / "general.py")  # an upload stored before the rename
    admin = admin_upload(web.app.state.settings, key_of(settings, "sparta"))["headers"]
    source = web.get("/api/admin/bot/source", params={"team": "sparta"}, headers=admin)
    assert source.status_code == 200 and source.content == GOOD
