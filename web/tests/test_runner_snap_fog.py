"""runner.service snapshots → web team views. The per-player lists in the spectator envelope are
omniscient; team views must follow the published `visibility` map (engine LOS), never those lists."""
from web.filter import team_state
from web.store import _normalize_runner_snap


def _view(slug, player, units, every_enemy):
    return {"me": {"player": player, "team": slug, "civ": "spart", "res": {}}, "units": units, "buildings": [],
            "visible_enemies": every_enemy}  # omniscient, like teamstate.build_spectator_state


def test_team_view_follows_published_visibility_not_omniscient_lists():
    sparta_spear = {"id": 101, "kind": "infantry_spearman_b", "cls": ["infantry"], "x": 10.0, "z": 10.0}
    gaul_near = {"id": 202, "kind": "infantry_spearman_b", "cls": ["infantry"], "x": 50.0, "z": 50.0}
    gaul_far = {"id": 203, "kind": "cavalry_javelineer_b", "cls": ["cavalry"], "x": 900.0, "z": 900.0}
    as_enemy = lambda e, owner: {**e, "owner": owner, "fogged": False}  # noqa: E731
    snap = {
        "type": "snap",
        "t": 120.0,
        "players": {
            "1": _view("sparta", 1, [sparta_spear], [as_enemy(gaul_near, 2), as_enemy(gaul_far, 2)]),
            "2": _view("gaul", 2, [gaul_near, gaul_far], [as_enemy(sparta_spear, 1)]),
        },
        "visibility": {"1": {"202": "visible"}, "2": {}},
    }
    full = _normalize_runner_snap(snap)
    assert {enemy.id for enemy in team_state(full, 1).visible_enemies} == {202}
    assert {enemy.id for enemy in team_state(full, 2).visible_enemies} == set()


def test_no_visibility_published_means_no_enemies():
    snap = {"type": "snap", "t": 1.0, "players": {
        "1": _view("sparta", 1, [], [{"id": 202, "owner": 2, "kind": "x", "x": 1.0, "z": 1.0, "fogged": False}]),
        "2": _view("gaul", 2, [{"id": 202, "kind": "x", "x": 1.0, "z": 1.0}], []),
    }}
    assert team_state(_normalize_runner_snap(snap), 1).visible_enemies == []
