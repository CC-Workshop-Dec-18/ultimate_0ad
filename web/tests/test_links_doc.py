"""docs/LINKS.md and ME.md: every person's agent knows its team and where everything is (Mason, Dec 18)."""

from __future__ import annotations

import subprocess
from pathlib import Path

from web.config import DEFAULT_LINEAR_PROJECT_URLS, DEFAULT_SLACK_CHANNEL_IDS
from web.setup_page import setup_markdown

ROOT = Path(__file__).resolve().parents[2]
LINKS = (ROOT / "docs/LINKS.md").read_text()


def test_every_team_in_the_web_config_has_its_row_in_the_links_table():
    assert set(DEFAULT_LINEAR_PROJECT_URLS) == set(DEFAULT_SLACK_CHANNEL_IDS)
    for slug, linear_url in DEFAULT_LINEAR_PROJECT_URLS.items():
        row = next((line for line in LINKS.splitlines() if line.startswith(f"| {slug.capitalize()} | `{slug}` |")), "")
        assert row, f"docs/LINKS.md has no row for {slug}"
        assert f"https://arena.gameplan-science.com/team/{slug})" in row
        assert f"https://ccworkshopdec18.slack.com/archives/{DEFAULT_SLACK_CHANNEL_IDS[slug]})" in row
        assert f"({linear_url})" in row


def test_me_md_is_gitignored_and_claude_md_reads_it_first():
    assert (ROOT / "ME.example.md").exists()
    ignored = subprocess.run(["git", "check-ignore", "-q", "ME.md"], cwd=ROOT, check=False)
    assert ignored.returncode == 0
    claude = (ROOT / "CLAUDE.md").read_text()
    assert claude.index("Read ME.md first") < claude.index("@AGENTS.md")
    assert "docs/LINKS.md" in claude and "docs/LINKS.md" in (ROOT / "AGENTS.md").read_text()[:600]


def test_the_ready_prompt_says_to_write_me_md_first():
    text = setup_markdown()
    assert "First write ME.md" in text and "I'm <your name>, on team <your team>" in text
