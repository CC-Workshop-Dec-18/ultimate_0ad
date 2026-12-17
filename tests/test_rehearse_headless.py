"""Test stacks (tools/rehearse.py, tools/acceptance.py) start every process with no screen."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import rehearse  # noqa: E402


def test_headless_env_drops_the_display_and_forces_the_dummy_video_driver():
    """A test engine that saw WAYLAND_DISPLAY opened a window and flipped Mason's screen fullscreen."""
    env = rehearse.headless_env({"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-1", "SDL_VIDEODRIVER": "wayland", "PATH": "/usr/bin", "HOME": "/h"})
    assert "DISPLAY" not in env and "WAYLAND_DISPLAY" not in env
    assert env["SDL_VIDEODRIVER"] == "dummy" and env["PATH"] == "/usr/bin" and env["HOME"] == "/h"


def test_headless_env_keeps_the_real_config_and_data_out():
    env = rehearse.headless_env({"ARENA_TEAM_KEY": "k", "XDG_DATA_HOME": "/home/x/.local/share", "LANG": "C"})
    assert env == {"LANG": "C", "SDL_VIDEODRIVER": "dummy"}


def test_the_stack_uses_it(tmp_path, monkeypatch):
    started = {}

    def fake_popen(argv, **kwargs):
        started.update(kwargs["env"])
        return object()

    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-1")
    monkeypatch.setattr(rehearse.subprocess, "Popen", fake_popen)
    stack = rehearse.Stack.__new__(rehearse.Stack)
    stack.home, stack.logs, stack.processes = tmp_path, tmp_path, []
    stack.start("engine", ["true"])
    assert "WAYLAND_DISPLAY" not in started and started["SDL_VIDEODRIVER"] == "dummy"
