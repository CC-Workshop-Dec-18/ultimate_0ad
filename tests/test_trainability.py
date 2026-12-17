"""Train orders: the catalog knows what each 0.28.0 building trains and from which phase; the runner
rejects an untrainable kind with a clear reason instead of a silent engine no-op."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from arena.catalog import load_catalog, resolve_unit  # noqa: E402
from arena.orders import train  # noqa: E402
from arena.templates import civ_trainers, merge_tokens, required_phase, resolve  # noqa: E402
from runner.orders import validate_orders  # noqa: E402
from runner.training import choose_training  # noqa: E402

FIXTURE = {
    "template_unit": '<Entity><Identity><Civ>gaia</Civ></Identity><Cost><Food>50</Food></Cost></Entity>',
    "units/x/support_civilian": '<Entity parent="template_unit"><Builder><Entities datatype="tokens">structures/{civ}/barracks</Entities></Builder></Entity>',
    "units/x/infantry_spearman_b": '<Entity parent="template_unit"><Identity><Requirements><Techs datatype="tokens">phase_town</Techs></Requirements></Identity></Entity>',
    "units/x/infantry_swordsman_b": '<Entity parent="template_unit"/>',
    "units/x/infantry_slinger_b": '<Entity parent="template_unit"/>',
    "template_structure": '<Entity><Trainer><Entities datatype="tokens">units/{native}/support_civilian</Entities></Trainer><Cost disable=""/></Entity>',
    "structures/x/civil_centre": '<Entity parent="template_structure"><Trainer><Entities datatype="tokens">units/{civ}/infantry_swordsman_b units/{civ}/infantry_slinger_b -units/{civ}/infantry_slinger_b</Entities></Trainer></Entity>',
    "mixins/drill": '<Entity><Trainer><Entities datatype="tokens">units/{civ}/infantry_slinger_b</Entities></Trainer></Entity>',
    "structures/x/barracks": '<Entity parent="drill|template_structure"><Trainer><Entities datatype="tokens" replace="">units/{civ}/infantry_spearman_b</Entities></Trainer></Entity>',
}


def test_template_rules_tokens_mixins_replace_and_phases():
    assert merge_tokens("a b", "c -a") == "b c"
    assert required_phase(("phase_village",)) == "village"
    assert required_phase(("phase_town_athen",)) == "town"
    assert required_phase(("roman_reforms",)) == "tech:roman_reforms"
    trainers = civ_trainers("x", FIXTURE.get)
    assert trainers["structures/x/civil_centre"]["trains"] == {"units/x/support_civilian": "village", "units/x/infantry_swordsman_b": "village"}
    assert trainers["structures/x/barracks"]["trains"] == {"units/x/infantry_spearman_b": "town"}  # replace="" drops inherited + mixin tokens
    assert resolve("units/x/infantry_swordsman_b", FIXTURE.get).find("Cost/Food").text == "50"


CATALOG = load_catalog()
needs_trainers = pytest.mark.skipif(not CATALOG.get("trainers"), reason="catalog has no trainer data")


@needs_trainers
def test_every_kind_for_every_civ_is_really_trainable_and_worker_is_phase_one():
    trainers = CATALOG["trainers"]
    for kind, by_civ in CATALOG["units"].items():
        for civ, template in by_civ.items():
            assert any(template in table["trains"] for table in trainers.values()), (kind, civ, template)
    for civ in CATALOG["civs"]:
        cc = trainers[f"structures/{civ}/civil_centre"]["trains"]
        assert cc.get(CATALOG["units"]["worker"][civ]) == "village", civ  # the civic centre trains the gatherer at once
    for kind, civs in CATALOG["untrainable"].items():
        for civ in civs:
            with pytest.raises(KeyError, match="cannot train"):
                resolve_unit(civ, kind)


@needs_trainers
def test_rome_and_iber_spearman_is_refused_in_phase_one_with_the_reason():
    for civ in ("rome", "iber"):
        choice = choose_training(CATALOG, f"structures/{civ}/barracks", "village", "spearman", None)
        assert choice.template is None and "town phase" in choice.problem
        cc = choose_training(CATALOG, f"structures/{civ}/civil_centre", "village", "spearman", None)
        assert cc.template is None and "it trains" in cc.problem and "worker" in cc.problem
    assert choose_training(CATALOG, "structures/rome/barracks", "town", "spearman", None).template == "units/rome/infantry_spearman_b"
    assert choose_training(CATALOG, "structures/gaul/civil_centre", "village", "spearman", None).template == "units/gaul/infantry_spearman_b"
    assert choose_training(CATALOG, "structures/rome/civil_centre", "village", "worker", None).template == "units/rome/support_civilian"


@needs_trainers
def test_foundation_wrong_building_and_missing_unit_reasons():
    assert "foundation" in choose_training(CATALOG, "foundation|structures/gaul/barracks", "village", "spearman", None).problem
    assert "does not train" in choose_training(CATALOG, "structures/gaul/house_x", "village", "spearman", None).problem
    archer = choose_training(CATALOG, "structures/rome/civil_centre", "village", "archer", None)
    assert archer.template is None and "rome has no archer" in archer.problem


@needs_trainers
def test_runner_rejects_only_the_untrainable_order():
    rome_cc, rome_barracks = 10, 11
    command = train(rome_cc, "spearman", 2).to_engine(civ="rome")
    assert command["kind"] == "spearman"
    templates = {rome_cc: "structures/rome/civil_centre", rome_barracks: "structures/rome/barracks"}

    def train_choice(building_id, kind, template):
        return choose_training(CATALOG, templates.get(building_id), "village", kind, template)

    good = train(rome_cc, "javelineer", 1).to_engine(civ="rome")
    accepted, drops = validate_orders([command, good], owned_ids=templates, train_choice=train_choice)
    assert [a["template"] for a in accepted] == ["units/rome/infantry_javelineer_b"] and "kind" not in accepted[0]
    assert len(drops) == 1 and "train spearman" in drops[0].reason
    no_archer = train(rome_cc, "archer", 1).to_engine(civ="rome")  # no KeyError in the bot's worker
    assert no_archer["template"] == "archer" and json.dumps(no_archer)
