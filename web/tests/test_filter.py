"""Rival numbers and hidden units must never appear in a team payload."""

from __future__ import annotations

import json

from web.filter import match_status, match_winner_name, spectator_state, team_state
from web.models import SpectatorState, TeamState


def test_team_state_matches_spec_4_4(full_snap):
    st = team_state(full_snap, player=1)
    TeamState.model_validate(st.model_dump())
    assert st.me.player == 1
    assert st.me.team == "sparta"
    assert "food" in st.me.res.model_dump()
    assert isinstance(st.units, list) and st.units
    assert isinstance(st.buildings, list) and st.buildings
    assert isinstance(st.diplomacy, dict)
    assert "enemyUnitsKilled" in st.stats


def test_no_rival_resource_or_pop_leak(full_snap):
    gaul = next(t for t in full_snap["teams"] if t["player"] == 2)
    marker_food = 99999
    marker_pop = 777
    gaul["res"]["food"] = marker_food
    gaul["pop"] = marker_pop
    gaul["stats"]["secret"] = 424242
    payload = json.dumps(team_state(full_snap, player=1).model_dump())
    assert str(marker_food) not in payload
    assert str(marker_pop) not in payload
    assert "424242" not in payload
    st = team_state(full_snap, player=1)
    other = [r for r in st.scoreboard if r.player == 2][0]
    assert other.hidden is True
    assert other.pop is None
    assert other.military is None


def test_hidden_entities_omitted(full_snap):
    vis = full_snap.setdefault("visibility", {})
    vis["1"] = {}
    st = team_state(full_snap, player=1)
    assert st.visible_enemies == []
    # Own units still present.
    assert all(u.id for u in st.units)


def test_fogged_enemy_stays_at_last_seen_not_live_coords():
    """H1: fogged unit 2 x 100→140→180 and hp 1.0→0.4→0.1 stay at last-seen."""
    from copy import deepcopy

    from web.fog import FOG_KEY

    def _snap(x: float, hp: float, mark: str, units: list | None = None) -> dict:
        u2 = {"id": 2, "kind": "swordsman", "cls": ["infantry"], "x": x, "z": 50, "hp": hp}
        return {
            "match": "A",
            "t": 10 if mark == "visible" else 11,
            "step": 10,
            "teams": [
                {
                    "player": 1,
                    "team": "sparta",
                    "name": "Sparta",
                    "civ": "sparta",
                    "color": "#D9561F",
                    "res": {"food": 0, "wood": 0, "stone": 0, "metal": 0},
                    "pop": 1,
                    "popLimit": 20,
                    "phase": "village",
                    "units": [{"id": 1, "kind": "spearman", "cls": ["infantry"], "x": 10, "z": 10, "hp": 1}],
                    "buildings": [{"id": 101, "kind": "civic_centre", "x": 10, "z": 10, "hp": 1}],
                    "stats": {"enemyUnitsKilled": 0, "unitsLost": 0, "percentMapControlled": 0},
                    "state": "active",
                },
                {
                    "player": 2,
                    "team": "gaul",
                    "name": "Gaul",
                    "civ": "gaul",
                    "color": "#3D8A3E",
                    "res": {"food": 0, "wood": 0, "stone": 0, "metal": 0},
                    "pop": 1,
                    "popLimit": 20,
                    "phase": "village",
                    "units": units if units is not None else [u2],
                    "buildings": [{"id": 201, "kind": "civic_centre", "x": 80, "z": 80, "hp": 1}],
                    "stats": {"enemyUnitsKilled": 0, "unitsLost": 0, "percentMapControlled": 0},
                    "state": "active",
                },
            ],
            "visibility": {"1": {"2": mark, "201": "fogged"}},
            "map": {"size": 320, "name": "valley", "scenery": []},
            "feed": [],
            "kills": [],
        }

    seen = _snap(100, 1.0, "visible")
    st = team_state(seen, 1)
    hit = next(e for e in st.visible_enemies if e.id == 2)
    assert hit.fogged is False
    assert hit.x == 100.0 and hit.hp == 1.0
    fog_blob = seen[FOG_KEY]

    for x, hp in ((140.0, 0.4), (180.0, 0.1)):
        fogged = _snap(x, hp, "fogged")
        fogged[FOG_KEY] = deepcopy(fog_blob)
        st = team_state(fogged, 1)
        hit = next(e for e in st.visible_enemies if e.id == 2)
        assert hit.fogged is True
        assert hit.x == 100.0
        assert hit.z == 50.0
        assert hit.hp == 1.0
        assert hit.kind == "swordsman"
        dumped = json.dumps(st.model_dump())
        assert "140" not in dumped
        assert "180" not in dumped
        assert "0.4" not in dumped
        assert "0.1" not in dumped
        fog_blob = fogged[FOG_KEY]

    dead = _snap(180, 0.1, "fogged", units=[])
    dead[FOG_KEY] = deepcopy(fog_blob)
    st = team_state(dead, 1)
    hit = next(e for e in st.visible_enemies if e.id == 2)
    assert hit.fogged is True
    assert hit.x == 100.0
    assert hit.hp == 1.0
    assert FOG_KEY not in st.model_dump()


