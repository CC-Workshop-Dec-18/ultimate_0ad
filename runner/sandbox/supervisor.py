"""Long-lived bot subprocess: 150 ms budget, hard kill, respawn, bench."""

from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from arena.protocol import (
    MAX_MESSAGE_BYTES,
    ProtocolClosed,
    ProtocolError,
    ProtocolTimeout,
    read_message,
    write_message,
)
from arena.validate import InvalidOrders, validate_orders
from arena.view import View
from runner.sandbox.health import (
    SandboxHealth,
    SandboxSettings,
    after_act_error,
    after_crash,
    after_success,
    after_timeout,
    is_benched,
)
from runner.sandbox.launcher import (
    DEFAULT_MEMORY_BYTES,
    SandboxLaunchError,
    bwrap_available,
    build_bwrap_command,
    build_fallback_command,
    default_python,
)

BUDGET_MS = 150
CRASH_LIMIT = 3
BENCH_SECONDS = 30.0
STARTUP_TIMEOUT_S = 5.0


@dataclass(frozen=True)
class DecideResult:
    orders: list[dict[str, Any]] = field(default_factory=list)
    logs: list[str] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    dropped: bool = False
    benched: bool = False
    reason: str | None = None
    elapsed_ms: float = 0.0
    used_bwrap: bool = False


