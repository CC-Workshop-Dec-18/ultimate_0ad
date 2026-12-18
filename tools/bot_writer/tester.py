"""Offline bot tester: run strategy.py on recorded game states and check every order. No network.

    python3 tester.py              # tests ./strategy.py (or an old ./general.py)
    python3 tester.py other.py

It plays the recorded states in states/ (real fogged team views from a headless match: Rome,
Gaul and Athens at 5, 10 and 15 game minutes) one after another, carrying view.memory, and also
two harder cases made from them: the army wiped out, and the civic centre gone. It checks what the
upload check and the runner check: the file passes the upload rules (imports, act(view)), act()
never raises, answers within 150 ms, returns at most 50 orders of at most 200 of your own entity
ids, every train kind exists for that civ, every gather target is a node the team has explored,
and the memory stays JSON. First it checks the SDK's game data (arena.cost, arena.can_afford,
arena.soldier_kind on arena/game_stats.json and arena/catalog.json) for each recorded civ. Exit 0 and "PASS sha256 <hash of the file>" when all is well, else 1 and one line per problem.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import math
import os
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
if not (HERE / "arena").is_dir() and (HERE.parents[1] / "arena").is_dir():
    sys.path.insert(1, str(HERE.parents[1]))  # run from the repo (tools/bot_writer/): its arena, not an installed one

import arena  # noqa: E402
from arena import View  # noqa: E402
from arena.catalog import resolve_unit  # noqa: E402

BUDGET_MS = 150.0
MAX_ORDERS = 50
MAX_IDS = 200
UNIT_ORDER_TYPES = {"attack-walk", "walk", "gather", "stance", "formation", "stop", "garrison", "ungarrison", "retreat", "construct", "repair", "attack", "train"}
MILITARY_WORDS = ("infantry", "cavalry", "champion", "hero", "siege", "elephant")


def load_states(folder: Path) -> list[dict[str, Any]]:
    return [json.loads(path.read_text()) for path in sorted(folder.glob("*.json"))]


def is_military(unit: dict[str, Any]) -> bool:
    text = " ".join([str(unit.get("kind") or ""), *[str(c) for c in unit.get("cls") or ()]]).lower()
    return any(word in text for word in MILITARY_WORDS)


def army_wiped(state: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(state)
    out["units"] = [u for u in out.get("units") or [] if not is_military(u)]
    return out


def capital_lost(state: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(state)
    out["buildings"] = [b for b in out.get("buildings") or [] if "civic" not in json.dumps(b).lower() and "centre" not in json.dumps(b).lower()]
    return out


def cases(states: list[dict[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
    """Each recorded state as it is, then the hard cases from the latest one of each civ."""
    out = [(f"t={s['t']:.0f}s {s['me'].get('team')}", s) for s in states]
    latest: dict[str, dict[str, Any]] = {}
    for state in states:
        latest[str(state["me"].get("team"))] = state
    for team, state in latest.items():
        out.append((f"t={state['t']:.0f}s {team}, army wiped", army_wiped(state)))
        out.append((f"t={state['t']:.0f}s {team}, civic centre lost", capital_lost(state)))
    return out


def load_bot(path: Path) -> Any:
    spec = importlib.util.spec_from_file_location("strategy", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def upload_problems(path: Path) -> list[str]:
    """The site's own upload rules (upload_check.py is a copy of the server's check)."""
    try:
        import upload_check
    except ImportError:
        return []
    verdict = upload_check.validate_bot_py(path.read_bytes())
    return list(verdict.errors)


def resolves(resolve: Any, civ: str, kind: str | None) -> bool:
    try:
        return bool(resolve(civ, kind or ""))
    except (KeyError, ValueError):
        return False


def order_problems(order: Any, state: dict[str, Any], view: View) -> list[str]:
    """What the runner would reject in one order."""
    if not isinstance(order, arena.Order):
        return [f"not an arena.Order: {type(order).__name__} (use the arena.orders helpers)"]
    problems = []
    own = {int(e["id"]) for e in (state.get("units") or []) + (state.get("buildings") or [])}
    entities = list(order.entities or ())
    if len(entities) > MAX_IDS:
        problems.append(f"{order.type}: {len(entities)} entity ids (at most {MAX_IDS} per order; split into groups)")
    if order.type in UNIT_ORDER_TYPES:
        foreign = [i for i in entities if int(i) not in own]
        if foreign:
            problems.append(f"{order.type}: ids that are not your own units: {foreign[:5]}")
    if order.type == "construct" and order.template is None and not resolves(arena.resolve_structure, view.me.civ, order.structure_kind):
        problems.append(f"construct: unknown structure kind {order.structure_kind!r} for civ {view.me.civ}")
    if order.type == "train":
        if order.template is None and not resolves(resolve_unit, view.me.civ, order.unit_kind):
            problems.append(f"train: unknown unit kind {order.unit_kind!r} for civ {view.me.civ} (see arena/catalog.json)")
    if order.type == "gather" and order.target is not None:
        known = {int(n["id"]) for n in state.get("nodes") or []}
        if int(order.target) not in known | own:
            problems.append(f"gather: target {order.target} is not a node your team has explored")
    try:
        order.to_engine(civ=view.me.civ, view=view)
    except Exception as exc:  # noqa: BLE001
        problems.append(f"{order.type}: cannot be sent to the engine: {exc}")
    return problems


def with_starts(state: dict[str, Any], map_size_m: float = 1024.0) -> dict[str, Any]:
    """The state with `starts` (every player's start), as the runner sends it, when the recording has none.

    Ours is our first civic centre; the others sit around the map centre at the same distance, spaced
    evenly, as on the symmetric workshop maps. So a bot that marches on view.enemy_starts() is tested.
    """
    if state.get("starts"):
        return state
    me = state.get("me") or {}
    own = int(me.get("player") or me.get("id") or 0)
    centres = [b for b in state.get("buildings") or [] if "civic" in str(b.get("kind")) or "civil" in str(b.get("kind"))]
    if not own or not centres:
        return state
    home_x, home_z = float(centres[0]["x"]), float(centres[0]["z"])
    middle = map_size_m / 2
    radius = math.hypot(home_x - middle, home_z - middle)
    angle = math.atan2(home_z - middle, home_x - middle)
    players = sorted({own, *(int(player) for player in state.get("diplomacy") or {})})
    step = 2 * math.pi / len(players)
    turn = {player: (index - players.index(own)) * step for index, player in enumerate(players)}
    starts = {str(player): {"x": round(middle + radius * math.cos(angle + turn[player]), 1),
                            "z": round(middle + radius * math.sin(angle + turn[player]), 1)} for player in players}
    starts[str(own)] = {"x": home_x, "z": home_z}
    return {**state, "starts": starts}


def game_data_problems(view: View) -> list[str]:
    """The SDK's game data (arena/game_stats.json, arena/catalog.json) works for this civ: the helpers a
    bot should use instead of its own constants."""
    civ = view.me.civ
    problems = []
    try:
        soldier = arena.soldier_kind(civ)
        if not resolves(resolve_unit, civ, soldier) or not resolves(resolve_unit, civ, arena.WORKER_KIND):
            problems.append(f"game data: {civ} cannot train {soldier!r} or {arena.WORKER_KIND!r}")
        for kind in (arena.WORKER_KIND, soldier, *arena.BUILDING_KINDS):
            if not arena.cost(kind, civ):
                problems.append(f"game data: no cost for {kind!r} ({civ})")
        arena.can_afford(view, "barracks")
        if arena.house_room(civ) <= 0:
            problems.append(f"game data: no house room for {civ}")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"game data: {type(exc).__name__}: {exc} (arena/game_stats.json or arena/catalog.json missing?)")
    return problems


def run(bot_path: Path, states_dir: Path) -> list[str]:
    problems = [f"upload check: {p}" for p in upload_problems(bot_path)]
    if problems:
        return problems
    for civ_view in {View.from_state(state).me.civ: View.from_state(state) for state in load_states(states_dir)}.values():
        problems += game_data_problems(civ_view)
    if problems:
        return problems
    try:
        bot = load_bot(bot_path)
    except Exception as exc:  # noqa: BLE001
        return [f"import failed: {type(exc).__name__}: {exc}"]
    if not callable(getattr(bot, "act", None)):
        return ["no act(view) function"]
    memory: dict[str, Any] = {}
    for name, state in cases(load_states(states_dir)):
        view = View.from_state({**with_starts(state), "memory": memory})
        started = time.perf_counter()
        try:
            orders = bot.act(view)
        except Exception as exc:  # noqa: BLE001
            problems.append(f"[{name}] act() raised {type(exc).__name__}: {exc}")
            continue
        elapsed_ms = (time.perf_counter() - started) * 1000
        if elapsed_ms > BUDGET_MS:
            problems.append(f"[{name}] act() took {elapsed_ms:.0f} ms (budget {BUDGET_MS:.0f} ms per tick)")
        if not isinstance(orders, list):
            problems.append(f"[{name}] act() returned {type(orders).__name__}, not a list of orders")
            continue
        if len(orders) > MAX_ORDERS:
            problems.append(f"[{name}] {len(orders)} orders (at most {MAX_ORDERS} per tick)")
        for order in orders:
            problems += [f"[{name}] {p}" for p in order_problems(order, state, view)]
        try:
            memory = json.loads(json.dumps(view.memory))
        except (TypeError, ValueError) as exc:
            problems.append(f"[{name}] view.memory is not JSON: {exc}")
            memory = {}
        print(f"  {name}: {len(orders)} orders in {elapsed_ms:.1f} ms" + (f", log: {view._logs[-1][:80]}" if view._logs else ""))
    return problems


SECRET_PREFIXES = ("CLAUDE", "ANTHROPIC", "ARENA_", "GH_", "GITHUB")


def main(argv: list[str]) -> int:
    # The bot under test never sees the session's token or other secrets.
    if any(name.startswith(SECRET_PREFIXES) for name in os.environ):
        clean = {k: v for k, v in os.environ.items() if not k.startswith(SECRET_PREFIXES)}
        os.execve(sys.executable, [sys.executable, "-I", str(Path(__file__).resolve()), *argv[1:]], clean)
    default = next((name for name in ("strategy.py", "general.py") if Path(name).is_file()), "strategy.py")
    bot_path = Path(argv[1] if len(argv) > 1 else default).resolve()
    if not bot_path.is_file():
        print(f"FAIL: {bot_path.name} not found")
        return 1
    problems = run(bot_path, HERE / "states")
    if problems:
        print("FAIL")
        for problem in problems[:40]:
            print(" -", problem)
        return 1
    print(f"PASS sha256 {hashlib.sha256(bot_path.read_bytes()).hexdigest()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
