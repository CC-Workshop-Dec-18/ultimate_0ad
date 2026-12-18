"""One source for team colours: what the web serves from stored matches follows the roster, not the
colour the runner recorded when it started (the audit runner kept writing Sparta's old orange)."""

from __future__ import annotations

import json
from dataclasses import MISSING, fields
from pathlib import Path

from arena.history import MatchRecord, TeamResult
from web.config import TEAM_COLORS, roster_color
from web.history import with_roster_colors

ROOT = Path(__file__).resolve().parents[2]


def filled(kind, **given):
    """A dataclass with every required field not given set to zero or None."""
    missing = {f.name: (0 if f.type in ("int", "float") else None) for f in fields(kind)
               if f.name not in given and f.default is MISSING and f.default_factory is MISSING}
    return kind(**missing, **given)


def test_the_roster_file_is_the_colour_source():
    roster = {team["slug"]: team["color"] for team in json.loads((ROOT / "match" / "eight.json").read_text())["teams"]}
    assert TEAM_COLORS == roster and roster["sparta"] != "#D9561F"


def test_a_stored_colour_is_replaced_by_the_roster_colour():
    assert roster_color("sparta", "#D9561F") == TEAM_COLORS["sparta"]
    assert roster_color("Sparta", None) == TEAM_COLORS["sparta"]
    assert roster_color("atlantis", "#123456") == "#123456"


def test_a_history_record_is_served_in_todays_colours():
    old = filled(TeamResult, slug="sparta", name="Sparta", color="#D9561F", civ="spart", result="win", bot_sha=None)
    record = filled(MatchRecord, id="R1-M1", status="ended", winner="sparta", results=(old,))
    assert with_roster_colors(record).results[0].color == TEAM_COLORS["sparta"]
