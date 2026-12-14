"""A bot that satisfies the WS8 smoke: imports, act(view) -> list, allowed orders only."""


def act(view):
    _ = view.me, view.t, view.memory
    return []
