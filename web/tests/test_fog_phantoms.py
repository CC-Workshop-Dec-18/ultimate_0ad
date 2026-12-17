"""Destroyed or eliminated enemy buildings must not stay in team views forever (armies chased phantoms)."""
from web.fog import FOG_KEY, fold_fog, last_seen_for

CC = {"id": 50, "kind": "civil_centre", "x": 100.0, "z": 100.0, "hp": 1.0, "cls": ["civic"]}


def snapshot(t, *, my_unit, rival_buildings, rival_state="active", visible=(), fog=None, third=None):
    teams = [
        {"player": 1, "state": "active", "units": [{"id": 1, "kind": "spearman", "x": my_unit[0], "z": my_unit[1], "cls": ["infantry"]}], "buildings": []},
        {"player": 2, "state": rival_state, "units": [], "buildings": list(rival_buildings)},
    ]
    if third is not None:
        teams.append(third)
    out = {"match": "R1-M1", "t": t, "teams": teams, "visibility": {"1": {str(i): "visible" for i in visible}}}
    if fog is not None:
        out[FOG_KEY] = fog
    return out


def remembered(snap):
    return set(last_seen_for(fold_fog(snap), 1))


def test_a_destroyed_civic_centre_is_forgotten_once_a_unit_sees_the_spot_empty():
    first = snapshot(10, my_unit=(80, 100), rival_buildings=[CC], visible=[50])
    assert remembered(first) == {50}
    unseen_death = snapshot(20, my_unit=(400, 400), rival_buildings=[], fog=first[FOG_KEY])
    assert remembered(unseen_death) == {50}  # a death nobody saw stays unknown: no information leak
    at_the_spot = snapshot(30, my_unit=(110, 100), rival_buildings=[], fog=unseen_death[FOG_KEY])
    assert remembered(at_the_spot) == set()
    walked_away = snapshot(40, my_unit=(400, 400), rival_buildings=[], fog=at_the_spot[FOG_KEY])
    assert remembered(walked_away) == set()  # gone from memory, not only from this view


def test_an_eliminated_players_buildings_are_forgotten_at_once():
    first = snapshot(10, my_unit=(80, 100), rival_buildings=[CC], visible=[50])
    assert remembered(first) == {50}
    defeated = snapshot(20, my_unit=(400, 400), rival_buildings=[], rival_state="defeated", fog=first[FOG_KEY])
    assert remembered(defeated) == set()


def test_a_building_still_standing_in_the_fog_is_kept_even_with_a_unit_nearby():
    first = snapshot(10, my_unit=(80, 100), rival_buildings=[CC], visible=[50])
    fold_fog(first)
    fogged = snapshot(20, my_unit=(110, 100), rival_buildings=[CC], fog=first[FOG_KEY])
    assert remembered(fogged) == {50}


def test_animals_do_not_count_as_lookouts():
    first = snapshot(10, my_unit=(80, 100), rival_buildings=[CC], visible=[50])
    fold_fog(first)
    snap = snapshot(20, my_unit=(400, 400), rival_buildings=[], fog=first[FOG_KEY])
    snap["teams"][0]["units"].append({"id": 2, "kind": "sheep", "x": 100.0, "z": 100.0, "cls": ["fauna_sheep_trainable"]})
    assert remembered(snap) == {50}
