"""Rejected bots and orders: frozen dataclasses, team-scoped API, no rival leak."""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from web.rejects import (
    Reject,
    TeamRejects,
    collected_rejects,
    feed_item_for_reject,
    parsed_reject,
    rejects_for_player,
    with_reject,
)


def test_reject_is_frozen():
    item = Reject(t=1.0, source="order", error="nope", team="sparta", player=1)
    with pytest.raises(FrozenInstanceError):
        item.error = "changed"  # type: ignore[misc]


def test_with_reject_is_pure():
    empty = TeamRejects(match="A", team="sparta", player=1)
    item = Reject(t=2.0, source="bot", error="import socket is not allowed", team="sparta", player=1)
    nxt = with_reject(empty, item)
    assert empty.rejects == ()
    assert nxt.rejects == (item,)
    again = with_reject(nxt, item)
    assert again.rejects == (item,)


def test_parsed_reject_from_feed_prefix():
    item = parsed_reject(
        {
            "t": 10,
            "kind": "runner",
            "text": "order rejected: command 'evaluate' is not allow-listed",
            "player": 1,
            "team": "sparta",
        }
    )
    assert item.source == "order"
    assert item.error == "command 'evaluate' is not allow-listed"
    feed = feed_item_for_reject(item)
    assert feed["rejected"] is True
    assert feed["source"] == "order"


def test_collected_rejects_from_snap_and_bot_status(full_snap):
    items = collected_rejects(full_snap)
    sources = {(r.player, r.source, r.error) for r in items}
    assert (1, "order", "command 'evaluate' is not allow-listed") in sources
    assert (2, "bot", "import socket is not allowed") in sources
    sparta = rejects_for_player(full_snap, 1)
    assert all(r.player == 1 for r in sparta)
    assert any(r.source == "order" for r in sparta)
    assert not any(r.player == 2 for r in sparta)


def test_bot_status_does_not_duplicate_same_sha():
    snap = {
        "match": "A",
        "t": 20,
        "step": 99,
        "teams": [
            {
                "player": 2,
                "team": "gaul",
                "bot": {"status": "rejected", "error": "import socket is not allowed", "sha": "abc", "loaded_at": 10},
            }
        ],
        "feed": [
            {
                "t": 10,
                "kind": "runner",
                "text": "bot code rejected: import socket is not allowed",
                "player": 2,
                "team": "gaul",
                "source": "bot",
                "rejected": True,
                "error": "import socket is not allowed",
                "sha": "abc",
                "step": 50,
            }
        ],
        "rejects": [],
    }
    items = collected_rejects(snap)
    assert len(items) == 1
    assert items[0].source == "bot"


def test_github_pr_text_is_not_a_reject():
    snap = {
        "match": "A",
        "t": 1,
        "step": 1,
        "teams": [{"player": 1, "team": "sparta", "bot": {"status": "live", "error": None}}],
        "feed": [{"t": 1, "kind": "github", "text": "PR #4 checks failed", "player": 1, "team": "sparta"}],
        "rejects": [],
    }
    assert collected_rejects(snap) == ()
