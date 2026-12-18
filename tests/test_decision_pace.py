"""The workshop's pace: bots act every 2 game-seconds and snapshots go out at the same rate, and every
document a team or its agent reads says so."""

import os
from pathlib import Path

from runner.config import load_match
from runner.pacing import STEP_GAME_SECONDS
from runner.service import build_parser
from tools.team_agents import claude_md

ROOT = Path(__file__).resolve().parent.parent
PACE_WORDS = "every 2 game-seconds"


def test_the_workshop_bots_act_every_2_game_seconds():
    config = load_match(ROOT / "match" / "eight.json")
    assert config.decision_interval_steps * STEP_GAME_SECONDS == 2.0


def test_snapshots_go_out_every_10_steps_by_default(monkeypatch):
    monkeypatch.delenv("ARENA_SNAPSHOT_EVERY", raising=False)
    assert build_parser().parse_args([]).snapshot_every == 10
    monkeypatch.setenv("ARENA_SNAPSHOT_EVERY", "5")
    assert build_parser().parse_args([]).snapshot_every == 5


def test_the_docs_say_the_same_pace():
    for path in ("AGENTS.md", "tools/bot_writer/skill/SKILL.md", "docs/SPEC.md"):
        assert PACE_WORDS in (ROOT / path).read_text(), path
    assert PACE_WORDS in claude_md("rome")
