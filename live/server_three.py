"""Two-team 0 A.D. runner + dashboard (Sparta vs Gaul on Arcadia/R28). Agents poll state and POST orders.

DEPRECATED for the workshop: the Dec 18 runner is `python -m runner.service` behind the web app
(see docs/WORKSHOP_READINESS.md). Kept for local poking only. Keys come from the web app's key file
(ARENA_KEYS_FILE, team keys `ccworkshop_<slug>_<PIN>`), so nothing here mints its own team keys.
"""
from __future__ import annotations

import asyncio
import collections
import copy
import json
import logging
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import uvicorn

import sys

# zero_ad RL client: vendored in live/vendor (MIT); ARENA_ZERO_AD_PATH overrides.
PYAD = os.environ.get("ARENA_ZERO_AD_PATH") or str(Path(__file__).resolve().parent / "vendor")
if PYAD not in sys.path:
    sys.path.insert(0, PYAD)
import zero_ad  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from team_results import engine_kill_counts  # noqa: E402

_REPO = str(Path(__file__).resolve().parent.parent)
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)
from runner.resources import (  # noqa: E402
    diff_nodes,
    full_delta,
    gather_target_problem,
    node_rows,
    observe_spectator,
    observe_team,
    observation_iife,
    parse_observation,
    parse_statics,
    statics_iife,
)

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import history_rows as hr  # noqa: E402
import match_ctl as mc  # noqa: E402
from history_sink import HistorySink, default_db_path  # noqa: E402
from live_admin import LiveController, start_admin  # noqa: E402

WEB = HERE / "web" / "index.html"
LOGS_WWW = HERE / "logs-www"
MEDIA_DIR = HERE.parent.parent / "media" / "three-team-play"
CFG_PATH = HERE / "match_duel.json"
KEYS_PATH = Path(os.environ.get("ARENA_DUEL_KEYS_OUT") or Path.home() / ".cache" / "arena" / "duel-keys.json")  # convenience copy, 0600

FACTIONS = {
    1: {"name": "Sparta", "color": "#D9561F", "civ": "spart", "slug": "sparta"},
    2: {"name": "Gaul", "color": "#2F6FDE", "civ": "gaul", "slug": "gaul"},
}
ALLOWED_TYPES = frozenset({
    "walk", "attack-walk", "attack", "gather", "train", "construct", "stance",
    "formation", "stop", "garrison", "ungarrison",
})

clients: dict = {}
latest: dict[str, Any] = {"snap": None}
feed: collections.deque = collections.deque(maxlen=200)
errors: collections.deque = collections.deque(maxlen=500)
error_id = 0
error_lock = threading.Lock()
loop_ref: dict = {}
order_lock = threading.Lock()
pending_orders: dict[int, list[dict]] = {p: [] for p in FACTIONS}
game_state_lock = threading.Lock()
ownable_ids: dict[int, set[int]] = {p: set() for p in FACTIONS}
positions_log: dict[int, tuple[float, float]] = {}
match_ended: dict[str, Any] = {"ended": False, "winner": None, "t": 0.0}
log = logging.getLogger("arena.live")
SNAP_MIN_WALL_S = 0.2
node_statics: tuple = ()
node_mem: dict[int, dict] = {p: {} for p in FACTIONS}
node_spec: dict = {}
node_sent: dict[int, dict] = {p: {} for p in FACTIONS}
node_spec_sent: dict = {}


def _write_keys(teams: dict[int, str], spectator: str) -> None:
    KEYS_PATH.parent.mkdir(parents=True, exist_ok=True)
    KEYS_PATH.touch(mode=0o600, exist_ok=True)
    KEYS_PATH.write_text(json.dumps({
        "teams": teams,
        "spectator": spectator,
        "paths": {
            "spectator": f"/?key={spectator}",
            **{str(p): f"/team/{p}?key={k}" for p, k in teams.items()},
            "state": {str(p): f"/api/state?key={k}" for p, k in teams.items()},
            "orders": {str(p): f"/api/orders?key={k}" for p, k in teams.items()},
            "errors": {str(p): f"/api/errors?key={k}" for p, k in teams.items()},
            "errors_spectator": f"/api/errors?key={spectator}",
            "logs": "/logs",
        },
    }, indent=2))


