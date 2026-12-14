"""Bot subprocess entry: load ``general.act`` and serve ticks over stdin/stdout."""

from __future__ import annotations

import importlib.util
import os
import resource
import sys
import traceback
from pathlib import Path
from typing import Any, Callable

# Restrictions go on before the faction module is imported.
from arena.restrict import apply_restrictions  # noqa: E402

apply_restrictions()

from arena.orders import Order  # noqa: E402
from arena.protocol import ProtocolClosed, read_message, write_message  # noqa: E402
from arena.view import View  # noqa: E402


def _apply_memory_limit() -> None:
    raw = os.environ.get("ARENA_MEMORY_BYTES")
    if not raw:
        return
    try:
        limit = int(raw)
    except ValueError:
        return
    try:
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    except (ValueError, resource.error, OSError):
        pass


def _load_act(faction_dir: Path) -> Callable[[View], list[Any]]:
    path = faction_dir / "general.py"
    if not path.is_file():
        raise FileNotFoundError(f"missing {path}")
    spec = importlib.util.spec_from_file_location("general", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules["general"] = module
    spec.loader.exec_module(module)
    act = getattr(module, "act", None)
    if not callable(act):
        raise TypeError(f"{path} does not define act(view)")
    return act


def _finalize(raw: Any, view: View) -> list[dict[str, Any]]:
    if raw is None:
        items = []
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        raise TypeError("act() must return a list of orders")
    out: list[dict[str, Any]] = []
    civ = view.me.civ
    for item in items:
        if isinstance(item, Order):
            out.append(item.to_engine(civ=civ, view=view))
        elif isinstance(item, dict):
            out.append(dict(item))
        else:
            raise TypeError(f"order is not an Order or dict: {type(item)!r}")
    return out


def serve(act: Callable[[View], list[Any]], stdin: Any, stdout: Any) -> None:
    write_message(stdout, {"type": "ready"})
    while True:
        try:
            msg = read_message(stdin)
        except ProtocolClosed:
            return
        if not isinstance(msg, dict):
            write_message(stdout, {"type": "error", "error": "message is not an object"})
            continue
        op = msg.get("type") or msg.get("op")
        if op == "shutdown":
            return
        if op != "tick":
            write_message(stdout, {"type": "error", "error": f"unknown op {op!r}"})
            continue
        state = dict(msg.get("view") or {})
        incoming_memory = msg.get("memory")
        if isinstance(incoming_memory, dict):
            state["memory"] = incoming_memory
        elif "memory" not in state or not isinstance(state.get("memory"), dict):
            state["memory"] = {}
        try:
            view = View.from_state(state)
            orders = _finalize(act(view), view)
            write_message(
                stdout,
                {
                    "type": "result",
                    "orders": orders,
                    "logs": list(view._logs),
                    "memory": view.memory,
                },
            )
        except Exception as exc:  # noqa: BLE001 — bot code is untrusted
            write_message(
                stdout,
                {
                    "type": "error",
                    "error": f"{type(exc).__name__}: {exc}",
                    "trace": traceback.format_exc()[-2000:],
                },
            )


def main() -> None:
    _apply_memory_limit()
    # Keep the protocol on a dedicated fd pair so print() cannot corrupt frames.
    stdout_fd = os.dup(sys.stdout.fileno())
    stdin_fd = os.dup(sys.stdin.fileno())
    sys.stdout.flush()
    sys.stderr.flush()
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    prot_in = os.fdopen(stdin_fd, "rb", buffering=0)
    prot_out = os.fdopen(stdout_fd, "wb", buffering=0)

    faction_dir = Path(os.environ.get("ARENA_FACTION_DIR") or os.getcwd())
    act = _load_act(faction_dir)
    serve(act, prot_in, prot_out)


if __name__ == "__main__":
    main()
