"""Regression (Dec 17): test engines started with -autostart-nonvisual still opened a window on Mason's
desktop and flipped it in and out of fullscreen, because ops/lib.sh exports DISPLAY=:0 and pyrogenesis
inherits DISPLAY / WAYLAND_DISPLAY. ops/bin/run-game.sh must start a headless engine with no display."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def launch(tmp_path: Path, game_args: str, extra_env: dict[str, str] | None = None, match: str = "A") -> dict[str, str]:
    """Runs ops/bin/run-game.sh with a fake pyrogenesis that records the environment it was given."""
    home = tmp_path / "home"
    (home / ".config" / "arena").mkdir(parents=True)
    seen = tmp_path / "seen.env"
    fake = tmp_path / "pyrogenesis"
    fake.write_text(f"#!/usr/bin/env bash\nenv > {seen}\necho \"ARGS=$*\" >> {seen}\n")
    fake.chmod(0o755)
    (home / ".config" / "arena" / "env").write_text(f'PYROGENESIS="{fake}"\nARENA_GAME_ARGS="{game_args}"\nARENA_RL_PORT_BASE=6390\n')
    env = {"PATH": os.environ["PATH"], "HOME": str(home), "DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-1",
           "XAUTHORITY": str(home / ".Xauthority"), **(extra_env or {})}
    result = subprocess.run(["bash", str(ROOT / "ops" / "bin" / "run-game.sh"), match], env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    return dict(line.split("=", 1) for line in seen.read_text().splitlines() if "=" in line)


def test_nonvisual_engine_gets_no_display(tmp_path):
    seen = launch(tmp_path, "-mod=user -autostart-nonvisual -autostart=scenarios/arcadia")
    assert "DISPLAY" not in seen and "WAYLAND_DISPLAY" not in seen and "XAUTHORITY" not in seen
    assert seen["SDL_VIDEODRIVER"] == "dummy"
    assert "-rl-interface=127.0.0.1:6390" in seen["ARGS"]


def test_arena_headless_forces_it_and_the_driver_can_be_changed(tmp_path):
    seen = launch(tmp_path, "-mod=user", {"ARENA_HEADLESS": "1", "ARENA_SDL_VIDEODRIVER": "offscreen"})
    assert "DISPLAY" not in seen and "WAYLAND_DISPLAY" not in seen
    assert seen["SDL_VIDEODRIVER"] == "offscreen"


def test_practice_engine_gets_no_display(tmp_path):
    seen = launch(tmp_path, "-mod=user -conf=windowed:true", {"ARENA_SCRIMMAGE": "1", "ARENA_SCRIMMAGE_MATCH": "B"}, match="B")
    assert "DISPLAY" not in seen and "WAYLAND_DISPLAY" not in seen and seen["SDL_VIDEODRIVER"] == "dummy"


def test_the_projector_engine_keeps_its_display(tmp_path):
    seen = launch(tmp_path, "-mod=user -conf=windowed:true")
    assert seen["DISPLAY"] == ":0" and seen["WAYLAND_DISPLAY"] == "wayland-1"
    assert "SDL_VIDEODRIVER" not in seen
