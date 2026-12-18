#!/usr/bin/env python3
"""Prove diplomacy and tribute on a real, headless 0 A.D. engine (no window, own port, own HOME).

Bots go through the same path as in a match: fogged team view -> arena.View -> act() ->
runner.orders.validate_orders -> runner.diplomacy.check_commands -> engine /step.

Run 1, "ally, tribute, peace, war" (Rome, Persia, Gaul idle):
  0:30  Rome and Persia ally each other         -> both one-way stances flip to ally
  0:40  Rome sends Persia 100 food              -> Persia's food rises by 100
  0:45  Rome walks its soldiers into Persia's base and waits there -> no damage either way
  3:00  Rome declares Persia an enemy and attacks; Persia answers (stance_toward_me) -> damage both ways
Run 2, "no shared win" (Rome + Persia allied against Gaul): Gaul is wiped. With last man standing the
  match must go on (Rome and Persia stay active); the same run with allied victory on ends with both
  "won", which is the bug this setting fixes.

    python ops/bin/diplomacy-live-check.py [--port 6345] [--home ~/.cache/arena-diplo/home]

Exit 0 when every check passed. Stops its own engine.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import arena  # noqa: E402
from runner import fog  # noqa: E402
from runner.config import match_from_dict  # noqa: E402
from runner.diplomacy import GameRules, check_commands, player_rows, stance_changes, stance_matrix, tribute_text  # noqa: E402
from runner.game import HttpGame, wait_for_port  # noqa: E402
from runner.headless import HEADLESS_ARGS, engine_env  # noqa: E402
from runner.orders import validate_orders  # noqa: E402

PYROGENESIS = Path.home() / ".local/opt/0ad-r28/squashfs-root/usr/bin/pyrogenesis"
ROME, PERSIA, GAUL = 1, 2, 3
STEP_S = 0.2


def match(port: int, *, last_man_standing: bool = True, ceasefire: int = 0) -> Any:
    teams = [
        {"slug": "rome", "name": "Rome", "civ": "rome", "player_id": ROME, "color": "#AA3377", "team": 1},
        {"slug": "persia", "name": "Persia", "civ": "pers", "player_id": PERSIA, "color": "#CCBB44", "team": 2},
        {"slug": "gaul", "name": "Gaul", "civ": "gaul", "player_id": GAUL, "color": "#4477AA", "team": 3},
    ]
    return match_from_dict({
        "id": "diplo", "map": "maps/random/mainland", "map_type": "random", "size": 128, "seed": 7,
        "victory": ["conquest_units"], "ceasefire": ceasefire, "teams_locked": False,
        "last_man_standing": last_man_standing, "game_port": port, "teams": teams,
    })


def start_engine(port: int, home: Path) -> subprocess.Popen[bytes]:
    """pyrogenesis with the RL interface, no display, our user mod, a private HOME."""
    mods = home / ".local/share/0ad/mods/user"
    if not mods.exists():
        shutil.copytree(ROOT / "ops/0ad-mod/user", mods)
    for folder in (".local/share/0ad/replays/0.28.0", ".local/state/0ad/log", ".cache/0ad", ".config/0ad/config"):
        (home / folder).mkdir(parents=True, exist_ok=True)
    env = engine_env({**os.environ, "HOME": str(home), "XDG_DATA_HOME": str(home / ".local/share"),
                      "XDG_CONFIG_HOME": str(home / ".config"), "XDG_CACHE_HOME": str(home / ".cache"),
                      "XDG_STATE_HOME": str(home / ".local/state"), "ARENA_ENGINE_HEADLESS": "1", "SDL_VIDEODRIVER": "dummy"})
    for name in ("DISPLAY", "WAYLAND_DISPLAY"):
        env.pop(name, None)
    # The same arguments as ops/bin/run-game.sh headless: without -autostart the engine exits at once.
    command = [str(PYROGENESIS), f"-rl-interface=127.0.0.1:{port}", "-mod=public", "-mod=user", *HEADLESS_ARGS, "-autostart=scenarios/arcadia"]
    log = open(home / "engine.log", "ab")
    proc = subprocess.Popen(command, env=env, stdout=log, stderr=subprocess.STDOUT, cwd=str(home))
    if not wait_for_port("127.0.0.1", port, deadline=60.0):
        proc.kill()
        raise SystemExit(f"engine did not open port {port}; see {home / 'engine.log'}")
    return proc


Bot = Callable[[arena.View], list]


class Match:
    """One game driven like the runner drives it, with a log of every check."""

    def __init__(self, game: HttpGame, config: Any, bots: dict[int, Bot]) -> None:
        self.game, self.config, self.bots = game, config, bots
        self.ids = [t.player_id for t in config.teams]
        self.names = {t.player_id: t.name for t in config.teams}
        fog.reset_fog()
        self.raw = game.reset(config.to_scenario_json())
        self.stances = stance_matrix(player_rows(self.raw), self.ids)
        self.events: list[str] = []
        self.rejects: list[str] = []
        self.memory: dict[int, dict] = {pid: {} for pid in self.ids}

    @property
    def t(self) -> float:
        return float(self.raw.get("timeElapsed") or 0) / 1000.0

    def rows(self) -> dict[int, dict]:
        return player_rows(self.raw)

    def view(self, pid: int) -> arena.View:
        vis = fog.query_visibility(self.game, self.ids)
        state = fog.team_state(self.raw, pid, self.config, vis)
        return replace(arena.View.from_state(state), memory=self.memory[pid])

    def step(self, decide: bool) -> None:
        commands: list[tuple[int, dict]] = []
        if decide:
            for pid, bot in self.bots.items():
                if str(self.rows().get(pid, {}).get("state") or "active") != "active":
                    continue
                view = self.view(pid)
                owned = [e.id for e in view.units()] + [e.id for e in view.buildings()]
                visible = owned + [e.id for e in view.enemies()] + [e.id for e in view._enemies]
                accepted, drops = validate_orders(bot(view), owned_ids=owned, visible_ids=visible, player_id=pid, players=self.ids)
                accepted, refused = check_commands(accepted, player_id=pid, rows=self.rows(), t_game=self.t,
                                                   rules=GameRules(60.0 * self.config.ceasefire, self.config.teams_locked), names=self.names)
                for reason in [d.reason for d in drops] + [r.reason for r in refused]:
                    self.rejects.append(f"{clock(self.t)} {self.names[pid]}: {reason}")
                for command in accepted:
                    if command["type"] == "tribute":
                        self.events.append(f"{clock(self.t)} {tribute_text(self.names[pid], self.names[command['player']], command['amounts'])}")
                commands += [(pid, command) for command in accepted]
        self.raw = self.game.step(commands)
        now = stance_matrix(self.rows(), self.ids)
        for change in stance_changes(self.stances, now, self.names):
            self.events.append(f"{clock(self.t)} {change.text}")
        self.stances = now

    def run_until(self, seconds: float, each: Callable[["Match"], None] | None = None) -> None:
        n = 0
        while self.t < seconds:
            self.step(decide=n % 5 == 0)
            n += 1
            if each:
                each(self)

    def food(self, pid: int) -> float:
        return float((self.rows().get(pid, {}).get("resourceCounts") or {}).get("food") or 0)

    def hp(self, pid: int) -> float:
        """Total hit points of the player's units and buildings: falls when anything of theirs is hurt."""
        return sum(float(e.get("hitpoints") or 0) for e in (self.raw.get("entities") or {}).values() if int(e.get("owner") or 0) == pid)

    def states(self) -> dict[str, str]:
        return {self.names[pid]: str(self.rows().get(pid, {}).get("state") or "?") for pid in self.ids}


