"""The tournament-first pages (FLOW.md): /tournaments, /tournaments/<id>, the team view, the front page,
their APIs and caching. Pure rules in web/tournament_pages.py, routes in web/routes_tournaments.py."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from arena import team_records as tr
from arena.db import connect
from web import tournament_pages as tp
from web.prompt_store import Generation, Prompt
from web.tests.test_round_reveal import STRATEGY_PY, StandInTournament, seed_round, tournament_app  # noqa: F401 (fixture)

JS = Path(__file__).resolve().parents[1] / "static" / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="needs node")


def result_row(slot, round_no, placement, result, tournament_id="T1", infantry=0, civilians=0, centres=0, match_id=None):
    return tr.ResultRow(
        match_id=match_id or f"R{round_no}", slot=slot, civ=slot, workshop_team_id=None, kind="live", bot_sha256="", placement=placement,
        result=result, score=0.0, eliminated_t=None, ended_at=f"2026-12-18T1{round_no}:00:00Z", tournament_id=tournament_id, round=round_no,
        infantry_killed=infantry, civilians_killed=civilians, civic_centres_destroyed=centres,
    )


# ---- pure ---------------------------------------------------------------------------------------


def test_running_totals_add_up_round_by_round_and_a_skipped_round_adds_nothing():
    rows = [
        result_row("rome", 1, 1, "win", infantry=5, civilians=2), result_row("gaul", 1, 2, "loss", infantry=1),
        result_row("rome", 3, 2, "loss", infantry=4, centres=1), result_row("gaul", 3, 1, "win", infantry=9),
        result_row("rome", 1, 1, "win", tournament_id="OTHER", infantry=100),
    ]
    totals = tp.running_totals(rows, "T1", [1, 2, 3])
    assert totals["rome"] == {"rounds_won": [1, 1, 1], "infantry_killed": [5, 5, 9], "civilians_killed": [2, 2, 2], "civic_centres_destroyed": [0, 0, 1]}
    assert totals["gaul"]["rounds_won"] == [0, 0, 1] and totals["gaul"]["infantry_killed"] == [1, 1, 10]


def test_tournaments_list_puts_the_running_one_first_then_newest():
    facts = [
        tp.TournamentFacts("T-old", "", None, "2026-12-01T10:00:00Z", None, 6, 6, "2026-12-01T11:00:00Z"),
        tp.TournamentFacts("T-new", "", None, "2026-12-10T10:00:00Z", None, 6, 2, "2026-12-10T10:30:00Z"),
        tp.TournamentFacts("T-live", "Friday final", None, "2026-12-05T10:00:00Z", None, 6, 1, None),
    ]
    listed = tp.tournament_summaries(facts, {}, {"id": "T-live", "stage": "review", "rounds_total": 8})
    assert [summary.id for summary in listed] == ["T-live", "T-new", "T-old"]
    assert [summary.state for summary in listed] == ["live", "finished", "finished"]
    assert listed[0].name == "Friday final" and listed[0].rounds_planned == 8 and listed[1].name == "Tournament"
    assert tp.tournament_state("T-live", {"id": "T-live", "stage": "idle"}) == "setup"


def test_a_stored_name_that_repeats_the_id_reads_without_it():
    assert tp.tournament_name("T20261218-001328", "Workshop tournament T20261218-001328") == "Workshop tournament"
    assert tp.tournament_name("T1", "") == "Tournament"


def test_how_a_match_ended_in_plain_words():
    assert tp.how_it_ended("cap", "rome") == "Time cap: score tiebreak"
    assert tp.how_it_ended("conquest", "rome") == "Conquest"


def test_the_running_tournament_shows_a_round_only_once_revealed():
    matches = [tp.RoundMatch(round_no, f"R{round_no}", "rome", "cap", 2000.0, None, None, "mainland") for round_no in (1, 2)]
    assert [row["round"] for row in tp.round_rows(matches, {}, 1)] == [1]
    assert [row["round"] for row in tp.round_rows(matches, {}, None)] == [1, 2]


def prompt(prompt_id, round_no, time, team="rome", name="Ana", text="boom"):
    return Prompt(prompt_id, team, name, "T1", round_no, time, text, "sha")


def test_the_played_prompt_is_the_one_whose_bot_was_pinned_else_the_last_built():
    first, second = prompt("p1", 1, "2026-12-18T10:00:00"), prompt("p2", 1, "2026-12-18T10:01:00")
    generations = [Generation("p1", "rome", 1, "ready", "2026-12-18T10:02:00", upload_id="u1"),
                   Generation("p2", "rome", 1, "failed", "2026-12-18T10:03:00", reason="tests failed")]
    assert tp.played_prompt_id([first, second], "u1", generations, True) == "p1"
    assert tp.played_prompt_id([first, second], None, generations, True) == "p1"  # p2 never built
    assert tp.played_prompt_id([first, second], None, generations, False) is None  # not played yet
    assert tp.played_prompt_id([first, second], None, generations, True, "starter") is None  # ready after the start: the starter played


def test_team_prompts_hide_texts_until_the_round_is_revealed():
    prompts = [prompt("p1", 1, "2026-12-18T10:00:00", text="round one plan"), prompt("p2", 2, "2026-12-18T10:10:00", name="Bo", text="secret")]
    generations = [Generation("p1", "rome", 1, "ready", "2026-12-18T10:02:00", upload_id="u1", usd=0.4),
                   Generation("p2", "rome", 2, "writing", "2026-12-18T10:11:00")]
    payload = tp.team_prompts_payload("T1", "rome", prompts, generations, {1: {"upload_id": "u1", "source": "bot"}},
                                      {1: {"placement": 1}}, revealed_through=1, rounds_over=[1])
    two, one = payload["rounds"]
    assert two["round"] == 2 and two["submissions"][0]["text"] is None and two["submissions"][0]["name"] == "Bo"
    assert two["submissions"][0]["generation"]["status"] == "writing" and two["submissions"][0]["code_api"] is None
    assert one["submissions"][0]["text"] == "round one plan" and one["submissions"][0]["played"] is True
    assert one["submissions"][0]["code_api"] == "/api/prompts/code?team=rome&prompt_id=p1" and one["result"] == {"placement": 1}
    assert one["played_bot_round"] == 1 and two["played_bot_round"] is None  # 'the round 1 bot played'; round 2 has no pin yet
    finished = tp.team_prompts_payload("T1", "rome", prompts, generations, {}, {}, revealed_through=None, rounds_over=[1, 2])
    assert finished["rounds"][0]["submissions"][0]["text"] == "secret"


# ---- routes -------------------------------------------------------------------------------------


def add_old_tournament(db_path: str) -> None:
    connection = connect(db_path)
    connection.execute(
        "INSERT INTO matches (id, status, map, size, round, kind, tournament_id, started_at, ended_at, ended_by, winner_team, duration_s) "
        "VALUES ('OLD-R1', 'ended', 'mainland', 512, 1, 'live', 'T0', '2026-12-01T10:00:00Z', '2026-12-01T10:06:00Z', 'cap', 'gaul', 1800.0)"
    )
    for slug, placement, result in (("gaul", 1, "win"), ("rome", 2, "loss")):
        connection.execute("INSERT INTO teams (slug, name, civ, match_id, player_id) VALUES (?, ?, ?, 'OLD-R1', ?)", (slug, slug.title(), slug, placement))
        connection.execute(
            "INSERT INTO team_match_results (match_id, slot, civ, kind, bot_sha256, placement, result, score, ended_at, tournament_id, round, ended_by, infantry_killed) "
            "VALUES ('OLD-R1', ?, ?, 'live', '', ?, ?, 0, '2026-12-01T10:06:00Z', 'T0', 1, 'cap', ?)",
            (slug, slug, placement, result, 9 if slug == "gaul" else 3),
        )
    connection.commit()
    connection.close()


def test_every_tournament_is_listed_and_the_running_one_comes_first(tournament_app, settings):
    add_old_tournament(settings.history_db)
    body = tournament_app.get("/api/tournaments").json()
    assert body["current"] == "T1" and [t["id"] for t in body["tournaments"]] == ["T1", "T0"]
    assert body["tournaments"][0]["state"] == "live" and body["tournaments"][1]["state"] == "finished"
    assert body["tournaments"][1]["leader"] == "gaul" and body["tournaments"][1]["href"] == "/tournaments/T0"


def test_a_running_tournament_hides_its_round_until_the_match_ends(tournament_app):
    before = tournament_app.get("/api/tournaments/T1").json()
    assert before["rounds"] == [] and before["charts"]["rounds"] == []
    assert all(row["rounds_won"] == 0 for row in before["leaderboard"])
    assert tournament_app.get("/api/tournaments/T1/rounds/1").status_code == 409
    tournament_app.stand_in.through, tournament_app.stand_in.stage = 1, "review"
    after = tournament_app.get("/api/tournaments/T1").json()
    assert [row["round"] for row in after["rounds"]] == [1] and after["rounds"][0]["winner"] == "rome"
    assert after["leaderboard"][0]["slot"] == "rome" and after["leaderboard"][0]["team_href"] == "/tournaments/T1/team/rome"
    rome = next(team for team in after["charts"]["teams"] if team["slot"] == "rome")
    assert rome["series"]["rounds_won"] == [1] and rome["color"]
    team = next(team for team in after["teams"] if team["slot"] == "rome")
    assert team["slack_channel"] == "#team-rome" and team["linear_url"]


def test_a_revealed_round_has_stats_prompts_and_bots_and_is_cached_for_good(tournament_app):
    tournament_app.stand_in.through, tournament_app.stand_in.stage = 1, "review"
    reply = tournament_app.get("/api/tournaments/T1/rounds/1")
    assert reply.status_code == 200 and "immutable" in reply.headers["cache-control"]
    body = reply.json()
    assert body["match"]["winner"] == "rome" and body["match"]["how"] == "Time cap: score tiebreak"
    assert body["links"]["page"] == "/rounds/1?tournament=T1#replay" and body["links"]["replay"] == "/api/replays/R1-M1.zip"
    rome = next(team for team in body["teams"] if team["slot"] == "rome")
    assert rome["placement"] == 1 and rome["points"] == 2 and "text" not in rome["bot"]["files"][0]  # the code is one link away
    assert rome["bot"]["code_api"] == "/api/tournaments/T1/rounds/1/bots/rome" and STRATEGY_PY not in reply.text
    code = tournament_app.get(rome["bot"]["code_api"])
    assert code.status_code == 200 and "immutable" in code.headers["cache-control"] and code.json()["files"][0]["text"] == STRATEGY_PY
    assert tournament_app.get("/api/tournaments/T1/rounds/2/bots/rome").status_code == 409
    assert tournament_app.get("/api/tournaments/T1/rounds/1/bots/atlantis").status_code == 404
    assert [group["title"] for group in rome["groups"]] == ["Kills", "Losses", "Army and town", "Gathered", "Spent"]
    gaul = next(team for team in body["teams"] if team["slot"] == "gaul")
    assert gaul["rejects"] == 1
    again = tournament_app.get("/api/tournaments/T1/rounds/1", headers={"If-None-Match": reply.headers["etag"]})
    assert again.status_code == 304


def test_an_old_tournament_shows_everything_but_says_where_its_bots_went(tournament_app, settings):
    add_old_tournament(settings.history_db)
    body = tournament_app.get("/api/tournaments/T0").json()
    assert body["summary"]["state"] == "finished" and [row["slot"] for row in body["leaderboard"]] == ["gaul", "rome"]
    round_one = tournament_app.get("/api/tournaments/T0/rounds/1").json()
    assert round_one["bots_note"].startswith("The bots of this round are kept in git") and round_one["teams"][0]["bot"] is None
    assert tournament_app.get("/api/tournaments/T0/rounds/1/bots/gaul").status_code == 404
    assert tournament_app.get("/api/tournaments/NOPE").status_code == 404
    assert tournament_app.get("/api/tournaments/T0/rounds/7").status_code == 404


def test_the_team_view_api_and_pages(tournament_app):
    tournament_app.stand_in.through, tournament_app.stand_in.stage = 1, "review"
    body = tournament_app.get("/api/tournaments/T1/prompts?team=rome").json()
    assert body["team"] == "rome" and body["rounds"][0]["round"] == 1 and body["rounds"][0]["result"]["placement"] == 1
    assert tournament_app.get("/api/tournaments/T1/prompts?team=atlantis").status_code == 404
    page = tournament_app.get("/tournaments/T1/team/rome")
    assert page.status_code == 200 and "teamview.js" in page.text and 'id="strategy-text"' in page.text and "tsidebar.js" in page.text
    assert 'id="pr-name"' not in page.text  # FLOW-2: no name field, the team sends it
    assert tournament_app.get("/tournaments/T1/team/atlantis").status_code == 404
    assert "tournaments.js" in tournament_app.get("/tournaments/T1").text and "tournaments.js" in tournament_app.get("/tournaments").text
    standings = tournament_app.get("/standings", follow_redirects=False)
    assert standings.status_code == 307 and standings.headers["location"] == "/tournaments/T1"


# ---- the page scripts' pure parts (node) -------------------------------------------------------


def run_node(module: str, expression: str):
    script = f"const m = require({json.dumps(str(JS / module))}); console.log(JSON.stringify({expression}));"
    return json.loads(subprocess.run([NODE, "-e", script], capture_output=True, text=True, check=True, timeout=30).stdout)


@needs_node
def test_chart_ticks_are_whole_round_numbers():
    assert run_node("tchart.js", "m.niceTicks(6)") == [0, 2, 4, 6]
    assert run_node("tchart.js", "m.niceTicks(466)") == [0, 200, 400, 600]
    assert run_node("tchart.js", "m.niceTicks(0)") == [0, 1]
    assert run_node("tchart.js", "m.niceTicks(1)") == [0, 1]


@needs_node
def test_page_helpers_read_paths_and_pick_the_front_tournament():
    assert run_node("tournaments.js", 'm.teamOf("/tournaments/T1/team/rome")') == "rome"
    assert run_node("tournaments.js", 'm.tournamentIdOf("/tournaments/T1")') == "T1"
    assert run_node("tournaments.js", 'm.frontTournament({current: "B", tournaments: [{id: "A"}, {id: "B"}]}).id') == "B"
    assert run_node("tournaments.js", 'm.frontTournament({current: null, tournaments: [{id: "A"}]}).id') == "A"
    assert run_node("tournaments.js", "[m.ordinal(1), m.ordinal(2), m.ordinal(3), m.ordinal(11), m.ordinal(22)]") == ["1st", "2nd", "3rd", "11th", "22nd"]
    assert run_node("tournaments.js", 'm.roundLine({winner_name: "Rome", how: "Conquest", duration_s: 2376, started_at: "2026-12-18T10:00:00Z", ended_at: "2026-12-18T10:06:02Z"})') == {
        "winner": "Rome won", "how": "Conquest", "game": "39:36 game time", "wall": "6:02"}


def test_the_running_tournament_says_which_round_is_playing():
    facts = [tp.TournamentFacts("T1", "", None, "2026-12-18T10:00:00Z", None, 2, 0, None)]
    playing = tp.tournament_summaries(facts, {}, {"id": "T1", "stage": "match", "round": 1, "rounds_total": 2})[0]
    assert playing.current_round == 1 and playing.stage == "match" and playing.rounds_planned == 2
    over = tp.tournament_summaries(facts, {}, {"id": "OTHER", "stage": "match", "round": 3})[0]
    assert over.current_round is None and over.stage is None


@needs_node
def test_the_header_names_the_round_being_played():
    words = lambda summary: run_node("tournaments.js", f"m.roundsWords({json.dumps(summary)})")
    assert words({"state": "live", "stage": "match", "current_round": 1, "rounds_played": 0, "rounds_planned": 2}) == "Round 1 of 2 · match playing"
    assert words({"state": "live", "stage": "review", "current_round": 1, "rounds_played": 1, "rounds_planned": 2}) == "Round 1 of 2 · review"
    assert words({"state": "finished", "rounds_played": 8, "rounds_planned": 20}) == "Round 8 of 20"
    assert words({"state": "setup", "rounds_played": 0, "rounds_planned": 6}) == "Not started · 6 rounds"


def test_no_prompt_is_taken_for_a_round_after_the_last():
    from web.routes_prompts import is_past_last_round

    assert is_past_last_round("review", 3, 2) and is_past_last_round("finished", 1, 2)
    assert not is_past_last_round("review", 2, 2) and not is_past_last_round("match", 2, 2)
    assert not is_past_last_round("idle", 1, 0)


def test_a_tournament_in_setup_is_the_current_one(tournament_app):
    """Made in the tournament maker, not started: the front page shows it (name, teams with 0s, Join)."""
    tournament_app.stand_in.stage = "idle"
    listed = tournament_app.get("/api/tournaments").json()
    assert listed["current"] == "T1" and listed["tournaments"][0]["state"] == "setup"
    current = tournament_app.get("/api/tournaments/current")
    assert current.status_code == 200 and current.json()["id"] == "T1" and current.json()["summary"]["state"] == "setup"


def test_an_old_history_tournament_never_ended_is_finished_once_a_newer_exists():
    from web.team_registry import Tournament, close_superseded, joinable_tournaments

    old = Tournament("T20261218-014111", "2026-12-18T01:41:11Z", started_at="2026-12-18T01:41:11Z")
    new = Tournament("T20261218-033009", "2026-12-18T03:30:09Z", started_at="2026-12-18T03:30:09Z")
    closed = {t.id: t for t in close_superseded([old, new])}
    assert closed["T20261218-014111"].state == "finished" and closed["T20261218-033009"].is_joinable
    assert [t.id for t in joinable_tournaments((), close_superseded([old, new]))] == ["T20261218-033009"]
    plan = Tournament("T20261218-040000", "2026-12-18T04:00:00Z")
    assert [t.id for t in joinable_tournaments((plan,), close_superseded([old]))] == ["T20261218-040000"]


def test_the_current_alias_is_never_cached_long(tournament_app):
    """/api/tournaments/current changes when the organiser makes a new tournament: short cache even once finished."""
    reply = tournament_app.get("/api/tournaments/current")
    assert reply.status_code == 200 and reply.json()["id"] == "T1" and reply.headers["cache-control"] == "public, max-age=5"


# ---- FLOW-2: the shared sidebar, the Setup list of joins, the admin slots --------------------------------


@needs_node
def test_the_sidebar_offers_join_until_you_are_on_a_team():
    teams = [{"slug": "rome", "name": "Rome", "members": ["Ana"], "persons": [{"id": 1, "name": "Ana"}], "size_max": 2},
             {"slug": "athens", "name": "Athens", "members": ["Bo", "Cy"], "size_max": 2}]
    rows = lambda me, joinable=True: run_node("tsidebar.js", f"m.teamRows({json.dumps(teams)}, {json.dumps(me)}, 'T1', {json.dumps(joinable)})")
    assert [row["action"] for row in rows(None)] == ["join", "full"]
    assert [row["action"] for row in rows({"name": "Ana", "tournament_id": "T1", "team": "rome"})] == ["mine", "none"]
    assert [row["action"] for row in rows({"name": "Ana", "tournament_id": "T0", "team": "rome"})] == ["join", "full"]  # another tournament
    assert [row["action"] for row in rows(None, False)] == ["none", "none"]  # finished: nobody joins
    first = rows(None)[0]
    assert first["href"] == "/tournaments/T1/team/rome" and first["persons"] == [{"id": 1, "name": "Ana"}]
    assert run_node("tsidebar.js", f"m.joinedCount({json.dumps(teams)})") == 3


@needs_node
def test_the_sidebar_state_says_stage_round_and_countdown():
    words = lambda status, summary=None, since=0: run_node("tsidebar.js", f"m.stateWords({json.dumps(status)}, {json.dumps(summary or {})}, 'T1', {since})")
    assert words({"id": "T1", "stage": "idle", "round": 0, "rounds_total": 5}) == {
        "stage": "Setup", "line": "5 rounds planned", "countdown": "Waiting for the organiser to start", "live": ""}
    match = words({"id": "T1", "stage": "match", "round": 2, "rounds_total": 5, "match_min": 5, "match_elapsed_s": 60}, None, 10)
    assert match["stage"] == "Round 2 match" and match["line"] == "Round 2 of 5" and match["countdown"] == "3:50 left (at most)" and match["live"] == "match"
    review = words({"id": "T1", "stage": "review", "round": 2, "rounds_total": 5, "review_left_s": 125, "next_match_round": 3})
    assert review["countdown"] == "Round 3 starts in 2:05" and review["live"] == "review"
    last = words({"id": "T1", "stage": "review", "round": 2, "rounds_total": 2, "review_left_s": 30, "next_match_round": 3})
    assert last["countdown"] == "The tournament ends after this review in 0:30"
    assert words({"id": "T9", "stage": "match", "round": 1}, {"state": "finished", "rounds_played": 4})["stage"] == "Finished"
    # Paused (Mason paused round 1 for 10 min; the page said 'ending…' while it played): the clock stands still.
    paused = words({"id": "T1", "stage": "match", "round": 1, "rounds_total": 3, "match_min": 10, "match_elapsed_s": 240, "is_paused": True}, None, 600)
    assert paused["countdown"] == "Match paused · 6:00 left (at most)"


def test_the_teams_api_lists_joins_newest_first_and_person_ids():
    from web.routes_teams import recent_joins
    from web.team_registry import Person

    people = [Person(1, "Ana", "rome", "2026-12-18T04:00:00Z"), Person(2, "Bo", "athens", "2026-12-18T04:05:00Z")]
    assert recent_joins(people, {"rome": "Rome", "athens": "Athens"}) == [
        {"name": "Bo", "team": "athens", "team_name": "Athens", "joined_at": "2026-12-18T04:05:00Z"},
        {"name": "Ana", "team": "rome", "team_name": "Rome", "joined_at": "2026-12-18T04:00:00Z"},
    ]


def test_joins_show_within_seconds_while_the_tournament_waits_to_start():
    from web.response_cache import DEFAULT_RULES, compiled_rules, rule_for, ttl_of

    rule = rule_for("/api/tournaments/T1/teams", compiled_rules(DEFAULT_RULES))
    assert rule is not None and ttl_of(rule, "idle") <= 2.0
    assert ttl_of(rule_for("/api/tournaments/T1", compiled_rules(DEFAULT_RULES)), "idle") > 2.0


def test_a_match_reports_how_long_it_has_run():
    from dataclasses import replace

    from web import tournament_flow as flow

    running = replace(flow.started("T1", 3, 300.0), match_started_at=100.0)
    assert flow.to_json(running, 160.0)["match_elapsed_s"] == 60.0
    assert flow.to_json(flow.Tournament(), 10.0)["match_elapsed_s"] is None


def test_match_time_leaves_out_pauses_like_the_runners_time_cap():
    from web import tournament_flow as flow

    began = flow.match_began(flow.started("T1", 3, 300.0), 1, 100.0)
    paused = flow.paused(began, 340.0)  # 4 min played
    assert flow.to_json(paused, 940.0)["match_elapsed_s"] == 240.0  # 10 min paused: still 4 min
    resumed = flow.resumed(paused, 940.0)
    assert flow.to_json(resumed, 1000.0)["match_elapsed_s"] == 300.0
    again = flow.resumed(flow.paused(resumed, 1000.0), 1060.0)
    assert flow.to_json(again, 1120.0)["match_elapsed_s"] == 360.0
    assert flow.match_began(again, 2, 2000.0).match_paused_s == 0.0  # each match starts its own count


def test_the_tournament_pages_carry_the_sidebar_and_the_admin_slots(tournament_app):
    page = tournament_app.get("/tournaments/T1").text
    assert 'class="t-layout"' in page and 'id="t-side"' in page and "/static/js/tsidebar.js" in page
    assert 'data-admin-slot="tournament-actions"' in page and "admininplace.js" not in page  # loaded only with an admin key
    listing = tournament_app.get("/tournaments").text
    assert 'data-admin-slot="tournaments-actions"' in listing
    assert "/static/js/admininplace.js?v=rn1" in (JS / "tournaments.js").read_text()
    sidebar = (Path(__file__).resolve().parents[1] / "static" / "js" / "tsidebar.js").read_text()
    assert 'data-admin-slot="person-actions"' in sidebar and "arena:rendered" in sidebar


def test_archived_tournaments_leave_the_list_but_their_link_still_opens():
    import sqlite3

    connection = sqlite3.connect(":memory:")
    connection.execute("CREATE TABLE tournaments (id TEXT, name TEXT, created_at TEXT, started_at TEXT, ended_at TEXT, settings_json TEXT, hidden_at TEXT)")
    connection.execute("CREATE TABLE tournament_plans (id TEXT, created_at TEXT, started_at TEXT, finished_at TEXT, rounds INT, name TEXT, hidden_at TEXT)")
    connection.execute("INSERT INTO tournaments VALUES ('T1', 'Old', 'a', 'a', 'b', '{}', '2026-12-18T05:00:00Z'), ('T2', 'Kept', 'c', 'c', NULL, '{}', NULL)")
    connection.execute("INSERT INTO tournament_plans VALUES ('T3', 'd', NULL, NULL, 5, 'Our First Tournament', NULL)")
    listed = {fact.id: fact.name for fact in tp.load_tournament_facts(connection)}
    assert listed == {"T2": "Kept", "T3": "Our First Tournament"}
    assert "T1" in {fact.id for fact in tp.load_tournament_facts(connection, include_hidden=True)}


@needs_node
def test_a_manual_next_round_waits_for_the_admin():
    words = run_node("tsidebar.js", "m.stateWords({id: 'T1', stage: 'review', round: 1, rounds_total: 3, review_left_s: 40, next_match_round: 2, next_round_mode: 'manual'}, {}, 'T1', 0)")
    assert words["countdown"] == "Waiting for the organiser to start round 2"
    last = run_node("tsidebar.js", "m.stateWords({id: 'T1', stage: 'review', round: 3, rounds_total: 3, next_match_round: 4, next_round_mode: 'manual'}, {}, 'T1', 0)")
    assert last["countdown"] == "The tournament ends after this review"


def test_player_only_controls_carry_one_marker_the_admin_view_hides():
    sidebar, page = (JS / "tsidebar.js").read_text(), (JS / "tournaments.js").read_text()
    assert sidebar.count("data-player-only") == 3 and page.count("data-player-only") == 2
    assert "Players · ${count} joined" in page


def test_the_round_page_names_the_round_once_and_waits_for_a_manual_start():
    page = (Path(__file__).resolve().parents[1] / "templates" / "round.html").read_text()
    assert 'id="rp-title"' not in page  # the round nav's pill already says "Round N"
    script = (JS / "round.js").read_text()
    assert "Waiting for the organiser to start round" in script and 'next_round_mode === "manual"' in script


def test_desktop_team_rows_are_one_line_with_members_behind_a_button():
    sidebar = (JS / "tsidebar.js").read_text()
    assert 'class="sb-expand" aria-expanded=' in sidebar and "aria-controls" in sidebar
    assert 'data-admin-slot="person-actions"' in sidebar  # the admin's controls stay inside the member list
    css = (JS.parent / "css" / "tsidebar.css").read_text()
    assert ".t-side .sb-people[hidden], .t-side .sb-members[hidden] { display: none; }" in css  # desktop: folded
    assert "@media (max-width: 899px)" in css  # phones: members stay shown


# ---- live without a refresh (livepoll.js) ---------------------------------------------------------------


@needs_node
def test_live_polling_sends_the_last_etag_and_spots_a_changed_body():
    assert run_node("livepoll.js", 'm.ifNoneMatch({etag: "\\"abc\\"", data: {}})') == '"abc"'
    assert run_node("livepoll.js", "m.ifNoneMatch(null)") == ""
    assert run_node("livepoll.js", "m.isChanged({data: {a: 1}}, {a: 1})") is False
    assert run_node("livepoll.js", "m.isChanged({data: {a: 1}}, {a: 2})") is True
    assert run_node("livepoll.js", "m.isChanged(null, {a: 1})") is True


def test_every_live_page_loads_livepoll_before_its_script():
    templates = Path(__file__).resolve().parents[1] / "templates"
    for name, script in (("tournament_page.html", "tsidebar.js"), ("tournaments.html", "tournaments.js"),
                         ("team_view.html", "tsidebar.js"), ("spectator.html", "tsidebar.js")):
        page = (templates / name).read_text()
        assert "/static/js/livepoll.js" in page and page.index("livepoll.js") < page.index(script), name
    for script in ("tournaments.js", "tsidebar.js", "teamview.js", "livestate.js"):
        assert "ArenaLive" in (JS / script).read_text(), script


def test_a_tournament_answers_304_when_nothing_changed(tournament_app):
    first = tournament_app.get("/api/tournaments/T1")
    etag = first.headers.get("etag")
    assert first.status_code == 200 and etag
    assert tournament_app.get("/api/tournaments/T1", headers={"If-None-Match": etag}).status_code == 304


@needs_node
def test_map_badges_name_what_they_count():
    script = "global.window = globalThis; global.document = undefined;"
    js = (JS / "minimap.js").read_text()
    assert "function badgeText(badge)" in js and "soldier" in js and "civilian" in js
    assert "fv-chips" not in (JS / "fullview.js").read_text().split("(No separate")[0][-400:]  # the duplicate key is gone
    spectator = (JS / "spectator.js").read_text()
    assert "card.hidden = !rows.length" in spectator  # no empty Standings box in a review


@needs_node
def test_one_sentence_for_a_bot_that_played_again_or_a_prompt_that_missed_the_start():
    assert run_node("promptwords.js", "m.noNewPromptWords(1)") == "No new prompt this round. Its round 1 bot played again."
    assert run_node("promptwords.js", "m.notPlayedWords({status: 'ready', ready_at: 'x'}, m.previousBot('starter', null), () => '5:26')") == \
        "This prompt's bot wasn't ready when the round started (ready at 5:26), so its previous bot played (the starter bot)."
    assert run_node("promptwords.js", "m.notPlayedWords({status: 'failed', reason: 'tests failed'}, m.previousBot('earlier prompt', 1), null)") == \
        "The agent couldn't build this prompt's bot (tests failed), so its previous bot played (its round 1 bot)."


def test_every_page_with_round_prompts_loads_the_shared_words_first():
    root = Path(__file__).resolve().parents[1] / "templates"
    for name, script in (("round.html", "round.js"), ("tournament_page.html", "tournaments.js"), ("team_view.html", "teamview.js")):
        page = (root / name).read_text()
        assert "/static/js/promptwords.js" in page and page.index("promptwords.js") < page.index(f"/static/js/{script}"), name
