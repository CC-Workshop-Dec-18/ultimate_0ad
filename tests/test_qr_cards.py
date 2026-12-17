"""tools/qr_cards.py: one card per team, admin + spectator marked DO NOT SHARE, never inside the repo."""
from __future__ import annotations

import importlib.util
import json
import stat
import sys
from pathlib import Path

import pytest

pytest.importorskip("segno")

_PATH = Path(__file__).resolve().parent.parent / "tools" / "qr_cards.py"
_spec = importlib.util.spec_from_file_location("qr_cards", _PATH)
qr_cards = importlib.util.module_from_spec(_spec)
sys.modules["qr_cards"] = qr_cards  # dataclasses look the module up
_spec.loader.exec_module(qr_cards)

KEYS = {
    "teams": {"gaul": "ccworkshop_gaul", "rome": "ccworkshop_rome", "new_team": "ccworkshop_new_team"},
    "spectator": "SPECkeySPECkeySPECkey123",
    "admin": "ADMINkeyADMINkeyADMIN<9>",
}
BASE = "https://arena.example.org/"


def test_cards_per_role_and_urls():
    cards = qr_cards.build_cards(KEYS, BASE, {"gaul": ("Gaul", "#2F6FDE")})
    assert [c.role for c in cards] == ["team", "team", "team", "spectator", "admin"]
    assert cards[0].url == "https://arena.example.org/t/ccworkshop_gaul"
    assert cards[0].title == "Gaul" and cards[0].color == "#2F6FDE"
    assert cards[2].title == "New Team"  # unknown slug still gets a card
    assert cards[3].url.endswith("/spectator/SPECkeySPECkeySPECkey123")
    assert cards[4].url.startswith("https://arena.example.org/admin/")


def test_render_marks_secrets_and_escapes():
    page = qr_cards.render(qr_cards.build_cards(KEYS, BASE, {}), BASE)
    assert page.count('class="card team"') == 3
    assert page.count('class="card secret"') == 2
    assert page.count("DO NOT SHARE") >= 4
    assert "ccworkshop_rome" in page
    assert "ADMIN&lt;9&gt;" in page and "ADMIN<9>" not in page
    assert page.count('class="qr"') == 5


def test_missing_teams_is_an_error():
    with pytest.raises(ValueError):
        qr_cards.build_cards({"admin": "x" * 24}, BASE, {})


def test_main_writes_private_file_and_refuses_repo(tmp_path):
    keys = tmp_path / "keys.json"
    keys.write_text(json.dumps(KEYS))
    out = tmp_path / "out" / "cards.html"
    assert qr_cards.main(["--keys", str(keys), "--out", str(out), "--base", BASE]) == 0
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    inside = qr_cards.REPO / "web" / "cards-should-not-exist.html"
    assert qr_cards.main(["--keys", str(keys), "--out", str(inside)]) == 1
    assert not inside.exists()
