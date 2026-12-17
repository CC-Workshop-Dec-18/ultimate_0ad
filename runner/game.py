"""0 A.D. RL HTTP client: attach, optional spawn, `/reset` + `/step`.

`/evaluate` exists on this object for runner-side fog (WS4) only. It is never
handed to bots or the sandbox protocol.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
from typing import Any, Protocol

from runner.config import MatchConfig
from runner.resources import (
    NodeObservation,
    NodeStatic,
    observation_iife,
    parse_observation,
    parse_statics,
    statics_iife,
)


class GameEngine(Protocol):
    def reset(self, scenario_json: str, save_replay: bool = False) -> dict[str, Any]: ...
    def step(self, commands: list[tuple[int, dict[str, Any]]]) -> dict[str, Any]: ...
    def evaluate(self, code: str) -> Any: ...
    def templates(self, names: list[str]) -> dict[str, str]: ...
    def resource_nodes(self) -> tuple[NodeStatic, ...]: ...
    def resource_observation(
        self, player_ids: list[int], statics: tuple[NodeStatic, ...]
    ) -> NodeObservation: ...
    def close(self) -> None: ...


class HttpGame:
    """Talk to pyrogenesis `-rl-interface=host:port`."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 6000,
        timeout: float = 30.0,
        proc: subprocess.Popen[bytes] | None = None,
    ):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.proc = proc
        self.url = f"http://{host}:{port}"

    def reset(self, scenario_json: str, save_replay: bool = False) -> dict[str, Any]:
        path = "reset?"
        if save_replay:
            path += "saveReplay=1&"
        raw = self._post(path, scenario_json)
        return json.loads(raw)

    def step(self, commands: list[tuple[int, dict[str, Any]]]) -> dict[str, Any]:
        lines = []
        for player, action in commands:
            if action is None:
                continue
            lines.append(f"{int(player)};{json.dumps(action, separators=(',', ':'))}")
        raw = self._post("step", "\n".join(lines))
        return json.loads(raw)

    def evaluate(self, code: str) -> Any:
        """Runner-only. Wrap scripts in an IIFE (SPEC §1)."""
        raw = self._post("evaluate", code)
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return raw

    def resource_nodes(self) -> tuple[NodeStatic, ...]:
        return parse_statics(self.evaluate(statics_iife()))

    def resource_observation(
        self, player_ids: list[int], statics: tuple[NodeStatic, ...]
    ) -> NodeObservation:
        return parse_observation(
            self.evaluate(observation_iife(player_ids, statics)), player_ids
        )

    def templates(self, names: list[str]) -> dict[str, str]:
        raw = self._post("templates", "\n".join(names))
        parts = raw.split("\n")
        return {name: parts[i] if i < len(parts) else "" for i, name in enumerate(names)}

    def close(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None

    def _post(self, route: str, body: str) -> str:
        request = urllib.request.Request(
            f"{self.url}/{route}",
            data=body.encode("utf-8"),
            method="POST",
            headers={"Content-Type": "text/plain; charset=utf-8"},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"game HTTP {exc.code} on /{route}: {detail}") from exc


def probe(host: str, port: int, timeout: float = 0.4) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def wait_for_port(host: str, port: int, deadline: float = 20.0) -> bool:
    end = time.monotonic() + deadline
    while time.monotonic() < end:
        if probe(host, port):
            return True
        time.sleep(0.1)
    return False


def try_spawn_pyrogenesis(host: str, port: int) -> subprocess.Popen[bytes] | None:
    """Start 0 A.D. with the RL interface: headless (no display) unless ARENA_ENGINE_HEADLESS=0.
    Never as root (SPEC §1)."""
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        return None
    binary = shutil.which("pyrogenesis") or shutil.which("0ad")
    if not binary:
        return None
    from runner.headless import HEADLESS_ARGS, engine_env, is_headless

    command = [binary, f"-rl-interface={host}:{port}", "-mod=public", *(HEADLESS_ARGS if is_headless(os.environ) else ())]
    try:
        return subprocess.Popen(
            command,
            env=engine_env(os.environ),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        return None


def open_engine(
    config: MatchConfig,
    force_fake: bool = False,
    spawn: bool = True,
) -> GameEngine:
    """Attach to a running game, spawn one, or fall back to FakeGame."""
    if force_fake:
        from runner.fake_engine import FakeGame

        return FakeGame(config)

    host, port = config.game_host, config.game_port
    proc = None
    if not probe(host, port) and spawn:
        proc = try_spawn_pyrogenesis(host, port)
        if proc is not None:
            if not wait_for_port(host, port, deadline=25.0):
                proc.kill()
                proc = None
    if probe(host, port):
        return HttpGame(host, port, proc=proc)

    from runner.fake_engine import FakeGame

    return FakeGame(config)
