"""The SDK examples in AGENTS.md must run against the real SDK."""

from __future__ import annotations

import re
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import arena  # noqa: E402

PYTHON_BLOCK = re.compile(r"```python\n(.*?)```", re.DOTALL)


def python_block_defining(markdown_path: Path, function_name: str) -> str:
    """The first ```python block in ``markdown_path`` that defines ``function_name``."""
    for block in PYTHON_BLOCK.findall(markdown_path.read_text(encoding="utf-8")):
        if f"def {function_name}(" in block:
            return block
    raise AssertionError(f"no python block defining {function_name} in {markdown_path}")


def load_example(markdown_path: Path, function_name: str) -> dict:
    """Run that block as a module (dataclasses need it registered) and return its globals."""
    module = types.ModuleType("agents_md_example")
    sys.modules[module.__name__] = module
    source = python_block_defining(markdown_path, function_name)
    exec(compile(source, str(markdown_path), "exec"), module.__dict__)
    return module.__dict__


def fake_state(memory: dict, nodes: list[dict]) -> dict:
    return {
        "me": {"player": 1, "civ": "rome", "res": {}, "pop": 3, "popLimit": 20, "phase": "village"},
        "t": 12.0,
        "units": [
            {"id": 11, "kind": "worker", "x": 100, "z": 100, "idle": True},
            {"id": 12, "kind": "worker", "x": 101, "z": 100, "idle": True},
            {"id": 13, "kind": "worker", "x": 102, "z": 100, "idle": False},
        ],
        "buildings": [{"id": 1, "kind": "civic_centre", "x": 100, "z": 100}],
        "nodes": nodes,
        "memory": memory,
    }


TREES = [
    {"id": 501, "k": "tree", "x": 110, "z": 100, "amount": 200, "seen_t": 10.0, "visible": True},
    {"id": 502, "k": "tree", "x": 150, "z": 100, "amount": 900, "seen_t": 10.0, "visible": True},
    {"id": 503, "k": "tree", "x": 400, "z": 400, "amount": 5000, "seen_t": 10.0, "visible": False},
]


def test_agents_md_wood_example_runs_and_sticks_to_its_node():
    example = load_example(ROOT / "AGENTS.md", "pick_wood")
    memory: dict = {}

    first = example["act"](arena.View.from_state(fake_state(memory, TREES)))
    assert len(first) == 1 and isinstance(first[0], arena.Order)
    assert first[0].type == "gather"
    assert first[0].entities == (11, 12)
    assert first[0].target == 502  # richest within 120 of the capital
    assert memory["wood_node"] == 502

    richer_nearby = TREES + [
        {"id": 504, "k": "tree", "x": 105, "z": 100, "amount": 3000, "seen_t": 12.0, "visible": True}
    ]
    second = example["act"](arena.View.from_state(fake_state(memory, richer_nearby)))
    assert second[0].target == 502  # the plan keeps a node while it is still live

    depleted = [dict(TREES[1], amount=0)] + [TREES[0]]
    third = example["act"](arena.View.from_state(fake_state(memory, depleted)))
    assert third[0].target == 501
    assert memory["wood_node"] == 501


def test_agents_md_example_validates_as_legal_orders():
    example = load_example(ROOT / "AGENTS.md", "pick_wood")
    view = arena.View.from_state(fake_state({}, TREES))
    engine_orders = [order.to_engine(civ=view.me.civ, view=view) for order in example["act"](view)]
    assert arena.validate_orders(engine_orders, owned_ids=view.owned_ids()) == engine_orders
