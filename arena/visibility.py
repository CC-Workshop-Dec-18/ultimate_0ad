"""Who may see which history data (Mason's rule). Pure functions.

- Team viewers: ended matches only; every team's results and stats; no other
  team's bot version hash (and, when added, code, prompts or strategy text)
  until the final retro is revealed.
- Spectator and admin: everything, including matches still running.
- A live match never leaks: team viewers get nothing about a match until it ended.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Literal

from arena.history import MatchRecord, MatchSummary, TeamResult

Role = Literal["team", "spectator", "admin"]


@dataclass(frozen=True)
class Viewer:
    role: Role
    slug: str = ""

    @property
    def sees_all(self) -> bool:
        """Spectators and admins see every match and every bot hash."""
        return self.role in ("spectator", "admin")


def can_see_match(viewer: Viewer, status: str) -> bool:
    """Team viewers see a match only once it has ended."""
    return viewer.sees_all or status == "ended"


def can_see_bot_sha(viewer: Viewer, owner_slug: str, revealed: bool) -> bool:
    """A team sees its own bot hash; other teams' hashes only after the retro reveal."""
    return viewer.sees_all or revealed or viewer.slug == owner_slug


def redact_result(viewer: Viewer, result: TeamResult, revealed: bool) -> TeamResult:
    """``result`` with ``bot_sha`` blanked if ``viewer`` may not see it."""
    if can_see_bot_sha(viewer, result.slug, revealed):
        return result
    return replace(result, bot_sha=None)


def visible_summaries(
    viewer: Viewer, summaries: tuple[MatchSummary, ...]
) -> tuple[MatchSummary, ...]:
    """Only the match summaries ``viewer`` may see."""
    return tuple(summary for summary in summaries if can_see_match(viewer, summary.status))


def visible_record(
    viewer: Viewer, record: MatchRecord, revealed: bool
) -> MatchRecord | None:
    """``record`` redacted for ``viewer``, or ``None`` if the match is hidden from them."""
    if not can_see_match(viewer, record.status):
        return None
    return replace(
        record,
        results=tuple(redact_result(viewer, result, revealed) for result in record.results),
    )
