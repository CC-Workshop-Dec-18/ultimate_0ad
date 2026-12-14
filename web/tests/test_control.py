from dataclasses import FrozenInstanceError

import pytest

from web.control import MapShare, overlay_control, percent_controlled


def test_map_share_is_frozen():
    share = MapShare(12.5)
    with pytest.raises(FrozenInstanceError):
        share.percent = 0  # type: ignore[misc]


def test_percent_controlled_is_zero_without_units():
    team = {"player": 1, "units": [], "buildings": []}
    assert percent_controlled(team, 320) == 0.0


def test_percent_controlled_from_vision():
    team = {
        "player": 2,
        "units": [
            {"id": 1, "kind": "swordsman", "cls": ["infantry"], "x": 160, "z": 160, "hp": 1}
            for _ in range(15)
        ],
        "buildings": [{"id": 9, "kind": "civic_centre", "x": 160, "z": 160, "hp": 1}],
    }
    pct = percent_controlled(team, 320)
    assert pct > 5


def test_overlay_control_fills_zero_never_shrinks():
    teams = [
        {
            "player": 1,
            "units": [{"id": 1, "kind": "swordsman", "cls": ["infantry"], "x": 40, "z": 40, "hp": 1}],
            "buildings": [{"id": 2, "kind": "civic_centre", "x": 40, "z": 40, "hp": 1}],
            "stats": {"percentMapControlled": 0, "enemyUnitsKilled": 0, "unitsLost": 0},
        },
        {
            "player": 2,
            "units": [{"id": 3, "kind": "swordsman", "cls": ["infantry"], "x": 200, "z": 200, "hp": 1}],
            "buildings": [],
            "stats": {"percentMapControlled": 88, "enemyUnitsKilled": 0, "unitsLost": 0},
        },
    ]
    out = overlay_control(teams, 320)
    assert out[0]["stats"]["percentMapControlled"] > 0
    assert out[1]["stats"]["percentMapControlled"] == 88


def test_overlay_uses_explored_or_territory_when_control_omitted():
    teams = [
        {
            "player": 1,
            "units": [],
            "buildings": [],
            "stats": {"percentMapControlled": 0, "percentMapExplored": 17},
        },
        {
            "player": 2,
            "units": [],
            "buildings": [],
            "stats": {"territory": 22},
        },
    ]
    out = overlay_control(teams, 320)
    assert out[0]["stats"]["percentMapControlled"] == 17
    assert out[1]["stats"]["percentMapControlled"] == 22