def _shared_keys() -> tuple[dict[int, str], str]:
    """Same key source and format as the web app (web.config.load_or_mint_keys on ARENA_KEYS_FILE)."""
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from web.config import load_or_mint_keys

    env = os.environ.get("ARENA_KEYS_FILE", "").strip()
    recs = load_or_mint_keys(Path(env) if env else Path(__file__).resolve().parent.parent / "data" / "keys.json")
    by_slug = {r.slug: r.key for r in recs.values() if r.role == "team"}
    teams = {p: by_slug[f["slug"]] for p, f in FACTIONS.items() if f["slug"] in by_slug}
    spectator = next((r.key for r in recs.values() if r.role == "spectator"), secrets.token_urlsafe(16))
    return teams, spectator


KEYS, SPECTATOR = _shared_keys()
_write_keys(KEYS, SPECTATOR)


def say(player: int, kind: str, text: str, t: float) -> None:
    ev = {"player": player, "kind": kind, "text": text, "t": round(t, 1)}
    feed.appendleft(ev)
    push({"type": "event", "event": ev})
    HISTORY.event(FACTIONS[player]["slug"] if player in FACTIONS else None, kind, text, t)


def record_error(player: int, kind: str, text: str, data: dict | None = None, t: float | None = None) -> dict:
    """Persist a pollable error event (rejected orders, engine, sandbox, invalid bot)."""
    global error_id
    with error_lock:
        error_id += 1
        ev = {
            "id": error_id,
            "player": player,
            "team": FACTIONS.get(player, {}).get("name", "runner"),
            "kind": kind,
            "text": text,
            "data": data or {},
            "t": round(t if t is not None else 0, 1),
            "t_wall": time.time(),
        }
        errors.appendleft(ev)
    say(player, kind, text, ev["t"])
    return ev


def errors_for(team: int, since: int = 0) -> list[dict]:
    with error_lock:
        items = list(errors)
    if team != 0:
        items = [e for e in items if e["player"] in (team, 0)]
    if since:
        items = [e for e in items if e["id"] > since]
    return items


def push(msg: dict) -> None:
    lp = loop_ref.get("loop")
    if lp:
        asyncio.run_coroutine_threadsafe(broadcast(msg), lp)


def view_for(msg: dict, team: int) -> dict | None:
    if team == 0:
        return msg
    if msg["type"] == "scenery":
        return None
    if msg["type"] == "event":
        return msg if msg["event"]["player"] in (team, 0) else None
    if msg["type"] == "snap":
        gath = msg.get("gather") or {}
        out = {
            "type": "snap",
            "t": msg["t"],
            "factions": {},
            "gather": gath if team == 0 else {team: gath.get(team)},
            "mapSize": msg.get("mapSize"),
        }
        tn = (msg.get("team_nodes") or {}).get(str(team))
        if tn is not None:
            out["team_nodes"] = {str(team): tn}
        for p, f in msg["factions"].items():
            p = int(p)
            if p == team:
                out["factions"][p] = f
            else:
                vis = msg["vis"].get(team, {})
                seen = [u for u in f["units"] if vis.get(u["id"]) in ("visible", "fogged")]
                out["factions"][p] = {
                    "name": f["name"], "color": f["color"], "hidden": True,
                    "units": [{**u, "fog": vis[u["id"]] == "fogged"} for u in seen],
                }
        return out
    return msg


async def broadcast(msg: dict) -> None:
    dead = []
    for ws, team in list(clients.items()):
        try:
            m = view_for(msg, team)
            if m is not None:
                await ws.send_text(json.dumps(m))
        except Exception:
            dead.append(ws)
    for ws in dead:
        clients.pop(ws, None)


def cls(t: str) -> str:
    if "civil_centre" in t:
        return "civil_centre"
    if "support_female" in t or "support_civilian" in t:
        return "female"
    for c in ("cavalry", "infantry", "female"):
        if c in t:
            return c
    return "building" if "/" in t and "structures/" in t else "other"


