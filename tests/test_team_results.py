"""Team-of-people result rules: score, timeout winner, elimination time."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "live"))

from team_results import SeriesSample, Standing, elimination_time, match_score, timeout_winner  # noqa: E402


def test_score_is_share_of_rivals_outlasted():
    assert [match_score(place, 8) for place in (1, 2, 8)] == [1.0, round(6 / 7, 4), 0.0]
    assert match_score(1, 2) == 1.0 and match_score(2, 2) == 0.0 and match_score(1, 1) == 1.0


def test_timeout_winner_is_the_highest_score_still_standing():
    standings = [
        Standing("rome", is_defeated=True, population=999, kills=999),
        Standing("gaul", is_defeated=False, population=40, kills=3),
        Standing("athens", is_defeated=False, population=40, kills=9),
        Standing("sparta", is_defeated=False, population=12, kills=50),
    ]
    assert timeout_winner(standings) == "athens"
    assert timeout_winner([Standing("a", False, 5, 5), Standing("b", False, 5, 5)]) == "a"
    assert timeout_winner([Standing("rome", True, 0, 0)]) is None


def test_elimination_time_is_when_the_slot_stayed_out():
    samples = [SeriesSample(0, 5, 0), SeriesSample(10, 0, 1), SeriesSample(20, 2, 1), SeriesSample(30, 0, 1), SeriesSample(40, 0, 1)]
    assert elimination_time(samples) == 30
    assert elimination_time(samples[:3]) is None
