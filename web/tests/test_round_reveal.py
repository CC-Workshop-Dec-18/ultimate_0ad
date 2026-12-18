"""The post-match reveal: rules in web/round_reveal.py, routes in web/routes_rounds.py and the admin
tournament controls in web/routes_admin.py, through the real app with a stand-in director."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from arena import team_records as tr
from arena.db import connect, migrate
from web import round_reveal as rv
from web.app import create_app
from web.keys import by_role, by_slug
from web.round_director import Reply
from web.routes_admin import parse_tournament_action, tournament_failure_status
from web.routes_rounds import practice_lane_status, round_rows, tournament_status

# ---- pure rules -------------------------------------------------------------------------------


def test_a_round_opens_only_after_its_match_ended():
    assert not rv.is_round_revealed(1, 0)
    assert rv.is_round_revealed(1, 1) and rv.is_round_revealed(2, 3)
    assert not rv.is_round_revealed(3, 2) and not rv.is_round_revealed(0, 5)


def test_refusal_says_409_while_running_and_404_for_no_such_round():
    assert rv.reveal_refusal(2, 1, 6)[0] == 409
    assert rv.reveal_refusal(7, 6, 6)[0] == 404 and rv.reveal_refusal(0, 6, 6)[0] == 404
    assert rv.reveal_refusal(2, 2, 6) is None and rv.reveal_refusal(2, 2, None) is None


def test_pins_of_another_round_or_malformed_rows_are_ignored():
    data = {"round": 2, "pins": [{"team": "rome", "sha": "aa", "path": "/x", "source": "bot", "upload_id": "u1"}, {"team": 5}, {"team": "gaul", "source": "nope"}]}
    assert [pin.team for pin in rv.parse_pins(data, 2)] == ["rome"]
    assert rv.parse_pins(data, 3) == () and rv.parse_pins([], 2) == ()


def test_a_pinned_path_outside_the_vault_is_never_read(tmp_path):
    league = tmp_path / "league"
    league.mkdir()
    outside = rv.PinRecord("rome", "aa", str(tmp_path / "elsewhere"), "bot")
    assert rv.bot_directory(outside, league, tmp_path / "starter" / "strategy.py") is None
    sneaky = rv.PinRecord("rome", "aa", str(league / ".." / "elsewhere"), "bot")
    assert rv.bot_directory(sneaky, league, tmp_path / "starter" / "strategy.py") is None
    assert rv.bot_directory(rv.PinRecord("rome", "", "", "idle"), league, tmp_path / "g.py") is None


def test_big_and_binary_files_are_listed_without_text(tmp_path):
    league = tmp_path / "league"
    bot = league / "submissions" / "rome" / "u1" / "bot"
    bot.mkdir(parents=True)
    (bot / "strategy.py").write_text("def act(view):\n    return []\n")
    (bot / "helper.py").write_text("X = 1\n")
    (bot / "blob.bin").write_bytes(b"\xff\xfe\x00")
    (bot / "big.py").write_text("#" * 300)
    files = rv.read_bot_files(rv.PinRecord("rome", "aa", str(bot), "bot"), league, tmp_path / "g.py", rv.RevealPolicy(max_file_bytes=200))
    by_path = {source_file.path: source_file for source_file in files}
    assert files[0].path == "strategy.py" and "def act" in files[0].text
    assert by_path["blob.bin"].text is None and "binary" in by_path["blob.bin"].note
    assert by_path["big.py"].text is None and by_path["helper.py"].text == "X = 1\n"


def frame(t, **teams):
    return rv.Frame(t, {slug: rv.TeamSample(tuple(rv.UnitSample(*unit) for unit in units), (), 0) for slug, units in teams.items()})


def test_fights_are_where_units_vanished_between_samples():
    frames = (
        frame(0.0, rome=[(1, 100.0, 100.0, True), (2, 102.0, 98.0, True)], gaul=[(9, 110.0, 100.0, True)]),
        frame(5.0, rome=[(1, 100.0, 100.0, True)], gaul=[]),
        frame(10.0, rome=[(1, 400.0, 400.0, True)], gaul=[]),
    )
    fights = rv.find_fights(frames)
    assert len(fights) == 1
    assert fights[0].deaths == 2 and fights[0].losses_by_team == {"gaul": 1, "rome": 1} and fights[0].t_first == 5.0


def test_frames_are_spread_from_first_to_last():
    frames = tuple(frame(float(t), rome=[]) for t in range(10))
    picked = rv.pick_frames(frames, 4)
    assert [f.t_game for f in picked] == [0.0, 3.0, 6.0, 9.0]
    assert rv.pick_frames(frames, 20) == frames and rv.pick_frames((), 3) == ()


def test_snapshot_rows_become_army_workers_and_centres():
    sample = rv.team_sample_from_snapshot({
        "units": [{"id": 1, "x": 5, "z": 6, "cls": ["melee"]}, {"id": 2, "x": 1, "z": 1, "cls": []}, {"id": 3}],
        "buildings": [{"id": 7, "kind": "civic_centre", "x": 50, "z": 60}, {"id": 8, "kind": "house", "x": 1, "z": 1}],
    })
    as_json = rv.frame_to_json(rv.Frame(5.0, {"rome": sample}))["teams"]["rome"]
    assert as_json == {"army": [[5, 6]], "workers": 1, "centres": [[50, 60]], "buildings": 2}


def test_round_rows_hide_facts_of_unrevealed_rounds():
    rows = round_rows(1, 2, {1: {"id": "R1-M1", "ended_at": "t", "ended_by": "cap", "winner_team": "rome"}})
    assert rows[0]["match_id"] == "R1-M1" and rows[0]["is_revealed"]
    assert rows[1] == {"round": 2, "is_revealed": False, "match_id": None, "ended_at": None, "ended_by": None, "winner": None, "api": None, "bots_api": None}


def test_practice_lane_off_unless_the_runner_says_on():
    assert practice_lane_status({"ok": True, "stub": True})["enabled"] is None
    assert practice_lane_status({"scrimmage": {"enabled": False}})["enabled"] is False
    assert practice_lane_status({"scrimmage": {"enabled": True, "paused": True}}) == {"enabled": True, "paused": True}


def test_tournament_actions_map_to_director_methods():
    assert parse_tournament_action("start").method_name == "start_tournament"
    assert parse_tournament_action("next").method_name == "next_match_now"
    assert parse_tournament_action("extend").extend_s == 120.0
    assert parse_tournament_action("extend", 60).extend_s == 60.0
    assert parse_tournament_action("extend", 5).http_status == 400
    assert parse_tournament_action("explode").http_status == 404
    assert tournament_failure_status(409) == 409 and tournament_failure_status(0) == 502 and tournament_failure_status(500) == 502


def test_an_older_director_reads_as_an_idle_tournament():
    assert tournament_status(object())["stage"] == "idle"


# ---- through the app ---------------------------------------------------------------------------

STRATEGY_PY = "import arena\n\ndef act(view):\n    return []  # red wolves secret plan\n"
LATER_PY = "def act(view):\n    return []  # uploaded during the review\n"


class StandInTournament:
    """What web/round_director.py exposes for the tournament of rounds, minimally."""

    def __init__(self, director) -> None:
        self.director = director
        self.through = 0
        self.stage = "match"
        self.calls: list[tuple] = []

    def tournament_json(self):
        return {"id": "T1", "stage": self.stage, "round": max(1, self.through), "rounds_total": 3, "review_left_s": 200.0 if self.stage == "review" else None,
                "is_paused": False, "revealed_through": self.through, "next_match_round": self.through + 1, "match_id": "R1-M1"}

    def revealed_through(self):
        return self.through

    def install(self) -> None:
        director = self.director
        director.tournament_json = self.tournament_json
        director.revealed_through = self.revealed_through

        def action(name):
            def call(*arguments):
                self.calls.append((name, *arguments))
                director.log_action(f"tournament-{name}", True, f"tournament {name}")
                if name == "next_match_now" and self.stage == "match":
                    return Reply(False, 409, {}, "a match is already running")
                return Reply(True, 200, {"text": f"tournament {name} done"})
            return call

        for name in ("start_tournament", "pause_tournament", "resume_tournament", "extend_review", "next_match_now", "end_tournament"):
            setattr(director, name, action(name))


def seed_round(db_path: Path, bot_dir: Path) -> None:
    connection = connect(db_path)
    migrate(connection)
    connection.execute("INSERT INTO workshop_teams (id, name, name_folded, members_json, key_slug, slot) VALUES (1, 'Red Wolves', 'red wolves', '[\"Ana\", \"Bo\"]', 'rome', 'rome')")
    connection.execute(
        "INSERT INTO matches (id, status, map, size, round, kind, tournament_id, ended_at, ended_by, winner_team, duration_s) "
        "VALUES ('R1-M1', 'ended', 'mainland', 512, 1, 'live', 'T1', '2026-12-18T15:10:00Z', 'cap', 'rome', 2100.0)"
    )
    connection.execute("INSERT INTO matches (id, status, round, kind, tournament_id) VALUES ('R2-M1', 'running', 2, 'live', 'T1')")
    for team_id, slug, player in ((1, "rome", 1), (2, "gaul", 2)):
        connection.execute(
            "INSERT INTO teams (id, slug, name, civ, match_id, player_id, workshop_team_id) VALUES (?, ?, ?, ?, 'R1-M1', ?, ?)",
            (team_id, slug, slug.title(), slug, player, 1 if slug == "rome" else None),
        )
    for slug, placement, result in (("rome", 1, "win"), ("gaul", 2, "loss")):
        connection.execute(
            "INSERT INTO history_results VALUES ('R1-M1', ?, ?, NULL, ?, ?, ?, NULL, 3, 2, 100, 100, 0, 0, 30, 12, 9, 0, 0)",
            (slug, slug.title(), slug, placement, result),
        )
        connection.execute(
            "INSERT INTO team_match_results (match_id, slot, civ, workshop_team_id, kind, bot_sha256, placement, result, score, ended_at, "
            "tournament_id, round, points, ended_by, units_killed, food_gathered, peak_population) "
            "VALUES ('R1-M1', ?, ?, ?, 'live', ?, ?, ?, ?, '2026-12-18T15:10:00Z', 'T1', 1, ?, 'cap', ?, 400, 31)",
            (slug, slug, 1 if slug == "rome" else None, "ab12" if slug == "rome" else "", placement, result, 1.0 if placement == 1 else 0.0, 3 - placement, 7 - placement),
        )
        connection.execute("INSERT INTO history_series VALUES ('R1-M1', ?, 5.0, 10, 10, 0, 0, 5, 2, 1, 0, 0, 0, 0)", (slug,))
    connection.execute("INSERT INTO history_events (match_id, t_game, team, kind, text) VALUES ('R1-M1', 300.0, 'gaul', 'game', 'Gaul lost a civic centre')")
    for t_game, units in ((0.0, [{"id": 1, "x": 100, "z": 100, "cls": ["melee"]}, {"id": 2, "x": 104, "z": 100, "cls": ["melee"]}]), (5.0, [{"id": 1, "x": 100, "z": 100, "cls": ["melee"]}])):
        connection.execute("INSERT INTO snapshots (match_id, t_game, team_id, json) VALUES ('R1-M1', ?, 1, ?)", (t_game, json.dumps({"units": units, "buildings": []})))
    connection.execute("INSERT INTO events (match, t_game, t_wall, team, kind, text) VALUES ('R1-M1', 12.0, '0', 'gaul', 'bot', 'order rejected: gather: node 77 is not explored')")
    connection.execute("INSERT INTO events (match, t_game, t_wall, team, kind, text) VALUES ('R1-M1', 13.0, '0', 'gaul', 'bot', 'bot error: boom')")
    connection.execute("INSERT INTO events (match, t_game, t_wall, team, kind, text) VALUES ('R2-M1', 2.0, '0', 'rome', 'bot', 'order rejected: round two secret')")
    connection.commit()
    connection.close()


@pytest.fixture
def tournament_app(settings, tmp_path, monkeypatch):
    # The stand-in swaps the director's methods, not its `tournament`, so the response cache's state token
    # (web/app.py tournament_token) would not see a reveal here: test the routes without it.
    monkeypatch.setenv("ARENA_RESPONSE_CACHE", "off")
    settings.history_db = str(tmp_path / "arena.db")
    settings.public_db = str(tmp_path / "arena_public.db")
    settings.league_dir = tmp_path / "league"
    app = create_app(settings, ingest=False)
    vault_root = app.state.vault.dirs.root
    bot_dir = vault_root / "submissions" / "rome" / "u1" / "bot"
    bot_dir.mkdir(parents=True)
    (bot_dir / "strategy.py").write_text(STRATEGY_PY)
    later_dir = vault_root / "submissions" / "rome" / "u2" / "bot"
    later_dir.mkdir(parents=True)
    (later_dir / "strategy.py").write_text(LATER_PY)
    for round_no, path in ((1, bot_dir), (2, later_dir)):
        (vault_root / "rounds" / str(round_no)).mkdir(parents=True)
        pins = {"round": round_no, "pins": [
            {"team": "rome", "sha": "ab12", "path": str(path), "source": "bot", "upload_id": f"u{round_no}"},
            {"team": "gaul", "sha": "", "path": "", "source": "starter", "upload_id": None},
            {"team": "sparta", "sha": "", "path": "", "source": "idle", "upload_id": None},
        ]}
        (vault_root / "rounds" / str(round_no) / "pins.json").write_text(json.dumps(pins))
    seed_round(Path(settings.history_db), bot_dir)
    stand_in = StandInTournament(app.state.director)
    stand_in.install()
    with TestClient(app) as client:
        client.stand_in = stand_in
        yield client


def team_headers(settings, slug="gaul"):
    return {"X-Team-Key": by_slug(settings, slug).key}


def admin_headers(settings):
    return {"Authorization": "Bearer " + by_role(settings, "admin").key}


def test_nothing_is_revealed_while_round_one_is_playing(tournament_app, settings):
    for path in ("/api/rounds/1", "/api/rounds/1/bots"):
        reply = tournament_app.get(path, headers=team_headers(settings))
        assert reply.status_code == 409, path
        assert "secret plan" not in reply.text and "order rejected" not in reply.text
    listing = tournament_app.get("/api/rounds", headers=team_headers(settings)).json()
    assert listing["rounds"][0]["is_revealed"] is False and listing["rounds"][0]["match_id"] is None


def test_no_route_needs_a_key_but_the_reveal_still_waits_for_the_match(tournament_app):
    """No team secrets: anyone reads the rounds; a round still opens only once its match ended."""
    assert tournament_app.get("/api/rounds").status_code == 200
    assert tournament_app.get("/api/tournament/standings").status_code == 200
    for path in ("/api/rounds/1", "/api/rounds/1/bots"):
        assert tournament_app.get(path).status_code == 409, path


def test_after_the_match_every_team_sees_every_bot_pinned_for_that_round(tournament_app, settings):
    tournament_app.stand_in.through, tournament_app.stand_in.stage = 1, "review"
    reply = tournament_app.get("/api/rounds/1/bots", headers=team_headers(settings, "gaul"))
    assert reply.status_code == 200
    bots = {bot["slot"]: bot for bot in reply.json()["bots"]}
    assert bots["rome"]["strategy_py"] == STRATEGY_PY and bots["rome"]["team"] == {"id": 1, "name": "Red Wolves", "members": ["Ana", "Bo"]}
    assert bots["rome"]["sha"] == "ab12" and bots["rome"]["nation"] == "Rome"
    assert bots["gaul"]["source"] == "starter" and "def act" in bots["gaul"]["strategy_py"]
    assert bots["sparta"]["source"] == "idle" and bots["sparta"]["files"] == []
    assert "uploaded during the review" not in reply.text
    assert "ccworkshop_" not in reply.text


def test_round_two_stays_hidden_while_round_one_is_in_review(tournament_app, settings):
    tournament_app.stand_in.through = 1
    assert tournament_app.get("/api/rounds/2/bots", headers=team_headers(settings)).status_code == 409
    assert tournament_app.get("/api/rounds/2", headers=team_headers(settings)).status_code == 409
    assert tournament_app.get("/api/rounds/4", headers=team_headers(settings)).status_code == 404


def test_the_post_match_view_is_omniscient_and_carries_every_teams_rejects(tournament_app, settings):
    tournament_app.stand_in.through = 1
    body = tournament_app.get("/api/rounds/1", headers=team_headers(settings, "rome")).json()
    assert body["match"]["id"] == "R1-M1" and body["match"]["ended_by"] == "cap" and body["match"]["winner"] == "rome"
    rome = next(team for team in body["teams"] if team["slot"] == "rome")
    assert rome["team"]["name"] == "Red Wolves" and rome["points"] == 2 and rome["units_killed"] == 6 and rome["version_no"] == 1
    assert {"infantry_killed", "civilians_killed", "civic_centres_destroyed", "round_won", "civic_centres_lost"} <= set(rome)  # the main metrics
    assert "cc_destroyed" not in rome and "cc_lost" not in rome  # one name for civic centres
    assert "ab12" not in json.dumps(body["teams"])
    assert body["rejects"]["gaul"]["count"] == 1 and "node 77" in body["rejects"]["gaul"]["rejects"][0]["text"]
    assert "round two secret" not in json.dumps(body)
    assert body["timeline"][0]["text"] == "Gaul lost a civic centre"
    assert body["map"]["size"] == 512 and body["map"]["fights"][0]["deaths"] == 1 and len(body["map"]["frames"]) == 2
    assert body["replay"] == "/api/replays/R1-M1.zip" and body["series"]["rome"][0][0] == 5.0


def test_standings_rank_every_nation_slot_without_keys_or_hashes(tournament_app, settings):
    tournament_app.stand_in.through = 1
    body = tournament_app.get("/api/tournament/standings", headers=team_headers(settings)).json()
    assert body["tournament_id"] == "T1" and body["kind"] == "live"
    rows = {row["slot"]: row for row in body["standings"]}
    rome = rows["rome"]
    assert rome["name"] == "Rome" and rome["members"] == ["Ana", "Bo"] and rome["points"] == 2 and rome["versions"] == [1]
    assert {"infantry_killed", "civilians_killed", "civic_centres_destroyed", "rounds_won"} <= set(rome)
    assert "gaul" in rows and "sparta" in rows  # house-bot slots are teams too
    from arena.team_records import RANKING_RULE

    assert body["ranking_rule"] == RANKING_RULE  # the one rule every standings view shows
    assert tournament_app.get("/api/public/tournament").json()["ranking_rule"] == RANKING_RULE
    assert "ab12" not in json.dumps(body) and "ccworkshop_" not in json.dumps(body)


def test_round_pages_need_the_right_key(tournament_app, settings):
    team_key = by_slug(settings, "gaul").key
    assert tournament_app.get(f"/t/{team_key}/rounds/1").status_code == 200
    assert tournament_app.get("/t/gaul/rounds/1").status_code == 200
    assert tournament_app.get(f"/spectator/{team_key}/rounds/1").status_code == 200
    assert tournament_app.get(f"/admin/{team_key}/rounds/1").status_code == 403
    assert tournament_app.get("/rounds/1").status_code == 200


def test_admin_tournament_buttons_call_the_director(tournament_app, settings):
    stand_in = tournament_app.stand_in
    assert tournament_app.post("/api/admin/tournament/start", headers=team_headers(settings)).status_code == 403
    started = tournament_app.post("/api/admin/tournament/start", headers=admin_headers(settings))
    assert started.status_code == 200 and started.json()["text"] == "tournament start_tournament done"
    assert started.json()["tournament"]["rounds_total"] == 3
    tournament_app.post("/api/admin/tournament/extend", headers=admin_headers(settings))
    tournament_app.post("/api/admin/tournament/extend?seconds=60", headers=admin_headers(settings))
    assert ("extend_review", 120.0) in stand_in.calls and ("extend_review", 60.0) in stand_in.calls
    refused = tournament_app.post("/api/admin/tournament/next", headers=admin_headers(settings))
    assert refused.status_code == 409 and refused.json()["error"] == "a match is already running"
    assert tournament_app.post("/api/admin/tournament/fly", headers=admin_headers(settings)).status_code == 404
    status = tournament_app.get("/api/admin/tournament", headers=admin_headers(settings)).json()
    assert status["tournament"]["stage"] == "match"
    assert "tournament" in tournament_app.get("/api/admin/round", headers=admin_headers(settings)).json()


def test_a_director_without_tournament_methods_answers_501(settings, tmp_path):
    settings.history_db = str(tmp_path / "arena.db")
    app = create_app(settings, ingest=False)
    if hasattr(app.state.director, "end_tournament"):
        pytest.skip("the round director has its tournament methods now")
    with TestClient(app) as client:
        assert client.post("/api/admin/tournament/end", headers=admin_headers(settings)).status_code == 501


def test_standings_join_teams_with_no_match_yet(settings, tmp_path):
    rows = (tr.ResultRow("m", "rome", "rome", 1, "live", "", 1, "win", 1.0, None, "t", tournament_id="T"),)
    teams = {1: tr.TeamIdentity(1, "A", (), "rome"), 2: tr.TeamIdentity(2, "B", (), "gaul")}
    assert [row.slot for row in tr.tournament_standings(rows, teams, "T", include_team_ids=[2])] == ["rome", "gaul"]


# ---- public, no key (/standings, /spectate) ----------------------------------------------


def test_the_public_tournament_needs_no_key_and_shows_no_names_or_bots(tournament_app, settings):
    tournament_app.stand_in.through, tournament_app.stand_in.stage = 1, "review"
    reply = tournament_app.get("/api/public/tournament")
    assert reply.status_code == 200
    body = reply.json()
    assert body["tournament"]["stage"] == "review" and body["tournament"]["review_left_s"] == 200.0
    assert body["rounds"][0]["is_revealed"] is True and body["rounds"][0]["bots_api"] is None
    assert body["standings"][0]["points"] == 2 and "members" not in body["standings"][0]
    assert "Ana" not in reply.text and "ccworkshop_" not in reply.text and "ab12" not in reply.text


def test_a_public_round_opens_only_after_its_match_and_without_names(tournament_app, settings):
    assert tournament_app.get("/api/public/rounds/1").status_code == 409  # round 1 still playing
    tournament_app.stand_in.through = 1
    reply = tournament_app.get("/api/public/rounds/1")
    assert reply.status_code == 200 and reply.json()["match"]["id"] == "R1-M1"
    assert "Ana" not in reply.text and "round two secret" not in reply.text
    assert tournament_app.get("/api/public/rounds/2").status_code == 409
    assert tournament_app.get("/api/rounds/1/bots").status_code == 200  # after its match, every bot is public


def test_public_routes_share_a_room_sized_per_ip_bucket():
    from web.security import DEFAULT_LIMITS, PER_IP_CLASSES, route_class

    assert route_class("/api/public/tournament") == "spectate" and "spectate" in PER_IP_CLASSES
    assert DEFAULT_LIMITS["spectate"].burst_tokens >= 100


def test_a_public_round_drops_every_members_list():
    from web.routes_rounds import public_round

    view = {"match": {"id": "M"}, "teams": [{"slot": "rome", "team": {"name": "Rome", "members": ["Ana"]}}]}
    assert public_round(view)["teams"] == [{"slot": "rome", "team": {"name": "Rome"}}]


def test_tournament_and_people_controls_refuse_everyone_but_a_same_site_admin(tournament_app, settings):
    stand_in = tournament_app.stand_in
    calls_before = list(stand_in.calls)
    controls = [f"/api/admin/tournament/{action}" for action in ("start", "pause", "resume", "extend", "next", "end")]
    controls += ["/api/admin/people/1/move", "/api/admin/people/1/remove", "/api/admin/team-count"]
    spectator = {"X-Team-Key": by_role(settings, "spectator").key}
    for path in controls:
        for headers in ({}, team_headers(settings), spectator):
            assert tournament_app.post(path, headers=headers, json={"team": "rome", "count": 2}).status_code == 403, (path, headers)
        cross_site = {**admin_headers(settings), "Origin": "https://evil.example", "Content-Type": "text/plain"}
        assert tournament_app.post(path, headers=cross_site, content='{"team": "rome"}').status_code == 403, path
    assert stand_in.calls == calls_before


def test_the_reveal_names_who_submitted_each_pinned_bot():
    pins = (rv.PinRecord(team="rome", sha="ab12", path="", source="bot", upload_id="u1"), rv.PinRecord(team="gaul", sha="", path="", source="starter"))
    bots = {bot["slot"]: bot for bot in rv.bots_json(1, pins, {}, {}, {}, "R1-M1", {"u1": "Ada"})["bots"]}
    assert bots["rome"]["uploaded_by"] == "Ada" and bots["gaul"]["uploaded_by"] is None


def test_the_team_count_opens_again_once_a_tournament_has_finished(tournament_app, settings):
    """Dec 17 live: after ending a tournament the admin could not pick the next one's team count."""
    stand_in = tournament_app.stand_in
    stand_in.stage = "match"
    blocked = tournament_app.post("/api/admin/team-count", headers=admin_headers(settings), json={"count": 2})
    assert blocked.status_code == 409
    stand_in.stage = "finished"
    allowed = tournament_app.post("/api/admin/team-count", headers=admin_headers(settings), json={"count": 2})
    assert allowed.status_code == 200 and allowed.json()["team_count"] == 2


