"""Engines run without a display unless ARENA_ENGINE_HEADLESS=0 says otherwise.

Mason, Dec 17: test engines inherited DISPLAY / WAYLAND_DISPLAY and flipped his screen in and out of
fullscreen even with -autostart-nonvisual. The projector shows the web spectator page, so every
engine (tournament, practice, rehearsal, soak, tests) runs with no display and SDL's dummy video
driver (verified on R28: the RL interface answers, no window appears). Only an explicit
ARENA_ENGINE_HEADLESS=0 opens a window.
"""

from __future__ import annotations

from typing import Mapping

DISPLAY_VARIABLES = ("DISPLAY", "WAYLAND_DISPLAY")
HEADLESS_VIDEO_DRIVER = "dummy"
HEADLESS_ARGS = ("-autostart-nonvisual",)


def is_headless(environ: Mapping[str, str]) -> bool:
    return str(environ.get("ARENA_ENGINE_HEADLESS", "1")).strip() != "0"


def engine_env(environ: Mapping[str, str]) -> dict[str, str]:
    """The environment to start an engine with: no display variables when headless."""
    out = dict(environ)
    if is_headless(environ):
        for name in DISPLAY_VARIABLES:
            out.pop(name, None)
        out["SDL_VIDEODRIVER"] = HEADLESS_VIDEO_DRIVER
        out["ARENA_ENGINE_HEADLESS"] = "1"
    return out
