"""Resource nodes: ids, amounts, deltas, and depletion in /api/state."""

from __future__ import annotations

from web.keys import by_role, by_slug
from web.nodes import NodeBook, merge_payload, with_payloads


def row(i, amount, visible=True, seen_t=10.0, k="tree"):
    return {"id": i, "k": k, "x": float(i), "z": 1.0, "amount": amount, "seen_t": seen_t, "visible": visible}


def test_merge_full_replaces_delta_upserts_and_removes():
    base = merge_payload({}, {"full": True, "rows": [row(1, 100), row(2, 50)], "removed": []})
    assert set(base) == {1, 2}
    nxt = merge_payload(base, {"full": False, "rows": [row(2, 40)], "removed": [1]})
    assert set(nxt) == {2} and nxt[2]["amount"] == 40
    assert set(merge_payload(nxt, {"full": True, "rows": [row(9, 1)], "removed": []})) == {9}


def test_book_audiences_are_independent():
    book = with_payloads(NodeBook(), {"1": {"full": True, "rows": [row(1, 5)]}, "2": {"full": True, "rows": [row(2, 5)]}})
    book = with_payloads(book, {"1": {"full": False, "rows": [], "removed": [1]}})
    assert book.rows["1"] == {} and set(book.rows["2"]) == {2}


def _push(client, full_snap, team_nodes, spectator=None):
    snap = dict(full_snap)
    snap["map"] = {k: v for k, v in full_snap["map"].items() if k != "scenery"}
    snap["map"]["scenery"] = []
    snap["team_nodes"] = team_nodes
    if spectator is not None:
        snap["map"]["nodes"] = spectator
    client.app.state.store.apply_snap(snap)


def _scenery(client, key):
    return {n["id"]: n for n in client.get(f"/api/state?key={key}").json()["map"]["scenery"]}


def test_api_state_carries_ids_amounts_and_depletion(client, full_snap):
    s = client.app.state.settings
    sparta, gaul = by_slug(s, "sparta"), by_slug(s, "gaul")
    spec_key = by_role(s, "spectator").key
    both = [row(1, 200), row(2, 300, k="stone"), row(3, 80, k="berry")]
    _push(
        client,
        full_snap,
        {
            "1": {"full": True, "rows": both[:2], "removed": []},
            "2": {"full": True, "rows": both[2:], "removed": []},
        },
        {"full": True, "rows": both, "removed": []},
    )
    a = _scenery(client, sparta.key)
    assert set(a) == {1, 2} and a[1]["amount"] == 200 and a[2]["k"] == "stone"
    assert set(_scenery(client, gaul.key)) == {3}
    assert set(_scenery(client, spec_key)) == {1, 2, 3}

    _push(
        client,
        full_snap,
        {"1": {"full": False, "rows": [row(1, 120)], "removed": [2]}},
        {"full": False, "rows": [row(1, 120)], "removed": [2]},
    )
    a = _scenery(client, sparta.key)
    assert set(a) == {1} and a[1]["amount"] == 120
    assert set(_scenery(client, gaul.key)) == {3}
    assert set(_scenery(client, spec_key)) == {1, 3}


def test_fogged_row_keeps_last_seen_value_and_timestamp(client, full_snap):
    s = client.app.state.settings
    sparta = by_slug(s, "sparta")
    _push(client, full_snap, {"1": {"full": True, "rows": [row(1, 90, visible=False, seen_t=33.0)], "removed": []}})
    got = _scenery(client, sparta.key)[1]
    assert (got["amount"], got["seen_t"], got["visible"]) == (90, 33.0, False)


def test_unchanged_snapshot_without_nodes_keeps_state(client, full_snap):
    s = client.app.state.settings
    sparta = by_slug(s, "sparta")
    _push(client, full_snap, {"1": {"full": True, "rows": [row(1, 7)], "removed": []}})
    snap = dict(full_snap)
    snap.pop("team_nodes", None)
    snap["map"] = {k: v for k, v in full_snap["map"].items() if k != "scenery"}
    client.app.state.store.apply_snap(snap)
    assert set(_scenery(client, sparta.key)) == {1}