def test_store_team_view_freezes_fogged_and_omits_fog_book(settings):
    from web.filter import dump_team
    from web.store import Store

    def snap(x: float, hp: float, mark: str, *, gone: bool = False) -> dict:
        units = [] if gone else [{"id": 2, "kind": "swordsman", "cls": ["infantry"], "x": x, "z": 50, "hp": hp}]
        return {
            "match": "A",
            "t": 10 if mark == "visible" else 12,
            "step": 10,
            "teams": [
                _team_row(1, "sparta", "Sparta", [{"id": 1, "kind": "spearman", "cls": ["infantry"], "x": 10, "z": 10, "hp": 1}]),
                _team_row(2, "gaul", "Gaul", units),
            ],
            "visibility": {"1": {"2": mark}},
            "map": {"size": 320, "name": "valley", "scenery": []},
            "feed": [],
            "kills": [],
        }

    def _team_row(player: int, slug: str, name: str, units: list) -> dict:
        return {
            "player": player,
            "team": slug,
            "name": name,
            "civ": slug,
            "color": "#D9561F",
            "res": {"food": 0, "wood": 0, "stone": 0, "metal": 0},
            "pop": len(units),
            "popLimit": 20,
            "phase": "village",
            "units": units,
            "buildings": [{"id": 900 + player, "kind": "civic_centre", "x": 10, "z": 10, "hp": 1}],
            "stats": {"enemyUnitsKilled": 0, "unitsLost": 0, "percentMapControlled": 0},
            "state": "active",
        }

    store = Store(settings)
    store.apply_snap(snap(100, 1.0, "visible"))
    store.apply_snap(snap(140, 0.4, "fogged"))
    view = dump_team(team_state(store.full, 1))
    hit = next(e for e in view["visible_enemies"] if e["id"] == 2)
    assert hit["fogged"] is True
    assert hit["x"] == 100.0
    assert hit["hp"] == 1.0
    blob = json.dumps(view)
    assert "_fog" not in blob
    assert "140" not in blob
    assert "0.4" not in blob
    store.apply_snap(snap(180, 0.1, "fogged"))
    view = dump_team(team_state(store.full, 1))
    hit = next(e for e in view["visible_enemies"] if e["id"] == 2)
    assert hit["x"] == 100.0 and hit["hp"] == 1.0
    store.apply_snap(snap(180, 0.1, "fogged", gone=True))
    view = dump_team(team_state(store.full, 1))
    hit = next(e for e in view["visible_enemies"] if e["id"] == 2)
    assert hit["x"] == 100.0
    events_blob = json.dumps(view.get("events") or []) + json.dumps(view.get("kills") or [])
    assert "180" not in events_blob
    assert "0.1" not in json.dumps(view["visible_enemies"])


