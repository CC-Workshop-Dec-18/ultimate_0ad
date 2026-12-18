"""Participants read 'your team's agent', never 'engineer' (orchestrator, Dec 18): pages, scripts, the served
rules and the prompt answer's note. Code identifiers (engineerLine, adminengineers.js) may keep the old word."""

from __future__ import annotations

import re
from pathlib import Path

from web.routes_prompts import round_note

WEB = Path(__file__).resolve().parents[1]
WORD = re.compile(r"\bengineers?\b", re.IGNORECASE)


def test_no_page_script_or_served_rule_says_engineer():
    files = [*(WEB / "templates").glob("*.html"), *(WEB / "static").rglob("*.js"), WEB / "participant" / "AGENTS.md"]
    said = [f"{path.relative_to(WEB)}:{number}" for path in files
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1) if WORD.search(line)]
    assert said == []


def test_the_prompt_note_names_the_agent():
    note = round_note(3, "Ada", "2026-12-18T15:02:01.123+00:00")
    assert "Your team's agent" in note and not WORD.search(note)


def test_no_participant_doc_says_engineer():
    """The repo's docs a person's own Claude reads (AGENTS.md, CLAUDE.md, docs/roles, …) say 'agent' too."""
    root = WEB.parent
    files = [root / name for name in ("AGENTS.md", "CLAUDE.md", "README.md", "ONBOARDING.md", "ME.example.md",
                                      "factions/README.md", "factions/_template/README.md", "docs/LINKS.md", "docs/GAME.md",
                                      "docs/PROMPTS.md", "docs/SITE.md", "docs/SPEC.md", "docs/TOURNAMENT.md",
                                      ".cursor/skills/arena-team-bot/SKILL.md")]
    files += [*(root / "docs/roles").glob("*.md"), *(root / "docs/agent-architecture").glob("*.md")]
    said = [f"{path.relative_to(root)}:{number}" for path in files
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1) if WORD.search(line)]
    assert said == []
