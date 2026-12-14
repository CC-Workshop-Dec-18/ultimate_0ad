from __future__ import annotations

import itertools

import pytest

from arena.standings import (
    Game,
    GameSide,
    StandingsSettings,
    compute_standings,
    pair_rate,
)


def game(mid: str, a: str, b: str, winner: str | None, *, va: int = 1, vb: int = 1,
         ka: int = 4, kb: int = 2, t: str | None = None, tournament: str = "t") -> Game:
    return Game(
        match_id=mid,
        tournament_id=tournament,
        ended_at=t or f"2026-12-18T18:{int(mid[1:]) % 60:02d}:00Z",
        ended_by="win",
        sides=(
            GameSide(a, a.title(), va, 1 if winner == a else 2, ka, kb, 100),
            GameSide(b, b.title(), vb, 1 if winner == b else 2, kb, ka, 80),
        ),
        winner=winner,
    )


def round_robin(teams: list[str], quota: int, winner_of, start: int = 0) -> list[Game]:
    out: list[Game] = []
    n = start
    for x, y in itertools.combinations(teams, 2):
        for i in range(quota):
            n += 1
            a, b = (x, y) if i % 2 == 0 else (y, x)
            out.append(game(f"g{n}", a, b, winner_of(x, y)))
    return out


def by_slug(rows):
    return {r.slug: r for r in rows}


def test_pair_rate_shrinks_toward_half() -> None:
    assert pair_rate(0, 0, 0, 2.0) == 0.5
    assert pair_rate(4, 0, 4, 2.0) == pytest.approx(5 / 6)
    assert pair_rate(0, 4, 4, 2.0) == pytest.approx(0.5)


def test_ranking_and_complete_quota() -> None:
    order = {"alpha": 0, "bravo": 1, "charlie": 2}
    games = round_robin(list(order), 4, lambda x, y: x if order[x] < order[y] else y)
    st = compute_standings(games, StandingsSettings(quota=4, shrink=2.0))
    rows = st.rows
    assert [r.slug for r in rows] == ["alpha", "bravo", "charlie"]
    assert [r.rank for r in rows] == [1, 2, 3]
    assert all(not r.provisional and r.games_vs_each_min == 4 for r in rows)
    assert rows[0].score > rows[1].score > rows[2].score
    assert rows[0].wins == 8 and rows[0].losses == 0
    assert len(st.head_to_head) == 6


def test_provisional_until_quota_and_ranked_last() -> None:
    games = round_robin(["alpha", "bravo"], 4, lambda x, y: y)
    games += [game("g90", "charlie", "alpha", "charlie"), game("g91", "charlie", "bravo", "charlie")]
    rows = by_slug(compute_standings(games).rows)
    assert rows["charlie"].provisional and rows["charlie"].games_vs_each_min == 1
    assert rows["alpha"].provisional and rows["bravo"].provisional
    st = compute_standings(
        round_robin(["alpha", "bravo", "charlie"], 4, lambda x, y: y)
        + [game("g99", "charlie", "alpha", "charlie")]
    )
    assert all(not r.provisional for r in st.rows)


def test_incomplete_team_ranks_below_complete_teams_even_with_perfect_score() -> None:
    games = round_robin(["alpha", "bravo", "charlie"], 4, lambda x, y: x)
    games = [g for g in games if "charlie" not in {s.slug for s in g.sides}]
    games += [game(f"h{i}", "delta", "alpha", "delta") for i in range(2)]
    games += [game(f"i{i}", "delta", "bravo", "delta") for i in range(2)]
    games += [game(f"j{i}", "delta", "charlie", "delta") for i in range(2)]
    rows = compute_standings(games).rows
    assert rows[-1].provisional or any(r.provisional for r in rows)
    first_prov = next(i for i, r in enumerate(rows) if r.provisional)
    assert all(r.provisional for r in rows[first_prov:])


def test_only_current_versions_count_and_old_games_dropped() -> None:
    base = round_robin(["alpha", "bravo"], 4, lambda x, y: x)
    assert by_slug(compute_standings(base).rows)["alpha"].score > 0.8
    bravo_v2 = [game(f"n{i}", "alpha", "bravo", "bravo", vb=2) for i in range(4)]
    rows = by_slug(compute_standings(base + bravo_v2).rows)
    assert rows["bravo"].version == 2 and rows["alpha"].version == 1
    assert rows["bravo"].score > rows["alpha"].score
    assert rows["alpha"].games == 4


def test_extra_games_beyond_quota_do_not_change_score() -> None:
    games = round_robin(["alpha", "bravo", "charlie"], 4, lambda x, y: x)
    base = by_slug(compute_standings(games).rows)
    lopsided = games + [
        game(f"x{i}", "charlie", "alpha", "charlie", t=f"2027-01-01T00:{i:02d}:00Z") for i in range(20)
    ]
    after = by_slug(compute_standings(lopsided).rows)
    for slug in base:
        assert after[slug].score == base[slug].score
        assert after[slug].games == base[slug].games


def test_queue_order_and_volume_cannot_help_a_team() -> None:
    teams = ["alpha", "bravo", "charlie"]
    games = round_robin(teams, 4, lambda x, y: y)
    spam = games + [
        game(f"s{i}", "alpha", "bravo", "alpha", t=f"2027-01-01T01:{i:02d}:00Z") for i in range(30)
    ]
    assert compute_standings(spam).rows == compute_standings(games).rows
    assert compute_standings(list(reversed(spam))).rows == compute_standings(games).rows


def test_spamming_old_versions_does_not_help() -> None:
    games = round_robin(["alpha", "bravo"], 4, lambda x, y: y)
    old_wins = [game(f"o{i}", "alpha", "bravo", "alpha", va=0, vb=1) for i in range(10)]
    rows = by_slug(compute_standings(games + old_wins).rows)
    assert rows["alpha"].version == 1 and rows["alpha"].score < 0.5


def test_equal_weight_per_rival_not_per_game() -> None:
    games = [game(f"a{i}", "alpha", "bravo", "alpha") for i in range(4)]
    games += [game(f"b{i}", "alpha", "charlie", "charlie") for i in range(4)]
    rows = by_slug(compute_standings(games, StandingsSettings(quota=4, shrink=0.0)).rows)
    assert rows["alpha"].score == pytest.approx(0.5)


def test_tournaments_are_separate() -> None:
    a = round_robin(["alpha", "bravo"], 4, lambda x, y: x)
    b = [game(f"z{i}", "alpha", "bravo", "bravo", tournament="other") for i in range(4)]
    st = compute_standings(a + b)
    scores = {(r.tournament_id, r.slug): r.score for r in st.rows}
    assert scores[("t", "alpha")] > 0.5 > scores[("other", "alpha")]


def test_versions_summarise_all_games_for_analysis() -> None:
    games = [game("g1", "alpha", "bravo", "alpha"), game("g2", "alpha", "bravo", "bravo", va=2)]
    versions = {(v.slug, v.version): v for v in compute_standings(games).versions}
    assert versions[("alpha", 1)].wins == 1 and versions[("alpha", 2)].losses == 1
    assert versions[("bravo", 1)].games == 2