def test_visible_and_fogged_enemies_only(full_snap):
    gaul = next(t for t in full_snap["teams"] if t["player"] == 2)
    uid = gaul["units"][0]["id"]
    bid = gaul["buildings"][0]["id"]
    hidden_id = gaul["units"][1]["id"]
    full_snap["visibility"] = {"1": {str(uid): "visible", str(bid): "fogged"}}
    st = team_state(full_snap, player=1)
    ids = {e.id: e for e in st.visible_enemies}
    assert uid in ids and ids[uid].fogged is False
    assert bid not in ids
    assert hidden_id not in ids
    full_snap["visibility"] = {"1": {str(uid): "fogged", str(bid): "fogged"}}
    st = team_state(full_snap, player=1)
    ids = {e.id: e for e in st.visible_enemies}
    assert uid in ids and ids[uid].fogged is True
    assert hidden_id not in ids


def test_team_feed_includes_rejects_not_copied_into_feed(full_snap):
    """Live runner may put rejects only in rejects[], not in feed."""
    full_snap["feed"] = [
        e
        for e in (full_snap.get("feed") or [])
        if not e.get("rejected") and str(e.get("kind") or "") not in ("reject", "rejected")
    ]
    st = team_state(full_snap, player=1)
    texts = [e.text for e in st.feed]
    assert any("rejected" in t.lower() for t in texts)
    gaul = team_state(full_snap, player=2)
    assert not any("evaluate" in (e.text or "") for e in gaul.feed)


def test_team_rejects_hide_rival_errors(full_snap):
    st = team_state(full_snap, player=1)
    assert any("evaluate" in r["error"] for r in st.rejects)
    assert not any("socket" in r["error"] for r in st.rejects)
    texts = [e.text for e in st.feed]
    assert any("order rejected" in t for t in texts)
    assert not any("socket" in t for t in texts)
    gaul = team_state(full_snap, player=2)
    assert any("socket" in r["error"] for r in gaul.rejects)
    assert gaul.bot is not None and gaul.bot.status == "rejected"


def test_team_page_sees_own_rejects_never_rival(full_snap):
    """Team overlay/history: own bot/order rejects only. Never the other team's."""
    full_snap["feed"] = [
        {
            "t": 10,
            "kind": "reject",
            "text": "order rejected: command 'evaluate' is not allow-listed",
            "player": 1,
            "team": "sparta",
            "source": "order",
            "rejected": True,
        },
        {
            "t": 11,
            "kind": "reject",
            "text": "bot code rejected: import socket is not allowed",
            "player": 2,
            "team": "gaul",
            "source": "bot",
            "rejected": True,
        },
        {"t": 12, "kind": "kill", "text": "Sparta killed 1 Gaul soldier", "player": 1, "team": "sparta"},
        {"t": 13, "kind": "victory", "text": "Gaul wins", "player": 2, "team": "gaul"},
    ]
    full_snap["rejects"] = [
        {"t": 10, "player": 1, "team": "sparta", "source": "order", "error": "command 'evaluate' is not allow-listed"},
        {"t": 11, "player": 2, "team": "gaul", "source": "bot", "error": "import socket is not allowed"},
    ]
    sparta = team_state(full_snap, player=1)
    gaul = team_state(full_snap, player=2)
    sparta_feed = [e.text for e in sparta.feed]
    gaul_feed = [e.text for e in gaul.feed]
    assert any("evaluate" in t for t in sparta_feed)
    assert not any("socket" in t for t in sparta_feed)
    assert any("socket" in t for t in gaul_feed)
    assert not any("evaluate" in t for t in gaul_feed)
    assert all(r["player"] == 1 for r in sparta.rejects)
    assert all(r["player"] == 2 for r in gaul.rejects)
    assert not any("socket" in (r.get("error") or "") for r in sparta.rejects)
    assert not any("evaluate" in (r.get("error") or "") for r in gaul.rejects)
    spec = spectator_state(full_snap)
    spec_feed = [e.text for e in spec.feed]
    assert any("evaluate" in t for t in spec_feed)
    assert any("socket" in t for t in spec_feed)
    assert spec_feed.count("Gaul wins") <= 1


