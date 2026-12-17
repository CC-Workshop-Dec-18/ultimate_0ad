from runner.bench import BenchPolicy, BotHealth, health_after_failure, health_after_success

POLICY = BenchPolicy(crash_limit=3, bench_s=30.0)


def test_benched_on_third_failure_then_fresh_streak():
    health = BotHealth()
    for expected in (1, 2):
        outcome = health_after_failure(health, "boom", 100.0, POLICY)
        assert not outcome.is_newly_benched and outcome.failures_in_a_row == expected
        health = outcome.health
    outcome = health_after_failure(health, "boom", 100.0, POLICY)
    assert outcome.is_newly_benched and outcome.failures_in_a_row == 3
    assert outcome.health.is_benched(129.0) and not outcome.health.is_benched(130.0)
    assert outcome.health.crash_streak == 0


def test_success_clears_streak_and_error():
    health = health_after_failure(BotHealth(), "boom", 0.0, POLICY).health
    assert health_after_success(health) == BotHealth()
