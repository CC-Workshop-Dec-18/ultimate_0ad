import json
import os
import stat
from pathlib import Path

import pytest

from web.config import (
    load_or_mint_keys,
    mint_keys,
    is_valid_privileged_key,
    is_strong_secret,
    is_workshop_team_key,
    pin_of,
    workshop_key,
)
from web.keys import RedactKeysFilter, key_from, redact


def _by_role(keys, role):
    return [key_record for key_record in keys.values() if key_record.role == role]


def test_persist_roundtrip(tmp_path: Path):
    path = tmp_path / "keys.json"
    first = load_or_mint_keys(path)
    assert path.exists()
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    second = load_or_mint_keys(path)
    assert set(first) == set(second)
    for key_record in first.values():
        if key_record.role == "team":
            assert is_workshop_team_key(key_record.key, key_record.slug) and len(pin_of(key_record.key)) == 4
        else:
            assert is_valid_privileged_key(key_record.key)
    data = json.loads(path.read_text())
    assert data["mode"] == "workshop" and data["prefix"] == "ccworkshop"
    assert data["teams"]["gaul"].startswith("ccworkshop_gaul_") and data["teams"]["gaul"] == second_key(second, "gaul")
    assert is_workshop_team_key(data["teams"]["britain"], "britain")


def second_key(keys, slug):
    return next(record.key for record in keys.values() if record.slug == slug)


def test_keys_file_from_before_pins_gets_a_pin_and_the_bare_key_stops_working(tmp_path):
    path = tmp_path / "keys.json"
    path.write_text(json.dumps({"mode": "workshop", "prefix": "ccworkshop", "teams": {"rome": "ccworkshop_rome"}}))
    keys = load_or_mint_keys(path)
    assert "ccworkshop_rome" not in keys and is_workshop_team_key(second_key(keys, "rome"), "rome")


def test_pins_are_four_random_digits_and_regenerate_changes_one_team_only():
    from web.config import mint_keys, mint_pin, with_new_team_key

    assert all(len(mint_pin()) == 4 and mint_pin().isdigit() for _ in range(50))
    assert workshop_key("rome", "0042") == "ccworkshop_rome_0042" and pin_of("ccworkshop_rome_0042") == "0042"
    keys = mint_keys()
    again = with_new_team_key(keys, "rome")
    assert second_key(again, "rome") != second_key(keys, "rome") and second_key(again, "gaul") == second_key(keys, "gaul")
    assert len(again) == len(keys) and second_key(keys, "rome") not in again


def test_mint_keys_unique():
    keys = mint_keys()
    assert len(keys) == 10  # 8 teams + spectator + admin
    assert len({key_record.slug for key_record in keys.values()}) == 10


def test_workshop_mode_is_default_and_privileged_keys_stay_random():
    keys = mint_keys()
    teams = _by_role(keys, "team")
    assert all(is_workshop_team_key(key_record.key, key_record.slug) for key_record in teams)
    for role in ("spectator", "admin"):
        (key_record,) = _by_role(keys, role)
        assert is_valid_privileged_key(key_record.key)
        assert not key_record.key.lower().startswith("ccworkshop")
    # Two mints give different PINs (so different team keys) and different admin/spectator secrets.
    again = mint_keys()
    assert {key_record.key for key_record in _by_role(again, "team")} != {key_record.key for key_record in teams}
    assert _by_role(again, "admin")[0].key != _by_role(keys, "admin")[0].key


def test_custom_prefix(monkeypatch):
    monkeypatch.setenv("ARENA_KEY_PREFIX", "demo2026")
    keys = mint_keys()
    assert all(is_workshop_team_key(key_record.key, key_record.slug, "demo2026") for key_record in _by_role(keys, "team"))
    monkeypatch.setenv("ARENA_KEY_PREFIX", "Bad Prefix!")
    with pytest.raises(ValueError):
        mint_keys()