def test_team_history_labels_acting_team_from_killer_slug(full_snap):
    """Team pages have no teams[]; DeathBook kills often omit player. Still label Gaul, not Arena."""
    full_snap["feed"] = []
    full_snap["kills"] = [
        {"t": 20, "killer": "gaul", "victim": "sparta", "text": "Gaul killed 1 Sparta soldier"},
        {"t": 21, "killer": "sparta", "victim": "gaul", "text": "Sparta killed 1 Gaul soldier"},
    ]
    sparta = team_state(full_snap, player=1)
    gaul_row = next(e for e in sparta.feed if "Gaul killed" in e.text)
    own = next(e for e in sparta.feed if "Sparta killed" in e.text)
    assert gaul_row.team == "gaul"
    assert gaul_row.player == 2
    assert own.team == "sparta"
    assert own.player == 1
    assert all(e.team not in (None, "", "Arena") for e in sparta.feed)
    spec = spectator_state(full_snap)
    spec_gaul = next(e for e in spec.feed if "Gaul killed" in e.text)
    assert spec_gaul.player == 2
    assert spec_gaul.team == "gaul"


def test_team_feed_hides_other_bot_github_linear(full_snap):
    full_snap["kills"] = [
        {
            "t": 4,
            "kind": "kill",
            "text": "Sparta killed 1 Gaul soldier(s)",
            "player": 1,
            "team": "sparta",
            "killer": "sparta",
            "victim": "gaul",
        },
    ]
    full_snap["feed"] = [
        {"t": 1, "kind": "bot", "text": "sparta secret plan", "player": 1, "team": "sparta"},
        {"t": 2, "kind": "bot", "text": "gaul secret plan", "player": 2, "team": "gaul"},
        {"t": 3, "kind": "github", "text": "PR gaul", "player": 2, "team": "gaul"},
        {"t": 4, "kind": "kill", "text": "Sparta killed 1 Gaul soldier(s)", "player": 1, "team": "sparta", "killer": "sparta", "victim": "gaul"},
        {"t": 5, "kind": "runner", "text": "match live", "player": 0, "team": None},
        {"t": 6, "kind": "github", "text": "PR #4 merged", "player": 1, "team": "sparta"},
        {"t": 7, "kind": "victory", "text": "Sparta is victorious", "player": 1, "team": "sparta"},
    ]
    texts = [e.text for e in team_state(full_snap, player=1).feed]
    assert "Sparta killed 1 Gaul soldier" in texts
    assert texts.count("Sparta killed 1 Gaul soldier") == 1
    assert "soldier(s)" not in " ".join(texts)
    assert "PR #4 merged" in texts
    assert "Sparta is victorious" in texts
    assert "sparta secret plan" not in texts
    assert "match live" not in texts
    assert "gaul secret plan" not in texts
    assert "PR gaul" not in texts


def test_ws2_factions_envelope_normalizes(settings):
    from web.store import Store

    st = Store(settings)
    st.apply_snap(
        {
            "type": "snap",
            "match": "A",
            "t": 12.0,
            "step": 10,
            "mapSize": 256,
            "mapName": "azure_coast_2p",
            "factions": [
                {
                    "slug": "sparta",
                    "player": 1,
                    "name": "Sparta",
                    "civ": "spart",
                    "color": "#D9561F",
                    "units": [{"id": 1, "kind": "spearman", "cls": ["infantry"], "x": 1, "z": 1, "hp": 1}],
                    "buildings": [{"id": 2, "kind": "civic_centre", "x": 2, "z": 2, "hp": 1}],
                    "me": {
                        "player": 1,
                        "team": "sparta",
                        "civ": "spart",
                        "res": {"food": 10, "wood": 20, "stone": 0, "metal": 0},
                        "pop": 4,
                        "popLimit": 20,
                        "phase": "village",
                    },
                }
            ],
        }
    )
    from web.keys import by_slug

    view = st.view_for(by_slug(settings, "sparta"))
    assert view is not None
    assert view["me"]["team"] == "sparta"
    assert view["units"]
    assert view["map"]["name"] == "Mainland Giant"
    assert "azure_coast" not in (view["map"]["name"] or "").lower()
    spec = spectator_state(st.full)
    assert spec.map and spec.map.name == "Mainland Giant"
    assert spec.standings[0].percentMapControlled > 0


