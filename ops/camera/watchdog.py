#!/usr/bin/env python3
"""Keep the live 0 A.D. engine alive.

Watches the RL interface (127.0.0.1:6000). If it goes dark, relaunches
pyrogenesis with the same flags as the live stack, waits for the RL interface,
tells the runner to restart the match, and re-fullscreens the window.

Run:  setsid python3 /tmp/arena_watchdog.py > /tmp/arena_watchdog.log 2>&1 &
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import time
import urllib.request
from pathlib import Path

RL_HOST = "127.0.0.1"
RL_PORT = 6000
ADMIN = "http://127.0.0.1:8200"
# Persistent install from ops/install-0ad.sh; PYROGENESIS overrides (same var as ops/env).
_DEFAULT_BIN = Path.home() / ".local/opt/0ad-r28/squashfs-root/usr/bin/pyrogenesis"
BIN = Path(shutil.which(os.environ.get("PYROGENESIS", "")) or _DEFAULT_BIN).resolve()
SQUASH = BIN.parents[2] if len(BIN.parents) > 2 else BIN.parent
CHECK_EVERY = 10.0

PYRO_ARGS = [
    str(BIN),
    "-rl-interface=127.0.0.1:6000",
    "-mod=mod",
    "-mod=public",
    "-mod=user",
    "-conf=windowed:true",
    "-conf=xres:1920",
    "-conf=yres:1080",
]


def log(msg: str) -> None:
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}", flush=True)


def port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=2.0):
            return True
    except OSError:
        return False


def wait_port(host: str, port: int, deadline: float) -> bool:
    while time.time() < deadline:
        if port_open(host, port):
            return True
        time.sleep(1.0)
    return False


def launch_pyro() -> None:
    env = dict(os.environ)
    env["DISPLAY"] = ":0"
    log(f"relaunching pyrogenesis: {' '.join(PYRO_ARGS[1:])}")
    subprocess.Popen(
        PYRO_ARGS,
        cwd=str(SQUASH),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def restart_match() -> bool:
    try:
        req = urllib.request.Request(
            ADMIN + "/restart", data=b"{}",
            headers={"Content-Type": "application/json"}, method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as r:
            body = json.loads(r.read())
        log(f"restart -> {body.get('message')} (phase {body.get('phase')})")
        return bool(body.get("ok"))
    except Exception as e:  # noqa: BLE001
        log(f"restart failed: {e}")
        return False


def refullscreen() -> None:
    # Find the pyrogenesis window and fullscreen it on workspace 4.
    try:
        out = subprocess.run(
            ["hyprctl", "clients", "-j"], capture_output=True, text=True, timeout=5
        ).stdout
        clients = json.loads(out)
        addr = next(
            (c["address"] for c in clients if c.get("class") == "pyrogenesis"), None
        )
        if addr:
            subprocess.run(["hyprctl", "dispatch", "focuswindow", f"address:{addr}"], timeout=5)
            subprocess.run(["hyprctl", "dispatch", "fullscreen", "1"], timeout=5)
            log(f"fullscreened {addr}")
    except Exception as e:  # noqa: BLE001
        log(f"fullscreen skipped: {e}")


def main() -> None:
    log("watchdog started")
    down_since = None
    while True:
        if port_open(RL_HOST, RL_PORT):
            if down_since is not None:
                log(f"RL back after {round(time.time() - down_since, 1)}s down")
                down_since = None
        else:
            if down_since is None:
                down_since = time.time()
                log("RL interface down; reviving")
                launch_pyro()
                if wait_port(RL_HOST, RL_PORT, time.time() + 25.0):
                    log("RL interface listening")
                    time.sleep(1.0)
                    restart_match()
                    time.sleep(3.0)
                    refullscreen()
                else:
                    log("engine did not come up in 25s; will retry")
        time.sleep(CHECK_EVERY)


if __name__ == "__main__":
    main()
