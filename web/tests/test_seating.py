"""A team is whichever player the CURRENT match seats it as: the seating changes when the team count does."""

from __future__ import annotations

import copy

from fastapi.testclient import TestClient

from web.app import create_app
from web.config import TEAM_DEFS
from web.store import seat_of, seats


def two_team_match(full_snap: dict, first: str, second: str) -> dict:
    """The 8-team snapshot cut to two teams, re-seated as players 1 and 2 (the runner seats by order)."""
    snap = copy.deepcopy(full_snap)
    keep = {team["team"]: team for team in snap["teams"]}
    snap["teams"] = [dict(keep[first], player=1), dict(keep[second], player=2)]
    return snap


def stored_player(slug: str) -> int:
    return next(team_def.player for team_def in TEAM_DEFS if team_def.slug == slug)


def test_seats_come_from_the_snapshot_never_the_stored_player(full_snap):
    snap = two_team_match(full_snap, "athens", "rome")
    assert seats(snap) == {"athens": 1, "rome": 2}
    assert seat_of(snap, "rome", stored_player("rome")) == 2
    assert seat_of(snap, "sparta", stored_player("sparta")) is None  # not playing
    anonymous = {"teams": [{"player": 1}, {"player": 2}]}  # an old runner with no slugs
    assert seat_of(anonymous, "rome", 2) == 2 and seat_of(anonymous, "rome", 5) is None


def test_a_team_count_change_between_tournaments_keeps_every_team_view_right(settings, full_snap):
    """1v1 log: /api/state?team=rome was 500 all tournament (KeyError 'no team for player 3'): the key
    record still held Rome's seat from the 8-team match."""
    app = create_app(settings, ingest=False)
    app.state.store.apply_snap(full_snap)
    with TestClient(app) as client:
        eight = client.get("/api/state", params={"team": "rome"})
        assert eight.status_code == 200 and eight.json()["me"]["team"] == "rome"
        app.state.store.apply_snap(two_team_match(full_snap, "athens", "rome"))  # the next tournament: 2 teams
        for slug in ("rome", "athens"):
            state = client.get("/api/state", params={"team": slug})
            assert state.status_code == 200, state.text
            assert state.json()["me"]["team"] == slug  # its own view, never the team in its old seat
            rejects = client.get("/api/rejects", params={"team": slug})
            assert rejects.status_code == 200 and rejects.json()["team"] == slug
        benched = client.get("/api/state", params={"team": "sparta"})
        assert benched.status_code == 503 and "not playing" in benched.json()["error"]
        assert client.get("/api/rejects", params={"team": "sparta"}).json()["rejects"] == []
        assert client.get("/team/rome").status_code == 200
