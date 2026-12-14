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
from types import SimpleNamespace

ALLOWED_COMMANDS = frozenset(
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
BUDGET_S = 0.150
MAX_ORDERS = 50
MAX_ENTITY_IDS = 200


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

    def log(self, msg):
        return None


def _bot_file(bot_dir: Path) -> Path:
    for name in ("strategy.py", "general.py"):
        path = bot_dir / name
        if path.is_file():
            return path
    raise SystemExit(f"no strategy.py or general.py in {bot_dir}")


def _load_act(bot_dir: Path):
    general = _bot_file(bot_dir)
    spec = importlib.util.spec_from_file_location("arena_bot_general", general)
    if spec is None or spec.loader is None:
        raise SystemExit(f"cannot load {general}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    act = getattr(mod, "act", None)
    if not callable(act):
        raise SystemExit(f"{general} has no callable act(view)")
    return act


def _order_type(order) -> str | None:
    if order is None:
        return None
    if isinstance(order, dict):
        for key in ("type", "command", "kind"):
            val = order.get(key)
            if isinstance(val, str):
                return val
        return None
    for key in ("type", "command", "kind"):
        val = getattr(order, key, None)
        if isinstance(val, str):
            return val
    return None


def _entity_ids(order) -> list:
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


def check_bot(bot_dir: Path) -> None:
    act = _load_act(bot_dir)
    view = FakeView()
    t0 = time.perf_counter()
    try:
        orders = act(view)
    except Exception as exc:
        raise SystemExit(f"act() raised: {exc}\n{traceback.format_exc()}") from exc
    elapsed = time.perf_counter() - t0
    if elapsed > BUDGET_S:
        raise SystemExit(f"act() over budget: {elapsed:.3f}s > {BUDGET_S:.3f}s")
    if orders is None:
        orders = []
    if not isinstance(orders, list):
        raise SystemExit(f"act() must return a list, got {type(orders).__name__}")
    if len(orders) > MAX_ORDERS:
        raise SystemExit(f"too many orders: {len(orders)} > {MAX_ORDERS}")
    own_ids = {u.id for u in view.units()} | {b.id for b in view.buildings()}
    for i, order in enumerate(orders):
        kind = _order_type(order)
        if kind is None:
            raise SystemExit(f"order {i} has no type/command")
        if kind not in ALLOWED_COMMANDS:
            raise SystemExit(f"order {i} type {kind!r} is not allowed")
        ids = _entity_ids(order)
        if len(ids) > MAX_ENTITY_IDS:
            raise SystemExit(f"order {i} has too many entity ids")
        for eid in ids:
            if eid not in own_ids:
                raise SystemExit(f"order {i} references entity {eid} not owned by this bot")


def _self_test() -> int:
    here = Path(__file__).resolve().parent / "testdata"
    good = here / "good"
    bad = here / "bad"
    try:
        check_bot(good)
    except SystemExit as exc:
        print(f"FAIL: good bot was rejected: {exc}", file=sys.stderr)
        return 1
    print("ok: good bot accepted")
    try:
        check_bot(bad)
    except SystemExit as exc:
        print(f"ok: bad bot rejected ({exc})")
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
        return _self_test()
    if args.bot is None:
        parser.error("pass --bot DIR or --self-test")
    try:
        check_bot(args.bot.resolve())
    except SystemExit as exc:
        if exc.code in (0, None):
            return 0
        print(exc, file=sys.stderr)
        return 1
    print(f"ok: {args.bot}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
