"""Hold the civic centre: gather, train, defensive stance, retreat, towers."""

from __future__ import annotations

from arena import orders


def act(view):
    cmds = []
    capital = view.capital()
    point = (capital.x, capital.z) if capital is not None else (0.0, 0.0)

    idle = view.idle_workers()
    if idle:
        food = view.resources_near("food", point, 140)
        wood = view.resources_near("wood", point, 140)
        stone = view.resources_near("stone", point, 140)
        n = len(idle)
        if food:
            cmds.append(orders.gather(idle[: max(1, n // 2)], food[0]))
        rest = idle[max(1, n // 2) :] if food else idle
        if wood and rest:
            cmds.append(orders.gather(rest[: max(1, len(rest) // 2)], wood[0]))
        stone_workers = rest[max(1, len(rest) // 2) :] if wood and rest else rest
        if stone and stone_workers:
            cmds.append(orders.gather(stone_workers, stone[0]))
        elif wood and not food:
            cmds.append(orders.gather(idle, wood[0]))

    res = view.me.resources
    if capital is not None and view.me.pop < view.me.pop_limit:
        workers = view.units("worker")
        if res.get("food", 0) >= 50 and len(workers) < 10:
            cmds.append(orders.train(capital, "worker", 1))
        elif res.get("food", 0) >= 50 and res.get("wood", 0) >= 50:
            cmds.append(orders.train(capital, "spearman", 1))

    army = view.units("infantry") + view.units("cavalry")
    if army:
        cmds.append(orders.stance(army, "defensive"))
        cmds.append(orders.retreat(army))

    builders = view.idle_workers()
    if capital is not None and builders and res.get("stone", 0) >= 100 and res.get("wood", 0) >= 100:
        cmds.append(orders.build(builders[:3], "tower", capital.x + 18, capital.z + 18))

    return cmds
