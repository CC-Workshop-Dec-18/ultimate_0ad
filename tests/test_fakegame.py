from __future__ import annotations

import json
from pathlib import Path

from arena.models import parsed_team_state
from runner.fakegame import load_recording
from runner.recording import generate_fake_match

SNAPSHOT = Path("tests/snapshots/fake_match_A.json")


def test_checked_in_recording_matches_generator() -> None:
    generated = generate_fake_match()
    on_disk = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert on_disk["match"] == generated["match"]
    assert len(on_disk["frames"]) == len(generated["frames"])
    assert on_disk == generated


def test_every_frame_is_a_team_state() -> None:
    recording = load_recording(SNAPSHOT)
    assert recording["frames"]
    for frame in recording["frames"]:
        assert set(frame["states"]) == {"rome", "gaul"}
        for raw in frame["states"].values():
            state = parsed_team_state(raw)
            assert state.match == "A"
            # Fog: a team state must not include the other team's full army as own units.
            owners_in_enemies = {e.owner for e in state.visible_enemies}
            assert state.me.player not in owners_in_enemies


def test_load_recording_falls_back(tmp_path: Path) -> None:
    missing = tmp_path / "nope.json"
    data = load_recording(missing)
    assert data["frames"]