def test_team_hq_badge_hides_rival_counts_even_if_hq_visible(full_snap):
    """0 A.D. does not show enemy pop. Team /api/state must not carry rival HQ chips."""
    gaul = next(t for t in full_snap["teams"] if t["player"] == 2)
    gaul["units"] = [
        {"id": 5000 + i, "kind": "swordsman", "cls": ["infantry"], "x": 80, "z": 80, "hp": 1} for i in range(17)
    ] + [
        {"id": 6000 + i, "kind": "citizen", "cls": ["worker"], "x": 81, "z": 81, "hp": 1} for i in range(11)
    ]
    gaul["buildings"] = [{"id": 7000, "kind": "civic_centre", "cls": ["civic"], "x": 80, "z": 80, "hp": 1}]
    vis = full_snap.setdefault("visibility", {})
    vis["1"] = {str(gaul["buildings"][0]["id"]): "visible", str(gaul["units"][0]["id"]): "visible"}
    st = team_state(full_snap, player=1)
    assert st.hq_badges
    assert all(b["player"] == 1 for b in st.hq_badges)
    dumped_badges = json.dumps(st.hq_badges)
    assert '"player": 2' not in dumped_badges
    assert "17" not in dumped_badges
    assert "11" not in dumped_badges
    spec = spectator_state(full_snap)
    gaul_badge = next(b for b in spec.hq_badges if b["player"] == 2)
    assert gaul_badge["infantry"] == 17
    assert gaul_badge["civilians"] == 11
    assert len(spec.hq_badges) >= 2


def test_team_force_is_own_army_only(full_snap):
    st = team_state(full_snap, player=1)
    assert st.force["infantry"] >= 1
    assert st.force["civilians"] >= 1
    gaul = next(t for t in full_snap["teams"] if t["player"] == 2)
    gaul_n = len(gaul["units"])
    own_n = len(next(t for t in full_snap["teams"] if t["player"] == 1)["units"])
    assert st.force["infantry"] + st.force["cavalry"] + st.force["civilians"] == own_n
    assert gaul_n != own_n
    dumped = json.dumps(st.model_dump())
    assert "legend" in dumped
    assert any(i["label"] == "Civilians" for i in st.legend)
    assert any(i["label"] == "Food" for i in st.resource_labels)


def test_spectator_sees_all_numbers(full_snap):
    spec = spectator_state(full_snap)
    SpectatorState.model_validate(spec.model_dump())
    assert len(spec.teams) == 8
    assert spec.standings[0].rank == 1
    foods = [t.res.food for t in spec.teams]
    assert any(f > 0 for f in foods)
    assert spec.kills
    assert all(t.force for t in spec.teams)
    assert any(t.force.get("civilians", 0) >= 1 for t in spec.teams)
    assert any(i["label"] == "Trees" for i in spec.legend)
    assert any(i["role"] == "food" for i in spec.legend)
    kinds = {s.get("k") for s in spec.map.scenery}
    if kinds:
        assert kinds & {"tree", "food", "stone", "metal", "rock"}


