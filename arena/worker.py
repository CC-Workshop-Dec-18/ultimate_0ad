"""Bot subprocess entry: load ``strategy.act`` (or an old ``general.act``) and serve ticks over stdin/stdout."""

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

from arena.bot_file import BOT_FILE, find_bot_file  # noqa: E402
from arena.orders import Order  # noqa: E402
from arena.protocol import ProtocolClosed, read_message, write_message  # noqa: E402
from arena.view import View  # noqa: E402


def _apply_memory_limit() -> None:
    """Cap address space at ``ARENA_MEMORY_BYTES`` (if set) and disable core dumps."""
    raw_limit = os.environ.get("ARENA_MEMORY_BYTES")
    if not raw_limit:
        return
    try:
        limit_bytes = int(raw_limit)
    except ValueError:
        return
    try:
        resource.setrlimit(resource.RLIMIT_AS, (limit_bytes, limit_bytes))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    except (ValueError, resource.error, OSError):
        pass


def _load_act(faction_dir: Path) -> Callable[[View], list[Any]]:
    """Import ``strategy.py`` (or an old ``general.py``) from ``faction_dir`` and return its ``act``."""
    path = find_bot_file(faction_dir)
    if path is None:
        raise FileNotFoundError(f"missing {faction_dir / BOT_FILE}")
    module_name = path.stem
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    act = getattr(module, "act", None)
    if not callable(act):
        raise TypeError(f"{path} does not define act(view)")
    return act


def engine_commands(returned: Any, view: View) -> list[dict[str, Any]]:
    """Turn what ``act`` returned (``None`` or a list of ``Order``/dict) into engine commands."""
    if returned is None:
        items = []
    elif isinstance(returned, (list, tuple)):
        items = list(returned)
    else:
        raise TypeError("act() must return a list of orders")
    commands: list[dict[str, Any]] = []
    for item in items:
        if isinstance(item, Order):
            commands.append(item.to_engine(civ=view.me.civ, view=view))
        elif isinstance(item, dict):
            commands.append(dict(item))
        else:
            raise TypeError(f"order is not an Order or dict: {type(item)!r}")
    return commands


def serve(act: Callable[[View], list[Any]], stdin: Any, stdout: Any) -> None:
    """Answer ``tick`` messages with ``result``/``error`` frames until ``shutdown`` or EOF."""
    write_message(stdout, {"type": "ready"})
    while True:
        try:
            message = read_message(stdin)
        except ProtocolClosed:
            return
        if not isinstance(message, dict):
            write_message(stdout, {"type": "error", "error": "message is not an object"})
            continue
        operation = message.get("type") or message.get("op")
        if operation == "shutdown":
            return
        if operation != "tick":
            write_message(stdout, {"type": "error", "error": f"unknown op {operation!r}"})
            continue
        state = dict(message.get("view") or {})
        incoming_memory = message.get("memory")
        if isinstance(incoming_memory, dict):
            state["memory"] = incoming_memory
        elif "memory" not in state or not isinstance(state.get("memory"), dict):
            state["memory"] = {}
        try:
            view = View.from_state(state)
            orders = engine_commands(act(view), view)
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
    saved_stdout_descriptor = os.dup(sys.stdout.fileno())
    saved_stdin_descriptor = os.dup(sys.stdin.fileno())
    sys.stdout.flush()
    sys.stderr.flush()
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    protocol_in = os.fdopen(saved_stdin_descriptor, "rb", buffering=0)
    protocol_out = os.fdopen(saved_stdout_descriptor, "wb", buffering=0)

    faction_dir = Path(os.environ.get("ARENA_FACTION_DIR") or os.getcwd())
    act = _load_act(faction_dir)
    serve(act, protocol_in, protocol_out)


if __name__ == "__main__":
    main()
