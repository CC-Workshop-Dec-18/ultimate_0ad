#!/usr/bin/env python3
"""Minimal bot contract smoke. No 0 A.D.

WS3 owns tests/test_contract.py (imports, 200 snapshots, budget, ownership).
This harness is the WS8 fallback so `check` can reject a bad bot and accept
a good one before that file exists. When test_contract.py or `make test` is
present, run-check.sh prefers those.

Usage:
  python3 ops/repos/contract_smoke.py --bot path/to/dir
  python3 ops/repos/contract_smoke.py --self-test
"""

from __future__ import annotations

import argparse
import importlib.util
import sys
import time
import traceback
from pathlib import Path
from dataclasses import dataclass
from types import SimpleNamespace

@dataclass(frozen=True)
class SmokePolicy:
    """Contract limits (SPEC section 4): budget per act(), orders per tick, entity ids per order."""

    budget_s: float = 0.150
    max_orders: int = 50
    max_entity_ids: int = 200
    allowed_commands: frozenset[str] = frozenset(
        {
            "walk",
            "attack-walk",
            "attack",
            "gather",
            "train",
            "construct",
            "stance",
            "formation",
            "diplomacy",
            "tribute",
            "stop",
            "garrison",
            "ungarrison",
        }
    )


class FakeView:
    """Stub of arena.View so a bot can call the SDK-shaped surface without 0 A.D."""

    def __init__(self) -> None:
        self.me = SimpleNamespace(
            id=1,
            civ="rome",
            resources={"food": 200, "wood": 200, "stone": 0, "metal": 0},
            pop=8,
            pop_limit=20,
            phase="village",
        )
        self.t = 0.0
        self.diplomacy = {}
        self.stats = {}
        self.memory = {}
        self._units = [
            SimpleNamespace(
                id=1001,
                kind="spearman",
                cls=["infantry", "melee"],
                x=100.0,
                z=100.0,
                hp=1.0,
                owner=1,
            )
        ]
        self._buildings = [
            SimpleNamespace(
                id=301,
                kind="civic_centre",
                cls=["civic"],
                x=90.0,
                z=90.0,
                hp=1.0,
                owner=1,
            )
        ]

    def units(self, cls=None):
        if cls is None:
            return list(self._units)
        return [u for u in self._units if cls in getattr(u, "cls", [])]

    def buildings(self, cls=None):
        if cls is None:
            return list(self._buildings)
        return [b for b in self._buildings if cls in getattr(b, "cls", [])]

    def capital(self):
        civic = self.buildings("civic")
        return civic[0] if civic else None

    def idle_workers(self):
        return []

    def enemies(self, cls=None):
        return []

    def resources_near(self, kind, point, radius):
        return []

    def log(self, message):
        return None


def find_bot_file(bot_dir: Path) -> Path:
    for name in ("strategy.py", "general.py"):
        path = bot_dir / name
        if path.is_file():
            return path
    raise SystemExit(f"no strategy.py or general.py in {bot_dir}")


def load_act(bot_dir: Path):
    bot_file = find_bot_file(bot_dir)
    spec = importlib.util.spec_from_file_location("arena_bot_strategy", bot_file)
    if spec is None or spec.loader is None:
        raise SystemExit(f"cannot load {bot_file}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    act = getattr(module, "act", None)
    if not callable(act):
        raise SystemExit(f"{bot_file} has no callable act(view)")
    return act


def order_type(order) -> str | None:
    if order is None:
        return None
    for field_name in ("type", "command", "kind"):
        value = order.get(field_name) if isinstance(order, dict) else getattr(order, field_name, None)
        if isinstance(value, str):
            return value
    return None


def entity_ids_of(order) -> list:
    if isinstance(order, dict):
        raw = order.get("units") or order.get("entities") or order.get("ids") or []
    else:
        raw = (
            getattr(order, "units", None)
            or getattr(order, "entities", None)
            or getattr(order, "ids", None)
            or []
        )
    if raw is None:
        return []
    if isinstance(raw, (str, bytes)):
        return [raw]
    try:
        return list(raw)
    except TypeError:
        return [raw]


def find_contract_violation(
    orders,
    own_entity_ids: set,
    elapsed_s: float,
    policy: SmokePolicy = SmokePolicy(),
) -> str | None:
    """The first rule act()'s result breaks, as a message; None when it passes."""
    if elapsed_s > policy.budget_s:
        return f"act() over budget: {elapsed_s:.3f}s > {policy.budget_s:.3f}s"
    if orders is None:
        orders = []
    if not isinstance(orders, list):
        return f"act() must return a list, got {type(orders).__name__}"
    if len(orders) > policy.max_orders:
        return f"too many orders: {len(orders)} > {policy.max_orders}"
    for index, order in enumerate(orders):
        command = order_type(order)
        if command is None:
            return f"order {index} has no type/command"
        if command not in policy.allowed_commands:
            return f"order {index} type {command!r} is not allowed"
        entity_ids = entity_ids_of(order)
        if len(entity_ids) > policy.max_entity_ids:
            return f"order {index} has too many entity ids"
        for entity_id in entity_ids:
            if entity_id not in own_entity_ids:
                return f"order {index} references entity {entity_id} not owned by this bot"
    return None


def check_bot(bot_dir: Path, policy: SmokePolicy = SmokePolicy()) -> None:
    """Edge: load the bot, time one act() on a FakeView, exit with the first violation."""
    act = load_act(bot_dir)
    view = FakeView()
    started_s = time.perf_counter()
    try:
        orders = act(view)
    except Exception as error:
        raise SystemExit(f"act() raised: {error}\n{traceback.format_exc()}") from error
    elapsed_s = time.perf_counter() - started_s
    own_entity_ids = {unit.id for unit in view.units()} | {building.id for building in view.buildings()}
    violation = find_contract_violation(orders, own_entity_ids, elapsed_s, policy)
    if violation is not None:
        raise SystemExit(violation)


def run_self_test() -> int:
    testdata_dir = Path(__file__).resolve().parent / "testdata"
    good_bot_dir = testdata_dir / "good"
    bad_bot_dir = testdata_dir / "bad"
    try:
        check_bot(good_bot_dir)
    except SystemExit as error:
        print(f"FAIL: good bot was rejected: {error}", file=sys.stderr)
        return 1
    print("ok: good bot accepted")
    try:
        check_bot(bad_bot_dir)
    except SystemExit as error:
        print(f"ok: bad bot rejected ({error})")
        return 0
    print("FAIL: bad bot was accepted", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--bot", type=Path, help="directory containing strategy.py or general.py"
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="accept testdata/good and reject testdata/bad",
    )
    args = parser.parse_args(argv)
    if args.self_test:
        return run_self_test()
    if args.bot is None:
        parser.error("pass --bot DIR or --self-test")
    try:
        check_bot(args.bot.resolve())
    except SystemExit as error:
        if error.code in (0, None):
            return 0
        print(error, file=sys.stderr)
        return 1
    print(f"ok: {args.bot}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