def test_team_kills_are_own_side_not_fogged_rivals(full_snap):
    full_snap["kills"] = [
        {"t": 10, "killer": "sparta", "victim": "gaul", "text": "Sparta killed 1 Gaul soldier(s)", "player": 1, "team": "sparta"},
        {"t": 11, "killer": "rome", "victim": "carthage", "text": "Rome killed 3 Carthage soldier(s)", "player": 3, "team": "rome"},
    ]
    full_snap["feed"] = [
        {"t": 10, "kind": "kill", "text": "Sparta killed 1 Gaul soldier(s)", "player": 1, "team": "sparta"},
        {"t": 11, "kind": "kill", "text": "Rome killed 3 Carthage soldier(s)", "player": 3, "team": "rome"},
        {"t": 12, "kind": "victory", "text": "Gaul wins", "player": 2, "team": "gaul"},
    ]
    sparta = team_state(full_snap, player=1)
    kill_texts = [k.text for k in sparta.kills]
    feed_texts = [e.text for e in sparta.feed]
    assert "Sparta killed 1 Gaul soldier" in kill_texts
    assert "Sparta killed 1 Gaul soldier" in feed_texts
    assert feed_texts.count("Sparta killed 1 Gaul soldier") == 1
    assert "Rome killed 3 Carthage soldiers" not in kill_texts
    assert "Rome killed 3 Carthage soldiers" not in feed_texts
    assert not any(e.kind == "victory" for e in sparta.feed)
    spec = spectator_state(full_snap)
    spec_kills = [k.text for k in spec.kills]
    spec_feed = [e.text for e in spec.feed]
    assert len(spec_feed) == len(set(spec_feed))
    assert spec_kills.count("Sparta killed 1 Gaul soldier") == 1
    assert spec_feed.count("Sparta killed 1 Gaul soldier") == 1
    assert spec_feed.count("Rome killed 3 Carthage soldiers") == 1
    assert "Rome killed 3 Carthage soldiers" in spec_kills


def test_feed_kill_rows_share_canonical_id_with_kills(settings):
    """E5: spectator and team feed kill rows carry the same id as kills, so the DOM paints once."""
    from web.store import Store

    def unit(i, x, z):
        return {"id": i, "kind": "swordsman", "cls": ["infantry"], "x": x, "z": z, "hp": 1.0}

    def team(player, slug, name, units, killed=0, lost=0):
        return {
            "player": player,
            "team": slug,
            "name": name,
            "civ": slug,
            "color": "#888",
            "res": {"food": 10, "wood": 10, "stone": 0, "metal": 0},
            "pop": len(units),
            "popLimit": 50,
            "phase": "village",
            "units": units,
            "buildings": [{"id": 900 + player, "kind": "civic_centre", "x": 10, "z": 10, "hp": 1}],
            "stats": {"enemyUnitsKilled": killed, "unitsLost": lost, "percentMapControlled": 12},
            "state": "active",
        }

    def snap(teams, t, kills=None):
        return {
            "match": "A",
            "t": t,
            "step": int(t),
            "status": "running",
            "teams": teams,
            "feed": [],
            "kills": kills or [],
            "map": {"size": 320, "name": "valley", "scenery": []},
        }

    store = Store(settings)
    alpha = [unit(1, 10, 10)]
    beta = [unit(20, 40, 40)]
    gamma = [unit(30 + i, 90, 90) for i in range(3)]
    store.apply_snap(snap([team(1, "alpha", "Alpha", alpha), team(2, "beta", "Beta", beta), team(3, "gamma", "Gamma", gamma)], 18))
    store.apply_snap(
        snap(
            [
                team(1, "alpha", "Alpha", alpha),
                team(2, "beta", "Beta", beta, killed=3),
                team(3, "gamma", "Gamma", gamma, lost=3),
            ],
            20,
            kills=[
                {
                    "t": 20,
                    "killer": "beta",
                    "victim": "gamma",
                    "text": "Beta killed 3 Gamma soldiers",
                    "player": 2,
                }
            ],
        )
    )
    spec = spectator_state(store.full)
    kill = next(k for k in spec.kills if "Beta killed 3 Gamma" in (k.text or ""))
    feed = next(e for e in spec.feed if "Beta killed 3 Gamma" in (e.text or ""))
    assert kill.id
    assert feed.id == kill.id
    dumped = spec.model_dump()
    feed_ids = [e.get("id") for e in dumped["feed"] if "Beta killed 3 Gamma" in str(e.get("text") or "")]
    kill_ids = [k.get("id") for k in dumped["kills"] if "Beta killed 3 Gamma" in str(k.get("text") or "")]
    assert feed_ids == kill_ids
    assert None not in feed_ids
    beta_view = team_state(store.full, 2)
    gamma_view = team_state(store.full, 3)
    for view in (beta_view, gamma_view):
        v_kill = next(k for k in view.kills if "Beta killed 3 Gamma" in (k.text or ""))
        v_feed = next(e for e in view.feed if "Beta killed 3 Gamma" in (e.text or ""))
        assert v_feed.id == v_kill.id == kill.id
    alpha_view = team_state(store.full, 1)
    assert not any("Beta killed" in (e.text or "") for e in alpha_view.feed)


