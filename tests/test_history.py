from __future__ import annotations

import json
from pathlib import Path

import pytest

from arena import briefing as br
from arena.history import (
    RawEvent, RawMatch, RawSample, RawTeam, build_match_record, cc_credit, count_army,
)
from arena.history_db import (
    is_revealed, list_summaries, load_ended_records, load_record, record_match,
    set_revealed, to_json,
)
from arena.history_demo import PROFILES, seed_demo_league
from arena.visibility import Viewer, redact_result, visible_record, visible_summaries
from tests.support import migrated_db, seed_match_a


@pytest.fixture()
def league(tmp_path: Path):
    conn = migrated_db(tmp_path / "arena.db")
    seed_demo_league(conn)
    yield conn
    conn.close()


def test_record_fixture_match_a(tmp_path: Path) -> None:
    conn = migrated_db(tmp_path / "a.db")
    seed_match_a(conn)
    rec = record_match(conn, "A", round_n=1)
    assert rec.round == 1 and rec.duration_s == 20.0 and rec.winner == "rome"
    rome, cart = rec.results
    assert (rome.slug, rome.placement, rome.result) == ("rome", 1, "win")
    assert (cart.placement, cart.cc_lost, rome.cc_destroyed) == (2, 1, 1)
    assert rome.kills == 18 and rome.gathered == 900 + 400 + 20 + 80
    assert [p.t for p in rec.series["rome"]] == [0.0, 10.0, 20.0]
    assert rec.series["rome"][-1].pop == 28 and rec.series["rome"][0].army == 2
    loaded = load_record(conn, "A")
    assert loaded is not None and loaded.results == rec.results
    assert loaded.series == rec.series


def test_record_is_idempotent_and_rejects_live(league) -> None:
    before = load_record(league, "R1A")
    record_match(league, "R1A")
    assert load_record(league, "R1A") == before
    with pytest.raises(ValueError):
        record_match(league, "R4A")
    with pytest.raises(KeyError):
        record_match(league, "nope")


def test_key_events_exclude_strategy_leaks(league) -> None:
    rec = load_record(league, "R1A")
    kinds = {e.kind for e in rec.events}
    assert kinds <= {"game", "diplomacy", "admin", "derived"}
    text = " ".join(e.text for e in rec.events)
    assert "rush_v3" not in text and "boom economy" not in text
    assert any(e.text.startswith("First blood") for e in rec.events)


def test_placement_and_cc_credit() -> None:
    teams = tuple(RawTeam(s, s.title(), "#fff", s, i, f"sha{i}") for i, s in enumerate("abc", 1))
    ev = RawEvent(5.0, "c", "game", "c capital destroyed", {"building": "civic_centre"})
    assert cc_credit(ev, ["a", "b", "c"]) is None
    assert cc_credit(ev, ["a", "c"]) == "a"
    assert cc_credit(RawEvent(5.0, "c", "game", "x", {"by": "b"}), ["a", "b", "c"]) == "b"
    stats = tuple(
        RawSample(t, s, {"enemyUnitsKilled": k, "unitsLost": 0, "resourcesGathered": {"food": 10}})
        for t in (0.0, 10.0)
        for s, k in (("a", 3), ("b", 1), ("c", 0))
    )
    snaps = tuple(RawSample(t, s, {"me": {"pop": 0 if s == "c" else 9}}) for t in (0.0, 10.0) for s in "abc")
    raw = RawMatch("m", "map", 1, "ended", 1, None, None, "b", teams, stats, snaps, (ev,))
    rec = build_match_record(raw)
    assert [r.slug for r in rec.results] == ["b", "a", "c"]
    assert rec.results[-1].result == "eliminated"


def test_count_army() -> None:
    units = [{"cls": ["infantry", "melee"]}, {"cls": ["worker"]}, {"cls": ["ranged"]}, {}]
    assert count_army(units) == 2


def test_summaries_include_live_only_for_spectator(league) -> None:
    all_s = list_summaries(league)
    assert {s.id for s in all_s} == {"R1A", "R1B", "R2A", "R2B", "R3A", "R3B", "R4A"}
    team = visible_summaries(Viewer("team", "gaul"), all_s)
    assert "R4A" not in {s.id for s in team}
    assert len(visible_summaries(Viewer("spectator"), all_s)) == 7


