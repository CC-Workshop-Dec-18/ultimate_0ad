"""Contracts from SPEC section 4 round-trip through frozen dataclasses."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from arena.codec import to_jsonable
from arena.models import (
    DEFAULT_MATCH_POLICY,
    Event,
    MatchConfig,
    MatchPolicy,
    TeamState,
    is_over_player_cap,
    parsed_event,
    parsed_match_config,
    parsed_team_state,
)

SPEC_STATE = {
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
    "units": [
        {"id": 4211, "kind": "swordsman", "cls": ["infantry", "melee"], "x": 402, "z": 388, "hp": 0.4}
    ],
    "buildings": [{"id": 301, "kind": "civic_centre", "x": 300, "z": 310, "hp": 1.0}],
    "visible_enemies": [
        {
            "id": 5120,
            "owner": 1,
            "kind": "cavalry_spearman",
            "x": 380,
            "z": 410,
            "fogged": False,
        }
    ],
    "stats": {"enemyUnitsKilled": 11, "unitsLost": 23, "percentMapControlled": 14},
    "feed": [{"t": 588, "kind": "game", "text": "lost 6 swordsmen near (380, 410)"}],
}


def test_spec_team_state_example_parses() -> None:
    state = parsed_team_state(SPEC_STATE)
    assert state.me.team == "rome"
    assert state.visible_enemies[0].fogged is False
    dumped = to_jsonable(state)
    again = parsed_team_state(dumped)
    assert again.step == 3062
    assert dataclasses.is_dataclass(state) and state.__dataclass_params__.frozen  # type: ignore[attr-defined]


def test_team_state_is_frozen() -> None:
    state = parsed_team_state(SPEC_STATE)
    with pytest.raises(dataclasses.FrozenInstanceError):
        state.t = 0  # type: ignore[misc]


def test_event_shape() -> None:
    event = Event(
        id=1,
        match="A",
        t_game=12.0,
        t_wall=1.0,
        team="rome",
        kind="github",
        text="PR merged",
        data_json={"number": 4},
    )
    assert event.kind == "github"
    with pytest.raises(ValueError):
        parsed_event(
            {
                "match": "A",
                "t_game": 0,
                "t_wall": 0,
                "kind": "not-a-kind",
                "text": "x",
            }
        )


def test_match_config_caps_players() -> None:
    raw = json.loads((Path("match/A.json")).read_text())
    cfg = parsed_match_config(raw)
    assert cfg.id == "A"
    assert len(cfg.teams) == 2
    raw["teams"] = [
        {**raw["teams"][0], "slug": f"t{i}", "player_id": i} for i in range(1, 10)
    ]
    with pytest.raises(ValueError):
        parsed_match_config(raw, policy=DEFAULT_MATCH_POLICY)
    assert is_over_player_cap(9, MatchPolicy(max_players_per_match=8))
    assert not is_over_player_cap(8, MatchPolicy(max_players_per_match=8))


def test_eight_is_not_hardcoded_outside_match_validation() -> None:
    """SPEC section 2: do not hardcode 8 in runner/web/sdk besides match.json validation."""
    offenders = []
    skip = {
        "arena/constants.py",
        "arena/models.py",
        "tests/test_models.py",
        "tests/test_python_style.py",
    }
    for path in Path(".").rglob("*.py"):
        rel = path.as_posix()
        if rel.startswith(".") or "/__pycache__/" in rel or rel in skip:
            continue
        if rel.startswith("prototype/"):
            continue
        text = path.read_text(encoding="utf-8")
        if "MAX_NUM_PLAYERS" in text or "max_players = 8" in text:
            offenders.append(rel)
    assert offenders == []
