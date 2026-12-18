"""Every text a participant reads says the same thing, and it matches the code.

Texts: the served rules (web/participant/AGENTS.md at /bot/AGENTS.md), the repo AGENTS.md,
factions/README.md, docs/SPEC.md and the /docs route descriptions. Numbers come from the
policies the server actually enforces, so a changed limit fails here until the docs follow.
"""

from __future__ import annotations

import re
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import arena  # noqa: E402
from arena.validate import MAX_ENTITIES_PER_ORDER, MAX_ORDERS_PER_TICK  # noqa: E402
from runner.bench import BenchPolicy  # noqa: E402
from web.api_docs import ROUTE_DOCS  # noqa: E402
from web.submissions import DEFAULT_POLICY, validate_bot_py  # noqa: E402
from web.team_registry import join_prompt  # noqa: E402

SERVED_RULES = ROOT / "web" / "participant" / "AGENTS.md"
PARTICIPANT_TEXTS = (SERVED_RULES, ROOT / "AGENTS.md", ROOT / "factions" / "README.md", ROOT / "docs" / "SPEC.md")
PYTHON_BLOCK = re.compile(r"```python\n(.*?)```", re.S)
MEBIBYTE = 1024 * 1024


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def submit_route_text() -> str:
    route = ROUTE_DOCS[("POST", "/api/submit")]
    return f"{route.summary} {route.description}"


def test_no_text_still_promises_a_423_lock():
    """Uploads are open at any time; a live round queues them for the next round."""
    for path in PARTICIPANT_TEXTS:
        assert not re.search(r"\b423\b", read(path)), f"{path.name} still mentions 423"
    assert "423" not in submit_route_text()


def test_no_text_says_diplomacy_drops_the_tick():
    for path in PARTICIPANT_TEXTS:
        text = read(path)
        assert "disallowed type" not in text, path.name
        assert "drop that whole" not in text, path.name


def test_upload_limits_match_the_submit_policy():
    file_mb = DEFAULT_POLICY.max_file_bytes // MEBIBYTE
    zip_mb = DEFAULT_POLICY.max_zip_bytes // MEBIBYTE
    rules, route = read(SERVED_RULES), submit_route_text()
    for text in (rules, route):
        assert f"{file_mb} MB for `strategy.py`" in text
        assert f"{zip_mb} MB for a zip" in text
        assert f"{DEFAULT_POLICY.rate_max} uploads" in text or f"{DEFAULT_POLICY.rate_max} per minute" in text
    assert f"{DEFAULT_POLICY.rate_max} per minute per team" in read(ROOT / "factions" / "README.md")


def test_tick_limits_match_the_validator_and_bench_policy():
    rules = read(SERVED_RULES)
    assert f"**{MAX_ORDERS_PER_TICK} orders**" in rules and f"**{MAX_ENTITIES_PER_ORDER} unit ids**" in rules
    bench = BenchPolicy()
    assert f"**{bench.crash_limit} in a row**" in rules and f"**{bench.bench_s:g} s**" in rules
    repo_rules = read(ROOT / "AGENTS.md")
    assert f"**{MAX_ORDERS_PER_TICK}** orders/tick" in repo_rules and f"**{MAX_ENTITIES_PER_ORDER}** entity ids/order" in repo_rules


def test_no_participant_text_asks_for_a_team_key():
    """No team secrets (Mason, Dec 17): /join, the team page and ?team=<slug> reads need no key."""
    for path in PARTICIPANT_TEXTS:
        text = read(path)
        assert "TEAM_KEY" not in text and "PASTE-YOUR-TEAM-KEY" not in text and "ccworkshop_" not in text, path.name
        assert "-H \"X-Team-Key" not in text, path.name
    assert "/team/<slug>" in read(SERVED_RULES) and "?team=" in read(SERVED_RULES)
    prompt = join_prompt(read(SERVED_RULES), "gaul", "https://arena.example", "Ada")
    assert "Our team is gaul; I am Ada." in prompt and "export ARENA_URL=https://arena.example TEAM=gaul" in prompt
    assert "{{" not in prompt and "key" not in prompt.lower()


def fake_view() -> arena.View:
    return arena.View.from_state(
        {
            "me": {"player": 1, "civ": "gaul", "res": {"food": 300}, "pop": 3, "popLimit": 20, "phase": "village"},
            "t": 10.0,
            "units": [{"id": 11, "kind": "worker", "x": 100, "z": 100, "idle": True}]
            + [{"id": 100 + i, "kind": "spearman", "cls": ["infantry", "melee"], "x": 90, "z": 90} for i in range(25)],
            "buildings": [{"id": 1, "kind": "civic_centre", "x": 100, "z": 100}],
            "visible_enemies": [{"id": 900, "kind": "civic_centre", "x": 300, "z": 300, "owner": 2}],
            "nodes": [{"id": 501, "k": "berry", "x": 110, "z": 100, "amount": 200, "visible": True}],
        }
    )


def test_the_served_example_bot_passes_upload_and_returns_legal_orders():
    blocks = [block for block in PYTHON_BLOCK.findall(read(SERVED_RULES)) if "def act(" in block and "..." not in block]
    assert blocks, "the served rules lost their complete example bot"
    source = blocks[-1]
    assert validate_bot_py(source.encode()).ok
    module = types.ModuleType("served_example")
    exec(compile(source, "served_example", "exec"), module.__dict__)
    view = fake_view()
    orders = module.act(view)
    assert {order.type for order in orders} >= {"gather", "train", "attack-walk"}
    commands = [order.to_engine(civ=view.me.civ, view=view) for order in orders]
    assert arena.validate_orders(commands, owned_ids=view.owned_ids()) == commands


@pytest.mark.parametrize("path", PARTICIPANT_TEXTS, ids=lambda path: path.name)
def test_order_snippets_are_valid_python(path):
    for block in PYTHON_BLOCK.findall(read(path)):
        compile(block, path.name, "exec")


def test_no_participant_text_promises_the_practice_lane():
    """The workshop format is a tournament of rounds with no practice lane (Mason, Dec 17)."""
    for path in (SERVED_RULES, ROOT / "AGENTS.md", ROOT / "factions" / "README.md"):
        text = read(path).lower()
        assert "scrimmage" not in text and "practice lane" not in text, path.name
    assert "practice" not in submit_route_text().lower()


def test_every_text_says_uploads_play_in_the_next_match_and_get_revealed():
    for path in (SERVED_RULES, ROOT / "AGENTS.md"):
        text = read(path)
        assert "/api/rounds/<n>/bots" in text and "/api/tournament/standings" in text, path.name
    assert "next match" in submit_route_text()