def building_kind(template: str) -> str:
    t = template.lower()
    if "civil_centre" in t:
        return "civic_centre"
    if "fortress" in t:
        return "fortress"
    if "house" in t:
        return "house"
    if "tower" in t:
        return "tower"
    if "barracks" in t:
        return "barracks"
    if "farm" in t:
        return "farmstead"
    return "building"


def unit_kind(c: str) -> str:
    if c in ("female", "other"):
        return "female"
    return c or "infantry"


def unit_cls_tokens(kind: str) -> list[str]:
    if kind == "female":
        return ["worker"]
    if kind == "cavalry":
        return ["cavalry"]
    if kind == "infantry":
        return ["infantry"]
    return [kind]


def gather_hints(s, player: int) -> dict[str, dict | None]:
    ccs = [u for u in s.units(owner=player) if "civil_centre" in u.type()]
    if not ccs:
        return {}
    cx = sum(u.position()[0] for u in ccs) / len(ccs)
    cz = sum(u.position()[1] for u in ccs) / len(ccs)
    known = [n for n in node_mem.get(player, {}).values() if n.amount]

    def pick(kind: str) -> dict | None:
        cands = [n for n in known if n.kind == kind]
        if not cands:
            return None
        n = min(cands, key=lambda n: (n.x - cx) ** 2 + (n.z - cz) ** 2)
        return {"id": n.id, "x": round(n.x), "z": round(n.z)}

    return {"berry": pick("berry"), "tree": pick("tree"), "mine": pick("metal") or pick("stone")}


def validate_orders(player: int, orders: list[dict], owned: set[int]) -> tuple[list[dict], str | None]:
    if len(orders) > 50:
        return [], "too many orders"
    clean = []
    known = node_mem.get(player) or {}
    for o in orders:
        if o.get("type") not in ALLOWED_TYPES:
            return [], f"disallowed type {o.get('type')}"
        ents = o.get("entities", [])
        if len(ents) > 200:
            return [], "too many entities"
        if not all(int(i) in owned for i in ents):
            return [], "entity not owned by this team"
        if o.get("type") == "gather" and o.get("target") is not None:
            problem = gather_target_problem(int(o["target"]), known, owned)
            if problem:
                return [], problem
        clean.append(o)
    return clean, None


def victor_from_state(s) -> int | None:
    for p in FACTIONS:
        if (s.data["players"][p].get("state") or "").lower() == "won":
            return p
    active = [
        p for p in FACTIONS
        if (s.data["players"][p].get("state") or "active").lower() == "active"
    ]
    if len(active) == 1:
        return active[0]
    defeated = sum(
        1 for p in FACTIONS
        if (s.data["players"][p].get("state") or "").lower() in ("defeated", "lost")
    )
    if defeated >= len(FACTIONS) - 1:
        for p in FACTIONS:
            if (s.data["players"][p].get("state") or "").lower() not in ("defeated", "lost"):
                return p
    return None


def refresh_nodes(g, t: float, *, force_full: bool = False) -> tuple[dict, dict, list]:
    """Fogged per-team node payloads plus spectator map.nodes."""
    global node_mem, node_spec, node_sent, node_spec_sent
    obs = parse_observation(
        g.evaluate(observation_iife(list(FACTIONS), node_statics)),
        list(FACTIONS),
    )
    team_nodes: dict[str, Any] = {}
    for p in FACTIONS:
        node_mem[p] = observe_team(
            node_mem[p], node_statics, obs.amounts, obs.los.get(p, {}), t
        )
        send_full = force_full or not node_sent[p]
        d = full_delta(node_mem[p]) if send_full else diff_nodes(node_sent[p], node_mem[p])
        team_nodes[str(p)] = d.to_json(full=send_full)
        node_sent[p] = dict(node_mem[p])
    node_spec = observe_spectator(node_statics, obs.amounts, t)
    send_full = force_full or not node_spec_sent
    sd = full_delta(node_spec) if send_full else diff_nodes(node_spec_sent, node_spec)
    spec_payload = sd.to_json(full=send_full)
    spec_rows = node_rows(node_spec)
    node_spec_sent = dict(node_spec)
    return team_nodes, spec_payload, spec_rows


