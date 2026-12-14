"""Arena match runner (WS2).

Owns the lockstep loop, match JSON, order validation, pacing, hot reload,
admin controls, and multi-match ports. WS3 owns ``runner.sandbox`` (the
package). Fog, web, and DB are imported when present; otherwise stubs here.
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