def clock(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


def soldiers(view: arena.View) -> list:
    return [u for u in view.units() if u.has_class("infantry") or u.has_class("cavalry") or u.has_class("melee") or u.has_class("ranged")]


# --- run 1 bots -----------------------------------------------------------------------------------
def rome_run1(view: arena.View) -> list:
    persia = view.player_id("persia")
    out = []
    if view.t >= 30 and view.diplomacy.get(persia) != "ally" and view.t < 180:
        out.append(arena.orders.diplomacy(persia, "ally"))
    if view.t >= 40 and not view.memory.get("paid"):
        view.memory["paid"] = True
        out.append(arena.orders.tribute(persia, {"food": 100}))
    target = view.starts().get(persia)
    army = [u.id for u in soldiers(view)]
    if 45 <= view.t < 180 and target and army and not view.memory.get("visiting"):
        view.memory["visiting"] = True  # walk (not attack-move) into the ally's base and stand there
        out.append(arena.orders.walk(army, target[0] + 12, target[1] + 12))
    if view.t >= 180:
        if view.diplomacy.get(persia) != "enemy":
            out.append(arena.orders.diplomacy(persia, "enemy"))
        elif target and army and not view.memory.get("charged"):
            view.memory["charged"] = True
            out.append(arena.orders.attack_move(army, target[0], target[1]))
    return out


def persia_run1(view: arena.View) -> list:
    rome = view.player_id("rome")
    mine = view.diplomacy.get(rome)
    if view.t >= 30 and view.stance_toward_me(rome) == "ally" and mine != "ally":
        return [arena.orders.diplomacy(rome, "ally")]  # answer an alliance
    if view.stance_toward_me(rome) == "enemy" and mine == "ally" and view.t >= 180:
        army = [u.id for u in soldiers(view)]
        home = view.my_start()
        return [arena.orders.diplomacy(rome, "enemy")] + ([arena.orders.attack_move(army, *home)] if army and home else [])
    return []


def idle(view: arena.View) -> list:
    return []


def run1(game: HttpGame, port: int) -> dict[str, Any]:
    m = Match(game, match(port), {ROME: rome_run1, PERSIA: persia_run1, GAUL: idle})
    out: dict[str, Any] = {"checks": {}}
    m.run_until(29)
    out["stances_0:29"] = {"rome->persia": m.stances[(ROME, PERSIA)], "persia->rome": m.stances[(PERSIA, ROME)]}
    m.run_until(38)
    out["stances_0:38"] = {"rome->persia": m.stances[(ROME, PERSIA)], "persia->rome": m.stances[(PERSIA, ROME)]}
    out["checks"]["both stances flip to ally"] = out["stances_0:38"] == {"rome->persia": "ally", "persia->rome": "ally"}
    food_before = m.food(PERSIA)
    rome_before = m.food(ROME)
    m.run_until(42)
    out["persia_food"] = [food_before, m.food(PERSIA)]
    out["rome_food"] = [rome_before, m.food(ROME)]
    out["checks"]["tribute moved 100 food"] = m.food(PERSIA) - food_before >= 100 - 1e-6 and rome_before - m.food(ROME) >= 100 - 1e-6
    # Allies in one place: Rome's soldiers stand in Persia's base from ~1:30 to 3:00.
    rome_view = m.view(ROME)
    persia_home = rome_view.starts().get(PERSIA)
    m.run_until(150)
    near = [u for u in soldiers(m.view(ROME)) if persia_home and math.dist((u.x, u.z), persia_home) < 60]
    hp_peace = (m.hp(ROME), m.hp(PERSIA))
    m.run_until(179)
    out["peace_2:30-2:59"] = {"rome_soldiers_in_persia_base": len(near), "rome_hp": [hp_peace[0], m.hp(ROME)], "persia_hp": [hp_peace[1], m.hp(PERSIA)]}
    out["checks"]["allies side by side do not fight"] = bool(near) and m.hp(ROME) >= hp_peace[0] - 1e-6 and m.hp(PERSIA) >= hp_peace[1] - 1e-6
    hp_war = (m.hp(ROME), m.hp(PERSIA))
    m.run_until(260)
    out["war_3:00-4:20"] = {"rome_hp": [hp_war[0], m.hp(ROME)], "persia_hp": [hp_war[1], m.hp(PERSIA)],
                            "stances": {"rome->persia": m.stances[(ROME, PERSIA)], "persia->rome": m.stances[(PERSIA, ROME)]}}
    out["checks"]["at war they fight (both lose hit points)"] = m.hp(ROME) < hp_war[0] and m.hp(PERSIA) < hp_war[1]
    out["events"], out["rejects"] = m.events, m.rejects
    return out


# --- run 2: no shared win ---------------------------------------------------------------------------
def ally_against(slug: str, foe_slug: str) -> Bot:
    """Ally `slug`; send every soldier at `foe_slug`'s start; keep training soldiers and gathering."""
    def bot(view: arena.View) -> list:
        friend, foe = view.player_id(slug), view.player_id(foe_slug)
        out = [arena.orders.diplomacy(friend, "ally")] if view.diplomacy.get(friend) != "ally" else []
        target = view.starts().get(foe)
        army = [u.id for u in soldiers(view)]
        if target and army and view.t >= 5:
            out.append(arena.orders.attack_move(army, *target))
        capital = view.capital()
        if capital is not None and view.me.resources.get("food", 0) >= 50 and view.me.resources.get("wood", 0) >= 50:
            out.append(arena.orders.train(capital.id, "javelineer" if view.me.civ != "pers" else "archer", 1))
        workers = view.idle_workers()
        for kind in ("berry", "tree"):
            node = view.nearest(kind, capital) if capital is not None else None
            if workers and node is not None:
                out.append(arena.orders.gather(workers[: len(workers) // 2 or 1], node))
                workers = workers[len(workers) // 2 or 1:]
        return out
    return bot


WIPE_GAUL = """(function () {
  const cmpRange = Engine.QueryInterface(SYSTEM_ENTITY, IID_RangeManager);
  const ids = cmpRange.GetEntitiesByPlayer(%d);
  for (const id of ids) Engine.DestroyEntity(id);
  return ids.length;
})()"""


def run2(game: HttpGame, port: int, last_man_standing: bool, fight_minutes: float) -> dict[str, Any]:
    m = Match(game, match(port, last_man_standing=last_man_standing),
              {ROME: ally_against("persia", "gaul"), PERSIA: ally_against("rome", "gaul"), GAUL: idle})
    m.run_until(10)
    allied = m.stances[(ROME, PERSIA)] == "ally" and m.stances[(PERSIA, ROME)] == "ally"
    gaul_hp_start = m.hp(GAUL)

    def gaul_out(match_: Match) -> bool:
        return match_.states()["Gaul"] == "defeated"

    while m.t < 60 * fight_minutes and not gaul_out(m):  # the allied armies take Gaul down
        m.run_until(m.t + 10)
    wiped_by = "allied armies" if gaul_out(m) else None
    if wiped_by is None:  # not done in time: finish Gaul off by script (the win rule is what is tested)
        game.evaluate(WIPE_GAUL % GAUL)
        wiped_by = f"script after {fight_minutes:g} game minutes of allied attack"
    gaul_hp_end = m.hp(GAUL)
    gaul_down = m.t
    m.run_until(m.t + 30)
    return {"last_man_standing": last_man_standing, "allied": allied, "gaul_hp": [gaul_hp_start, gaul_hp_end],
            "rejects": sorted(set(r.split(" ", 1)[1] for r in m.rejects))[:8], "gaul_defeated_at": clock(gaul_down),
            "gaul_wiped_by": wiped_by, "states_30s_later": m.states(), "events": m.events}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--port", type=int, default=6345)
    parser.add_argument("--home", type=Path, default=Path.home() / ".cache/arena-diplo/home")
    parser.add_argument("--only", choices=["run1", "run2"], default=None)
    parser.add_argument("--fight-minutes", type=float, default=15.0, help="game minutes the allies get to wipe Gaul")
    args = parser.parse_args()
    if args.port in (6000, 6022, 6023):
        raise SystemExit("pick your own port: 6000/6022/6023 belong to the live and audit stacks")
    args.home.mkdir(parents=True, exist_ok=True)
    proc = start_engine(args.port, args.home)
    report: dict[str, Any] = {}
    try:
        game = HttpGame("127.0.0.1", args.port)
        if args.only in (None, "run1"):
            report["run1"] = run1(game, args.port)
        if args.only in (None, "run2"):
            report["run2_last_man_standing"] = run2(game, args.port, last_man_standing=True, fight_minutes=args.fight_minutes)
            report["run2_allied_victory_old_setting"] = run2(game, args.port, last_man_standing=False, fight_minutes=0)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
    checks = dict(report.get("run1", {}).get("checks", {}))
    if "run2_last_man_standing" in report:
        lms, old = report["run2_last_man_standing"], report["run2_allied_victory_old_setting"]
        checks["no shared win: Rome and Persia still active after Gaul is wiped"] = (
            lms["allied"] and lms["states_30s_later"]["Gaul"] == "defeated" and lms["states_30s_later"]["Rome"] == "active" and lms["states_30s_later"]["Persia"] == "active")
        checks["(contrast) allied victory on would end it with both won"] = old["states_30s_later"]["Rome"] == "won" and old["states_30s_later"]["Persia"] == "won"
    report["checks"] = checks
    print(json.dumps(report, indent=1))
    print("\n".join(f"{'PASS' if ok else 'FAIL'}  {name}" for name, ok in checks.items()))
    return 0 if checks and all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