def test_random_mode_still_available(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ARENA_KEY_MODE", "random")
    path = tmp_path / "keys.json"
    keys = load_or_mint_keys(path)
    for key_record in keys.values():
        assert is_strong_secret(key_record.key)
        assert not key_record.key.startswith("ccworkshop")
    assert json.loads(path.read_text())["mode"] == "random"


def test_switching_modes_rewrites_team_keys_but_keeps_admin(monkeypatch, tmp_path: Path):
    path = tmp_path / "keys.json"
    monkeypatch.setenv("ARENA_KEY_MODE", "random")
    random_keys = load_or_mint_keys(path)
    admin = _by_role(random_keys, "admin")[0].key
    monkeypatch.setenv("ARENA_KEY_MODE", "workshop")
    workshop = load_or_mint_keys(path)
    assert _by_role(workshop, "admin")[0].key == admin
    assert all(is_workshop_team_key(key_record.key, key_record.slug) for key_record in _by_role(workshop, "team"))
    # Back to random: the guessable team keys are not kept.
    monkeypatch.setenv("ARENA_KEY_MODE", "random")
    back = load_or_mint_keys(path)
    assert all(is_strong_secret(key_record.key) for key_record in _by_role(back, "team"))


def test_pattern_admin_in_file_is_replaced(tmp_path: Path):
    path = tmp_path / "keys.json"
    path.write_text(json.dumps({"teams": {}, "spectator": "ccworkshop_spectator", "admin": "ccworkshop_admin_xxxxxxxxxxxx"}))
    keys = load_or_mint_keys(path)
    for role in ("spectator", "admin"):
        key_record = _by_role(keys, role)[0]
        assert is_valid_privileged_key(key_record.key) and "ccworkshop" not in key_record.key
    assert not is_valid_privileged_key("ccworkshop_admin_xxxxxxxxxxxx")
    assert not is_strong_secret("ccworkshop_gaul")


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

    redaction_filter = RedactKeysFilter(("ccworkshop_gaul",))
    log_record = logging.LogRecord("uvicorn.error", logging.INFO, "", 0, '%s - "WebSocket %s" [accepted]', ("127.0.0.1:5", "/ws?key=ccworkshop_gaul"), None)
    redaction_filter.filter(log_record)
    assert "ccworkshop_gaul" not in log_record.getMessage()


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


def test_workshop_keys_with_their_pin_open_that_team_only(client):
    """ccworkshop_<slug>_<PIN> opens that team; the bare ccworkshop_<slug> (guessable) no longer does."""
    from web.config import TEAM_DEFS
    from web.keys import by_slug

    for td in TEAM_DEFS:
        k = by_slug(client.app.state.settings, td.slug).key
        assert client.get(f"/t/{k}").status_code == 200
        r = client.get("/api/whoami", headers={"X-Team-Key": k})
        assert r.status_code == 200 and r.json()["slug"] == td.slug
    client.app.state.limiter.reset()
    for bad in ("ccworkshop_rome", "ccworkshop_admin", "ccworkshop_unknown", "ccworkshop_", "CCWORKSHOP_rome"):
        client.app.state.limiter.reset()
        assert client.get(f"/t/{bad}").status_code == 403, bad
        assert client.get("/api/whoami", headers={"X-Team-Key": bad}).status_code == 403, bad
        assert client.get(f"/admin/{bad}").status_code == 403, bad
        assert client.get(f"/spectator/{bad}").status_code == 403, bad
    # The pattern never grants admin or spectator.
    client.app.state.limiter.reset()
    assert client.get("/admin/ccworkshop_rome").status_code == 403
    assert client.get("/api/admin/round", headers={"X-Team-Key": "ccworkshop_rome"}).status_code == 403


def test_random_mode_keeps_20_char_rule(monkeypatch):
    from web.config import KeyPolicy, is_valid_team_key

    monkeypatch.setenv("ARENA_KEY_MODE", "random")
    keys = mint_keys()
    assert all(len(key_record.key) >= 20 for key_record in keys.values())
    assert not is_valid_team_key("ccworkshop_rome_4821", "rome", KeyPolicy(mode="random"))
    assert is_valid_team_key("ccworkshop_rome_4821", "rome", KeyPolicy(mode="workshop"))
    assert not is_valid_team_key("ccworkshop_rome", "rome", KeyPolicy(mode="workshop"))  # no PIN: re-minted
    assert not is_valid_team_key("ccworkshop_rome_482", "rome", KeyPolicy(mode="workshop"))
    assert not is_valid_team_key("ccworkshop_rome_4821", "gaul", KeyPolicy(mode="workshop"))


def test_key_policy_from_env_is_pure():
    from web.config import KeyPolicy, key_policy_from_env

    assert key_policy_from_env({}) == KeyPolicy("workshop", "ccworkshop")
    assert key_policy_from_env({"ARENA_KEY_MODE": "random", "ARENA_KEY_PREFIX": "lib307"}) == KeyPolicy("random", "lib307")
    with pytest.raises(ValueError):
        key_policy_from_env({"ARENA_KEY_MODE": "open"})


def test_startup_banner_masks_privileged_keys_unless_asked():
    from web.__main__ import startup_banner_lines
    from web.config import Settings

    settings = Settings()
    admin_key = _by_role(settings.keys, "admin")[0].key
    masked = "\n".join(startup_banner_lines(settings, Path("/k.json"), show_secrets=False))
    assert admin_key not in masked and "/t/ccworkshop_gaul_" in masked and "full key in /k.json" in masked
    assert admin_key in "\n".join(startup_banner_lines(settings, Path("/k.json"), show_secrets=True))


def test_old_people_slugs_in_keys_file_are_replaced(tmp_path, monkeypatch, caplog):
    """A keys file from before the place-name rename (britons, mauryas) still loads."""
    monkeypatch.delenv("ARENA_KEY_MODE", raising=False)
    path = tmp_path / "keys.json"
    load_or_mint_keys(path)
    data = json.loads(path.read_text())
    data["teams"]["britons"] = data["teams"].pop("britain").replace("britain", "britons")
    data["teams"]["mauryas"] = data["teams"].pop("maurya").replace("maurya", "mauryas")
    path.write_text(json.dumps(data))
    with caplog.at_level("WARNING"):
        keys = load_or_mint_keys(path)
    assert "britons, mauryas" in caplog.text
    team_keys = {key_record.slug: key_record.key for key_record in keys.values() if key_record.role == "team"}
    assert is_workshop_team_key(team_keys["britain"], "britain") and is_workshop_team_key(team_keys["maurya"], "maurya")
    assert "britons" not in team_keys and "mauryas" not in team_keys
    rewritten = json.loads(path.read_text())["teams"]
    assert set(rewritten) == set(team_keys)
