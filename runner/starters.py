"""Built-in bots used when faction folders are not present yet.

WS3 owns `starter_economy` / `starter_rush` / `starter_turtle`. These names
stay out of that set so a later merge does not collide.
"""

from __future__ import annotations

import math
from typing import Any, Callable

View = dict[str, Any]
OrderList = list[dict[str, Any]]
BotFn = Callable[[View], OrderList]


def idle(view: View) -> OrderList:
    del view
    return []


def wander(view: View) -> OrderList:
    units = list(view.get("units") or [])
    if not units:
        return []
    ids = [int(u["id"]) for u in units[:12] if "id" in u]
    if not ids:
        return []
    game_s = float(view.get("t") or 0)
    x = 200 + 80 * math.cos(game_s / 8.0)
    z = 200 + 80 * math.sin(game_s / 8.0)
    return [{"type": "walk", "entities": ids, "x": x, "z": z, "queued": False}]


BUILTINS: dict[str, BotFn] = {
    "idle": idle,
    "wander": wander,
    "starter": idle,
}


def get_builtin(name: str) -> BotFn | None:
    return BUILTINS.get(name)
