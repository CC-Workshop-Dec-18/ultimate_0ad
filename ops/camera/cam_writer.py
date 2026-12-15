#!/usr/bin/env python3
"""Write the live fight target for the native 0 A.D. camera session script.

Reads the runner's /api/state, picks the most interesting point (clash / raid
/ march / army / base) and writes it to the user mod so the in-engine session
script (gui/session/z_arena_camera.js) pans the camera there with
Engine.CameraMoveTo — no mouse, no focus stealing, no workspace switch.

Replaces the XTest-based cam_follow.py (which moved the cursor and clicked).
"""
from __future__ import annotations

import json
import math
import time
import urllib.request
from pathlib import Path

STATE = "http://127.0.0.1:8000/api/state?key=KYUPb79V2Us"
HEALTH = "http://127.0.0.1:8000/api/health"
TARGET = Path.home() / ".local/share/0ad/mods/user/gui/session/arena_cam_target.json"

CLASH_R = 220.0
# +Z is north. Nudge the look-at point south so the fight sits in the upper frame.
SOUTH = 150.0


def get_json(url: str):
    with urllib.request.urlopen(url, timeout=3) as r:
        return json.loads(r.read())


def units_of(st, pid, kinds):
    fac = (st.get("factions") or {}).get(str(pid)) or {}
    out = []
    for u in fac.get("units") or []:
        if u.get("c") in kinds and u.get("x") is not None and u.get("z") is not None:
            out.append(u)
    return out


def centroid(us):
    return (sum(u["x"] for u in us) / len(us), sum(u["z"] for u in us) / len(us))


def closest_pair(a, b):
    best = None
    for ua in a:
        for ub in b:
            d = math.hypot(ua["x"] - ub["x"], ua["z"] - ub["z"])
            if best is None or d < best[0]:
                best = (d, ua, ub)
    return best


def pick(st):
    mil1 = units_of(st, 1, ("infantry", "cavalry"))
    mil2 = units_of(st, 2, ("infantry", "cavalry"))
    civ1 = units_of(st, 1, ("female",))
    civ2 = units_of(st, 2, ("female",))
    cc1 = units_of(st, 1, ("civil_centre",))
    cc2 = units_of(st, 2, ("civil_centre",))
    all1 = mil1 or civ1 or cc1
    all2 = mil2 or civ2 or cc2

    if mil1 and mil2:
        hit = closest_pair(mil1, mil2)
        if hit and hit[0] <= CLASH_R:
            d, ua, ub = hit
            return ((ua["x"] + ub["x"]) / 2, (ua["z"] + ub["z"]) / 2, "clash", d)
        raid = None
        if mil1 and (civ2 or cc2 or all2):
            raid = closest_pair(mil1, civ2 or cc2 or all2)
        if mil2 and (civ1 or cc1 or all1):
            r2 = closest_pair(mil2, civ1 or cc1 or all1)
            if raid is None or (r2 and r2[0] < raid[0]):
                raid = r2
        if raid and raid[0] <= CLASH_R:
            d, ua, ub = raid
            return ((ua["x"] + ub["x"]) / 2, (ua["z"] + ub["z"]) / 2, "raid", d)
        c1, c2 = centroid(mil1), centroid(mil2)
        d1 = math.hypot(c1[0] - cc1[0]["x"], c1[1] - cc1[0]["z"]) if cc1 else 0
        d2 = math.hypot(c2[0] - cc2[0]["x"], c2[1] - cc2[0]["z"]) if cc2 else 0
        if d1 >= d2:
            return (c1[0], c1[1], "march-sparta", d1)
        return (c2[0], c2[1], "march-gaul", d2)

    if mil2 and (civ1 or cc1):
        hit = closest_pair(mil2, civ1 or cc1)
        if hit:
            d, ua, ub = hit
            if d <= CLASH_R:
                return ((ua["x"] + ub["x"]) / 2, (ua["z"] + ub["z"]) / 2, "raid", d)
            return (ua["x"], ua["z"], "march-gaul", d)
    if mil1 and (civ2 or cc2):
        hit = closest_pair(mil1, civ2 or cc2)
        if hit:
            d, ua, ub = hit
            if d <= CLASH_R:
                return ((ua["x"] + ub["x"]) / 2, (ua["z"] + ub["z"]) / 2, "raid", d)
            return (ua["x"], ua["z"], "march-sparta", d)
    if mil1:
        c = centroid(mil1)
        return (c[0], c[1], "army-sparta", 0)
    if mil2:
        c = centroid(mil2)
        return (c[0], c[1], "army-gaul", 0)
    if cc1:
        return (cc1[0]["x"], cc1[0]["z"], "base-sparta", 0)
    if cc2:
        return (cc2[0]["x"], cc2[0]["z"], "base-gaul", 0)
    return None


def main():
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    last = None
    while True:
        try:
            h = get_json(HEALTH)
            if (h.get("match") or {}).get("ended") or h.get("victor"):
                if last == "ended":
                    # already reported this end; idle until the next match
                    time.sleep(2.0)
                    continue
                last = "ended"
                print("match over; idling for next match", flush=True)
                # drop the stale target so the engine recentres on the new match
                try:
                    TARGET.unlink(missing_ok=True)
                except OSError:
                    pass
                time.sleep(2.0)
                continue
            st = get_json(STATE)
            tgt = pick(st)
            if tgt:
                x, z, kind, dist = tgt
                key = (round(x / 20), round(z / 20), kind.split("-")[0])
                if key != last:
                    TARGET.write_text(json.dumps({
                        "x": round(x, 1),
                        "z": round(z - SOUTH, 1),
                        "kind": kind,
                        "t": int(time.time()),
                    }))
                    print("target", kind, round(x, 1), round(z, 1), "d", round(dist, 1), flush=True)
                    last = key
        except Exception as e:
            print("err", e, flush=True)
        time.sleep(0.7)


if __name__ == "__main__":
    main()
