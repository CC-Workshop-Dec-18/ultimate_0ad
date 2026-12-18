"""arena/game_stats.py and the op="add"/"mul" layers in arena/templates.py: small XML in, numbers out."""

from __future__ import annotations

from arena import game_stats as gs
from arena.templates import apply_number_op, resolve

TEMPLATES = {
    "template_unit": """<Entity><Cost><Population>1</Population><BuildTime>10</BuildTime>
      <Resources><food>50</food><wood>0</wood><stone>0</stone><metal>0</metal></Resources></Cost>
      <Health><Max>100</Max></Health><UnitMotion><WalkSpeed>9</WalkSpeed></UnitMotion>
      <Resistance><Entity><Damage><Hack>1</Hack><Pierce>1</Pierce><Crush>1</Crush></Damage></Entity></Resistance></Entity>""",
    "units/rome/archer_b": """<Entity parent="template_unit"><Cost><Resources><wood>50</wood></Resources></Cost>
      <UnitMotion><WalkSpeed op="add">1.3</WalkSpeed></UnitMotion><Health><Max op="mul">0.5</Max></Health>
      <Attack><Ranged><Damage><Pierce>6</Pierce></Damage><MaxRange>60</MaxRange><RepeatTime>1250</RepeatTime></Ranged></Attack>
      <ResourceGatherer><Rates><food.fruit>0.5</food.fruit><wood.tree>0</wood.tree></Rates></ResourceGatherer></Entity>""",
}


def node(name: str):
    return resolve(name, TEMPLATES.get)


def test_op_add_and_mul_change_the_parents_number():
    assert apply_number_op("9", "1.3", "add") == "10.3" and apply_number_op("100", "0.5", "mul") == "50"
    assert apply_number_op("", "2", "add") == "2" and apply_number_op("3", "x", "mul") == "x"
    assert apply_number_op("10", "1.26", "mul_round") == "13"


def test_template_stats_reads_cost_health_attack_speed_and_gather_rates():
    stats = gs.template_stats(node("units/rome/archer_b"))
    assert stats["cost"] == {"food": 50, "wood": 50} and stats["population"] == 1 and stats["build_time_s"] == 10
    assert stats["health"] == 50 and stats["speed_m_s"] == 10.3 and stats["armour"] == {"hack": 1, "pierce": 1, "crush": 1}
    assert stats["attack"] == {"ranged": {"damage": {"pierce": 6}, "range_m": 60, "repeat_s": 1.25}}
    assert stats["gather_per_s"] == {"food.fruit": 0.5}
    assert "population_bonus" not in stats and "garrison" not in stats  # missing parts are left out


def test_game_stats_and_its_filter_go_by_kind_then_civ():
    catalog = {"units": {"archer": {"rome": "units/rome/archer_b", "gaul": "units/gaul/missing"}}, "structures": {}}
    stats = {"source": "test", **gs.game_stats(catalog, node)}
    assert list(stats["units"]["archer"]) == ["rome"] and stats["units"]["archer"]["rome"]["template"] == "units/rome/archer_b"
    assert gs.filter_stats(stats, civ="rome")["units"]["archer"]["rome"]["health"] == 50
    assert gs.filter_stats(stats, civ="gaul")["units"] == {} and gs.filter_stats(stats, kind="house")["units"] == {}
    assert gs.filter_stats(stats)["source"] == "test"


def test_the_shipped_stats_file_covers_every_catalog_kind_with_real_numbers():
    stats = gs.load_game_stats()
    spearman = stats["units"]["spearman"]["athen"]
    assert spearman["cost"]["food"] > 0 and spearman["health"] > 0 and spearman["attack"]["melee"]["damage"]
    assert stats["structures"]["house"]["rome"]["population_bonus"] > 0
    assert all(row.get("speed_m_s", 0) > 3 for row in stats["units"]["archer"].values())  # op="add" applied, not 1.3
