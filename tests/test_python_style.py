"""Mason's rule: frozen dataclasses as the contract, pure functions for updates."""

from __future__ import annotations

import ast
from pathlib import Path

from arena.models import FeedItem, TeamState, parsed_team_state, with_feed_item
from arena.view import logged_lines
from tests.test_models import SPEC_STATE

CONTRACT_FILES = [
    Path("arena/models.py"),
    Path("arena/view.py"),
    Path("arena/orders.py"),
]


def test_arena_models_do_not_import_pydantic() -> None:
    text = Path("arena/models.py").read_text(encoding="utf-8")
    tree = ast.parse(text)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(alias.name.split(".")[0] != "pydantic" for alias in node.names)
        if isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] != "pydantic"


def test_contract_dataclasses_are_frozen() -> None:
    for path in CONTRACT_FILES:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            frozen = False
            is_dataclass = False
            for dec in node.decorator_list:
                call = dec if isinstance(dec, ast.Call) else None
                name = None
                if isinstance(dec, ast.Name):
                    name = dec.id
                elif call and isinstance(call.func, ast.Name):
                    name = call.func.id
                if name == "dataclass":
                    is_dataclass = True
                    if call:
                        for kw in call.keywords:
                            if kw.arg == "frozen" and isinstance(kw.value, ast.Constant):
                                frozen = bool(kw.value.value)
            if is_dataclass:
                assert frozen, f"{path}:{node.name} must be @dataclass(frozen=True)"


def test_with_feed_item_does_not_mutate_previous() -> None:
    previous = parsed_team_state(SPEC_STATE)
    item = FeedItem(t=700, kind="bot", text="hello")
    nxt = with_feed_item(previous, item)
    assert previous.feed[-1].text != "hello" or len(previous.feed) == len(SPEC_STATE["feed"])
    assert nxt.feed[-1] == item
    assert len(nxt.feed) == len(previous.feed) + 1
    assert previous is not nxt
    assert isinstance(previous, TeamState) and isinstance(nxt, TeamState)


def test_logged_lines_does_not_mutate_previous() -> None:
    previous = ("keep",)
    nxt = logged_lines(previous, "new")
    assert previous == ("keep",)
    assert nxt == ("keep", "new")
