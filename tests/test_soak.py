"""Pure parts of tools/soak.py: statistics, and the tournament checks (uploads -> next match, reveals,
standings, join plan)."""

from __future__ import annotations

import importlib.util
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_soak():
    spec = importlib.util.spec_from_file_location("tools_soak", ROOT / "tools" / "soak.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["tools_soak"] = module  # dataclasses look their module up while the class is built
    spec.loader.exec_module(module)
    return module


soak = load_soak()


def test_percentile_nearest_rank():
    values = [float(v) for v in range(1, 101)]
    assert soak.percentile(values, 0.50) == 50.0
    assert soak.percentile(values, 0.95) == 95.0
    assert soak.percentile([], 0.5) is None
    assert soak.percentile([7.0], 0.95) == 7.0


def test_summarize_requests_separates_designed_answers_from_failures():
    samples = [
        soak.RequestSample("GET /api/state", 1.0, 0.010, 200),
        soak.RequestSample("GET /api/state", 2.0, 0.020, 503),
        soak.RequestSample("GET /api/state", 3.0, 0.030, 500),
        soak.RequestSample("GET /api/state", 4.0, 5.000, 0),
        soak.RequestSample("GET /api/rounds/N/bots", 5.0, 0.040, 409),
    ]
    summary = soak.summarize_requests(samples)
    state = summary["GET /api/state"]
    assert (state["count"], state["http_5xx"], state["http_503"], state["no_answer"]) == (4, 1, 1, 1)
    assert state["max_ms"] == 30.0  # an unanswered request has no latency
    assert summary["GET /api/rounds/N/bots"]["http_409"] == 1
    assert summary["GET /api/rounds/N/bots"]["http_4xx_other"] == 0


def test_slope_warmup_and_gaps():
    rising = [(t * 60.0, 100.0 + t) for t in range(30)]  # +1 per minute
    assert abs(soak.slope_per_hour(rising) - 60.0) < 1e-9
    assert soak.slope_per_hour(rising[:2]) is None
    assert soak.settled(rising, 600)[0][0] == 600.0
    assert soak.longest_gap_s([1.0, 2.0, 6.0], 0.0, 7.0) == 4.0
    assert soak.longest_gap_s([], 0.0, 7.0) == 7.0
    stages = [(0.0, "match", 1), (300.0, "review", 1), (600.0, "match", 2)]
    assert soak.stage_windows(stages, 900.0, "match") == [(0.0, 300.0), (600.0, 900.0)]


def upload(team, at, sha, round_no, stage="match", status=200):
    return soak.Upload(team, at, at + 0.5, status, sha * 12, round_no, stage)


def rounds(*pins):
    return [soak.PlayedRound(index + 1, pinned, played) for index, (pinned, played) in enumerate(pins)]


def test_each_upload_plays_in_the_next_match():
    uploads = [upload("rome", 1, "a", 1, "idle"), upload("rome", 400, "b", 2, "match"), upload("rome", 500, "c", 2, "review"),
               upload("gaul", 2, "d", 1, "idle")]
    played = rounds((10, {"rome": "a" * 12, "gaul": "d" * 12}), (600, {"rome": "c" * 12, "gaul": "d" * 12}))
    assert soak.check_next_match(uploads, played, 2.0) == []


def test_upload_check_catches_a_stale_bot_and_a_wrong_round():
    uploads = [upload("rome", 1, "a", 1, "idle"), upload("rome", 400, "b", 3)]
    played = rounds((10, {"rome": "a" * 12}), (600, {"rome": "a" * 12}))
    problems = soak.check_next_match(uploads, played, 2.0)
    assert any("queued for round 3, next match is [2]" in problem for problem in problems)
    assert any("round 2: rome played aaaaaaaaaaaa" in problem for problem in problems)


def test_upload_racing_a_pin_may_go_either_way():
    uploads = [upload("rome", 1, "a", 1, "idle"), soak.Upload("rome", 599.5, 600.4, 200, "b" * 12, 2, "review")]
    assert soak.check_next_match(uploads, rounds((10, {"rome": "a" * 12}), (600, {"rome": "a" * 12})), 2.0) == []
    assert soak.check_next_match(uploads, rounds((10, {"rome": "a" * 12}), (600, {"rome": "b" * 12})), 2.0) == []


def test_upload_check_reports_refused_uploads():
    problems = soak.check_next_match([upload("rome", 1, "a", 1, status=-1)], rounds((10, {})), 2.0)
    assert problems and "answered http -1" in problems[0]


def test_reveals_must_stay_409_until_the_match_ends_then_open():
    ended = {1: 1000.0}
    good = [soak.RevealProbe(1, "bots", 900.0, 409), soak.RevealProbe(1, "bots", 1010.0, 200),
            soak.RevealProbe(1, "view", 1003.0, 404), soak.RevealProbe(2, "view", 1010.0, 409),
            soak.RevealProbe(1, "bots", 999.5, 200)]  # inside the slack: either is fine
    assert soak.check_reveals(good, ended, 2.0) == []
    bad = [soak.RevealProbe(1, "bots", 900.0, 200), soak.RevealProbe(2, "bots", 900.0, 500), soak.RevealProbe(1, "bots", 1010.0, 409)]
    problems = soak.check_reveals(bad, ended, 2.0)
    assert len(problems) == 3 and "100s before its end" in problems[0]


def result_row(team_id, round_no, placement, points, result="loss", killed=3):
    return {"workshop_team_id": team_id, "round": round_no, "match_id": f"R{round_no}-M1", "placement": placement,
            "points": points, "result": result, "units_killed": killed, "units_lost": 1, "units_trained": 5,
            "food_gathered": 100, "wood_gathered": 50}


def standing(rank, team_id, rows):
    return {"rank": rank, "team_id": team_id, "name": f"team {team_id}", "matches": len(rows),
            "wins": sum(r["result"] == "win" for r in rows), "points": sum(r["points"] for r in rows),
            "units_killed": sum(r["units_killed"] for r in rows), "units_lost": len(rows), "units_trained": 5 * len(rows),
            "food_gathered": 100 * len(rows), "wood_gathered": 50 * len(rows),
            "rounds": [{"round": r["round"], "match_id": r["match_id"], "placement": r["placement"], "points": r["points"]} for r in rows]}


def test_standings_add_up_and_a_wrong_total_is_caught():
    first = [result_row(1, 1, 1, 8, "win"), result_row(1, 2, 2, 7)]
    second = [result_row(2, 1, 2, 7), result_row(2, 2, 1, 8, "win", killed=9)]
    standings = [standing(1, 2, second), standing(2, 1, first)]
    assert soak.check_standings(standings, first + second) == []
    standings[0] = {**standings[0], "points": 99, "units_killed": 1}
    problems = soak.check_standings(standings, first + second)
    assert any("points 99" in problem for problem in problems) and any("units_killed 1" in problem for problem in problems)
    assert any("not in the standings" in problem for problem in soak.check_standings(standings[1:], first + second))


def test_join_plan_fills_rome_then_overflows():
    plan = soak.join_plan(30, 5, random.Random(1))
    assert len(plan) == 30 and [team for _, team in plan[:6]] == ["rome"] * 6
    assert sum(team == "anywhere" for _, team in plan) >= 7 and len({name for name, _ in plan}) == 30