def control_fields(ctl: mc.Control) -> dict[str, Any]:
    status = "ended" if ctl.phase == "ended" else ("paused" if ctl.paused else "running")
    return {
        "match": ctl.match_id,
        "round": ctl.round_no,
        "status": status,
        "paused": ctl.paused,
        "speed": ctl.speed,
        "simRate": ctl.speed,
        "measuredSpeed": CONTROL.rate(),
        "pins": mc.pins_to_json(ctl.pins),
        "winner": ctl.winner,
    }


def control_event(kind: str, text: str) -> None:
    ctl = CONTROL.snapshot()
    sim_t = (latest.get("snap") or {}).get("t") or 0
    if kind == "admin":
        say(0, "admin", text, sim_t)
    else:
        record_error(0, kind, text, {"match": ctl.match_id}, sim_t)


CONTROL = LiveController(on_event=control_event)
HISTORY = HistorySink(
    default_db_path(),
    on_error=lambda msg: record_error(0, "engine", msg, {"src": "history"}, (latest.get("snap") or {}).get("t") or 0),
    every_s=float(os.environ.get("ARENA_HISTORY_EVERY", "5")),
)


def engine_stats(g) -> dict[str, dict]:
    """StatisticsTracker numbers per team slug. Empty when the engine will not say; rows then use our own counts."""
    js = (
        "(function(){let o={};for (let p of " + json.dumps(list(FACTIONS)) + "){"
        "let st=QueryPlayerIDInterface(p, IID_StatisticsTracker); if(!st) continue;"
        "o[p]={enemyUnitsKilled:st.enemyUnitsKilled,unitsLost:st.unitsLost,"
        "enemyBuildingsDestroyed:st.enemyBuildingsDestroyed,buildingsLost:st.buildingsLost,"
        "percentMapControlled:st.GetPercentMapControlled?st.GetPercentMapControlled():null,"
        "resourcesGathered:st.resourcesGathered};}return o;})()"
    )
    try:
        raw = g.evaluate(js) or {}
        # R28 leaves the counters' `total` at 0: count by class (team_results.engine_kill_counts).
        return {
            FACTIONS[int(p)]["slug"]: {**v, **{k: n for k, n in engine_kill_counts(v).items() if n is not None}}
            for p, v in raw.items() if int(p) in FACTIONS and isinstance(v, dict)
        }
    except Exception as e:  # noqa: BLE001
        log.warning("engine statistics unavailable: %s", e)
        return {}


def finish_history(winner_slug: str | None) -> None:
    if HISTORY.active:
        HISTORY.end_match(winner_slug)


def publish_control(ctl: mc.Control) -> None:
    """Re-push the last snap with new control fields (pause, resume, speed, end) so pages update at once."""
    snap = latest.get("snap")
    if not snap:
        return
    snap.update(control_fields(ctl))
    push(snap)


def reset_match_state() -> None:
    global positions_log
    match_ended.update({"ended": False, "winner": None, "t": 0.0})
    feed.clear()
    with order_lock:
        for p in FACTIONS:
            pending_orders[p] = []
    with game_state_lock:
        for p in FACTIONS:
            ownable_ids[p] = set()
    positions_log = {}
    old = latest.get("snap")
    if old:
        old["status"] = "starting"
        push(old)


def game_thread() -> None:
    """One thread owns the RL handle. Admin commands arrive through CONTROL and are executed here."""
    g = zero_ad.ZeroAD(os.environ.get("RL_URL", "http://127.0.0.1:6000"))
    if os.environ.get("ARENA_AUTOSTART", "1") == "1":
        CONTROL.submit(mc.Command("start", {"round": 1}), wait_s=0)
    while True:
        CONTROL.beat()
        CONTROL.tick()
        ctl = CONTROL.take_reset()
        if ctl is None:
            time.sleep(0.1)
            continue
        try:
            play_match(g, ctl)
        except Exception as e:  # noqa: BLE001 - the loop must survive any match
            log.exception("match crashed")
            record_error(0, "engine", f"match crashed: {e}", {"exc": str(e)}, 0)
            CONTROL.failed(ctl.generation, f"match crashed: {e}")
            finish_history(None)


