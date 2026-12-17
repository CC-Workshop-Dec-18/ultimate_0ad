"""Engines never open a window unless ARENA_ENGINE_HEADLESS=0 (Mason, Dec 17: test engines flipped his
screen in and out of fullscreen). The rule, and ops/bin/run-game.sh against a fake engine binary."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from runner.headless import engine_env, is_headless

ROOT = Path(__file__).resolve().parent.parent
DESKTOP = {"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-1", "PATH": "/usr/bin"}


def test_headless_is_the_default_and_strips_every_display_variable():
    env = engine_env(DESKTOP)
    assert is_headless({}) and "DISPLAY" not in env and "WAYLAND_DISPLAY" not in env
    assert env["SDL_VIDEODRIVER"] == "dummy" and env["PATH"] == "/usr/bin"


def test_only_an_explicit_zero_keeps_the_display():
    assert engine_env({**DESKTOP, "ARENA_ENGINE_HEADLESS": "0"})["DISPLAY"] == ":0"
    assert "DISPLAY" not in engine_env({**DESKTOP, "ARENA_ENGINE_HEADLESS": "yes"})


def run_game(tmp_path: Path, match: str, **extra: str) -> tuple[str, str]:
    """Run run-game.sh with a fake pyrogenesis that records its environment and arguments."""
    record = tmp_path / "record"
    fake = tmp_path / "pyrogenesis"
    fake.write_text(f'#!/usr/bin/env bash\n{{ env; echo "ARGS $*"; }} > "{record}"\n')
    fake.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    environment = {"PATH": os.environ["PATH"], "HOME": str(home), "PYROGENESIS": str(fake), **DESKTOP, **extra}
    subprocess.run(["bash", str(ROOT / "ops" / "bin" / "run-game.sh"), match], env=environment, check=True, timeout=30,
                   capture_output=True)
    text = record.read_text()
    variables = {line.split("=", 1)[0] for line in text.splitlines() if "=" in line}
    return text, " ".join(sorted(variables & {"DISPLAY", "WAYLAND_DISPLAY"}))


def test_run_game_starts_the_tournament_engine_headless_by_default(tmp_path):
    text, display = run_game(tmp_path, "A")
    assert display == "" and "SDL_VIDEODRIVER=dummy" in text and "-autostart-nonvisual" in text


def test_run_game_keeps_the_practice_engine_headless_even_with_a_window_requested(tmp_path):
    text, display = run_game(tmp_path, "B", ARENA_SCRIMMAGE="1", ARENA_ENGINE_HEADLESS="0")
    assert display == "" and "SDL_VIDEODRIVER=dummy" in text


def test_run_game_opens_a_window_only_for_an_explicit_zero(tmp_path):
    x11 = Path("/tmp/.X11-unix/X0")
    text, display = run_game(tmp_path, "A", ARENA_ENGINE_HEADLESS="0")
    assert "DISPLAY" in display and "SDL_VIDEODRIVER=dummy" not in text and "-autostart-nonvisual" not in text
    assert x11.exists() or "WAYLAND_DISPLAY" in display


def test_rehearsal_and_soak_stacks_start_engines_without_a_display(tmp_path, monkeypatch):
    from tools.rehearse import Stack

    for name, value in DESKTOP.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("ARENA_ENGINE_HEADLESS", "0")  # the caller's setting must not leak in
    env = Stack(tmp_path, tmp_path).environment()
    assert "DISPLAY" not in env and "WAYLAND_DISPLAY" not in env and env["SDL_VIDEODRIVER"] == "dummy"
