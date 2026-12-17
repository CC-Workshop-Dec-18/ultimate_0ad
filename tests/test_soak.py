"""Pure parts of tools/soak.py: percentiles, request summaries, growth slopes, upload-round checks."""

from __future__ import annotations

import importlib.util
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


def test_summarize_requests_splits_not_ready_503_from_real_5xx():
    samples = [
        soak.RequestSample("GET /api/state", 1.0, 0.010, 200),
        soak.RequestSample("GET /api/state", 2.0, 0.020, 503),
        soak.RequestSample("GET /api/state", 3.0, 0.030, 500),
        soak.RequestSample("GET /api/state", 4.0, 5.000, 0),
        soak.RequestSample("POST /api/data/sql", 5.0, 0.040, 429),
    ]
    summary = soak.summarize_requests(samples)
    state = summary["GET /api/state"]
    assert (state["count"], state["http_5xx"], state["http_503"], state["no_answer"]) == (4, 1, 1, 1)
    assert state["max_ms"] == 30.0  # an unanswered request has no latency
    assert summary["POST /api/data/sql"]["http_429"] == 1


def test_slope_per_hour_and_warmup():
    flat = [(t * 60.0, 100.0) for t in range(30)]
    rising = [(t * 60.0, 100.0 + t) for t in range(30)]  # +1 per minute
    assert soak.slope_per_hour(flat) == 0.0
    assert abs(soak.slope_per_hour(rising) - 60.0) < 1e-9
    assert soak.slope_per_hour(rising[:2]) is None
    assert soak.settled(rising, 600)[0][0] == 600.0


def upload(team, sent_s, sha, round_no, status=200):
    return soak.Upload(team, sent_s, sent_s + 0.5, status, sha * 12, round_no)


def test_upload_rounds_pass_when_each_round_pins_the_newest_upload():
    uploads = [upload("rome", 1, "a", 1), upload("rome", 100, "b", 2), upload("rome", 200, "c", 2), upload("gaul", 5, "d", 1)]
    starts = [soak.RoundStart(1, 10, 11, {"rome": "a" * 12, "gaul": "d" * 12}),
              soak.RoundStart(2, 300, 301, {"rome": "c" * 12, "gaul": "d" * 12})]
    assert soak.check_upload_rounds(uploads, starts) == []


def test_upload_rounds_catch_a_stale_pin_and_a_wrong_round():
    uploads = [upload("rome", 1, "a", 1), upload("rome", 100, "b", 3)]
    starts = [soak.RoundStart(1, 10, 11, {"rome": "a" * 12}), soak.RoundStart(2, 300, 301, {"rome": "a" * 12})]
    problems = soak.check_upload_rounds(uploads, starts)
    assert any("queued for round 3" in problem for problem in problems)
    assert any("round 2 pinned rome=aaaaaaaaaaaa" in problem for problem in problems)


def test_upload_overlapping_a_start_may_land_in_either_round():
    uploads = [upload("rome", 1, "a", 1), soak.Upload("rome", 299.5, 300.5, 200, "b" * 12, 3)]
    starts = [soak.RoundStart(1, 10, 11, {"rome": "a" * 12}), soak.RoundStart(2, 300, 301, {"rome": "a" * 12}),
              soak.RoundStart(3, 600, 601, {"rome": "b" * 12})]
    assert soak.check_upload_rounds(uploads, starts) == []


def test_missing_ids():
    assert soak.missing_ids({"R1-M1", "S1"}, {"R1-M1"}) == ["S1"]
