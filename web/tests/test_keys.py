import json
import os
import stat
from pathlib import Path

import pytest

from web.config import (
    load_or_mint_keys,
    mint_keys,
    privileged_ok,
    secret_ok,
    workshop_key,
)
from web.keys import RedactKeysFilter, key_from, redact


def _by_role(keys, role):
    return [r for r in keys.values() if r.role == role]


def test_persist_roundtrip(tmp_path: Path):
    path = tmp_path / "keys.json"
    first = load_or_mint_keys(path)
    assert path.exists()
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    second = load_or_mint_keys(path)
    assert set(first) == set(second)
    for rec in first.values():
        if rec.role == "team":
            assert rec.key == f"ccworkshop_{rec.slug}"
        else:
            assert privileged_ok(rec.key)
    data = json.loads(path.read_text())
    assert data["mode"] == "workshop" and data["prefix"] == "ccworkshop"
    assert data["teams"]["gaul"] == "ccworkshop_gaul"
    assert data["teams"]["britons"] == "ccworkshop_britons"


def test_mint_keys_unique():
    keys = mint_keys()
    assert len(keys) == 10  # 8 teams + spectator + admin
    assert len({r.slug for r in keys.values()}) == 10


def test_workshop_mode_is_default_and_privileged_keys_stay_random():
    keys = mint_keys()
    teams = _by_role(keys, "team")
    assert {r.key for r in teams} == {workshop_key(r.slug) for r in teams}
    for role in ("spectator", "admin"):
        (rec,) = _by_role(keys, role)
        assert privileged_ok(rec.key)
        assert not rec.key.lower().startswith("ccworkshop")
    # Two mints give the same team keys but different admin/spectator secrets.
    again = mint_keys()
    assert {r.key for r in _by_role(again, "team")} == {r.key for r in teams}
    assert _by_role(again, "admin")[0].key != _by_role(keys, "admin")[0].key


def test_custom_prefix(monkeypatch):
    monkeypatch.setenv("ARENA_KEY_PREFIX", "demo2026")
    keys = mint_keys()
    assert {r.key for r in _by_role(keys, "team")} == {f"demo2026_{r.slug}" for r in _by_role(keys, "team")}
    monkeypatch.setenv("ARENA_KEY_PREFIX", "Bad Prefix!")
    with pytest.raises(ValueError):
        mint_keys()


