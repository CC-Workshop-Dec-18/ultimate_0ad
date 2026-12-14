"""Gather, train, defend. Beats a do-nothing opponent in the toy harness."""

from __future__ import annotations

from arena import orders


def act(view):
    cmds = []
    capital = view.capital()
    point = (capital.x, capital.z) if capital is not None else (0.0, 0.0)

    idle = view.idle_workers()
    if idle:
        food = view.resources_near("food", point, 180)
        wood = view.resources_near("wood", point, 180)
        n = len(idle)
        if food and wood and n > 1:
            cmds.append(orders.gather(idle[: n // 2], food[0]))
            cmds.append(orders.gather(idle[n // 2 :], wood[0]))
        elif food:
            cmds.append(orders.gather(idle, food[0]))
        elif wood:
            cmds.append(orders.gather(idle, wood[0]))

    workers = view.units("worker")
    res = view.me.resources
    if capital is not None and view.me.pop < view.me.pop_limit:
        # Keep a stockpile so gathering stays ahead of training.
        if res.get("food", 0) >= 100 and len(workers) < 10:
            cmds.append(orders.train(capital, "worker", 1))
        elif res.get("food", 0) >= 120 and res.get("wood", 0) >= 120:
            cmds.append(orders.train(capital, "spearman", 1))

    army = view.units("infantry") + view.units("cavalry")
    visible = [e for e in view.enemies() if not e.fogged]
    if army and visible:
        target = visible[0]
        cmds.append(orders.attack_move(army, target.x, target.z))
    elif army and capital is not None:
        cmds.append(orders.stance(army, "defensive"))
        cmds.append(orders.walk(army, capital.x, capital.z))

    return cmds