def test_team_events_hide_rival_on_rival_fights(full_snap):
    """Team /api/state events: own fights + public victory. Not Persia-on-Athens."""
    full_snap["events"] = [
        {
            "id": "1",
            "kind": "kill",
            "text": "Sparta killed 1 Gaul soldier",
            "team": "sparta",
            "player": 1,
            "t": 10,
            "data": {"killer": "sparta", "victim": "gaul"},
        },
        {
            "id": "2",
            "kind": "kill",
            "text": "Persia wiped an Athenian pack",
            "team": "persia",
            "player": 5,
            "t": 11,
            "data": {"killer": "persia", "victim": "athens"},
        },
        {
            "id": "3",
            "kind": "kill",
            "text": "Rome razed a Britain house",
            "team": "rome",
            "player": 3,
            "t": 12,
            "data": {"killer": "rome", "victim": "britain"},
        },
        {
            "id": "4",
            "kind": "victory",
            "text": "Rome is victorious over a Britain raid",
            "team": "rome",
            "player": 3,
            "t": 13,
            "data": {},
        },
    ]
    sparta = team_state(full_snap, player=1)
    texts = [e["text"] if isinstance(e, dict) else e.text for e in sparta.events]
    blob = " ".join(texts).lower()
    assert any("sparta killed" in t.lower() for t in texts)
    assert "persia wiped" not in blob
    assert "rome razed" not in blob
    assert not any("victorious" in t.lower() for t in texts)
    spec = spectator_state(full_snap)
    spec_texts = [e["text"] if isinstance(e, dict) else e.text for e in spec.events]
    assert any("persia wiped" in t.lower() for t in spec_texts)


def test_match_status_ended_when_gaul_won():
    """Runner often leaves status=running after a wipe. Header must not."""
    def team(player, slug, name, state, pop):
        return {
            "player": player,
            "team": slug,
            "name": name,
            "civ": slug,
            "color": "#888",
            "state": state,
            "pop": pop,
            "popLimit": 20,
            "phase": "village",
            "units": [],
            "buildings": [],
            "res": {"food": 0, "wood": 0, "stone": 0, "metal": 0},
            "stats": {},
        }

    full = {
        "match": "A",
        "t": 812,
        "status": "running",
        "teams": [
            team(1, "sparta", "Sparta", "defeated", 0),
            team(2, "gaul", "Gaul", "won", 11),
        ],
        "feed": [{"t": 800, "kind": "victory", "text": "Gaul wins", "team": "gaul", "player": 2}],
        "events": [],
        "kills": [],
        "map": {"size": 320, "name": "Mainland Giant", "scenery": []},
    }
    assert match_status(full) == "ended"
    assert match_winner_name(full) == "Gaul"
    spec = spectator_state(full)
    assert spec.status == "ended"
    assert spec.standings[0].state == "won"


