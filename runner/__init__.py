"""Arena match runner (WS2).

Owns the lockstep loop, match JSON, order validation, pacing, hot reload,
admin controls, and multi-match ports. ``python -m runner`` is this CLI.

WS0 owns ``runner.fakegame`` (recording replay). The in-memory RL HTTP stub
is ``runner.fake_engine.FakeGame``. WS3 owns ``runner.sandbox`` (the package).
Fog, web, and DB are imported when present; otherwise stubs here.
"""

from runner.config import MatchConfig, TeamConfig, load_match
from runner.manager import MatchManager
from runner.loop import MatchRunner

__all__ = [
    "MatchConfig",
    "TeamConfig",
    "load_match",
    "MatchManager",
    "MatchRunner",
]
