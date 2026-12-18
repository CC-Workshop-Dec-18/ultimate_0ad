"""Sandbox child: length-prefixed JSON in, `act(view)` out.

Used by the stub adapter. WS3's worker is ``arena.worker``; this remains the
fallback when that package is not on the tree.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any


class DictView(dict):
    """dict that also supports attribute access, for bots that use `view.me`."""

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc

    def __setattr__(self, name: str, value: Any) -> None:
        if name.startswith("_"):
            super().__setattr__(name, value)
        else:
            self[name] = value


def _wrap(value: Any) -> Any:
    if isinstance(value, dict):
        return DictView({k: _wrap(v) for k, v in value.items()})
    if isinstance(value, list):
        return [_wrap(v) for v in value]
    return value


def _load_act(path: Path):
    import importlib.util

    spec = importlib.util.spec_from_file_location("faction_strategy", path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    act = getattr(module, "act", None)
    if not callable(act):
        raise SystemExit(f"{path} has no act()")
    return act


def main(argv: list[str] | None = None) -> int:
    from runner.bot_io import read_msg, write_msg

    args = argv if argv is not None else sys.argv[1:]
    if not args:
        print("usage: python -m runner.worker path/to/strategy.py", file=sys.stderr)
        return 2
    act = _load_act(Path(args[0]))
    memory: dict[str, Any] = {}
    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer
    while True:
        try:
            message = read_msg(stdin)
        except EOFError:
            return 0
        op = message.get("op")
        if op == "shutdown":
            return 0
        if op == "reset_memory":
            memory = {}
            write_msg(stdout, {"ok": True})
            continue
        if op != "act":
            write_msg(stdout, {"orders": [], "error": f"unknown op {op!r}"})
            continue
        view = _wrap(message.get("view") or {})
        view["memory"] = memory
        log: list[str] = []

        def _log(text: str) -> None:
            log.append(str(text))

        view["log"] = _log
        try:
            orders = act(view)
        except Exception as exc:  # noqa: BLE001 — bot code
            write_msg(
                stdout,
                {"orders": [], "error": f"{type(exc).__name__}: {exc}", "log": log},
            )
            continue
        memory = dict(view.get("memory") or memory)
        write_msg(stdout, {"orders": _plain(orders), "log": log, "error": None})


def _plain(orders: Any) -> Any:
    import json

    return json.loads(json.dumps(orders, default=lambda o: getattr(o, "__dict__", str(o))))


if __name__ == "__main__":
    raise SystemExit(main())