def test_match_status_running_while_both_active():
    full = {
        "match": "A",
        "status": "running",
        "teams": [
            {"player": 1, "team": "sparta", "name": "Sparta", "state": "active", "pop": 8, "units": [{"id": 1}], "res": {}},
            {"player": 2, "team": "gaul", "name": "Gaul", "state": "active", "pop": 8, "units": [{"id": 2}], "res": {}},
        ],
        "feed": [],
        "events": [],
        "kills": [],
    }
    assert match_status(full) == "running"


def test_victory_raid_line_does_not_end_match():
    """A feed victory while teams are still fighting is not ENDED."""
    full = {
        "match": "A",
        "status": "running",
        "teams": [
            {"player": 1, "team": "sparta", "name": "Sparta", "state": "active", "pop": 8, "units": [{"id": 1}], "res": {}},
            {"player": 2, "team": "gaul", "name": "Gaul", "state": "active", "pop": 8, "units": [{"id": 2}], "res": {}},
            {"player": 3, "team": "rome", "name": "Rome", "state": "active", "pop": 8, "units": [{"id": 3}], "res": {}},
        ],
        "feed": [{"t": 96, "kind": "victory", "text": "Rome is victorious over a Britain raid", "team": "rome", "player": 3}],
        "events": [{"t": 96, "kind": "victory", "text": "Rome is victorious over a Britain raid", "team": "rome"}],
        "kills": [],
    }
    assert match_status(full) == "running"
    assert match_winner_name(full)  # feed still names Rome; match is not over


def test_rival_raid_victory_hidden_from_third_team_until_end():
    """Store: Alpha must not see Beta-vs-Gamma victory while the match is running."""
    def side(player, slug, name, state="active"):
        return {
            "player": player,
            "team": slug,
            "name": name,
            "civ": slug,
            "color": "#888",
            "state": state,
            "pop": 4,
            "popLimit": 20,
            "phase": "village",
            "units": [{"id": player, "kind": "swordsman", "cls": ["infantry"], "x": 10, "z": 10, "hp": 1}],
            "buildings": [{"id": 900 + player, "kind": "civic_centre", "x": 10, "z": 10, "hp": 1}],
            "res": {"food": 0, "wood": 0, "stone": 0, "metal": 0},
            "stats": {"enemyUnitsKilled": 0, "unitsLost": 0, "percentMapControlled": 0},
        }

    raid = {"t": 20, "kind": "victory", "text": "Beta is victorious over a Gamma raid", "team": "beta", "player": 2}
    running = {
        "match": "A",
        "t": 20,
        "status": "running",
        "teams": [side(1, "alpha", "Alpha"), side(2, "beta", "Beta"), side(3, "gamma", "Gamma")],
        "feed": [raid],
        "events": [dict(raid)],
        "kills": [],
        "map": {"size": 320, "name": "valley", "scenery": []},
    }
    alpha = team_state(running, 1)
    assert [e.text for e in alpha.feed] == []
    assert not any("victorious" in str(e.get("text") or "").lower() for e in alpha.events)
    beta = team_state(running, 2)
    assert any("Beta is victorious over a Gamma raid" in (e.text or "") for e in beta.feed)
    spec = spectator_state(running)
    assert any("Beta is victorious over a Gamma raid" in (e.text or "") for e in spec.feed)

    ended = dict(running)
    ended["status"] = "ended"
    ended["teams"] = [side(1, "alpha", "Alpha", "defeated"), side(2, "beta", "Beta", "won"), side(3, "gamma", "Gamma", "defeated")]
    ended["feed"] = [{"t": 40, "kind": "victory", "text": "Beta wins", "team": "beta", "player": 2}]
    ended["events"] = list(ended["feed"])
    alpha_end = team_state(ended, 1)
    assert any(e.kind == "victory" for e in alpha_end.feed)
    assert any("Beta wins" in (e.text or "") for e in alpha_end.feed)