def play_match(g, ctl: mc.Control) -> None:
    global positions_log, node_statics, node_mem, node_spec, node_sent, node_spec_sent
    reset_match_state()
    cfg = CFG_PATH.read_text()
    try:
        s = g.reset(cfg, save_replay=os.environ.get("ARENA_SAVE_REPLAY", "1") == "1")
    except Exception as e:
        record_error(0, "engine", f"reset failed: {e}", {"exc": str(e)}, 0)
        CONTROL.failed(ctl.generation, f"reset failed: {e}")
        return
    CONTROL.started(ctl.generation)
    try:
        seed = (json.loads(cfg).get("settings") or {}).get("Seed")
    except (ValueError, AttributeError):
        seed = None
    HISTORY.start_match(
        ctl.match_id, ctl.round_no, map_name="Mainland Giant", map_size=s.mapSize, seed=seed if isinstance(seed, int) else None,
        speed=ctl.speed, teams=[{**f, "player": p} for p, f in FACTIONS.items()],
        pins={p.team: p.sha for p in ctl.pins},
    )
    say(0, "admin", f"{ctl.match_id} started (round {ctl.round_no})", 0)
    size = s.mapSize
    node_statics = ()
    node_mem = {p: {} for p in FACTIONS}
    node_sent = {p: {} for p in FACTIONS}
    node_spec = {}
    node_spec_sent = {}
    spec_rows: list = []
    try:
        node_statics = parse_statics(g.evaluate(statics_iife()))
        obs0 = parse_observation(
            g.evaluate(observation_iife(list(FACTIONS), node_statics)),
            list(FACTIONS),
        )
        for p in FACTIONS:
            node_mem[p] = observe_team(
                {}, node_statics, obs0.amounts, obs0.los.get(p, {}), 0.0
            )
        node_spec = observe_spectator(node_statics, obs0.amounts, 0.0)
        spec_rows = node_rows(node_spec)
    except Exception as e:
        record_error(0, "engine", f"resource nodes failed: {e}", {"exc": str(e)}, 0)
    push({"type": "scenery", "size": size, "scenery": spec_rows})
    latest["scenery"] = {"size": size, "scenery": spec_rows}
    for p, f in FACTIONS.items():
        say(p, "runner", f"{f['name']}: waiting for agent orders", 0)
    step = 0
    prev_centroid: dict[int, tuple[float, float]] = {}
    unit_prev: dict[int, tuple[float, float, float]] = {}
    pace = mc.rebase_pace(time.monotonic(), s.data["timeElapsed"] / 1000, ctl.speed)
    shown = (ctl.phase, ctl.paused, ctl.speed)
    last_snap_wall = 0.0
    while True:
        CONTROL.beat()
        CONTROL.tick()
        if CONTROL.has_pending_reset():
            finish_history(None)
            return
        cur = CONTROL.snapshot()
        if cur.phase == "ended":
            finish_history(None)
        if (cur.phase, cur.paused, cur.speed) != shown:
            if cur.paused is False or cur.speed != shown[2]:
                pace = mc.rebase_pace(time.monotonic(), s.data["timeElapsed"] / 1000, cur.speed)
            shown = (cur.phase, cur.paused, cur.speed)
            publish_control(cur)
        if cur.phase != "running" or cur.paused:
            time.sleep(0.05)
            continue
        cmds, players = [], []
        with order_lock:
            for p in FACTIONS:
                batch = pending_orders[p]
                pending_orders[p] = []
                owned = ownable_ids.get(p, set())
                valid, err = validate_orders(p, batch, owned)
                if err and batch:
                    record_error(
                        p, "rejected_order", f"rejected orders: {err}",
                        {"reason": err, "count": len(batch)},
                        s.data["timeElapsed"] / 1000,
                    )
                for c in valid:
                    cmds.append(c)
                    players.append(p)
                    note = batch[0].get("_note") if isinstance(batch, list) else None
                if valid:
                    n = len(valid[0].get("entities", []))
                    say(p, "bot", f"agent: {n} units marching", s.data["timeElapsed"] / 1000)
        try:
            s = g.step(cmds, player=players) if cmds else g.step()
        except Exception as e:
            record_error(0, "engine", f"step error: {e}", {"exc": str(e)}, s.data["timeElapsed"] / 1000)
            time.sleep(0.5)
            continue
        step += 1
        CONTROL.progress(s.data["timeElapsed"] / 1000)
        with game_state_lock:
            for p in FACTIONS:
                ownable_ids[p] = {u.id() for u in s.units(owner=p)}
                army = [u for u in s.units(owner=p) if cls(u.type()) in ("infantry", "cavalry")]
                if army:
                    cx = sum(u.position()[0] for u in army) / len(army)
                    cz = sum(u.position()[1] for u in army) / len(army)
                    prev_centroid[p] = (cx, cz)
        wall_now = time.monotonic()
        if step % 3 == 0 and wall_now - last_snap_wall >= SNAP_MIN_WALL_S:
            last_snap_wall = wall_now
            t = s.data["timeElapsed"] / 1000
            snap = {"type": "snap", "t": round(t, 1), "factions": {}, "teams": [], "step": step, **control_fields(CONTROL.snapshot())}
            for p, f in FACTIONS.items():
                us = s.units(owner=p)
                pl = s.data["players"][p]
                units = []
                ws_units = []
                ws_buildings = []
                for u in us:
                    ux, uz = u.position()[0], u.position()[1]
                    c = cls(u.type())
                    uid = u.id()
                    px, pz, pt = unit_prev.get(uid, (ux, uz, t))
                    dt = max(0.05, t - pt)
                    vx, vz = (ux - px) / dt, (uz - pz) / dt
                    unit_prev[uid] = (ux, uz, t)
                    units.append({
                        "id": uid,
                        "x": round(ux),
                        "z": round(uz),
                        "c": c,
                        "template": u.type(),
                    })
                    if c in ("civil_centre", "building"):
                        ws_buildings.append({
                            "id": uid, "kind": building_kind(u.type()),
                            "x": ux, "z": uz, "hp": 1.0,
                        })
                    else:
                        kind = unit_kind(c)
                        ws_units.append({
                            "id": uid, "kind": kind, "cls": list(dict.fromkeys([*unit_cls_tokens(kind), *hr.template_class_tokens(u.type())])),
                            "x": ux, "z": uz, "hp": 1.0, "vx": vx, "vz": vz,
                        })
                mil = sum(1 for u in units if u["c"] in ("infantry", "cavalry"))
                snap["factions"][p] = {
                    **f,
                    "units": units,
                    "military": mil,
                    "pop": pl.get("popCount"),
                    "res": {k: round(v) for k, v in pl.get("resourceCounts", {}).items()},
                    "state": pl.get("state"),
                    "enemies": [FACTIONS[i]["name"] for i, e in enumerate(pl.get("isEnemy", [])) if e and i in FACTIONS],
                }
                snap["teams"].append({
                    "player": p,
                    "team": f["slug"],
                    "slug": f["slug"],
                    "name": f["name"],
                    "civ": f["civ"],
                    "color": f["color"],
                    "res": snap["factions"][p]["res"],
                    "pop": pl.get("popCount") or 0,
                    "popLimit": pl.get("popLimit") or 0,
                    "phase": "village",
                    "units": ws_units,
                    "buildings": ws_buildings,
                    "state": pl.get("state") or "active",
                    "stats": {},
                    "diplomacy": {},
                })
            js = (
                "(function(){let rm=Engine.QueryInterface(SYSTEM_ENTITY, IID_RangeManager); let o={};"
                f"for (let p of {list(FACTIONS)}) {{ o[p]={{}}; for (let q of {list(FACTIONS)}) {{ if(q==p) continue;"
                " for (let e of rm.GetEntitiesByPlayer(q)) { let v=rm.GetLosVisibility(e,p); if(v!='hidden') o[p][e]=v; } } } return o;})()"
            )
            vis = g.evaluate(js)
            snap["vis"] = {int(p): {int(e): v for e, v in d.items()} for p, d in vis.items()}
            snap["visibility"] = {str(p): {str(e): v for e, v in d.items()} for p, d in snap["vis"].items()}
            snap["gather"] = {p: gather_hints(s, p) for p in FACTIONS}
            snap["mapSize"] = size
            try:
                team_nodes, spec_payload, spec_rows = refresh_nodes(g, t)
            except Exception as e:
                record_error(0, "engine", f"resource nodes failed: {e}", {"exc": str(e)}, t)
                team_nodes, spec_payload, spec_rows = (
                    {},
                    {"full": True, "rows": [], "removed": []},
                    [],
                )
            snap["team_nodes"] = team_nodes
            snap["map"] = {
                "size": size,
                "name": "Mainland Giant",
                "nodes": spec_payload,
                "scenery": spec_rows,
            }
            snap["scenery"] = spec_rows
            snap["feed"] = list(feed)[:80]
            latest["snap"] = snap
            positions_log = dict(prev_centroid)
            push(snap)
            w = victor_from_state(s)
            sampling = hr.needs_engine_stats(HISTORY.last_t, t, HISTORY.every_s, w is not None)
            stats_now = engine_stats(g) if sampling and HISTORY.active else None
            if sampling and HISTORY.active and not stats_now:
                log.warning("engine statistics empty at t=%.1f; history stats use fallback counts", t)
            HISTORY.sample(t, hr.views_from_snap(snap, stats_now), force=w is not None)
            if w is not None:
                t = s.data["timeElapsed"] / 1000
                CONTROL.won(FACTIONS[w]["name"])
                match_ended["ended"] = True
                match_ended["winner"] = FACTIONS[w]["name"]
                match_ended["t"] = round(t, 1)
                record_error(
                    0, "engine", f"match ended — winner: {FACTIONS[w]['name']}",
                    {"winner_player": w, "winner": FACTIONS[w]["name"]}, t,
                )
                say(0, "victory", f"{FACTIONS[w]['name']} wins", t)
                finish_history(FACTIONS[w]["slug"])
                shown = (CONTROL.snapshot().phase, cur.paused, cur.speed)
                publish_control(CONTROL.snapshot())
        time.sleep(mc.pace_sleep(pace, time.monotonic(), s.data["timeElapsed"] / 1000))




