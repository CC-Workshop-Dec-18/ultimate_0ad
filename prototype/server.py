"""Prototype: runner + live dashboard. One process on the workshop desktop."""
import asyncio, json, math, threading, time, collections
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
import uvicorn, zero_ad

CFG = open('/tmp/0adsrc/source/tools/rlclient/python/samples/arcadia.json').read()
FACTIONS = {1: {"name": "Sparta", "color": "#D9561F"}, 2: {"name": "Gaul", "color": "#2F6FDE"}}
import secrets
KEYS = {p: secrets.token_urlsafe(6) for p in FACTIONS}; SPECTATOR = secrets.token_urlsafe(6)
clients, latest, feed = {}, {"snap": None}, collections.deque(maxlen=200)   # ws -> team (0 = spectator)
loop_ref = {}

def say(player, kind, text, t):
    ev = {"player": player, "kind": kind, "text": text, "t": round(t)}
    feed.appendleft(ev); push({"type": "event", "event": ev})

def push(msg):
    lp = loop_ref.get("loop")
    if lp: asyncio.run_coroutine_threadsafe(broadcast(msg), lp)

def view_for(msg, team):
    """Server-side fog of war: a team only ever receives its own data and what its units can see."""
    if team == 0: return msg
    if msg["type"] == "event": return msg if msg["event"]["player"] in (team, 0) else None
    if msg["type"] == "snap":
        out = {"type": "snap", "t": msg["t"], "factions": {}}
        for p, f in msg["factions"].items():
            if p == team: out["factions"][p] = f
            else:
                seen = [u for u in f["units"] if msg["vis"][team].get(u["id"]) in ("visible", "fogged")]
                out["factions"][p] = {"name": f["name"], "color": f["color"], "hidden": True,
                    "units": [{**u, "fog": msg["vis"][team][u["id"]] == "fogged"} for u in seen]}
        return out
    return msg

async def broadcast(msg):
    dead = []
    for ws, team in list(clients.items()):
        try:
            m = view_for(msg, team)
            if m is not None: await ws.send_text(json.dumps(m))
        except Exception: dead.append(ws)
    for ws in dead: clients.pop(ws, None)

def cls(t):
    for c in ("cavalry", "infantry", "female", "civil_centre"):
        if c in t: return c
    return "building" if "/" in t and ("structures" in t or "celt_" in t or "hellenic" in t) else "other"

# ---- two tiny bots (stand-ins for factions/*/general.py) ----
def army(s, p): return [u for u in s.units(owner=p) if "infantry" in u.type() or "cavalry" in u.type()]
def bot_attacker(s, p, step):
    a = army(s, p); enemy = [u for u in s.units() if u.owner() not in (0, p) and "civil_centre" in u.type()]
    if step % 50 == 0 and a and enemy:
        x, z = enemy[0].position()
        return [{"type": "attack-walk", "entities": [u.id() for u in a], "x": x, "z": z,
                 "targetClasses": {"attack": ["Unit", "Structure"]}, "queued": False, "allowCapture": False}], f"army of {len(a)} marching on the enemy capital"
    return [], None
def bot_defender(s, p, step):
    cc = [u for u in s.units(owner=p) if "civil_centre" in u.type()]
    if step % 60 == 0 and cc:
        tmpl = [u.type() for u in s.units(owner=p) if "infantry" in u.type()]
        if tmpl: return [{"type": "train", "entities": [cc[0].id()], "template": tmpl[0], "count": 2}], "training 2 spearmen at the capital"
    return [], None
BOTS = {1: bot_attacker, 2: bot_defender}

