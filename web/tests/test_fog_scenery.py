"""Team /api/state must not leak scenery the team has not explored."""

from __future__ import annotations

from web.filter import spectator_state, team_state
from web.keys import by_role, by_slug


def _big_snap(full_snap: dict) -> dict:
    snap = dict(full_snap)
    nodes = [{"id": 100 + i, "x": float(i % 60), "z": float(i // 60), "k": "tree"} for i in range(3298)]
    snap["map"] = {**snap["map"], "scenery": nodes}
    snap["team_nodes"] = {
        "1": {"full": True, "rows": nodes[:10], "removed": []},
        "2": {"full": True, "rows": nodes[2000:2007], "removed": []},
    }
    return snap


def test_team_gets_only_its_explored_nodes(full_snap):
    snap = _big_snap(full_snap)
    one = {n["id"] for n in team_state(snap, 1).map.scenery}
    two = {n["id"] for n in team_state(snap, 2).map.scenery}
    assert one == {100 + i for i in range(10)}
    assert two == {2100 + i for i in range(7)}
    assert one.isdisjoint(two)


def test_team_without_fogged_nodes_sees_none_not_everything(full_snap):
    snap = _big_snap(full_snap)
    assert team_state(snap, 3).map.scenery == []
    snap.pop("team_nodes")
    assert team_state(snap, 1).map.scenery == []


def test_spectator_still_sees_everything(full_snap):
    snap = _big_snap(full_snap)
    assert len(spectator_state(snap).map.scenery) == 3298


def test_api_state_scenery_is_fogged_per_team(client, full_snap):
    snap = _big_snap(full_snap)
    client.app.state.store.apply_snap(snap)
    s = client.app.state.settings
    sparta, gaul = by_slug(s, "sparta"), by_slug(s, "gaul")
    a = client.get(f"/api/state?key={sparta.key}").json()["map"]["scenery"]
    b = client.get(f"/api/state?key={gaul.key}").json()["map"]["scenery"]
    ids_a, ids_b = {n["id"] for n in a}, {n["id"] for n in b}
    assert len(ids_a) < 3298 and len(ids_b) < 3298
    assert ids_a.isdisjoint(ids_b)
    spec = client.get(f"/api/state?key={by_role(s, 'spectator').key}").json()["map"]["scenery"]
    assert len(spec) == 3298


def test_fake_match_teams_see_fewer_nodes_than_spectator(full_snap):
    total = len(full_snap["map"]["scenery"])
    for player in (1, 2, 3):
        mine = team_state(full_snap, player).map.scenery
        assert 0 < len(mine) < total


def test_rival_enemies_for_never_serves_live_values_under_fog():
    from web.filter import rival_enemies_for
    from web.fog import LastSeen

    rival = {"player": 2, "units": [{"id": 7, "kind": "spearman", "x": 99.0, "z": 99.0, "hp": 5}]}
    memory = {7: LastSeen(7, 2, "spearman", 10.0, 20.0, 50.0, ("infantry",), 3.0)}
    visible = rival_enemies_for(rival, {"7": "visible"}, memory, 9.0)
    assert (visible[0].x, visible[0].fogged, visible[0].last_seen_t) == (99.0, False, 9.0)
    fogged = rival_enemies_for(rival, {"7": "fogged"}, memory, 9.0)
    assert (fogged[0].x, fogged[0].fogged, fogged[0].last_seen_t) == (10.0, True, 3.0)
    assert rival_enemies_for(rival, {"7": "fogged"}, {}, 9.0) == []
    died_unseen = rival_enemies_for({"player": 2, "units": []}, {}, memory, 9.0)
    assert died_unseen[0].x == 10.0 and died_unseen[0].fogged
