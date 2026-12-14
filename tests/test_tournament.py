from __future__ import annotations

import pytest

from arena import tournament as tn
from tests.support import migrated_db

NOW = "2026-12-18T17:00:00Z"
LATER = "2026-12-18T17:20:00Z"


def test_lifecycle_is_a_one_way_street() -> None:
    t = tn.new_tournament("ws", "Workshop", NOW, tn.TournamentSettings(max_rounds=2))
    assert t.status == "draft" and t.rounds == () and t.open_round is None
    with pytest.raises(tn.TransitionError):
        tn.next_round(t, NOW)
    with pytest.raises(tn.TransitionError):
        tn.end(t, NOW)
    t = tn.start(t, NOW)
    assert t.status == "running" and t.open_round and t.open_round.n == 1 and t.started_at == NOW
    t = tn.next_round(t, LATER)
    assert [r.status for r in t.rounds] == ["closed", "open"] and t.rounds[0].closed_at == LATER
    with pytest.raises(tn.TransitionError, match="last round"):
        tn.next_round(t, LATER)
    done = tn.end(t, LATER)
    assert done.status == "ended" and done.open_round is None and done.ended_at == LATER
    for fn in (tn.start, tn.next_round, tn.end):
        with pytest.raises(tn.TransitionError):
            fn(done, LATER)


def test_validation() -> None:
    for bad in ("", "Has Space", "UPPER", "x" * 40):
        with pytest.raises(tn.TransitionError):
            tn.new_tournament(bad, "n", NOW)
    with pytest.raises(tn.TransitionError):
        tn.new_tournament("ok", "n", NOW, tn.TournamentSettings(max_rounds=0))


def test_db_roundtrip_and_single_running_tournament(tmp_path) -> None:
    conn = migrated_db(tmp_path / "a.db")
    assert tn.current(conn) is None
    tn.apply(conn, "create", "one", name="One", settings=tn.TournamentSettings(max_rounds=2, max_sim_seconds=600))
    tn.apply(conn, "create", "two", name="Two")
    with pytest.raises(tn.TransitionError, match="already exists"):
        tn.apply(conn, "create", "one")
    tn.apply(conn, "start", "one")
    with pytest.raises(tn.TransitionError, match="already running"):
        tn.apply(conn, "start", "two")
    t = tn.apply(conn, "next", "one")
    loaded = tn.load(conn, "one")
    assert loaded == t and loaded.settings.max_sim_seconds == 600 and len(loaded.rounds) == 2
    assert tn.current(conn).id == "one"
    tn.apply(conn, "end", "one")
    assert tn.load(conn, "one").status == "ended"
    tn.apply(conn, "start", "two")
    with pytest.raises(tn.TransitionError, match="no tournament"):
        tn.apply(conn, "start", "ghost")
    with pytest.raises(tn.TransitionError, match="unknown action"):
        tn.apply(conn, "explode", "two")
    conn.close()