def game_thread():
    g = zero_ad.ZeroAD("http://127.0.0.1:6000")
    s = g.reset(CFG); size = s.mapSize
    scenery = [{"x": e["position"][0], "z": e["position"][1], "k": "tree" if "tree" in e["template"] else "rock"}
               for e in s.data["entities"].values() if e["owner"] == 0 and ("tree" in e["template"] or "mine" in e["template"])][::3]
    push({"type": "scenery", "size": size, "scenery": scenery}); latest["scenery"] = {"size": size, "scenery": scenery}
    for p, f in FACTIONS.items(): say(p, "runner", f"{f['name']}: general.py loaded", 0)
    prev = {}; step = 0
    while True:
        cmds, players = [], []
        for p, bot in BOTS.items():
            out, note = bot(s, p, step)
            ids = {u.id() for u in s.units(owner=p)}
            for c in out:
                if all(i in ids for i in c.get("entities", [])): cmds.append(c); players.append(p)
            if note: say(p, "bot", note, s.data["timeElapsed"] / 1000)
        s = g.step(cmds, player=players); step += 1
        if step % 3 == 0:
            t = s.data["timeElapsed"] / 1000
            snap = {"type": "snap", "t": round(t, 1), "factions": {}}
            for p, f in FACTIONS.items():
                us = s.units(owner=p); pl = s.data["players"][p]
                units = [{"id": u.id(), "x": round(u.position()[0]), "z": round(u.position()[1]), "c": cls(u.type())} for u in us]
                mil = sum(1 for u in units if u["c"] in ("infantry", "cavalry"))
                if p in prev and mil < prev[p]: say(p, "game", f"lost {prev[p]-mil} soldier(s)", t)
                if p in prev and mil > prev[p]: say(p, "game", f"{mil-prev[p]} new soldier(s) ready", t)
                prev[p] = mil
                snap["factions"][p] = {**f, "units": units, "military": mil, "pop": pl.get("popCount"),
                    "res": {k: round(v) for k, v in pl.get("resourceCounts", {}).items()},
                    "state": pl.get("state"), "enemies": [FACTIONS[i]["name"] for i, e in enumerate(pl.get("isEnemy", [])) if e and i in FACTIONS]}
            js = ("(function(){let rm=Engine.QueryInterface(SYSTEM_ENTITY, IID_RangeManager); let o={};"
                  f"for (let p of {list(FACTIONS)}) {{ o[p]={{}}; for (let q of {list(FACTIONS)}) {{ if(q==p) continue;"
                  " for (let e of rm.GetEntitiesByPlayer(q)) { let v=rm.GetLosVisibility(e,p); if(v!='hidden') o[p][e]=v; } } } return o;})()")
            vis = g.evaluate(js)
            snap["vis"] = {int(p): {int(e): v for e, v in d.items()} for p, d in vis.items()}
            latest["snap"] = snap; push(snap)
        if step % 1500 == 0:  # restart the demo match every ~5 game minutes
            s = g.reset(CFG); prev = {}; say(0, "runner", "new match", 0)

app = FastAPI()
@app.on_event("startup")
async def start():
    loop_ref["loop"] = asyncio.get_running_loop()
    threading.Thread(target=game_thread, daemon=True).start()
@app.get("/")
@app.get("/team/{tid}")
async def page(tid: int = 0): return FileResponse("web/index.html")
def team_for_key(key):
    if key == SPECTATOR: return 0
    return next((p for p, k in KEYS.items() if k == key), None)

@app.get("/api/state")
async def api_state(key: str):
    """What a team's agent reads: its own units plus what it can see. Nothing else."""
    t = team_for_key(key)
    if t is None or not latest["snap"]: return {"error": "unknown key"}
    import copy; return view_for(copy.deepcopy(latest["snap"]), t)

@app.websocket("/ws")
async def ws(w: WebSocket, key: str = ""):
    team = team_for_key(key)
    await w.accept()
    if team is None: await w.close(); return
    clients[w] = team
    if latest.get("scenery"): await w.send_text(json.dumps({"type": "scenery", **latest["scenery"]}))
    for ev in reversed(feed):
        m = view_for({"type": "event", "event": ev}, team)
        if m: await w.send_text(json.dumps(m))
    try:
        while True: await w.receive_text()
    except WebSocketDisconnect: clients.pop(w, None)

if __name__ == "__main__":
    print("spectator:", f"/?key={SPECTATOR}")
    for p, k in KEYS.items(): print(FACTIONS[p]["name"], f"/team/{p}?key={k}")
    uvicorn.run(app, host="0.0.0.0", port=8000, log_level="warning")