def test_random_mode_still_available(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ARENA_KEY_MODE", "random")
    path = tmp_path / "keys.json"
    keys = load_or_mint_keys(path)
    for rec in keys.values():
        assert secret_ok(rec.key)
        assert not rec.key.startswith("ccworkshop")
    assert json.loads(path.read_text())["mode"] == "random"


def test_switching_modes_rewrites_team_keys_but_keeps_admin(monkeypatch, tmp_path: Path):
    path = tmp_path / "keys.json"
    monkeypatch.setenv("ARENA_KEY_MODE", "random")
    random_keys = load_or_mint_keys(path)
    admin = _by_role(random_keys, "admin")[0].key
    monkeypatch.setenv("ARENA_KEY_MODE", "workshop")
    workshop = load_or_mint_keys(path)
    assert _by_role(workshop, "admin")[0].key == admin
    assert {r.key for r in _by_role(workshop, "team")} == {f"ccworkshop_{r.slug}" for r in _by_role(workshop, "team")}
    # Back to random: the guessable team keys are not kept.
    monkeypatch.setenv("ARENA_KEY_MODE", "random")
    back = load_or_mint_keys(path)
    assert all(secret_ok(r.key) for r in _by_role(back, "team"))


def test_pattern_admin_in_file_is_replaced(tmp_path: Path):
    path = tmp_path / "keys.json"
    path.write_text(json.dumps({"teams": {}, "spectator": "ccworkshop_spectator", "admin": "ccworkshop_admin_xxxxxxxxxxxx"}))
    keys = load_or_mint_keys(path)
    for role in ("spectator", "admin"):
        rec = _by_role(keys, role)[0]
        assert privileged_ok(rec.key) and "ccworkshop" not in rec.key
    assert not privileged_ok("ccworkshop_admin_xxxxxxxxxxxx")
    assert not secret_ok("ccworkshop_gaul")


def test_redact_hides_path_and_query():
    assert "abc" not in redact("GET /t/abc123XYZ HTTP/1.1")
    assert "secret" not in redact("/api/state?key=secret&x=1")
    assert redact("/t/abcdefghijklmnopqr") == "/t/…"
    assert "zzz" not in redact("/data/zzzzzzzzzzzz")
    assert "ccworkshop_gaul" not in redact("/api/qr?data=http%3A%2F%2Fh%2Ft%2Fccworkshop_gaul")
    assert "tok" not in redact("Authorization: Bearer tok123")
    assert "s3cr3t" not in redact("x", ()) + redact("hello s3cr3t world", ("s3cr3t",))


def test_redact_filter_on_websocket_log_args():
    import logging

    f = RedactKeysFilter(("ccworkshop_gaul",))
    rec = logging.LogRecord("uvicorn.error", logging.INFO, "", 0, '%s - "WebSocket %s" [accepted]', ("127.0.0.1:5", "/ws?key=ccworkshop_gaul"), None)
    f.filter(rec)
    assert "ccworkshop_gaul" not in rec.getMessage()


def test_key_from_prefers_headers():
    assert key_from({"x-team-key": "a"}, {"key": "q"}) == "a"
    assert key_from({"authorization": "Bearer b"}, {"key": "q"}) == "b"
    assert key_from({"authorization": "Basic b"}, {"key": "q"}) == "q"
    assert key_from({}, {}) == ""


def test_roster_slugs_match_eight_json():
    from web.config import TEAM_DEFS

    root = Path(__file__).resolve().parents[2]
    eight = json.loads((root / "match" / "eight.json").read_text())
    slugs = {t["slug"] for t in eight.get("teams") or eight.get("factions") or eight.get("players")}
    assert slugs == {td.slug for td in TEAM_DEFS}


def test_fixed_workshop_keys_accepted_only_for_roster_slugs(client):
    """ccworkshop_<slug> (15+ chars, under the 20-char rule) opens that team only."""
    from web.config import TEAM_DEFS

    for td in TEAM_DEFS:
        k = f"ccworkshop_{td.slug}"
        assert client.get(f"/t/{k}").status_code == 200
        r = client.get("/api/whoami", headers={"X-Team-Key": k})
        assert r.status_code == 200 and r.json()["slug"] == td.slug
    for bad in ("ccworkshop_admin", "ccworkshop_spectator", "ccworkshop_unknown", "ccworkshop_", "ccworkshop_Rome", "CCWORKSHOP_rome"):
        assert client.get(f"/t/{bad}").status_code == 403, bad
        assert client.get("/api/whoami", headers={"X-Team-Key": bad}).status_code == 403, bad
        assert client.get(f"/admin/{bad}").status_code == 403, bad
        assert client.get(f"/spectator/{bad}").status_code == 403, bad
    # The pattern never grants admin or spectator.
    assert client.get("/admin/ccworkshop_rome").status_code == 403
    assert client.get("/api/admin/round", headers={"X-Team-Key": "ccworkshop_rome"}).status_code == 403


def test_random_mode_keeps_20_char_rule(monkeypatch):
    from web.config import team_key_ok

    monkeypatch.setenv("ARENA_KEY_MODE", "random")
    keys = mint_keys()
    assert all(len(r.key) >= 20 for r in keys.values())
    assert not team_key_ok("ccworkshop_rome", "rome", "random")
    assert team_key_ok("ccworkshop_rome", "rome", "workshop")
    assert not team_key_ok("ccworkshop_rome", "gaul", "workshop")
