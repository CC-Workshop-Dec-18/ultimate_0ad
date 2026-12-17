"""Own foundations are flagged: the engine gives them full hp, so bots could not tell them apart."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from arena.view import Entity, View  # noqa: E402
from runner.teamstate import build_team_state, foundation_fields  # noqa: E402
from runner.fog import FogState  # noqa: E402


def test_foundation_fields_from_engine_entity():
    assert foundation_fields({"foundationProgress": 40}, "foundation|structures/gaul/house") == {"foundation": True, "build_progress": 0.4}
    assert foundation_fields({}, "foundation|structures/gaul/house") == {"foundation": True, "build_progress": 0.0}
    assert foundation_fields({}, "structures/gaul/house") == {}


def test_own_foundation_reaches_the_bot_view():
    entities = {
        "10": {"id": 10, "owner": 1, "template": "structures/gaul/civil_centre", "position": [100, 100], "hitpoints": 3000, "maxHitpoints": 3000},
        "11": {"id": 11, "owner": 1, "template": "foundation|structures/gaul/house", "position": [120, 100], "hitpoints": 1, "maxHitpoints": 1, "foundationProgress": 25},
    }
    tick = build_team_state(match="A", t=1.0, step=5, observer=1, entities=entities, players=[{}, {"resourceCounts": {}}],
                            vis={1: {}}, fog=FogState(), meta=None, stats=None, feed=None)
    by_id = {b["id"]: b for b in tick.payload["buildings"]}
    assert by_id[11]["foundation"] is True and by_id[11]["build_progress"] == 0.25
    assert "foundation" not in by_id[10]
    view = View.from_state({**tick.payload, "me": {**tick.payload["me"], "player": 1}})
    house = next(b for b in view.buildings() if b.id == 11)
    assert not house.is_complete and house.build_progress == 0.25
    assert next(b for b in view.buildings() if b.id == 10).is_complete


def test_entity_defaults_stay_compatible_and_capital_prefers_finished():
    assert Entity.from_dict({"id": 1, "kind": "house"}).is_complete
    state = {"me": {"player": 1}, "units": [], "buildings": [
        {"id": 5, "kind": "civic_centre", "cls": ["civic"], "foundation": True, "build_progress": 0.1},
        {"id": 6, "kind": "civic_centre", "cls": ["civic"]},
    ]}
    assert View.from_state(state).capital().id == 6