class OrderBody(BaseModel):
    orders: list[dict]
    note: str | None = None


app = FastAPI()
if MEDIA_DIR.is_dir():
    app.mount("/media/three-team-play", StaticFiles(directory=str(MEDIA_DIR)), name="proof-media")
if LOGS_WWW.is_dir():
    app.mount("/logs", StaticFiles(directory=str(LOGS_WWW), html=True), name="logs-www")


@app.on_event("startup")
async def start() -> None:
    loop_ref["loop"] = asyncio.get_running_loop()
    start_admin(CONTROL, os.environ.get("ARENA_ADMIN_HOST", "127.0.0.1"), int(os.environ.get("ARENA_ADMIN_PORT", "8200")))
    threading.Thread(target=game_thread, daemon=True).start()


@app.get("/")
@app.get("/team/{tid}")
async def page(tid: int = 0):
    if tid not in (0, *FACTIONS):
        return JSONResponse({"error": "no such player"}, status_code=404)
    return FileResponse(WEB)


def team_for_key(key: str) -> int | None:
    if key == SPECTATOR:
        return 0
    return next((p for p, k in KEYS.items() if k == key), None)


@app.get("/api/state")
async def api_state(key: str):
    t = team_for_key(key)
    if t is None:
        return JSONResponse({"error": "unknown key"}, status_code=404)
    if not latest["snap"]:
        return JSONResponse({"error": "no snap yet", "errors": errors_for(t), "feed": []}, status_code=503)
    out = view_for(copy.deepcopy(latest["snap"]), t) or {}
    out["errors"] = errors_for(t)
    out["feed"] = [
        e for e in list(feed)
        if t == 0 or e.get("player") in (t, 0)
    ][:80]
    return out


