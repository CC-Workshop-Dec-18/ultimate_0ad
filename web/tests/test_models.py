from web.models import TeamState


def test_spec_4_4_example_validates():
    raw = {
        "match": "A",
        "t": 612.4,
        "step": 3062,
        "me": {
            "player": 3,
            "team": "rome",
            "civ": "rome",
            "res": {"food": 220, "wood": 540, "stone": 0, "metal": 100},
            "pop": 34,
            "popLimit": 50,
            "phase": "village",
        },
        "diplomacy": {"1": "enemy", "2": "ally", "4": "neutral"},
        "units": [{"id": 4211, "kind": "swordsman", "cls": ["infantry", "melee"], "x": 402, "z": 388, "hp": 0.4}],
        "buildings": [{"id": 301, "kind": "civic_centre", "x": 300, "z": 310, "hp": 1.0}],
        "visible_enemies": [{"id": 5120, "owner": 1, "kind": "cavalry_spearman", "x": 380, "z": 410, "fogged": False}],
        "stats": {"enemyUnitsKilled": 11, "unitsLost": 23, "percentMapControlled": 14},
        "feed": [{"t": 588, "kind": "game", "text": "lost 6 swordsmen near (380, 410)"}],
    }
    st = TeamState.model_validate(raw)
    assert st.me.civ == "rome"
    assert st.visible_enemies[0].fogged is False
