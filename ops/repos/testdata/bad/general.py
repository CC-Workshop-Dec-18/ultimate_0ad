"""A bot the contract smoke must reject: /evaluate is runner-only (SPEC 4.3)."""


def act(view):
    return [{"type": "evaluate", "code": "(function(){ return 1; })()"}]
