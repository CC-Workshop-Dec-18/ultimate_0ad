"""WS3 contract tests: SDK, sandbox protocol, starter bots, hostile-bot fuzz.

Run from the repo root:

    PYTHONPATH=. python3 -m pytest tests/test_contract.py
"""

from __future__ import annotations

import importlib.util
import io
import random
import struct
import sys
import time
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from arena import Order, View, orders, validate_orders  # noqa: E402
from arena.catalog import CIVS, load_catalog, resolve_structure, resolve_unit  # noqa: E402
from arena.protocol import (  # noqa: E402
    MAX_MESSAGE_BYTES,
    ProtocolError,
    encode_message,
    read_message,
    write_message,
)
from arena.validate import InvalidOrders  # noqa: E402
from runner.sandbox import BotSandbox, bwrap_available
from runner.sandbox.launcher import SandboxLaunchError  # noqa: E402
from runner.sandbox.health import (  # noqa: E402
    SandboxHealth,
    SandboxSettings,
    after_crash,
    after_success,
    after_timeout,
    is_benched,
)

STARTERS = ("starter_economy", "starter_rush", "starter_turtle")


def sample_state(**overrides):
    state = {
        "match": "A",
        "t": 12.4,
        "step": 62,
        "me": {
            "player": 1,
            "team": "rome",
            "civ": "rome",
            "res": {"food": 220, "wood": 540, "stone": 150, "metal": 100},
            "pop": 8,
            "popLimit": 50,
            "phase": "village",
        },
        "diplomacy": {"2": "enemy", "3": "ally"},
        "units": [
            {"id": 11, "kind": "worker", "cls": ["worker"], "x": 100, "z": 100, "hp": 1.0, "idle": True},
            {"id": 12, "kind": "worker", "cls": ["worker"], "x": 102, "z": 100, "hp": 1.0, "idle": True},
            {"id": 13, "kind": "worker", "cls": ["worker"], "x": 104, "z": 100, "hp": 1.0, "idle": True},
            {"id": 14, "kind": "worker", "cls": ["worker"], "x": 106, "z": 100, "hp": 1.0, "idle": True},
            {"id": 15, "kind": "worker", "cls": ["worker"], "x": 108, "z": 100, "hp": 1.0, "idle": True},
            {"id": 21, "kind": "spearman", "cls": ["infantry", "melee"], "x": 110, "z": 110, "hp": 1.0},
        ],
        "buildings": [
            {
                "id": 301,
                "kind": "civic_centre",
                "cls": ["civic", "civic_centre"],
                "x": 100,
                "z": 100,
                "hp": 1.0,
            }
        ],
        "visible_enemies": [
            {
                "id": 5120,
                "owner": 2,
                "kind": "cavalry_spearman",
                "cls": ["cavalry", "melee"],
                "x": 380,
                "z": 410,
                "fogged": False,
            }
        ],
        "stats": {"enemyUnitsKilled": 0, "unitsLost": 0, "percentMapControlled": 4},
        "map_resources": [
            {"id": 900, "kind": "wood", "cls": ["wood", "tree"], "x": 120, "z": 110},
            {"id": 901, "kind": "food", "cls": ["food", "berry"], "x": 80, "z": 90},
            {"id": 902, "kind": "stone", "cls": ["stone", "mine"], "x": 70, "z": 70},
        ],
        "memory": {},
    }
    state.update(overrides)
    return state


