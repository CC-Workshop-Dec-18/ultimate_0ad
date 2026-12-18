"""Workshop pace (Mason, Dec 18): 3 rounds of 10-minute matches (≈60 game-minutes), 5-minute reviews."""
from pathlib import Path

from web.config import Settings

ROOT = Path(__file__).resolve().parents[2]
DOCS = ("AGENTS.md", "ONBOARDING.md", "docs/GAME.md", "docs/TOURNAMENT.md", "docs/RUNBOOK.md",
        "web/participant/AGENTS.md", "web/templates/landing.html", "web/api_models.py")
OLD = ("5-min match", "5 wall-minutes", "5-minute match", "5-minute cap", "35–40 game", "six rounds",
       "(default **6**)", "(usually 6)", "All teams at once, about 5 minutes", "Match N<br/>about 5 min")


def test_defaults_are_three_rounds_of_ten_minutes(monkeypatch):
    for name in ("ARENA_ROUNDS", "ARENA_MATCH_MIN", "ARENA_REVIEW_MIN"):
        monkeypatch.delenv(name, raising=False)
    settings = Settings()
    assert (settings.tournament_rounds, settings.match_min, settings.review_s) == (3, 10.0, 300.0)


def test_no_doc_or_page_still_says_five_minute_matches():
    for rel in DOCS:
        text = (ROOT / rel).read_text()
        assert not [old for old in OLD if old in text], rel
    assert "10 wall-minutes" in (ROOT / "AGENTS.md").read_text()
    assert "(default **3**)" in (ROOT / "AGENTS.md").read_text()