def test_reveal_page_says_what_played_and_the_map_once():
    """The prompts list names the bot that actually played; the page says the map is the same every round; no shouty or repeated labels."""
    from pathlib import Path

    js = (Path(__file__).resolve().parents[1] / "static/js/round.js").read_text("utf-8")
    for caption in ("from this prompt", "an organiser upload", "the starter bot"):
        assert caption in js
    assert "Same map every round" in js and "No prompt for this round." in js
    assert "its engineer wrote the bot from this prompt" not in js and "starter bot (no upload yet)" not in js


def test_an_archived_general_py_bot_is_revealed_as_strategy_py_under_both_field_names(tmp_path):
    """Old tournaments' uploads hold general.py: the reveal reads it first and sends it as strategy_py (and general_py)."""
    league = tmp_path / "league"
    bot = league / "submissions" / "rome" / "u1" / "bot"
    bot.mkdir(parents=True)
    (bot / "helper.py").write_text("X = 1\n")
    (bot / "general.py").write_text("def act(view):\n    return []  # old name\n")
    pin = rv.PinRecord("rome", "aa", str(bot), "bot", upload_id="u1")
    files = rv.read_bot_files(pin, league, tmp_path / "starter.py")
    assert files[0].path == "general.py"
    revealed = rv.bots_json(1, (pin,), {"rome": files}, {}, {}, "R1-M1", {})["bots"][0]
    assert "old name" in revealed["strategy_py"] and revealed["general_py"] == revealed["strategy_py"]


