"""Stub bot I/O until WS3's ``runner.sandbox`` package is on the tree.

WS3 owns ``runner/sandbox/`` (BotSandbox, bwrap). This file must not be named
``sandbox.py`` or it shadows that package. Protocol here is length-prefixed
JSON for the fallback worker; WS3's framing lives in ``arena.protocol``.
"""

from __future__ import annotations

import json
import os
import select
import struct
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, BinaryIO

from arena.bot_file import resolve_bot_file
from runner.config import MatchConfig, TeamConfig
from runner.starters import BotFn, get_builtin

MAX_MESSAGE = 1_000_000


def write_msg(stream: BinaryIO, value: Any) -> None:
    data = json.dumps(value, separators=(",", ":")).encode("utf-8")
    if len(data) > MAX_MESSAGE:
        raise ValueError("outbound sandbox message too large")
    stream.write(struct.pack(">I", len(data)))
    stream.write(data)
    stream.flush()


def read_msg(stream: BinaryIO, max_size: int = MAX_MESSAGE) -> Any:
    header = _read_exact(stream, 4)
    (n,) = struct.unpack(">I", header)
    if n > max_size:
        raise ValueError("inbound sandbox message too large")
    payload = _read_exact(stream, n)
    return json.loads(payload.decode("utf-8"))


def _read_exact(stream: BinaryIO, size: int) -> bytes:
    buffer = b""
    while len(buffer) < size:
        chunk = stream.read(size - len(buffer))
        if not chunk:
            raise EOFError("sandbox pipe closed")
        buffer += chunk
    return buffer


@dataclass(frozen=True)
class ActResult:
    orders: Any
    error: str | None = None
    elapsed_ms: float = 0.0
    timed_out: bool = False
    crashed: bool = False
    log: list[str] = field(default_factory=list)

    @property
    def failed(self) -> bool:
        return bool(self.error or self.timed_out or self.crashed)


class Sandbox:
    """One long-lived bot. Subclasses implement `act` / `shutdown` / `reload`."""

    sha: str = "stub"
    kind: str = "stub"

    def act(self, view: dict[str, Any], budget_ms: int = 150) -> ActResult:
        raise NotImplementedError

    def reset_memory(self) -> None:
        return None

    def shutdown(self) -> None:
        return None


class InProcessSandbox(Sandbox):
    """Call a Python function with a wall-clock budget (no hard kill)."""

    kind = "inprocess"

    def __init__(self, fn: BotFn, sha: str = "builtin"):
        self.fn = fn
        self.sha = sha
        self.memory: dict[str, Any] = {}

    def act(self, view: dict[str, Any], budget_ms: int = 150) -> ActResult:
        payload = dict(view)
        payload["memory"] = self.memory
        box: dict[str, Any] = {}

        def run() -> None:
            try:
                box["orders"] = self.fn(payload)
            except Exception as exc:  # noqa: BLE001 — bot code
                box["error"] = f"{type(exc).__name__}: {exc}"

        started_s = time.monotonic()
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        thread.join(budget_ms / 1000.0)
        elapsed = (time.monotonic() - started_s) * 1000.0
        if thread.is_alive():
            return ActResult([], error="budget exceeded", elapsed_ms=elapsed, timed_out=True)
        if "error" in box:
            return ActResult([], error=box["error"], elapsed_ms=elapsed, crashed=True)
        self.memory = payload.get("memory") or self.memory
        return ActResult(box.get("orders") or [], elapsed_ms=elapsed)

    def reset_memory(self) -> None:
        self.memory = {}


