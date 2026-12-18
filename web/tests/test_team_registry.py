"""Pre-named teams and the people on them (web/team_registry.py): one test per rule, then the registry
against a temp database."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from web import team_registry as reg
from web.team_registry import Nation, Person, RegistryError, TeamRegistry, WorkshopTeam

SLOTS = ("rome", "athens", "sparta", "gaul", "carthage", "persia", "maurya", "britain")
NATIONS = tuple(Nation(slot, slot.title(), slot[:4], "#123456") for slot in SLOTS)


def person(person_id: int, name: str, team: str, removed_at: str | None = None) -> Person:
    return Person(person_id, name, team, "2026-12-18T15:00:00Z", None, removed_at)


# ---- rules ------------------------------------------------------------------------


def test_the_first_n_teams_play_in_masons_order():
    assert reg.playing_teams(3) == ("rome", "athens", "sparta")
    assert reg.playing_teams(99) == SLOTS and reg.playing_teams(0) == ("rome",)


def test_anywhere_picks_at_random_among_the_teams_with_the_fewest_people():
    sizes = {"rome": 2, "athens": 1, "sparta": 1, "gaul": 3}
    offered = []
    assert reg.team_with_room(sizes, 5, pick=lambda teams: offered.append(list(teams)) or teams[-1]) == "sparta"
    assert offered == [["athens", "sparta"]]  # only the emptiest, in team order
    assert {reg.team_with_room(sizes, 5) for _ in range(200)} == {"athens", "sparta"}  # random: both come up
    assert reg.team_with_room({"rome": 0, "athens": 5}, 5) == "rome"
    assert reg.team_with_room({"rome": 5, "athens": 5}, 5) is None


def test_removed_people_do_not_count_toward_a_team():
    sizes = reg.team_sizes([person(1, "Ana", "rome"), person(2, "Bo", "rome", removed_at="x"), person(3, "Cy", "gaul")], ("rome", "athens"))
    assert sizes == {"rome": 1, "athens": 0}


def test_join_puts_a_person_on_the_team_they_pick():
    decision = reg.decide_person_join("  Ana ", "Athens", [], ("rome", "athens"), 5)
    assert (decision.outcome, decision.name, decision.team) == ("joined", "Ana", "athens")


def test_join_without_a_choice_means_anywhere():
    people = [person(1, "Ana", "rome")]
    assert reg.decide_person_join("Bo", None, people, ("rome", "athens"), 5).team == "athens"
    assert reg.decide_person_join("Cy", "anywhere", people, ("rome", "athens"), 5).team == "athens"


def test_a_full_team_is_refused_and_anywhere_skips_it():
    people = [person(i, f"P{i}", "rome") for i in range(2)]
    assert reg.decide_person_join("Bo", "rome", people, ("rome", "athens"), 2).outcome == "team_full"
    assert reg.decide_person_join("Bo", "anywhere", people, ("rome", "athens"), 2).team == "athens"
    everyone = people + [person(9, "Z", "athens"), person(10, "Y", "athens")]
    assert reg.decide_person_join("Bo", "anywhere", everyone, ("rome", "athens"), 2).outcome == "all_full"


def test_a_team_outside_the_team_count_is_unknown():
    assert reg.decide_person_join("Ana", "britain", [], ("rome", "athens"), 5).outcome == "unknown_team"


def test_a_name_already_on_a_team_is_refused_look_alikes_included():
    people = [person(1, "Ana", "rome")]
    refused = reg.decide_person_join("ANA", "athens", people, ("rome", "athens"), 5)
    assert refused.outcome == "name_taken" and "rome" in refused.problems[0].lower()
    assert reg.decide_person_join("Аna", "athens", people, ("rome", "athens"), 5).outcome == "name_taken"  # Cyrillic А


def test_person_names_refuse_emails_markup_and_long_text():
    for bad in ("", "ana@example.com", "<script>", "x" * 40):
        assert reg.decide_person_join(bad, "rome", [], ("rome",), 5).outcome == "invalid"


def test_team_links_name_the_slack_channel_and_linear_project():
    assert reg.team_links("rome", "Rome", "{name}", "https://ws.slack.com", {"rome": "https://linear.app/x/project/rome-1"}, {}) == {
        "slack_channel": "#team-rome", "slack_url": "https://ws.slack.com/app_redirect?channel=team-rome",
        "slack_channel_url": "https://ws.slack.com/app_redirect?channel=team-rome",
        "linear_project": "Rome", "linear_url": "https://linear.app/x/project/rome-1"}


def test_a_known_channel_id_opens_the_channel_directly():
    by_id = reg.team_links("persia", "Persia", "{name}", "https://ws.slack.com", {}, {"persia": "C0P"})
    assert by_id["slack_channel_url"] == "https://ws.slack.com/archives/C0P" and "slack_app_url" not in by_id
    from web.config import DEFAULT_SLACK_CHANNEL_IDS, slack_channel_ids
    assert DEFAULT_SLACK_CHANNEL_IDS == {
        "gaul": "C0CTG7A5S67", "rome": "C0CUGQUCDEU", "carthage": "C0CTG7A7KMZ", "persia": "C0CTG7AB67M",
        "athens": "C0CTS521GN8", "maurya": "C0CTG7AEPU3", "britain": "C0CT72LT823", "sparta": "C0CT72LBHEK"}
    persia = reg.team_links("persia", "Persia", "{name}")
    assert persia["slack_channel_url"] == "https://ccworkshopdec18.slack.com/archives/C0CTG7AB67M"
    assert "C0C" not in (Path(__file__).resolve().parents[1] / "static" / "js" / "setup.js").read_text()  # config, not JS
    assert slack_channel_ids({"ARENA_SLACK_CHANNEL_IDS": '{"rome": "C9"}'})["rome"] == "C9"


def test_every_team_links_straight_to_its_own_linear_project_and_env_can_override_one():
    from web.config import TEAM_DEFS, linear_project_urls

    urls = linear_project_urls({})
    assert urls["rome"] == "https://linear.app/cc-workshop-dec-18/project/rome-15230f98d108"
    assert urls["britain"] == "https://linear.app/cc-workshop-dec-18/project/britain-0acf38e76a99"
    assert all(urls[team.slug].startswith(f"https://linear.app/cc-workshop-dec-18/project/{team.slug}-") for team in TEAM_DEFS)
    moved = linear_project_urls({"ARENA_LINEAR_PROJECT_URLS": '{"gaul": "https://linear.app/x/project/gaul-2"}'})
    assert moved["gaul"] == "https://linear.app/x/project/gaul-2" and moved["rome"] == urls["rome"]
    with pytest.raises(ValueError):
        linear_project_urls({"ARENA_LINEAR_PROJECT_URLS": '["no"]'})


def test_empty_slot_mode_defaults_to_the_starter_bot():
    assert reg.empty_slot_mode_from_settings({}) == "starter"
    assert reg.parse_empty_slot_mode("sit-out") == "sit_out"


def test_join_prompt_fills_the_key_and_server_into_the_rules_prompt():
    rules = "## Tell Claude Code:\n\n```text\nOur key is PASTE-YOUR-TEAM-KEY at {{ARENA_URL}}.\n```\n"
    assert reg.join_prompt(rules, "ccworkshop_gaul", "https://a.example/") == "Our key is ccworkshop_gaul at https://a.example.\n"


def test_public_team_json_never_carries_a_key():
    shown = reg.team_to_public_json(WorkshopTeam(1, "Rome", ("Ana",), "rome", "rome", "2026-12-18T15:00:00Z"), {"rome": NATIONS[0]})
    assert shown["nation"] == "Rome" and "key" not in shown and "key_slug" not in shown


# ---- registry against a real database -----------------------------------------------


@pytest.fixture
def registry(tmp_path) -> TeamRegistry:
    return TeamRegistry(tmp_path / "arena.db", NATIONS, default_team_count=8, team_size_max=2)


def test_reads_on_a_missing_database_create_nothing(tmp_path):
    empty = TeamRegistry(tmp_path / "none" / "arena.db", NATIONS)
    assert empty.slot_teams() == {} and empty.people() == () and empty.empty_teams() == SLOTS
    assert not (tmp_path / "none" / "arena.db").exists()


def test_the_first_person_creates_the_nation_team_and_everyone_shares_it(registry):
    _, ana = registry.join_person("Ana", "rome")
    _, bo = registry.join_person("Bo", "rome")
    team = registry.slot_teams()["rome"]
    assert (team.name, team.key_slug, team.members) == ("Rome", "rome", ("Ana", "Bo"))
    assert ana.team == bo.team == "rome" and len(registry.all_teams()) == 1


def test_a_full_team_and_a_full_arena_are_refused(registry):
    registry.set_team_count(1)
    registry.join_person("Ana", "rome")
    registry.join_person("Bo", "anywhere")
    assert registry.join_person("Cy", "rome")[0].outcome == "team_full"
    assert registry.join_person("Cy", "anywhere")[0].outcome == "all_full"


def test_move_and_remove_keep_the_team_members_in_step(registry):
    _, ana = registry.join_person("Ana", "rome")
    registry.join_person("Bo", "rome")
    registry.move_person(ana.id, "gaul")
    assert registry.slot_teams()["rome"].members == ("Bo",) and registry.slot_teams()["gaul"].members == ("Ana",)
    registry.remove_person(ana.id)
    assert "gaul" not in registry.slot_teams()  # nobody left: the house bot plays gaul
    assert registry.join_person("Ana", "athens")[0].is_joined  # a removed name is free again
    with pytest.raises(RegistryError) as missing:
        registry.move_person(999, "rome")
    assert missing.value.http_status == 404


def test_an_emptied_team_keeps_its_id_when_people_come_back(registry):
    _, ana = registry.join_person("Ana", "rome")
    team_id = registry.slot_teams()["rome"].id
    registry.remove_person(ana.id)
    registry.join_person("Bo", "rome")
    assert registry.slot_teams()["rome"].id == team_id


def test_team_count_is_saved_and_refuses_dropping_a_team_with_people(registry, tmp_path):
    registry.join_person("Ana", "britain")
    with pytest.raises(RegistryError) as refused:
        registry.set_team_count(4)
    assert refused.value.http_status == 409
    _, bo = registry.join_person("Bo", "rome")
    registry.remove_person(registry.people()[0].id)
    assert registry.set_team_count(4) == 4 and registry.playing_teams() == ("rome", "athens", "sparta", "gaul")
    assert json.loads((tmp_path / reg.SETTINGS_FILE_NAME).read_text())["team_count"] == 4
    with pytest.raises(RegistryError):
        registry.set_team_count(9)


def test_empty_slot_mode_persists_next_to_the_database(registry, tmp_path):
    assert registry.set_empty_slot_mode("sit_out") == "sit_out"
    assert TeamRegistry(tmp_path / "arena.db", NATIONS).empty_slot_mode() == "sit_out"


def test_old_self_named_teams_are_retired_by_the_migration_not_deleted(tmp_path):
    import shutil

    from arena.db import connect, migrate, migrations_dir

    before_007 = tmp_path / "migrations"
    before_007.mkdir()
    for script in sorted(migrations_dir().glob("00[1-6]_*.sql")):
        shutil.copy(script, before_007)
    connection = connect(tmp_path / "arena.db")
    migrate(connection, before_007)
    connection.execute("INSERT INTO workshop_teams (name, name_folded, key_slug, slot) VALUES ('Night Owls', 'night owls', 'gaul', 'gaul')")
    connection.commit()
    migrate(connection)
    row = connection.execute("SELECT name, slot, removed_at FROM workshop_teams").fetchone()
    assert row[0] == "Night Owls" and row[1] is None and row[2]


def test_team_size_problem_is_pure_and_refuses_shrinking_below_a_headcount():
    assert reg.team_size_problem("3", {"rome": 2}) == (3, None)
    assert reg.team_size_problem(0, {})[1] and reg.team_size_problem("x", {})[1]
    size_max, problem = reg.team_size_problem(1, {"rome": 2, "gaul": 1})
    assert size_max is None and "rome" in problem


def test_admin_raises_the_team_size_and_a_full_team_takes_one_more(registry):
    """WORKFLOW.md: 'every open team is full -> the facilitator raises the team size'. There was no way to."""
    registry.set_team_count(1)
    registry.join_person("Ana", "rome")
    registry.join_person("Bo", "rome")
    refused, _ = registry.join_person("Cy", "anywhere")
    assert refused.outcome == "all_full"
    assert registry.set_team_size_max(3) == 3 and registry.size_max() == 3
    decision, cy = registry.join_person("Cy", "anywhere")
    assert decision.is_joined and cy.team == "rome"
    with pytest.raises(reg.RegistryError):
        registry.set_team_size_max(2)


def test_a_name_may_carry_parentheses():
    """1v1 log: 'Mason (browser agent)' was refused."""
    assert reg.parse_person_name("Mason (browser agent)") == ("Mason (browser agent)", ())
    assert reg.parse_person_name("(x)") == ("(x)", ())  # Mason, Dec 18: any name with a letter, digit or emoji
    assert reg.parse_person_name("()")[1]
    assert reg.parse_person_name("<b>(x)</b>")[1]


def test_a_name_is_checked_before_any_team_is_picked():
    """Mason, Dec 17: /join step 1 is only the name; the same rules as joining, nothing saved."""
    people = (person(1, "Ana", "rome"), person(2, "Ana A.", "athens"), person(3, "Bo", "gaul", removed_at="2026-12-18T15:01:00Z"))
    assert reg.check_person_name("  Cy  ", people).is_ok
    assert reg.check_person_name("Bo", people).is_ok  # removed people free their name
    assert reg.check_person_name("ana@x.org", people).outcome == "invalid"
    assert reg.check_person_name("", people).outcome == "invalid"
    taken = reg.check_person_name("ana", people)
    assert taken.outcome == "name_taken" and taken.team == "rome"
    assert taken.suggestion == "ana B." and "ana B." in taken.problems[0]
    assert "Rome" in taken.problems[0] and "last initial" in taken.problems[0]


def test_the_initial_hint_never_suggests_a_taken_or_too_long_name():
    assert reg.initial_suggestion("Ana", (person(1, "Ana A.", "rome"),)) == "Ana B."
    assert reg.initial_suggestion("x" * 24, ()) == ""


def test_the_current_tournament_is_the_newest_open_plan_else_the_newest_plan_else_an_older_one():
    T = reg.Tournament
    plans = (T("T1", "2026-12-18T09:00:00Z", finished_at="x"), T("T2", "2026-12-18T10:00:00Z"), T("T3", "2026-12-18T11:00:00Z", finished_at="y"))
    assert reg.current_tournament(plans).id == "T2" and [t.id for t in reg.joinable_tournaments(plans)] == ["T2"]
    finished = (T("T1", "a", finished_at="x"), T("T3", "b", finished_at="y"))
    assert reg.current_tournament(finished).id == "T3" and reg.joinable_tournaments(finished) == ()
    older = (T("H1", "2026-12-17T00:00:00Z"),)
    assert reg.current_tournament((), older).id == "H1" and [t.id for t in reg.joinable_tournaments((), older)] == ["H1"]
    assert reg.current_tournament(()) is None and reg.joinable_tournaments(()) == ()
    assert T("x", started_at="s").state == "live" and T("x").state == "setup" and T("x", finished_at="f").state == "finished"
    assert reg.plan_teams('["gaul", "rome", "nope"]', SLOTS) == ("rome", "gaul") and reg.plan_teams("bad", SLOTS) == ()


def test_a_database_from_before_people_per_tournament_is_migrated_on_first_read(tmp_path):
    from arena.db import connect, migrate
    path = tmp_path / "arena.db"
    connection = connect(path)
    migrate(connection)
    connection.execute("INSERT INTO tournament_plans (id, created_at, teams_json, rounds, match_min, review_min, empty_slots, team_size) "
                       "VALUES ('T1', '2026-12-18T10:00:00Z', '[\"rome\"]', 6, 5, 5, 'starter', 5)")
    connection.execute("INSERT INTO workshop_people (name, name_folded, team_slug, tournament_id) VALUES ('Ana', 'ana', 'rome', 'T1')")
    connection.execute("DELETE FROM schema_migrations WHERE id = '011_people_per_tournament.sql'")
    connection.execute("DROP INDEX workshop_people_name")
    connection.execute("DROP INDEX workshop_people_team")
    connection.execute("ALTER TABLE workshop_people DROP COLUMN tournament_id")
    connection.commit()
    connection.close()
    registry = TeamRegistry(path, NATIONS)
    assert [p.name for p in registry.people()] == ["Ana"] and registry.people()[0].tournament_id == "T1"
