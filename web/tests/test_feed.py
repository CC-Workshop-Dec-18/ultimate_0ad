from dataclasses import FrozenInstanceError

import pytest

from web.fake import FakeMatch
from web.feed import RareFeed, is_rare_feed, team_may_see_feed
from web.filter import spectator_state, team_state
from web.store import ControlBus


def test_rare_feed_is_frozen():
    p = RareFeed()
    with pytest.raises(FrozenInstanceError):
        p.kinds = frozenset()  # type: ignore[misc]


def test_marching_is_not_a_feed_event():
    assert not is_rare_feed({"kind": "bot", "text": "army of 14 marching"})
    assert not is_rare_feed({"kind": "game", "text": "lost 1 soldier(s)"})
    assert not is_rare_feed({"kind": "linear", "text": "ROM-12 in progress"})
    assert is_rare_feed({"kind": "kill", "text": "Sparta killed 2 Gaul soldier(s)"})
    assert is_rare_feed({"kind": "github", "text": "PR #4 merged"})
    assert is_rare_feed({"kind": "victory", "text": "Rome is victorious"})
    assert is_rare_feed({"kind": "runner", "rejected": True, "source": "order", "text": "order rejected"})


def test_rival_pr_stays_off_team_feed():
    pr = {"kind": "github", "text": "PR gaul", "player": 2, "team": "gaul"}
    kill = {"kind": "kill", "text": "Sparta killed 1 Gaul soldier", "player": 1, "team": "sparta", "killer": "sparta", "victim": "gaul"}
    other = {"kind": "kill", "text": "Rome killed 2 Carthage soldiers", "player": 3, "team": "rome", "killer": "rome", "victim": "carthage"}
    assert not team_may_see_feed(pr, 1, "sparta")
    assert team_may_see_feed(kill, 1, "sparta")
    assert team_may_see_feed(kill, 2, "gaul")
    assert not team_may_see_feed(kill, 3, "rome")
    assert not team_may_see_feed(other, 1, "sparta")
    assert not team_may_see_feed(other, 2, "gaul")


def test_fake_feed_is_kills_rejects_pr_victory(settings):
    snap = FakeMatch(settings, ControlBus(), seed=28).snapshot()
    kinds = {e["kind"] for e in snap["feed"]}
    texts = " ".join(e["text"] for e in snap["feed"]).lower()
    assert "marching" not in texts
    assert "lost " not in texts
    assert kinds <= {"kill", "github", "victory", "runner"}
    assert "kill" in kinds
    assert "github" in kinds
    assert "victory" in kinds
    st = team_state(snap, 1)
    feed_kinds = {e.kind for e in st.feed}
    assert "bot" not in feed_kinds
    assert any(e.rejected for e in st.feed)
    spec = spectator_state(snap)
    assert all(e.kind in {"kill", "github", "victory", "runner", "reject"} for e in spec.feed)
    assert not any(e.kind in {"train", "gather"} for e in spec.feed)


def test_units_walk_and_keep_velocity(settings):
    match = FakeMatch(settings, ControlBus(), seed=28)
    before = {(u["id"], u["x"], u["z"]) for t in match.teams for u in t["units"]}
    snap = match.snapshot()
    u0 = snap["teams"][0]["units"][0]
    assert "vx" in u0 and "vz" in u0
    assert abs(u0["vx"]) + abs(u0["vz"]) > 0.5
    for _ in range(8):
        match.tick()
    after = {(u["id"], u["x"], u["z"]) for t in match.teams for u in t["units"]}
    moved = {a[0] for a in after} & {b[0] for b in before}
    changed = 0
    pos0 = {i: (x, z) for i, x, z in before}
    for i, x, z in after:
        if i in pos0 and (abs(pos0[i][0] - x) > 0.2 or abs(pos0[i][1] - z) > 0.2):
            changed += 1
    assert changed >= 20
    assert moved
