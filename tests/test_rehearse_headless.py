"""Test stacks (tools/rehearse.py, tools/acceptance.py) start every process with no screen."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import rehearse  # noqa: E402


def test_the_stack_starts_processes_with_no_display_and_none_of_the_real_settings(tmp_path, monkeypatch):
    """A test engine that saw WAYLAND_DISPLAY opened a window and flipped Mason's screen fullscreen."""
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-1")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setenv("XDG_DATA_HOME", "/home/someone/.local/share")
    monkeypatch.setenv("ARENA_TEAM_KEY", "secret")
    started = {}

    def fake_popen(argv, **kwargs):
        started.update(kwargs["env"])
        return object()

    monkeypatch.setattr(rehearse.subprocess, "Popen", fake_popen)
    stack = rehearse.Stack.__new__(rehearse.Stack)
    stack.home, stack.logs, stack.processes = tmp_path, tmp_path, []
    stack.start("engine", ["true"])
    assert "WAYLAND_DISPLAY" not in started and "DISPLAY" not in started and started["SDL_VIDEODRIVER"] == "dummy"
    assert "XDG_DATA_HOME" not in started and "ARENA_TEAM_KEY" not in started and started["HOME"] == str(tmp_path)
