#!/usr/bin/env python3
"""Keep the live 0 A.D. engine alive.

Watches the RL interface (127.0.0.1:6000). If it goes dark, relaunches
pyrogenesis with the same flags as the live stack, waits for the RL interface,
tells the runner to restart the match, and re-fullscreens the window.

The decisions (when to revive, which command, which window) are pure functions
over frozen dataclasses. Sockets, subprocesses, HTTP and the clock stay in the
thin edge functions below them.

Run:  setsid python3 ops/camera/watchdog.py > ~/.cache/arena-ops/watchdog.log 2>&1 &
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

# Persistent install from ops/install-0ad.sh; PYROGENESIS overrides (same var as ops/env).
DEFAULT_PYROGENESIS = Path.home() / ".local/opt/0ad-r28/squashfs-root/usr/bin/pyrogenesis"


@dataclass(frozen=True)
class WatchdogPolicy:
    rl_host: str = "127.0.0.1"
    rl_port: int = 6000
    runner_admin_url: str = "http://127.0.0.1:8200"
    check_every_s: float = 10.0
    engine_start_timeout_s: float = 25.0
    settle_before_restart_s: float = 1.0
    settle_before_fullscreen_s: float = 3.0
    display: str = ":0"
    window_class: str = "pyrogenesis"
    engine_flags: tuple[str, ...] = (
        "-mod=mod",
        "-mod=public",
        "-mod=user",
        "-conf=windowed:true",
        "-conf=xres:1920",
        "-conf=yres:1080",
    )


@dataclass(frozen=True)
class WatchdogState:
    """When the RL interface was first seen down (wall seconds), or None while it is up."""

    down_since_s: float | None = None


@dataclass(frozen=True)
class WatchdogDecision:
    should_revive: bool = False
    recovered_after_s: float | None = None


def next_watchdog_state(
    previous: WatchdogState,
    is_rl_listening: bool,
    now_s: float,
) -> tuple[WatchdogState, WatchdogDecision]:
    """Revive once when the interface first goes down; report recovery when it comes back."""
    if is_rl_listening:
        if previous.down_since_s is None:
            return previous, WatchdogDecision()
        return WatchdogState(), WatchdogDecision(recovered_after_s=now_s - previous.down_since_s)
    if previous.down_since_s is None:
        return WatchdogState(down_since_s=now_s), WatchdogDecision(should_revive=True)
    return previous, WatchdogDecision()


def resolve_pyrogenesis(configured: str, found_on_path: str | None, default: Path) -> Path:
    """PYROGENESIS (a path or a name on PATH) wins; else the persistent install."""
    if configured and found_on_path:
        return Path(found_on_path).resolve()
    return default.resolve()


def install_root_of(binary: Path) -> Path:
    """<root>/usr/bin/pyrogenesis -> <root> (the AppImage tree the engine runs from)."""
    return binary.parents[2] if len(binary.parents) > 2 else binary.parent


def engine_command(binary: Path, policy: WatchdogPolicy) -> list[str]:
    return [str(binary), f"-rl-interface={policy.rl_host}:{policy.rl_port}", *policy.engine_flags]


def find_window_address(clients: list[dict], window_class: str) -> str | None:
    return next((client["address"] for client in clients if client.get("class") == window_class), None)


# ---- edges -----------------------------------------------------------------


def log(message: str) -> None:
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}", flush=True)


def is_port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=2.0):
            return True
    except OSError:
        return False


def wait_for_port(host: str, port: int, timeout_s: float) -> bool:
    deadline_s = time.time() + timeout_s
    while time.time() < deadline_s:
        if is_port_open(host, port):
            return True
        time.sleep(1.0)
    return False


def launch_engine(command: list[str], install_root: Path, display: str) -> None:
    environment = dict(os.environ)
    environment["DISPLAY"] = display
    log(f"relaunching pyrogenesis: {' '.join(command[1:])}")
    subprocess.Popen(
        command,
        cwd=str(install_root),
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def restart_match(runner_admin_url: str) -> bool:
    try:
        request = urllib.request.Request(
            runner_admin_url + "/restart", data=b"{}",
            headers={"Content-Type": "application/json"}, method="POST",
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            body = json.loads(response.read())
        log(f"restart -> {body.get('message')} (phase {body.get('phase')})")
        return bool(body.get("ok"))
    except Exception as error:  # noqa: BLE001
        log(f"restart failed: {error}")
        return False


def fullscreen_engine_window(window_class: str) -> None:
    try:
        clients_json = subprocess.run(
            ["hyprctl", "clients", "-j"], capture_output=True, text=True, timeout=5
        ).stdout
        address = find_window_address(json.loads(clients_json), window_class)
        if address:
            subprocess.run(["hyprctl", "dispatch", "focuswindow", f"address:{address}"], timeout=5)
            subprocess.run(["hyprctl", "dispatch", "fullscreen", "1"], timeout=5)
            log(f"fullscreened {address}")
    except Exception as error:  # noqa: BLE001
        log(f"fullscreen skipped: {error}")


def revive_engine(binary: Path, policy: WatchdogPolicy) -> None:
    launch_engine(engine_command(binary, policy), install_root_of(binary), policy.display)
    if not wait_for_port(policy.rl_host, policy.rl_port, policy.engine_start_timeout_s):
        log(f"engine did not come up in {policy.engine_start_timeout_s:g}s; will retry")
        return
    log("RL interface listening")
    time.sleep(policy.settle_before_restart_s)
    restart_match(policy.runner_admin_url)
    time.sleep(policy.settle_before_fullscreen_s)
    fullscreen_engine_window(policy.window_class)


def main(policy: WatchdogPolicy = WatchdogPolicy()) -> None:
    configured = os.environ.get("PYROGENESIS", "")
    binary = resolve_pyrogenesis(configured, shutil.which(configured) if configured else None,
                                 DEFAULT_PYROGENESIS)
    log("watchdog started")
    state = WatchdogState()
    while True:
        is_listening = is_port_open(policy.rl_host, policy.rl_port)
        state, decision = next_watchdog_state(state, is_listening, time.time())
        if decision.recovered_after_s is not None:
            log(f"RL back after {round(decision.recovered_after_s, 1)}s down")
        if decision.should_revive:
            log("RL interface down; reviving")
            revive_engine(binary, policy)
        time.sleep(policy.check_every_s)


if __name__ == "__main__":
    main()
