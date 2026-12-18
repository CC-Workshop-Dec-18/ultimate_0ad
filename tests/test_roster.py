"""One source of truth for slug -> player id: match JSON == web roster, and the web refuses a mismatch."""
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
web_config = pytest.importorskip("web.config")
web_store = pytest.importorskip("web.store")


@pytest.mark.parametrize("path", sorted((ROOT / "match").glob("*.json")), ids=lambda p: p.name)
def test_every_match_file_agrees_with_roster(path):
    roster = {d.slug: d.player for d in web_config.TEAM_DEFS}
    for team in json.loads(path.read_text())["teams"]:
        assert roster.get(team["slug"]) == team["player_id"], (path.name, team["slug"], team["player_id"])


def test_a_team_is_seated_by_the_snapshot_never_another_teams_seat():
    full = {"teams": [{"player": 1, "team": "rome"}, {"player": 2, "team": "gaul"}]}
    assert web_store.seat_of(full, "sparta", 1) is None  # sparta's stored player 1 is rome now: never rome's view
    assert web_store.seat_of(full, "gaul", 7) == 2
