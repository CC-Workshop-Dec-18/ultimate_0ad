from pathlib import Path

from web.config import load_or_mint_keys, mint_keys, secret_ok
from web.keys import redact


def test_persist_roundtrip(tmp_path: Path):
    path = tmp_path / "keys.json"
    first = load_or_mint_keys(path)
    assert path.exists()
    second = load_or_mint_keys(path)
    assert set(first) == set(second)
    for rec in first.values():
        assert secret_ok(rec.key)


def test_mint_keys_unique():
    keys = mint_keys()
    assert len(keys) == 10  # 8 teams + spectator + admin
    assert len({r.slug for r in keys.values()}) == 10


def test_redact_hides_path_and_query():
    assert "abc" not in redact("GET /t/abc123XYZ HTTP/1.1")
    assert "secret" not in redact("/api/state?key=secret&x=1")
    assert redact("/t/abcdefghijklmnopqr") == "/t/…"