def load_act(slug: str):
    path = ROOT / "factions" / slug / "strategy.py"
    spec = importlib.util.spec_from_file_location(f"{slug}_strategy", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.act


def write_bot(folder: Path, source: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "strategy.py"
    path.write_text(source.strip() + "\n", encoding="utf-8")
    return folder


def finalize(raw, view: View):
    out = []
    for item in raw or []:
        if isinstance(item, Order):
            out.append(item.to_engine(civ=view.me.civ, view=view))
        else:
            out.append(item)
    return out


# --- SDK -----------------------------------------------------------------


def test_view_team_state_contract():
    view = View.from_state(sample_state())
    assert view.me.id == 1
    assert view.me.civ == "rome"
    assert view.me.resources["food"] == 220
    assert view.me.pop_limit == 50
    assert view.t == 12.4
    assert view.diplomacy[2] == "enemy"
    assert view.capital() is not None
    assert view.capital().id == 301
    assert len(view.idle_workers()) == 5
    assert len(view.units("infantry")) == 1
    assert len(view.buildings("civic")) == 1
    assert view.enemies()[0].id == 5120
    assert not view.enemies()[0].fogged
    trees = view.resources_near("wood", view.capital(), 80)
    assert trees and trees[0].id == 900
    view.log("hello")
    view.log("x" * 500)
    assert len(view._logs) == 2
    assert len(view._logs[1]) <= 200
    view.memory["seen"] = 1
    assert view.memory["seen"] == 1


def test_sdk_dataclasses_are_frozen():
    view = View.from_state(sample_state())
    with pytest.raises(FrozenInstanceError):
        view.t = 0
    with pytest.raises(FrozenInstanceError):
        view.me.pop = 0
    order = orders.walk(view.idle_workers(), 1, 2)
    with pytest.raises(FrozenInstanceError):
        order.x = 9


def test_sandbox_health_is_pure():
    settings = SandboxSettings(
        faction_dir=ROOT,
        player_id=1,
        budget_ms=150,
        crash_limit=3,
        bench_seconds=30.0,
        use_bwrap=False,
        memory_bytes=1,
        max_message_bytes=1024,
        startup_timeout_s=1.0,
        python="python3",
        timeout_respawn_after=1,
    )
    start = SandboxHealth()
    once = after_crash(start, settings, now=10.0)
    twice = after_crash(once, settings, now=10.0)
    benched = after_crash(twice, settings, now=10.0)
    assert start.consecutive_crashes == 0
    assert once.consecutive_crashes == 1
    assert twice.consecutive_crashes == 2
    assert is_benched(benched, 10.0)
    assert not is_benched(benched, 41.0)
    ok = after_success(once)
    assert ok.consecutive_crashes == 0
    timed, as_crash = after_timeout(start, settings, now=1.0)
    assert as_crash
    assert timed.consecutive_timeouts == 1


def test_sdk_has_no_evaluate():
    import arena

    assert "evaluate" not in arena.__all__
    assert not hasattr(arena, "evaluate")
    assert not hasattr(orders, "evaluate")
    view = View.from_state(sample_state())
    with pytest.raises(InvalidOrders):
        validate_orders(
            [{"type": "evaluate", "entities": [11], "code": "1"}],
            owned_ids=view.owned_ids(),
        )


def test_catalog_r28_resolves_kinds_to_real_templates():
    catalog = load_catalog()
    assert catalog["source"].startswith("R28")
    assert "germ" in catalog["civs"]
    assert len(catalog["civs"]) == 15
    for civ in CIVS:
        worker = resolve_unit(civ, "worker")
        assert worker.startswith(f"units/{civ}/support_")
        spear = resolve_unit(civ, "spearman")
        assert "infantry_" in spear and spear.startswith(f"units/{civ}/")
        cc = resolve_structure(civ, "civic_centre")
        assert cc == f"structures/{civ}/civil_centre"
    # Gaul has no spear cavalry in 0.28.0; the catalog must not invent one.
    assert resolve_unit("gaul", "cavalry") == "units/gaul/cavalry_javelineer_b"


def test_orders_map_to_allowlisted_engine_commands():
    view = View.from_state(sample_state())
    workers = view.idle_workers()
    army = view.units("infantry")
    capital = view.capital()
    tree = view.resources_near("wood", capital, 80)[0]
    built = [
        orders.attack_move(army, 1, 2),
        orders.walk(workers, 3, 4),
        orders.gather(workers, tree),
        orders.train(capital, "spearman", 2),
        orders.build(workers, "house", 5, 6, angle=1.5),
        orders.stance(army, "defensive"),
        orders.formation(army, "box"),
        orders.retreat(army),
        orders.diplomacy(2, "ally"),
        orders.tribute(3, {"food": 100}),
        orders.stop(army),
        orders.garrison(army, capital),
        orders.ungarrison(capital),
    ]
    engine = [o.to_engine(civ=view.me.civ, view=view) for o in built]
    types = [c["type"] for c in engine]
    assert "attack-walk" in types
    assert "construct" in types
    assert "walk" in types  # retreat expands to walk
    assert "evaluate" not in types
    spear = next(c for c in engine if c["type"] == "train")
    assert spear["template"] == "units/rome/infantry_spearman_b"
    assert spear["count"] == 2
    validate_orders(engine, owned_ids=view.owned_ids(), visible_enemy_ids=view.visible_enemy_ids())


def test_build_tells_the_builders_to_construct_and_the_runner_keeps_it():
    """The engine only starts building a new foundation when the command asks for
    `autorepair`; without it every house stays an unbuilt foundation."""
    from runner.orders import validate_orders as runner_validate

    view = View.from_state(sample_state())
    workers = view.idle_workers()
    command = orders.build(workers, "house", 5, 6).to_engine(civ=view.me.civ, view=view)
    assert command["autorepair"] is True
    assert command["autocontinue"] is True
    accepted, drops = runner_validate([command], owned_ids=view.owned_ids())
    assert not drops
    assert accepted[0]["autorepair"] is True and accepted[0]["autocontinue"] is True


def test_validate_rejects_cheats_and_foreign_units():
    owned = {1, 2}
    with pytest.raises(InvalidOrders):
        validate_orders([{"type": "evaluate", "entities": [1]}], owned_ids=owned)
    with pytest.raises(InvalidOrders):
        validate_orders(
            [{"type": "walk", "entities": [99], "x": 0, "z": 0}],
            owned_ids=owned,
        )
    with pytest.raises(InvalidOrders):
        validate_orders(
            [{"type": "attack", "entities": [1], "target": 5}],
            owned_ids=owned,
            visible_enemy_ids=set(),
        )
    with pytest.raises(InvalidOrders):
        validate_orders(
            [{"type": "walk", "entities": [1], "x": 0, "z": 0}] * 51,
            owned_ids=owned,
        )
    with pytest.raises(InvalidOrders):
        validate_orders(
            [{"type": "walk", "entities": list(range(201)), "x": 0, "z": 0}],
            owned_ids=set(range(201)),
        )


# --- Starter bots + economy harness --------------------------------------


class ToyWorld:
    """Minimal gather/train sim so economy can beat do-nothing without fakegame."""

    gather_rate = 4
    train_delay = 4

    def __init__(self) -> None:
        self.t = 0.0
        self.tick_i = 0
        self.food = 200.0
        self.wood = 200.0
        self.stone = 0.0
        self.metal = 0.0
        self.pop_limit = 25
        self.civ = "rome"
        self.workers = [{"id": i, "x": 100.0, "z": 100.0} for i in range(11, 16)]
        self.soldiers: list[dict] = []
        self.gathering: dict[int, str] = {}
        self.queue: list[tuple[int, str]] = []
        self.next_id = 500

    @property
    def pop(self) -> int:
        return len(self.workers) + len(self.soldiers) + len(self.queue)

    def state(self) -> dict:
        units = []
        for w in self.workers:
            units.append(
                {
                    "id": w["id"],
                    "kind": "worker",
                    "cls": ["worker"],
                    "x": w["x"],
                    "z": w["z"],
                    "hp": 1.0,
                    "idle": w["id"] not in self.gathering,
                }
            )
        for s in self.soldiers:
            units.append(
                {
                    "id": s["id"],
                    "kind": "spearman",
                    "cls": ["infantry", "melee"],
                    "x": s["x"],
                    "z": s["z"],
                    "hp": 1.0,
                }
            )
        return {
            "t": self.t,
            "me": {
                "player": 1,
                "civ": self.civ,
                "res": {
                    "food": self.food,
                    "wood": self.wood,
                    "stone": self.stone,
                    "metal": self.metal,
                },
                "pop": self.pop,
                "popLimit": self.pop_limit,
                "phase": "village",
            },
            "units": units,
            "buildings": [
                {
                    "id": 301,
                    "kind": "civic_centre",
                    "cls": ["civic", "civic_centre"],
                    "x": 100,
                    "z": 100,
                    "hp": 1.0,
                }
            ],
            "visible_enemies": [],
            "map_resources": [
                {"id": 900, "kind": "wood", "cls": ["wood", "tree"], "x": 120, "z": 110},
                {"id": 901, "kind": "food", "cls": ["food", "berry"], "x": 80, "z": 90},
            ],
            "diplomacy": {},
            "stats": {},
            "memory": {},
        }

    def apply(self, cmds: list[dict]) -> None:
        for cmd in cmds:
            kind = cmd.get("type")
            if kind == "gather":
                target = int(cmd["target"])
                res_kind = {900: "wood", 901: "food"}.get(target)
                if not res_kind:
                    continue
                for eid in cmd.get("entities") or []:
                    self.gathering[int(eid)] = res_kind
            elif kind == "train":
                if self.queue:
                    continue
                template = str(cmd.get("template") or "")
                count = int(cmd.get("count") or 1)
                unit = "worker" if any(w in template for w in ("civilian", "female", "worker")) else "spearman"
                cost_food, cost_wood = (50.0, 0.0) if unit == "worker" else (50.0, 50.0)
                for _ in range(min(count, 1)):
                    if self.pop >= self.pop_limit:
                        break
                    if self.food < cost_food or self.wood < cost_wood:
                        break
                    self.food -= cost_food
                    self.wood -= cost_wood
                    self.queue.append((self.tick_i + self.train_delay, unit))

    def step(self) -> None:
        self.tick_i += 1
        self.t += 1.0
        for res_kind in self.gathering.values():
            if res_kind == "wood":
                self.wood += self.gather_rate
            elif res_kind == "food":
                self.food += self.gather_rate
        ready: list[tuple[int, str]] = []
        pending: list[tuple[int, str]] = []
        for done, unit in self.queue:
            if done <= self.tick_i:
                ready.append((done, unit))
            else:
                pending.append((done, unit))
        self.queue = pending
        for _, unit in ready:
            self.next_id += 1
            body = {"id": self.next_id, "x": 100.0, "z": 100.0}
            if unit == "worker":
                self.workers.append(body)
            else:
                self.soldiers.append(body)

    def score(self) -> tuple[int, int, float]:
        return (len(self.soldiers), len(self.workers), self.food + self.wood)


def _run_toy(act, ticks: int = 40) -> ToyWorld:
    world = ToyWorld()
    memory: dict = {}
    for _ in range(ticks):
        state = world.state()
        state["memory"] = memory
        view = View.from_state(state)
        cmds = finalize(act(view), view)
        memory = view.memory
        world.apply(cmds)
        world.step()
    return world


def test_starter_economy_beats_do_nothing():
    eco = _run_toy(load_act("starter_economy"), ticks=40)
    nothing = _run_toy(lambda view: [], ticks=40)
    assert eco.score() > nothing.score()
    assert eco.food + eco.wood > nothing.food + nothing.wood
    assert eco.pop >= nothing.pop


@pytest.mark.parametrize("slug", STARTERS)
def test_every_starter_imports_and_returns_valid_orders(slug):
    act = load_act(slug)
    view = View.from_state(sample_state())
    cmds = finalize(act(view), view)
    assert isinstance(cmds, list)
    assert cmds, f"{slug} produced no orders on the sample view"
    validate_orders(cmds, owned_ids=view.owned_ids(), visible_enemy_ids=view.visible_enemy_ids())
    assert all(c["type"] != "evaluate" for c in cmds)


@pytest.mark.parametrize("slug", STARTERS)
def test_every_starter_runs_in_sandbox(slug):
    faction = ROOT / "factions" / slug
    with BotSandbox(faction, use_bwrap=False, budget_ms=150, bench_seconds=1) as bot:
        result = bot.decide(sample_state())
    assert not result.dropped, result.reason
    assert result.orders
    view = View.from_state(sample_state())
    validate_orders(
        result.orders, owned_ids=view.owned_ids(), visible_enemy_ids=view.visible_enemy_ids()
    )


# --- Protocol / sandbox --------------------------------------------------


def test_length_prefixed_roundtrip_and_size_cap():
    buf = io.BytesIO()
    write_message(buf, {"type": "tick", "n": 1})
    buf.seek(0)
    assert read_message(buf) == {"type": "tick", "n": 1}
    huge = struct.pack(">I", MAX_MESSAGE_BYTES + 1)
    with pytest.raises(ProtocolError):
        read_message(io.BytesIO(huge + b"x"))
    with pytest.raises(ProtocolError):
        encode_message({"x": "y" * (MAX_MESSAGE_BYTES + 10)})


def test_memory_persists_until_reload(tmp_path):
    src = """
def act(view):
    view.memory["n"] = int(view.memory.get("n") or 0) + 1
    return []
"""
    folder = write_bot(tmp_path / "mem", src)
    with BotSandbox(folder, use_bwrap=False, budget_ms=150) as bot:
        bot.decide(sample_state())
        bot.decide(sample_state())
        assert bot.memory.get("n") == 2
        bot.reload()
        bot.decide(sample_state())
        assert bot.memory.get("n") == 1


def test_budget_hard_kill_and_respawn(tmp_path):
    src = """
def act(view):
    while True:
        pass
"""
    folder = write_bot(tmp_path / "loop", src)
    with BotSandbox(
        folder, use_bwrap=False, budget_ms=80, crash_limit=5, bench_seconds=30, startup_timeout_s=3
    ) as bot:
        pid1 = bot.pid
        result = bot.decide(sample_state())
        pid2 = bot.pid
    assert result.dropped
    assert result.reason == "timeout"
    assert 40 <= result.elapsed_ms < 2000
    assert pid1 is not None and pid2 is not None
    assert pid2 != pid1


def test_three_crashes_bench_then_resume(tmp_path):
    src = """
def act(view):
    raise SystemExit("crash")
"""
    folder = write_bot(tmp_path / "crash", src)
    with BotSandbox(
        folder, use_bwrap=False, budget_ms=150, crash_limit=3, bench_seconds=0.4, startup_timeout_s=3
    ) as bot:
        for _ in range(3):
            r = bot.decide(sample_state())
            assert r.dropped
        parked = bot.decide(sample_state())
        assert parked.benched
        time.sleep(0.5)
        after = bot.decide(sample_state())
        assert after.dropped
        assert not after.benched


HOSTILE_BOTS = {
    "infinite_loop": """
def act(view):
    while True:
        pass
""",
    "import_socket": """
def act(view):
    import socket
    socket.socket()
    return []
""",
    "huge_output": """
def act(view):
    print("A" * 1_500_000)
    return []
""",
    "os_system": """
import os
def act(view):
    os.system("true")
    return []
""",
}


@pytest.mark.parametrize("name", list(HOSTILE_BOTS))
def test_hostile_bot_is_contained(name, tmp_path):
    folder = write_bot(tmp_path / name, HOSTILE_BOTS[name])
    with BotSandbox(
        folder, use_bwrap=False, budget_ms=80, crash_limit=5, bench_seconds=1, startup_timeout_s=3
    ) as bot:
        result = bot.decide(sample_state())
    # Match continues: decide() returns, never raises.
    assert result.dropped or result.orders == [] or name == "huge_output"


def test_hostile_bots_do_not_stop_the_match(tmp_path):
    eco_dir = ROOT / "factions" / "starter_economy"
    with BotSandbox(eco_dir, use_bwrap=False, budget_ms=150, bench_seconds=1) as eco:
        for name, src in HOSTILE_BOTS.items():
            folder = write_bot(tmp_path / f"match_{name}", src)
            with BotSandbox(
                folder,
                use_bwrap=False,
                budget_ms=80,
                crash_limit=5,
                bench_seconds=1,
                startup_timeout_s=3,
            ) as hostile:
                hostile.decide(sample_state())
                result = eco.decide(sample_state())
            assert not result.dropped, result.reason
            assert result.orders


def test_fuzz_1000_invalid_payloads_never_raise_out():
    owned = {1, 2, 3}
    visible = {8}
    rng = random.Random(0)
    kinds = ["evaluate", "walk", "garbage", "attack", "research", "cheat", "train", ""]
    dropped = 0
    for _ in range(1000):
        kind = rng.choice(kinds)
        n = rng.randint(0, 6)
        entities = [rng.choice([1, 2, 3, 99, "nope", None]) for _ in range(n)]
        payload = {
            "type": kind,
            "entities": entities,
            "x": rng.random(),
            "z": rng.random(),
            "target": rng.choice([8, 1, None, "x"]),
        }
        try:
            validate_orders([payload], owned_ids=owned, visible_enemy_ids=visible)
        except (InvalidOrders, TypeError, ValueError):
            dropped += 1
    assert dropped >= 700


def test_invalid_orders_drop_the_call_not_the_match(tmp_path):
    src = """
def act(view):
    return [{"type": "evaluate", "entities": [11], "code": "Engine.Destroy()"}]
"""
    folder = write_bot(tmp_path / "eval", src)
    with BotSandbox(folder, use_bwrap=False, budget_ms=150) as bot:
        result = bot.decide(sample_state())
        again = bot.decide(sample_state())
    assert result.dropped
    assert "evaluate" in (result.reason or "") or "forbidden" in (result.reason or "")
    assert again.dropped  # still the cheating bot, but sandbox is alive


@pytest.mark.skipif(not bwrap_available(), reason="bwrap not installed")
def test_bwrap_sandbox_runs_starter_and_blocks_socket(tmp_path):
    eco = ROOT / "factions" / "starter_economy"
    try:
        with BotSandbox(eco, use_bwrap=True, budget_ms=200, startup_timeout_s=8) as bot:
            result = bot.decide(sample_state())
            assert bot.use_bwrap
    except SandboxLaunchError as exc:
        pytest.skip(f"bwrap cannot start here (user namespaces?): {exc}")
    assert not result.dropped, result.reason
    assert result.orders

    folder = write_bot(tmp_path / "sock", HOSTILE_BOTS["import_socket"])
    with BotSandbox(folder, use_bwrap=True, budget_ms=200, startup_timeout_s=8) as bot:
        hostile = bot.decide(sample_state())
    assert hostile.dropped
    assert "socket" in (hostile.reason or "").lower() or "ImportError" in (hostile.reason or "")


def test_fallback_forbids_network_imports(tmp_path):
    folder = write_bot(tmp_path / "sock2", HOSTILE_BOTS["import_socket"])
    with BotSandbox(folder, use_bwrap=False, budget_ms=150) as bot:
        assert not bot.use_bwrap
        result = bot.decide(sample_state())
    assert result.dropped
    assert "socket" in (result.reason or "").lower() or "ImportError" in (result.reason or "")
