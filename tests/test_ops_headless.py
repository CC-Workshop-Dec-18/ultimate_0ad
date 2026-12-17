"""Regression (Dec 17): test engines started with -autostart-nonvisual still opened a window on Mason's
desktop, because pyrogenesis inherits DISPLAY / WAYLAND_DISPLAY. tests/test_engine_headless.py covers
ARENA_ENGINE_HEADLESS; these cover the extra guards in ops/lib.sh: a -autostart-nonvisual engine is
headless even with ARENA_ENGINE_HEADLESS=0, XAUTHORITY goes too, and the SDL driver can be changed."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def launch(tmp_path: Path, env_file: str, extra_env: dict[str, str] | None = None) -> dict[str, str]:
    """Runs ops/bin/run-game.sh A with a fake pyrogenesis that records the environment it was given."""
    home = tmp_path / "home"
    (home / ".config" / "arena").mkdir(parents=True)
    seen = tmp_path / "seen.env"
    fake = tmp_path / "pyrogenesis"
    fake.write_text(f"#!/usr/bin/env bash\nenv > {seen}\necho \"ARGS=$*\" >> {seen}\n")
    fake.chmod(0o755)
    (home / ".config" / "arena" / "env").write_text(f'PYROGENESIS="{fake}"\nARENA_RL_PORT_BASE=6390\n{env_file}')
    env = {"PATH": os.environ["PATH"], "HOME": str(home), "DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-1",
           "XAUTHORITY": str(home / ".Xauthority"), **(extra_env or {})}
    result = subprocess.run(["bash", str(ROOT / "ops" / "bin" / "run-game.sh"), "A"], env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    return dict(line.split("=", 1) for line in seen.read_text().splitlines() if "=" in line)


def test_a_nonvisual_engine_stays_headless_even_when_a_window_is_asked_for(tmp_path):
    seen = launch(tmp_path, 'ARENA_ENGINE_HEADLESS=0\nARENA_GAME_ARGS="-mod=user -autostart-nonvisual -autostart=scenarios/arcadia"\n')
    assert "DISPLAY" not in seen and "WAYLAND_DISPLAY" not in seen and "XAUTHORITY" not in seen
    assert seen["SDL_VIDEODRIVER"] == "dummy" and "-rl-interface=127.0.0.1:6390" in seen["ARGS"]


def test_headless_drops_xauthority_and_the_driver_can_be_changed(tmp_path):
    seen = launch(tmp_path, "", {"ARENA_SDL_VIDEODRIVER": "offscreen"})
    assert "XAUTHORITY" not in seen and "DISPLAY" not in seen
    assert seen["SDL_VIDEODRIVER"] == "offscreen"


def test_an_explicit_window_keeps_the_display(tmp_path):
    seen = launch(tmp_path, 'ARENA_ENGINE_HEADLESS=0\nARENA_GAME_ARGS="-mod=user -conf=windowed:true"\n')
    assert seen["DISPLAY"] == ":0" and seen["WAYLAND_DISPLAY"] == "wayland-1" and "SDL_VIDEODRIVER" not in seen