def test_visibility_hides_other_bot_hashes_until_reveal(league) -> None:
    rec = load_record(league, "R1A")
    view = visible_record(Viewer("team", "gaul"), rec, revealed=False)
    by = {r.slug: r for r in view.results}
    assert by["gaul"].bot_sha and by["sparta"].bot_sha is None
    assert all(r.kills >= 0 for r in view.results)  # stats stay comparable
    opened = visible_record(Viewer("team", "gaul"), rec, revealed=True)
    assert all(r.bot_sha for r in opened.results)
    assert all(r.bot_sha for r in visible_record(Viewer("admin"), rec, False).results)
    live = load_record(league, "R4A")
    assert visible_record(Viewer("team", "gaul"), live, False) is None
    assert visible_record(Viewer("spectator"), live, False) is not None
    assert redact_result(Viewer("team", "gaul"), rec.results[0], False).bot_sha != rec.results[0].bot_sha or rec.results[0].slug == "gaul"


def test_reveal_flag(league) -> None:
    assert not is_revealed(league)
    set_revealed(league)
    assert is_revealed(league)
    set_revealed(league, False)
    assert not is_revealed(league)


def test_briefing_versus_field(league) -> None:
    records = load_ended_records(league)
    assert br.latest_round(records) == 3
    b = br.build_briefing("carthage", records, 3)
    assert b is not None and b.field_size == 8 and b.matches == 2
    assert b.rank == 8
    assert {f.metric for f in b.didnt} >= {"placement", "kills"}
    assert any(h.metric == "stall" for h in b.hints)
    assert br.build_briefing("carthage", records, 9) is None
    assert br.build_briefing("nobody", records, 3) is None


def test_briefing_hints_resource_mix(league) -> None:
    records = load_ended_records(league)
    rome = br.build_briefing("rome", records, 1)
    texts = " ".join(h.text for h in rome.hints)
    assert "no stone" in texts and "no metal" in texts
    athens = br.build_briefing("athens", records, 1)
    assert any("food" in h.text and "%" in h.text for h in athens.hints)


def test_briefing_has_no_code_or_strategy_fields(league) -> None:
    records = load_ended_records(league)
    for p in PROFILES:
        b = br.build_briefing(p.slug, records, 2)
        blob = json.dumps(to_json(b))
        for banned in ("rush_v3", "boom economy", "strategy", "prompt", "bot_sha", "git_sha"):
            assert banned not in blob


def test_briefing_excludes_live_matches(league) -> None:
    records = load_ended_records(league)
    assert all(r.status == "ended" for r in records)
    assert br.build_briefing("sparta", records, 4) is None


def test_to_json_adds_gathered(league) -> None:
    data = to_json(load_record(league, "R1A"))
    assert data["results"][0]["gathered"] == sum(data["results"][0][k] for k in ("food", "wood", "stone", "metal"))
    assert data["series"]["sparta"][0]["t"] == 0.0
    json.dumps(data)


def test_cli_history(tmp_path: Path, capsys) -> None:
    from arena.cli import main

    db = str(tmp_path / "cli.db")
    assert main(["history", "seed-demo", "--db", db]) == 0
    assert main(["history", "briefing", "--db", db, "--team", "sparta"]) == 0
    out = capsys.readouterr().out
    assert '"team": "sparta"' in out
    assert main(["history", "briefing", "--db", db, "--team", "nobody"]) == 1
    assert main(["history", "reveal", "--db", db]) == 0


def test_key_events_use_display_names(league) -> None:
    rec = load_record(league, "R1A")
    text = " | ".join(e.text for e in rec.events)
    assert "Rome declared enemy on Gaul" in text
    assert "Carthage capital destroyed" in text
    assert "rome " not in text and "cart " not in text


def test_season_stats(league) -> None:
    from arena.season import build_season

    season = build_season(load_ended_records(league))
    assert season.matches == 6 and season.rounds == (1, 2, 3)
    assert len(season.teams) == 8 and len(season.trend) == 8 * 3
    assert sum(t.wins for t in season.teams) == 6
    top = season.teams[0]
    assert top.wins == max(t.wins for t in season.teams)
    assert len(top.match_ids) == 6 and len(top.win_ids) == top.wins
    t = next(t for t in season.teams if t.slug == "sparta")
    assert t.kd == round(t.kills / max(t.losses, 1), 2)
    assert t.avg_gathered == round(t.avg_food + t.avg_wood + t.avg_stone + t.avg_metal, 1) or abs(
        t.avg_gathered - (t.avg_food + t.avg_wood + t.avg_stone + t.avg_metal)
    ) < 1
    assert build_season(()).teams == ()


def test_match_highlights(league) -> None:
    from arena.season import match_highlights

    rec = load_record(league, "R1A")
    h = match_highlights(rec)
    assert h.winner.slug == rec.winner and h.duration_s == 600.0
    assert h.top_killer.value == max(r.kills for r in rec.results)
    assert h.top_gatherer.value == max(r.gathered for r in rec.results)