class BotSandbox:
    """One faction bot. The runner calls :meth:`decide` each decision tick."""

    def __init__(
        self,
        faction_dir: str | Path,
        *,
        player_id: int = 1,
        budget_ms: int = BUDGET_MS,
        crash_limit: int = CRASH_LIMIT,
        bench_seconds: float = BENCH_SECONDS,
        use_bwrap: bool | None = None,
        memory_bytes: int = DEFAULT_MEMORY_BYTES,
        max_message_bytes: int = MAX_MESSAGE_BYTES,
        startup_timeout_s: float = STARTUP_TIMEOUT_S,
        python: str | None = None,
        timeout_respawn_after: int = 1,
    ) -> None:
        if use_bwrap is None:
            bwrap = bwrap_available()
        else:
            bwrap = bool(use_bwrap)
            if bwrap and not bwrap_available():
                raise SandboxLaunchError("bwrap requested but not installed")
        self.settings = SandboxSettings(
            faction_dir=Path(faction_dir).resolve(),
            player_id=player_id,
            budget_ms=budget_ms,
            crash_limit=crash_limit,
            bench_seconds=bench_seconds,
            use_bwrap=bwrap,
            memory_bytes=memory_bytes,
            max_message_bytes=max_message_bytes,
            startup_timeout_s=startup_timeout_s,
            python=python or default_python(),
            timeout_respawn_after=max(1, timeout_respawn_after),
        )
        self.memory: dict[str, Any] = {}
        self._health = SandboxHealth()
        self._proc: subprocess.Popen[bytes] | None = None
        self._stderr_buf: deque[str] = deque(maxlen=80)
        self._stderr_thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def __enter__(self) -> BotSandbox:
        self._ensure_alive()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @property
    def faction_dir(self) -> Path:
        return self.settings.faction_dir

    @property
    def player_id(self) -> int:
        return self.settings.player_id

    @property
    def budget_ms(self) -> int:
        return self.settings.budget_ms

    @property
    def use_bwrap(self) -> bool:
        return self.settings.use_bwrap

    @property
    def benched(self) -> bool:
        return is_benched(self._health, time.monotonic())

    @property
    def pid(self) -> int | None:
        proc = self._proc
        return proc.pid if proc is not None and proc.poll() is None else None

    def reload(self) -> None:
        """Fresh process and wiped memory (hot-reload)."""
        self.memory = {}
        self._health = SandboxHealth()
        self._kill()
        self._spawn()

    def close(self) -> None:
        self._kill()

    def decide(self, view: dict[str, Any]) -> DecideResult:
        started = time.monotonic()
        if self.benched:
            return DecideResult(
                dropped=True,
                benched=True,
                reason="benched",
                elapsed_ms=(time.monotonic() - started) * 1000,
                used_bwrap=self.use_bwrap,
                events=[self._event("bot", f"player {self.player_id} is benched")],
            )

        try:
            self._ensure_alive()
        except Exception as exc:  # noqa: BLE001
            self._note_crash(f"spawn failed: {exc}")
            return self._dropped(started, f"spawn failed: {exc}")

        owned, visible = self._ids_from_view(view)
        payload = {
            "type": "tick",
            "view": view,
            "memory": self.memory,
        }
        proc = self._proc
        assert proc is not None and proc.stdin is not None and proc.stdout is not None
        budget_s = self.settings.budget_ms / 1000.0
        try:
            write_message(proc.stdin, payload, max_bytes=self.settings.max_message_bytes)
            reply = read_message(
                proc.stdout,
                timeout=budget_s,
                max_bytes=self.settings.max_message_bytes,
            )
        except ProtocolTimeout:
            self._kill()
            self._health, counted_crash = after_timeout(
                self._health, self.settings, time.monotonic()
            )
            if counted_crash:
                if is_benched(self._health, time.monotonic()):
                    self._kill()
                else:
                    self._spawn_quiet()
            else:
                self._spawn_quiet()
            return self._dropped(started, "timeout")
        except (ProtocolError, ProtocolClosed, BrokenPipeError, OSError) as exc:
            self._kill()
            self._note_crash(f"protocol: {exc}")
            return self._dropped(started, f"protocol: {exc}")

        elapsed_ms = (time.monotonic() - started) * 1000
        if not isinstance(reply, dict):
            self._note_crash("bad reply")
            return self._dropped(started, "bad reply")

        kind = reply.get("type")
        if kind == "error":
            # Exception inside act(): drop the call, keep the process.
            self._health = after_act_error(self._health)
            error = str(reply.get("error") or "act() raised")
            return DecideResult(
                dropped=True,
                reason=error,
                elapsed_ms=elapsed_ms,
                used_bwrap=self.use_bwrap,
                events=[self._event("bot", f"player {self.player_id} raised: {error}")],
            )
        if kind != "result":
            self._note_crash(f"unexpected reply {kind!r}")
            return self._dropped(started, f"unexpected reply {kind!r}")

        orders = reply.get("orders") or []
        logs = [str(x) for x in (reply.get("logs") or [])]
        memory = reply.get("memory")
        if isinstance(memory, dict):
            self.memory = memory

        if not isinstance(orders, list):
            return DecideResult(
                dropped=True,
                reason="orders is not a list",
                logs=logs,
                elapsed_ms=elapsed_ms,
                used_bwrap=self.use_bwrap,
                events=[self._event("bot", f"player {self.player_id} returned invalid orders")],
            )
        try:
            orders = validate_orders(
                orders,
                owned_ids=owned,
                visible_enemy_ids=visible,
            )
        except InvalidOrders as exc:
            return DecideResult(
                dropped=True,
                reason=str(exc),
                logs=logs,
                elapsed_ms=elapsed_ms,
                used_bwrap=self.use_bwrap,
                events=[self._event("bot", f"player {self.player_id} invalid orders: {exc}")],
            )

        self._health = after_success(self._health)
        return DecideResult(
            orders=orders,
            logs=logs,
            elapsed_ms=elapsed_ms,
            used_bwrap=self.use_bwrap,
        )

    def _ids_from_view(self, view: dict[str, Any]) -> tuple[set[int], set[int]]:
        parsed = View.from_state(view)
        return parsed.owned_ids(), parsed.visible_enemy_ids()

    def _dropped(self, started: float, reason: str) -> DecideResult:
        return DecideResult(
            dropped=True,
            reason=reason,
            elapsed_ms=(time.monotonic() - started) * 1000,
            used_bwrap=self.use_bwrap,
            events=[self._event("bot", f"player {self.player_id} {reason}")],
        )

    def _event(self, kind: str, text: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
        return {"kind": kind, "text": text, "data": data or {"player": self.player_id}}

    def _note_crash(self, reason: str) -> None:
        self._health = after_crash(self._health, self.settings, time.monotonic())
        if is_benched(self._health, time.monotonic()):
            self._kill()
            return
        self._spawn_quiet()

    def _spawn_quiet(self) -> None:
        try:
            self._spawn()
        except Exception:
            pass

    def _ensure_alive(self) -> None:
        proc = self._proc
        if proc is not None and proc.poll() is None:
            return
        self._spawn()

    def _spawn(self) -> None:
        self._kill()
        extra_env = {
            "ARENA_PLAYER_ID": str(self.settings.player_id),
        }
        if self.settings.use_bwrap:
            command = build_bwrap_command(
                faction_dir=self.settings.faction_dir,
                python=self.settings.python,
                memory_bytes=self.settings.memory_bytes,
                extra_env=extra_env,
            )
            env = os.environ.copy()
            cwd = None
        else:
            command, env, cwd = build_fallback_command(
                faction_dir=self.settings.faction_dir,
                python=self.settings.python,
                memory_bytes=self.settings.memory_bytes,
                extra_env=extra_env,
            )
        proc = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(cwd) if cwd is not None else None,
            env=env,
            bufsize=0,
            start_new_session=True,
        )
        self._proc = proc
        if proc.stderr is not None:
            self._stderr_thread = threading.Thread(
                target=self._drain_stderr,
                args=(proc.stderr,),
                daemon=True,
            )
            self._stderr_thread.start()
        try:
            assert proc.stdout is not None
            hello = read_message(
                proc.stdout,
                timeout=self.settings.startup_timeout_s,
                max_bytes=self.settings.max_message_bytes,
            )
        except Exception as exc:
            self._kill()
            raise SandboxLaunchError(f"bot failed to start: {exc}") from exc
        if not isinstance(hello, dict) or hello.get("type") != "ready":
            self._kill()
            raise SandboxLaunchError(f"bot did not send ready: {hello!r}")

    def _drain_stderr(self, stream: Any) -> None:
        """Read stderr in small chunks so a huge write cannot stall the tick."""
        try:
            fd = stream.fileno()
            while True:
                chunk = os.read(fd, 4096)
                if not chunk:
                    return
                text = chunk.decode("utf-8", "replace").replace("\n", " ")
                if text.strip():
                    self._stderr_buf.append(text[:200])
        except Exception:
            return

    def _kill(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError, OSError):
                    proc.kill()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2)
        finally:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass
