"""Train military and march on the first visible enemy."""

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
        if food:
            cmds.append(orders.gather(idle[: max(1, len(idle) // 3)], food[0]))
        wood_workers = idle[max(1, len(idle) // 3) :] if food else idle
        if wood and wood_workers:
            cmds.append(orders.gather(wood_workers, wood[0]))
        elif wood and not food:
            cmds.append(orders.gather(idle, wood[0]))

    if capital is not None and view.me.pop < view.me.pop_limit:
        res = view.me.resources
        if res.get("food", 0) >= 50 and res.get("wood", 0) >= 50:
            cmds.append(orders.train(capital, "spearman", 1))

    army = view.units("infantry") + view.units("cavalry")
    if army:
        cmds.append(orders.stance(army, "aggressive"))
        visible = [e for e in view.enemies() if not e.fogged]
        if visible:
            target = visible[0]
            cmds.append(orders.attack_move(army, target.x, target.z))
        elif capital is not None:
            cmds.append(orders.attack_move(army, capital.x + 80, capital.z + 80))

    return cmds
