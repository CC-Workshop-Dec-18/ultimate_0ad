from dataclasses import FrozenInstanceError

import pytest

from web.labels import (
    ForceCounts,
    counted_force,
    counted_seen,
    force_lines,
    is_civilian,
    labeled_role,
    with_count,
)


def test_force_counts_are_frozen():
    c = ForceCounts(infantry=2)
    with pytest.raises(FrozenInstanceError):
        c.infantry = 3  # type: ignore[misc]


def test_with_count_is_pure():
    empty = ForceCounts()
    nxt = with_count(empty, "civilian")
    assert empty.civilians == 0
    assert nxt.civilians == 1
    assert nxt.infantry == 0


def test_labeled_role_civilians_cavalry_infantry():
    assert labeled_role("citizen", ["worker"]) == "civilian"
    assert is_civilian("citizen", ["worker"])
    assert labeled_role("cavalry_spearman", ["cavalry", "melee"]) == "cavalry"
    assert labeled_role("swordsman", ["infantry", "melee"]) == "infantry"
    assert labeled_role("civic_centre", ["civic", "building"]) == "civic"
    assert labeled_role("house", ["building"]) == "building"


def test_counted_force_from_fake_like_entities():
    units = [
        {"kind": "swordsman", "cls": ["infantry", "melee"]},
        {"kind": "swordsman", "cls": ["infantry", "melee"]},
        {"kind": "cavalry_spearman", "cls": ["cavalry"]},
        {"kind": "citizen", "cls": ["worker"]},
    ]
    buildings = [{"kind": "civic_centre", "cls": ["civic", "building"]}, {"kind": "house", "cls": ["building"]}]
    f = counted_force(units, buildings)
    assert f.infantry == 2
    assert f.cavalry == 1
    assert f.civilians == 1
    assert f.civic == 1
    assert f.buildings == 1


def test_force_lines_keep_zero_civilians_and_singular():
    lines = force_lines(ForceCounts(infantry=1, cavalry=0, civilians=0, civic=1))
    assert "1 Infantry" in lines
    assert "0 Cavalry" in lines
    assert "0 Civilians" in lines
    assert "1 Civic centre" in lines
    assert "Civic centres" not in " ".join(lines)


def test_legend_describes_sprites_not_squares():
    from web.labels import MAP_LEGEND

    roles = {item.role: item.hint for item in MAP_LEGEND}
    assert "food" in roles
    assert "stone" in roles
    assert "metal" in roles
    joined = " ".join(item.hint for item in MAP_LEGEND).lower()
    assert "square" not in joined
    assert "sprite" in joined or "2.5d" in joined or "canopy" in joined


def test_counted_seen_skips_fogged():
    vis, fogged = counted_seen(
        [
            {"kind": "spearman", "cls": ["infantry"], "fogged": False},
            {"kind": "citizen", "cls": ["worker"], "fogged": True},
        ]
    )
    assert vis.infantry == 1
    assert vis.civilians == 0
    assert fogged == 1