class SubprocessSandbox(Sandbox):
    """Length-prefixed JSON child. Timeout kills the process (stub hard-kill)."""

    kind = "subprocess"

    def __init__(self, proc: subprocess.Popen[bytes], sha: str, strategy: Path):
        self.proc = proc
        self.sha = sha
        self.strategy = strategy
        self._lock = threading.Lock()

    def act(self, view: dict[str, Any], budget_ms: int = 150) -> ActResult:
        with self._lock:
            if self.proc.poll() is not None:
                return ActResult([], error="bot process dead", crashed=True)
            assert self.proc.stdin is not None
            assert self.proc.stdout is not None
            started_s = time.monotonic()
            try:
                write_msg(self.proc.stdin, {"op": "act", "view": view})
            except (BrokenPipeError, OSError) as exc:
                return ActResult([], error=str(exc), crashed=True)
            if not _wait_readable(self.proc.stdout, budget_ms / 1000.0):
                self._kill()
                return ActResult(
                    [],
                    error="budget exceeded",
                    elapsed_ms=(time.monotonic() - started_s) * 1000.0,
                    timed_out=True,
                    crashed=True,
                )
            try:
                message = read_msg(self.proc.stdout)
            except (EOFError, ValueError, json.JSONDecodeError) as exc:
                self._kill()
                return ActResult([], error=str(exc), crashed=True)
            elapsed = (time.monotonic() - started_s) * 1000.0
            error = message.get("error")
            if error:
                return ActResult([], error=str(error), elapsed_ms=elapsed, crashed=True)
            return ActResult(
                message.get("orders") or [],
                elapsed_ms=elapsed,
                log=list(message.get("log") or []),
            )

    def reset_memory(self) -> None:
        with self._lock:
            if self.proc.poll() is not None or self.proc.stdin is None:
                return
            try:
                write_msg(self.proc.stdin, {"op": "reset_memory"})
            except OSError:
                return

    def shutdown(self) -> None:
        with self._lock:
            if self.proc.poll() is not None:
                return
            try:
                if self.proc.stdin:
                    write_msg(self.proc.stdin, {"op": "shutdown"})
            except OSError:
                pass
            self._kill()

    def _kill(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
        for stream in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass


def _wait_readable(stream: BinaryIO, timeout: float) -> bool:
    raw = getattr(stream, "raw", stream)
    fd = getattr(raw, "fileno", lambda: None)()
    if fd is None:
        return True
    ready, _, _ = select.select([fd], [], [], timeout)
    return bool(ready)


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _faction_strategy(team: TeamConfig, root: Path | None = None) -> Path | None:
    """The team's strategy.py (or an old general.py): its faction_dir (file or folder), else factions/<slug>/."""
    root = root or _repo_root()
    candidates = []
    if team.faction_dir:
        candidates.append(Path(team.faction_dir))
    candidates.append(root / "factions" / team.slug)
    for path in candidates:
        found = resolve_bot_file(path if path.is_absolute() else root / path)
        if found is not None:
            return found
    return None


def open_sandbox(
    team: TeamConfig,
    config: MatchConfig | None = None,
    *,
    sha: str | None = None,
    builtin_override: BotFn | None = None,
    prefer_subprocess: bool = True,
) -> Sandbox:
    """Open a sandbox for this team. WS3 may wrap the same call with bwrap."""
    del config
    if builtin_override is not None:
        return InProcessSandbox(builtin_override, sha or "inject")

    strategy = _faction_strategy(team)
    if strategy is not None:
        resolved_sha = sha or _file_sha(strategy)
        if prefer_subprocess:
            proc = _spawn_worker(strategy)
            return SubprocessSandbox(proc, resolved_sha, strategy)
        fn = _load_act(strategy)
        return InProcessSandbox(fn, resolved_sha)

    fn = get_builtin(team.bot) or get_builtin("idle")
    assert fn is not None
    return InProcessSandbox(fn, sha or f"builtin:{team.bot}")


def _spawn_worker(strategy: Path) -> subprocess.Popen[bytes]:
    root = _repo_root()
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(
        [str(root), env.get("PYTHONPATH", "")]
    ).rstrip(os.pathsep)
    return subprocess.Popen(
        [sys.executable, "-m", "runner.worker", str(strategy)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        cwd=str(root),
        env=env,
    )


def _file_sha(path: Path) -> str:
    import hashlib

    return hashlib.sha1(path.read_bytes()).hexdigest()[:12]


def _load_act(strategy: Path) -> BotFn:
    import importlib.util

    spec = importlib.util.spec_from_file_location(f"faction_{strategy.parent.name}", strategy)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {strategy}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    act = getattr(module, "act", None)
    if not callable(act):
        raise ImportError(f"{strategy} has no act()")
    return act  # type: ignore[return-value]


class WS3Sandbox(Sandbox):
    """Adapt WS3 ``BotSandbox.decide`` to the runner's ``act`` interface."""

    kind = "ws3"

    def __init__(self, inner: Any, sha: str):
        self.inner = inner
        self.sha = sha

    def act(self, view: dict[str, Any], budget_ms: int = 150) -> ActResult:
        del budget_ms
        result = self.inner.decide(view)
        dropped = bool(getattr(result, "dropped", False))
        reason = getattr(result, "reason", None)
        return ActResult(
            getattr(result, "orders", None) or [],
            error=str(reason) if dropped else None,
            elapsed_ms=float(getattr(result, "elapsed_ms", 0.0) or 0.0),
            timed_out=reason == "timeout",
            crashed=dropped and reason not in {None, "timeout", "benched"},
            log=list(getattr(result, "logs", None) or []),
        )

    def reset_memory(self) -> None:
        if hasattr(self.inner, "memory"):
            self.inner.memory = {}

    def shutdown(self) -> None:
        close = getattr(self.inner, "close", None)
        if callable(close):
            close()


def maybe_ws3_open(
    team: TeamConfig,
    config: MatchConfig | None = None,
    **kwargs: Any,
) -> Sandbox:
    """Prefer WS3 ``runner.sandbox.BotSandbox`` when that package is present."""
    try:
        from runner.sandbox import BotSandbox  # type: ignore
    except ImportError:
        return open_sandbox(team, config, **kwargs)

    strategy = _faction_strategy(team)
    if strategy is None:
        return open_sandbox(team, config, **kwargs)
    inner = BotSandbox(
        strategy.parent,
        player_id=team.player_id,
        budget_ms=int(getattr(config, "bot_budget_ms", 150) if config else 150),
        crash_limit=int(getattr(config, "crash_limit", 3) if config else 3),
        bench_seconds=float(getattr(config, "bench_seconds", 30.0) if config else 30.0),
    )
    return WS3Sandbox(inner, sha=str(kwargs.get("sha") or "ws3"))
