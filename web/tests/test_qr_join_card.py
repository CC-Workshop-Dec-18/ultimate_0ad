"""tools/qr_cards.py: one JOIN card for the door by default; --per-slot keeps the old nation cards."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

pytest.importorskip("segno")

_PATH = Path(__file__).resolve().parents[2] / "tools" / "qr_cards.py"
_spec = importlib.util.spec_from_file_location("qr_cards_join", _PATH)
qr_cards = importlib.util.module_from_spec(_spec)
sys.modules["qr_cards_join"] = qr_cards
_spec.loader.exec_module(qr_cards)

KEYS = {
    "teams": {"gaul": "ccworkshop_gaul", "rome": "ccworkshop_rome"},
    "spectator": "SPECkeySPECkeySPECkey123",
    "admin": "ADMINkeyADMINkeyADMIN99",
}
BASE = "https://arena.example.org/"


def test_default_is_one_join_card_plus_the_secret_cards():
    cards = qr_cards.build_join_cards(KEYS, BASE, {})
    assert [card.role for card in cards] == ["join", "spectator", "admin"]
    assert cards[0].url == "https://arena.example.org/join" and cards[0].key == ""


def test_per_slot_adds_the_nation_cards_after_the_join_card():
    cards = qr_cards.build_join_cards(KEYS, BASE, {}, per_slot=True)
    assert [card.role for card in cards] == ["join", "team", "team", "spectator", "admin"]


def test_join_card_carries_no_key(tmp_path):
    page = qr_cards.render(qr_cards.build_join_cards(KEYS, BASE, {}), BASE)
    assert page.count('class="card join"') == 1 and "ccworkshop_" not in page
    assert "arena.example.org/join" in page


def test_main_writes_join_cards_and_per_slot_option(tmp_path):
    keys = tmp_path / "keys.json"
    keys.write_text(json.dumps(KEYS))
    out = tmp_path / "cards.html"
    assert qr_cards.main(["--keys", str(keys), "--out", str(out), "--base", BASE]) == 0
    assert 'class="card team"' not in out.read_text()
    assert qr_cards.main(["--keys", str(keys), "--out", str(out), "--base", BASE, "--per-slot"]) == 0
    assert out.read_text().count('class="card team"') == 2