@app.get("/api/errors")
async def api_errors(key: str, since: int = 0):
    """Pollable error events: rejected orders, engine, sandbox, invalid bot. Team-scoped."""
    t = team_for_key(key)
    if t is None:
        return JSONResponse({"error": "unknown key"}, status_code=404)
    items = errors_for(t, since=since)
    return {"team": t, "count": len(items), "errors": items}


@app.post("/api/errors")
async def api_errors_post(key: str, body: dict):
    """Agents report sandbox crash / invalid bot. Linear comes later; this is the pollable event."""
    t = team_for_key(key)
    if t is None or t == 0:
        return JSONResponse({"error": "unknown key"}, status_code=403)
    kind = body.get("kind") or "sandbox"
    if kind not in ("sandbox", "invalid_bot", "rejected_order", "engine", "runner"):
        kind = "sandbox"
    text = str(body.get("text") or "agent error")
    ev = record_error(t, kind, text, {"src": "agent", **(body.get("data") or {})})
    return {"ok": True, "id": ev["id"]}


@app.post("/api/orders")
async def api_orders(key: str, body: OrderBody):
    t = team_for_key(key)
    if t is None or t == 0:
        return JSONResponse({"error": "unknown key"}, status_code=403)
    with game_state_lock:
        owned = set(ownable_ids.get(t, set()))
    valid, err = validate_orders(t, body.orders, owned)
    if err:
        kind = "invalid_bot" if "disallowed" in err else "rejected_order"
        record_error(t, kind, err, {"orders": len(body.orders), "note": body.note})
        return JSONResponse({"error": err, "accepted": 0}, status_code=400)
    with order_lock:
        pending_orders[t].extend(valid)
    return {"accepted": len(valid), "player": t}


