"""Team prompts: the store (web/prompt_store.py), the routes (web/routes_prompts.py) and the reveal.

A team's prompt stays hidden from the other teams until its round's match ends; then everyone sees
every team's prompt on /api/rounds/<n>/prompts (and /rounds/<n>). A team always sees its own.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from web.keys import by_role, by_slug
from web.prompt_store import Generation, Prompt, PromptStore, bot_prompt_round, newest_by_team, prompt_problem, prompt_round, team_panel, total_usd
from web.tests.test_round_reveal import admin_headers, team_headers, tournament_app  # noqa: F401 - the shared fixture

ROME_PROMPT = "Rush: ten swordsmen at minute four, straight at the nearest civic centre. Our wolves' secret plan."


# ---- pure ------------------------------------------------------------------------------------


def test_a_prompt_is_for_the_next_match_until_the_review_cutoff():
    assert prompt_round(is_locked=False, round_no=3, stage="review", review_left_s=280, review_s=300, cutoff_s=120) == 3
    assert prompt_round(is_locked=True, round_no=3, stage="match", review_left_s=None, review_s=300, cutoff_s=120) == 4
    assert prompt_round(is_locked=False, round_no=3, stage="review", review_left_s=150, review_s=300, cutoff_s=120) == 4  # past the cutoff
    # Manual start: the review waits for the organiser, so a prompt in it always plays in the next match.
    assert prompt_round(is_locked=False, round_no=3, stage="review", review_left_s=-600, review_s=300, cutoff_s=120, is_manual_start=True) == 3


def test_the_last_prompt_for_a_round_wins_per_team():
    def prompt(team, time, round_no=2, tournament="T1"):
        return Prompt(f"{team}-{time}", team, "Ada", tournament, round_no, time, "x", "s")

    newest = newest_by_team([prompt("rome", "10:00"), prompt("rome", "10:05"), prompt("gaul", "10:01"), prompt("gaul", "10:09", round_no=3),
                             prompt("athens", "10:02", tournament="T0")], 2, "T1")
    assert {team: p.id for team, p in newest.items()} == {"rome": "rome-10:05", "gaul": "gaul-10:01"}


def test_prompt_problems():
    assert prompt_problem("   ") and prompt_problem("x" * 40001) and prompt_problem("Turtle and tower up.") is None


def test_the_admin_panel_has_a_row_per_team_and_the_cost_counts_each_prompt_once():
    prompt = Prompt("P1", "rome", "Ada", "T1", 2, "t", "x", "s")
    rows = [Generation("P1", "rome", 2, "writing", "t1", usd=0.02), Generation("P1", "rome", 2, "ready", "t2", sha="ab" * 32, usd=0.05),
            Generation("P2", "gaul", 2, "failed", "t3", reason="tester: boom", usd=0.04)]
    panel = {row["team"]: row for row in team_panel(["rome", "gaul", "athens"], {"rome": prompt}, {"P1": rows[1]}, 2)}
    assert panel["rome"]["status"] == "ready" and panel["athens"]["status"] == "waiting"
    assert total_usd(rows) == 0.09


# ---- routes: submit, own prompts, reveal ---------------------------------------------------------


def store_of(settings) -> PromptStore:
    return PromptStore(settings.league_dir)


def join(client, name: str, team: str) -> None:
    """Only people on a team may send its prompt (Mason, Dec 18). This fixture's history seeds an old 'rome' team
    row, so a real POST /api/join conflicts here: put the person in the registry's list instead (the real join and
    prompt run end to end in test_routes_teams.py)."""
    from web.team_registry import Person

    registry = client.app.state.director.registry
    joined = registry.__dict__.setdefault("_test_people", [])
    joined.append(Person(len(joined) + 1, name, team, "2026-12-18T15:00:00Z"))
    registry.people = lambda *args, **kwargs: tuple(joined)


def test_anyone_on_the_team_can_send_its_prompt_without_a_key(tournament_app, settings):
    join(tournament_app, "Ada", "rome")
    reply = tournament_app.post("/api/submit", data={"team": "rome", "name": "Ada", "prompt": ROME_PROMPT})
    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert body["status"] == "accepted" and body["team"] == "rome" and body["queued_for_round"] >= 1
    assert store_of(settings).prompts()[-1].text == ROME_PROMPT
    assert tournament_app.post("/api/prompt", json={"team": "nowhere", "name": "x", "prompt": "y"}).status_code == 400
    assert tournament_app.post("/api/prompt", json={"team": "rome", "name": "Ada", "prompt": " "}).status_code == 422


def test_prompts_are_hidden_during_the_match_and_revealed_after(tournament_app, settings):
    store = store_of(settings)
    sent = store.record("rome", "Ada", ROME_PROMPT, "T1", 1, datetime(2026, 12, 18, 15, 2, tzinfo=timezone.utc))
    store.report(Generation(sent.id, "rome", 1, "ready", "", upload_id="u1", sha="ab12"))

    # During round 1's match: no page shows the text or the code (teams have no secret, so not even Rome's page).
    for headers in ({}, team_headers(settings, "gaul"), team_headers(settings, "rome")):
        reply = tournament_app.get("/api/rounds/1/prompts", headers=headers)
        assert reply.status_code == 409 and "secret plan" not in reply.text
        listed = tournament_app.get("/api/prompts?team=rome", headers=headers)
        assert listed.status_code == 200 and "secret plan" not in listed.text
        assert tournament_app.get(f"/api/prompts/code?team=rome&prompt_id={sent.id}", headers=headers).status_code == 409
    own = tournament_app.get("/api/prompts?team=rome").json()["prompts"][0]
    assert own["name"] == "Ada" and own["round"] == 1 and own["text"] is None and own["generation"]["status"] == "ready"
    assert ROME_PROMPT in tournament_app.get("/api/prompts?team=rome", headers=admin_headers(settings)).text  # the organiser sees all

    # The match ended: everyone, with no key, sees every team's prompt for round 1 and the code it became.
    tournament_app.stand_in.through, tournament_app.stand_in.stage = 1, "review"
    reply = tournament_app.get("/api/rounds/1/prompts")
    assert reply.status_code == 200
    teams = {row["team"]: row for row in reply.json()["teams"]}
    assert teams["rome"]["prompt"] == ROME_PROMPT and teams["rome"]["by"] == "Ada" and teams["rome"]["sent"].startswith("2026-12-18T15:02")
    assert teams["rome"]["played"] == "prompt" and teams["rome"]["code"] == "/rounds/1#bot-rome"
    assert teams["gaul"]["prompt"] is None and teams["gaul"]["played"] == "starter"
    assert tournament_app.get("/api/prompts?team=rome").json()["prompts"][0]["text"] == ROME_PROMPT
    code = tournament_app.get(f"/api/prompts/code?team=rome&prompt_id={sent.id}")
    assert code.status_code == 200 and "red wolves secret plan" in code.text
    assert tournament_app.get("/api/rounds/2/prompts").status_code == 409  # round 2 still to play


def test_the_admin_uploads_as_a_team_and_reads_the_watchers_view(tournament_app, settings):
    admin = {"X-Team-Key": by_role(settings, "admin").key}
    reply = tournament_app.post("/api/submit", headers=admin, data={"team": "gaul", "name": "Engineer"},
                                files={"bot": ("strategy.py", b"def act(view):\n    return []\n", "text/x-python")})
    assert reply.status_code == 200 and reply.json()["status"] == "accepted", reply.text
    assert tournament_app.get("/api/admin/bot/source?team=gaul", headers=admin).text.startswith("def act")
    watcher = tournament_app.get("/api/admin/prompts", headers=admin).json()
    assert "gaul" in watcher["teams"] and "upcoming_round" in watcher
    assert tournament_app.get("/api/admin/prompts", headers={"X-Team-Key": by_slug(settings, "gaul").key}).status_code == 403
    assert tournament_app.post("/api/admin/generations", headers=admin, json={"prompt_id": "P9", "team": "gaul", "round": 1, "status": "ready", "usd": 0.03}).status_code == 200
    assert tournament_app.get("/api/admin/generations", headers=admin).json()["total_usd"] == 0.03


def test_the_confirmation_uses_the_rooms_local_time_and_the_page_remembers_the_name(tournament_app, settings):
    join(tournament_app, "Ada", "rome")
    reply = tournament_app.post("/api/prompt", json={"team": "rome", "name": "Ada", "prompt": "Turtle."}).json()
    assert "UTC" not in reply["note"] and reply["time"].startswith("20")
    from web.routes_prompts import local_clock

    assert local_clock("2026-12-18T22:29:05.123+00:00") == datetime(2026, 12, 18, 22, 29, 5, tzinfo=timezone.utc).astimezone().strftime("%H:%M")
    static = Path(__file__).resolve().parents[1] / "static" / "js"
    assert "#name=" in (static / "join.js").read_text()
    prompt_js = (static / "prompt.js").read_text()
    assert 'get("name")' in prompt_js and 'localStorage.getItem("arena_name")' in prompt_js and "UTC" not in prompt_js
    assert "UTC" not in (static / "round.js").read_text()


def test_the_served_rules_tell_one_story_prompts():
    rules = (Path(__file__).resolve().parents[1] / "participant" / "AGENTS.md").read_text()
    assert "details coming" not in rules and "/api/prompt" in rules and "2 to 2.5 minutes" in rules and "first **2 minutes**" in rules
    assert "Improve strategy.py" not in rules


def test_the_served_rules_fill_the_copy_paste_block_from_the_link(tournament_app):
    plain = tournament_app.get("/bot/AGENTS.md").text
    assert "{{" not in plain and "Our team is <your-team>; I am <your name>." in plain
    filled = tournament_app.get("/bot/AGENTS.md", params={"team": "rome", "name": "Ada"}).text
    assert "Our team is rome; I am Ada." in filled
    odd = tournament_app.get("/bot/AGENTS.md", params={"team": "atlantis", "name": "<script>"}).text
    assert "Our team is <your-team>; I am <your name>." in odd


def test_the_team_page_speaks_of_prompts_not_uploads():
    static = Path(__file__).resolve().parents[1] / "static" / "js"
    for name in ("teamwait.js", "tourney.js", "teamcard.js"):
        text = (static / name).read_text()
        assert "upload your next bot" not in text and "Uploads now play" not in text and "until you upload" not in text, name
    page = (Path(__file__).resolve().parents[1] / "templates" / "team.html").read_text()
    assert 'class="card briefing" id="brief"' in page  # the briefing stays up in the review


def test_a_short_review_closes_prompts_early_enough_for_the_engineer_to_finish():
    from web.prompt_store import effective_cutoff, prompt_round

    assert effective_cutoff(300, 120) == 120  # the workshop: 5-minute review, 2 minutes
    assert effective_cutoff(180, 120) == 20  # a 3-minute review: 20 s, or the bot would miss the match
    assert effective_cutoff(100, 120) == 0
    assert prompt_round(False, 2, "review", 150, 180, 120) == 3  # 30 s into a 3-minute review: the match after
    assert prompt_round(False, 2, "review", 170, 180, 120) == 2


def test_the_engineers_steps_and_what_each_round_played_are_in_words():
    from web.prompt_store import Generation, Prompt
    from web.routes_prompts import played_in_round, status_steps

    rows = [Generation("p1", "rome", 2, "writing", "2026-12-18T15:17:00Z"), Generation("p1", "rome", 2, "writing", "2026-12-18T15:17:30Z"),
            Generation("p1", "rome", 2, "checking", "2026-12-18T15:18:00Z"), Generation("p1", "rome", 2, "ready", "2026-12-18T15:19:00Z", upload_id="u1"),
            Generation("p2", "rome", 3, "writing", "2026-12-18T15:30:00Z")]
    assert [s["status"] for s in status_steps(rows, "p1")] == ["writing", "checking", "ready"]
    assert status_steps(rows, "p1")[0]["time"] == "2026-12-18T15:17:00Z"
    prompts = [Prompt(id="p1", team="rome", name="Ada", tournament_id="T1", round=2, time="2026-12-18T15:16:00Z", text="Rush.", sha="x")]
    assert played_in_round(3, {"source": "bot", "upload_id": "u1"}, prompts, rows) == {
        "round": 3, "kind": "prompt", "prompt_id": "p1", "prompt_round": 2, "by": "Ada", "sent": "2026-12-18T15:16:00Z"}
    assert played_in_round(3, {"source": "bot", "upload_id": "organiser"}, prompts, rows)["kind"] == "upload"
    assert played_in_round(3, {"source": "starter"}, prompts, rows)["kind"] == "starter"
    assert played_in_round(3, None, prompts, rows)["kind"] == "none"


def test_the_team_page_folds_the_form_and_follows_the_stage():
    web_dir = Path(__file__).resolve().parents[1]
    page = (web_dir / "templates" / "team.html").read_text()
    assert 'id="pr-edit"' in page and 'id="pr-form"' in page and 'id="pr-played"' in page
    prompt_js = (web_dir / "static" / "js" / "prompt.js").read_text()
    assert "wasn't built in time" in prompt_js and "an organiser upload" in prompt_js and "the starter bot" in prompt_js
    wait_js = (web_dir / "static" / "js" / "teamwait.js").read_text()
    assert "liveStage" in wait_js and '"review " + clock(left)' in wait_js and "slice(0, 12)" not in wait_js
    assert "Avg score" not in (web_dir / "static" / "js" / "teamcard.js").read_text()


def test_a_finished_tournament_has_no_next_round_lines_and_no_prompt_form():
    web_dir = Path(__file__).resolve().parents[1]
    prompt_js = (web_dir / "static" / "js" / "prompt.js").read_text()
    assert 'd.stage === "finished"' in prompt_js and 'jump.hidden = over' in prompt_js and 'el("upload").hidden = over' in prompt_js
    wait_js = (web_dir / "static" / "js" / "teamwait.js").read_text()
    assert 'status.stage === "finished"' in wait_js and 'href="/standings"' in wait_js


def test_a_setup_prompt_belongs_to_the_next_tournament_only_and_is_never_built_again():
    """Live, Dec 18 01:39Z: in Setup the server offered Athens' round-1 prompt from the Dec 17 Setup (no tournament
    id, round 1), so the watcher built a stale prompt, then the real one: two 'athens R1' bots."""
    import sys

    from web.prompt_store import Prompt, belongs_to, newest_by_team, tournament_start

    def prompt(stamp, tournament_id, round_no):
        return Prompt(id=f"{stamp}-athens", team="athens", name="x", tournament_id=tournament_id, round=round_no, time=stamp, text="t", sha="s")

    old_setup = prompt("2026-12-17T22:28:50.904+00:00", None, 1)  # Setup before the Dec 17 1v1
    one_v_one = [prompt(f"2026-12-17T22:{m}:00.000+00:00", "T20261217-223219", r) for m, r in (("36", 2), ("46", 3), ("56", 4))]
    new_setup = prompt("2026-12-18T01:39:20.740+00:00", None, 1)  # Setup before today's tournament
    assert tournament_start("T20261218-014111") == "2026-12-18T01:41:11" and tournament_start("nope") is None

    before = [old_setup, *one_v_one]
    assert newest_by_team(before, 1, None) == {}  # 01:39:07, today's Setup: the old prompt is not ours any more
    everything = [*before, new_setup]
    assert newest_by_team(everything, 1, None) == {"athens": new_setup}
    assert newest_by_team(everything, 1, "T20261218-014111") == {"athens": new_setup}  # Setup → Start: the same prompt
    assert belongs_to(old_setup, "T20261217-223219", everything) and not belongs_to(old_setup, "T20261218-014111", everything)

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
    import team_watcher as tw

    done = {"status": "ready", "prompt_id": "b", "done_prompt_id": "b", "built": ["a", "b"]}
    assert tw.next_step(done, {"id": "a", "round": 1}).action == "none"  # built before: never again
    assert tw.next_step(done, {"id": "c", "round": 1}).action == "start"


def test_a_prompt_needs_a_member_name_and_one_for_another_tournament_is_refused(tournament_app, settings):
    """The team page sends the name /join remembered (prefilled, editable); the server checks it is on the team."""
    from web.routes_prompts import wrong_tournament

    join(tournament_app, "Wren", "rome")
    nameless = tournament_app.post("/api/prompt", json={"team": "rome", "prompt": "Boom, then cavalry."})
    assert nameless.status_code == 403 and "join?team=rome" in nameless.json()["errors"][0]
    named = tournament_app.post("/api/prompt", data={"team": "rome", "prompt": "Turtle.", "name": "Wren"})
    assert named.status_code == 200 and store_of(settings).prompts()[-1].name == "Wren"
    taking = named.json()["tournament_id"]
    if taking:
        same = tournament_app.post("/api/prompt", json={"team": "rome", "prompt": "Rush.", "name": "Wren", "tournament": taking})
        assert same.status_code == 200, same.text
    stale = tournament_app.post("/api/prompt", json={"team": "rome", "prompt": "Rush.", "name": "Wren", "tournament": "T19990101-000000"})
    assert stale.status_code == 409 and "T19990101-000000" in stale.json()["errors"][0]
    assert "open its team page" in wrong_tournament("T1", "T2") and "not taking prompts" in wrong_tournament("T1", None)
    page = (Path(__file__).resolve().parents[1] / "static" / "js" / "teamview.js").read_text(encoding="utf-8")
    assert "tournament: tournamentId" in page and "pr-name" not in page


def test_which_rounds_prompt_made_the_bot_that_plays_again():
    prompts = [Prompt("p1", "rome", "Ana", "T1", 1, "t1", "x", "s")]
    generations = [Generation("p1", "rome", 1, "ready", "t2", upload_id="u1")]
    pins = {1: {"pins": [{"team": "rome", "source": "bot", "upload_id": "u1"}, {"team": "gaul", "source": "starter"}]},
            2: {"pins": [{"team": "rome", "source": "bot", "upload_id": "u1"}, {"team": "gaul", "source": "bot", "upload_id": "organiser"}]}}
    assert bot_prompt_round(pins[2]["pins"][0], prompts, generations) == 1  # round 2 played the round 1 bot again
    assert bot_prompt_round({"team": "gaul", "source": "starter"}, prompts, generations) is None


def test_only_people_on_the_team_may_send_its_prompt(tournament_app, settings):
    """Mason, Dec 18: the name must be someone who joined THAT team in the current tournament (trimmed, any case)."""
    from web.routes_prompts import is_team_member, not_member_message, same_name

    join(tournament_app, "Ana B.", "rome")
    join(tournament_app, "Gus", "gaul")
    ok = tournament_app.post("/api/prompt", json={"team": "rome", "name": "  ana b. ", "prompt": "Turtle."})
    assert ok.status_code == 200, ok.text
    for name in ("Gus", "Nobody", ""):  # on another team, never joined, no name
        refused = tournament_app.post("/api/prompt", json={"team": "rome", "name": name, "prompt": "Turtle."})
        assert refused.status_code == 403 and refused.json()["code"] == "not_on_team"
        assert refused.json()["errors"] == [
            "Only people on Rome can send Rome's prompt. Join Rome first: https://arena.gameplan-science.com/join?team=rome"]
    via_submit = tournament_app.post("/api/submit", data={"team": "rome", "name": "Gus", "prompt": "Turtle."})
    assert via_submit.status_code == 403  # /api/submit's prompt fields: the same rule
    assert tournament_app.post("/api/submit", data={"team": "gaul", "name": "GUS", "prompt": "Rush."}).status_code == 200
    # The organiser (admin key, which the admin host adds by itself) may send for any team.
    assert tournament_app.post("/api/prompt", json={"team": "athens", "name": "Organiser", "prompt": "Test."},
                               headers=admin_headers(settings)).status_code == 200
    assert same_name(" Ana  B. ", "ana b.") and not same_name("Ana", "Ana B.")
    assert not is_team_member("", "rome", []) and "join?team=sparta" in not_member_message("sparta", "Sparta")


def test_a_mega_prompt_of_30000_characters_is_accepted_and_one_over_the_cap_is_not(tournament_app, settings):
    from web.prompt_store import MAX_PROMPT_CHARS

    assert MAX_PROMPT_CHARS == 40000
    join(tournament_app, "Ada", "rome")
    mega = ("Boom the economy, then mass cavalry. Ünïcödé ⚔ too. " * 600)[:30000]
    reply = tournament_app.post("/api/prompt", json={"team": "rome", "name": "Ada", "prompt": mega})
    assert reply.status_code == 200, reply.text
    assert store_of(settings).prompts()[-1].text == mega
    by_form = tournament_app.post("/api/submit", data={"team": "rome", "name": "Ada", "prompt": mega})
    assert by_form.status_code == 200, by_form.text
    at_cap = "⚔" * MAX_PROMPT_CHARS  # 3 UTF-8 bytes each: past the old 64 KB body cap
    assert tournament_app.post("/api/prompt", json={"team": "rome", "name": "Ada", "prompt": at_cap}).status_code == 200
    too_long = tournament_app.post("/api/prompt", json={"team": "rome", "name": "Ada", "prompt": "x" * (MAX_PROMPT_CHARS + 1)})
    assert too_long.status_code == 422 and "too long" in too_long.text


def test_the_prompt_boxes_allow_the_whole_cap():
    from pathlib import Path

    from web.prompt_store import MAX_PROMPT_CHARS

    templates = Path(__file__).resolve().parents[1] / "templates"
    assert f'id="pr-text" spellcheck="true" maxlength="{MAX_PROMPT_CHARS}"' in (templates / "team.html").read_text()
    assert f'id="strategy-text" spellcheck="true" maxlength="{MAX_PROMPT_CHARS}"' in (templates / "team_view.html").read_text()