def test_the_replay_waits_for_the_match_then_is_gzipped_immutable_and_cached(tournament_app):
    assert tournament_app.get("/api/rounds/1/replay").status_code == 409
    tournament_app.stand_in.through = 1
    reply = tournament_app.get("/api/rounds/1/replay")
    assert reply.status_code == 200 and "immutable" in reply.headers["cache-control"]
    body = reply.json()
    assert body["match"] == "R1-M1" and body["times"] == [0.0, 5.0] and body["teams"][0]["slot"] == "rome"
    assert body["units"][0][3:5] == [100, 100] and "round two secret" not in reply.text
    assert tournament_app.get("/api/rounds/1/replay", headers={"If-None-Match": reply.headers["etag"]}).status_code == 304
    assert tournament_app.get("/api/rounds/2/replay").status_code == 409
    assert tournament_app.get("/api/tournaments/T1/rounds/1/replay").json()["match"] == "R1-M1"
    # an earlier tournament's rounds are all open (only ended matches are read); an unknown one has none
    assert tournament_app.get("/api/tournaments/T0/rounds/1/replay").status_code == 404
    assert tournament_app.get("/api/rounds/1?tournament=T0").status_code == 404


def test_the_round_page_plays_the_replay_in_the_live_map():
    page = (Path(__file__).resolve().parents[1] / "templates" / "round.html").read_text()
    for script in ("minimap.js", "fullview.js", "replay.js", "round.js"):
        assert f"/static/js/{script}?v=" in page
    round_js = (Path(__file__).resolve().parents[1] / "static" / "js" / "round.js").read_text()
    assert "ArenaReplay.mount" in round_js and "armiesMap" not in round_js and "rp-svg" not in round_js