@app.get("/api/logs")
async def api_logs(key: str = ""):
    """JSON log index. HTML dump is GET /logs on this tailnet."""
    t = team_for_key(key) if key else 0
    if key and t is None:
        return JSONResponse({"error": "unknown key"}, status_code=404)
    return {
        "html": "/logs",
        "errors": "/api/errors?key=",
        "events": errors_for(t if key else 0)[:50],
    }


@app.get("/api/health")
async def health():
    snap = latest.get("snap") or {}
    factions = snap.get("factions") or {}
    armies = {}
    for p, f in factions.items():
        armies[str(p)] = {
            "name": f.get("name"),
            "military": f.get("military"),
            "pop": f.get("pop"),
            "state": f.get("state"),
        }
    eng = "pyrogenesis" if snap else "starting"
    return {
        "ok": True,
        "engine": eng,
        "has_snap": bool(snap),
        "teams": len(FACTIONS),
        "t": snap.get("t"),
        "armies": armies,
        "moved": positions_log,
        "match": match_ended,
        "victor": match_ended.get("winner"),
        "simRate": CONTROL.snapshot().speed,
        "control": CONTROL.status(),
    }


@app.websocket("/ws")
async def ws(w: WebSocket, key: str = ""):
    team = team_for_key(key)
    await w.accept()
    if team is None:
        await w.close()
        return
    clients[w] = team
    if latest.get("scenery"):
        await w.send_text(json.dumps({"type": "scenery", **latest["scenery"]}))
    if latest.get("snap"):
        m = view_for(copy.deepcopy(latest["snap"]), team)
        if m:
            await w.send_text(json.dumps(m))
    for ev in reversed(feed):
        m = view_for({"type": "event", "event": ev}, team)
        if m:
            await w.send_text(json.dumps(m))
    try:
        while True:
            await w.receive_text()
    except WebSocketDisconnect:
        clients.pop(w, None)


if __name__ == "__main__":
    _write_keys(KEYS, SPECTATOR)
    print("keys:", KEYS_PATH)
    print("spectator:", f"/?key={SPECTATOR}")
    for p, k in KEYS.items():
        print(FACTIONS[p]["name"], f"/team/{p}?key={k}", f"state /api/state?key={k}")
    uvicorn.run(app, host=os.environ.get("ARENA_RUNNER_BIND", "127.0.0.1"), port=int(os.environ.get("PORT", "8000")), log_level="warning")