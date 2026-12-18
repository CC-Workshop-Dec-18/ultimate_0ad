"""Main-lane rules: safety time limit, team-of-people names, sit-out slots, replay dir per lane."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "live"))

import match_ctl as match_control  # noqa: E402

from runner.config import load_match  # noqa: E402
from runner.service import IDLE_DIR, is_past_limit, named_teams, replay_dir_for, standings_at, team_rows, teams_for_pins  # noqa: E402


def test_time_limit_counts_unpaused_wall_time_and_zero_is_off():
    tally = match_control.PaceTally(unpaused_wall_s=25 * 60.0)
    assert is_past_limit(tally, 25 * 60.0)
    assert not is_past_limit(match_control.PaceTally(unpaused_wall_s=24 * 60.0), 25 * 60.0)
    assert not is_past_limit(tally, 0.0)


def test_team_names_replace_nation_names_and_carry_the_team_id():
    config = load_match(str(ROOT / "match" / "two.json"))
    teams = named_teams(config.teams, {"gaul": (3, "Night Owls")})
    assert [(t.slug, t.name) for t in teams] == [("sparta", "Sparta"), ("gaul", "Night Owls")]
    assert [row["workshop_team_id"] for row in team_rows(teams, {"gaul": (3, "Night Owls")})] == [None, 3]


def test_a_slot_that_sits_out_plays_the_idle_bot():
    config = load_match(str(ROOT / "match" / "two.json"))
    teams = teams_for_pins(config, (match_control.Pin("sparta", "", "", "starter"), match_control.Pin("gaul", "", "", "idle")))
    assert Path(teams[1].faction_dir) == IDLE_DIR and (IDLE_DIR / "strategy.py").is_file()


def test_only_the_pinned_teams_play_as_players_one_to_n():
    """ARENA_TEAM_COUNT: Mason plays fewer than eight teams; the engine needs players 1..N."""
    config = load_match(str(ROOT / "match" / "eight.json"))
    pins = tuple(match_control.Pin(slug, "", "", "starter") for slug in ("rome", "athens", "sparta", "gaul"))
    teams = teams_for_pins(config, pins)
    assert sorted((t.player_id, t.slug) for t in teams) == [(1, "sparta"), (2, "gaul"), (3, "rome"), (4, "athens")]
    assert len(teams_for_pins(config, ())) == 8  # no pins (a test match): everyone


def test_standings_from_engine_state():
    config = load_match(str(ROOT / "match" / "two.json"))
    raw = {"players": [{}, {"state": "active", "popCount": 12}, {"state": "defeated", "popCount": 0}]}
    standings = standings_at(raw, config.teams, {"sparta": {"enemyUnitsKilled": 4}})
    assert [(s.slug, s.is_defeated, s.population, s.kills) for s in standings] == [("sparta", False, 12, 4), ("gaul", True, 0, 0)]


def test_each_lane_finds_its_own_replay_dir(tmp_path: Path):
    for name, match_id in (("2026-12-18_0001", "R1-M1"), ("2026-12-18_0002", "S20261218-100000-1")):
        (tmp_path / name).mkdir()
        (tmp_path / name / "commands.txt").write_text('start {"settings":{"Name":"' + match_id + '","Size":256}}\n')
    assert replay_dir_for("R1-M1", set(), tmp_path).name == "2026-12-18_0001"
    assert replay_dir_for("S20261218-100000-1", set(), tmp_path).name == "2026-12-18_0002"
