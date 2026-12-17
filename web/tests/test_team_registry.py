"""Teams of people (web/team_registry.py): one test per rule, then the registry against a temp database."""

from __future__ import annotations

import json
import sqlite3

import pytest

from web import team_registry as reg
from web.team_registry import Nation, RegistryError, TeamRegistry, WorkshopTeam

SLOTS = ("rome", "athens", "sparta", "gaul", "carthage", "persia", "maurya", "britain")
NATIONS = tuple(Nation(slot, slot.title(), slot[:4], "#123456") for slot in SLOTS)


def first(options):
    return options[0]


def team(team_id: int, name: str, slot: str | None, removed_at: str | None = None) -> WorkshopTeam:
    return WorkshopTeam(team_id, name, ("Ana",), slot or "rome", slot, "2026-12-18T15:00:00Z", removed_at)


# ---- names -------------------------------------------------------------------------


def test_team_name_is_trimmed_and_single_spaced():
    assert reg.validate_team_name("  Red   Wolves ") == ("Red Wolves", ())


def test_team_name_is_required():
    assert reg.validate_team_name("   ")[1] == ("team name is required",)
    assert reg.validate_team_name(None)[1] == ("team name is required",)


def test_team_name_length_is_capped_both_ways():
    assert reg.validate_team_name("A")[1]
    assert reg.validate_team_name("x" * 33)[1]
    assert not reg.validate_team_name("x" * 32)[1]


def test_team_name_refuses_markup_and_control_characters():
    assert reg.validate_team_name("<script>")[1]
    assert reg.validate_team_name("Red\x00Wolves")[0] == "RedWolves"


def test_team_name_allows_unicode_letters_and_light_punctuation():
    assert reg.validate_team_name("Les Gaulois d'Été & Co.")[1] == ()


def test_team_names_are_unique_case_insensitively_among_teams_not_removed():
    teams = [team(1, "Red Wolves", "rome"), team(2, "Old Name", None, removed_at="2026-12-18T16:00:00Z")]
    assert reg.is_name_taken("red  WOLVES", teams)
    assert not reg.is_name_taken("old name", teams)
    assert not reg.is_name_taken("Red Wolves", teams, except_team_id=1)



@pytest.mark.parametrize(
    "look_alike",
    [
        "\uff32\uff45\uff44 Wolves",  # fullwidth Ｒｅｄ
        "R\u0435d Wolves",  # Cyrillic е
        "Red W\u03bflves",  # Greek ο
        "R\u00e9d Wolves",  # accented é
        "Red\u200b Wolves",  # zero-width space
    ],
)
def test_look_alike_names_count_as_taken(look_alike):
    """Security pass, Dec 17: homoglyphs of an existing name could join as a second team."""
    assert reg.is_name_taken(look_alike, [team(1, "Red Wolves", "rome")])
    assert reg.decide_join(look_alike, ["Bo"], [team(1, "Red Wolves", "rome")], SLOTS, first).outcome == "name_taken"


def test_fullwidth_names_are_stored_as_plain_letters():
    assert reg.validate_team_name("\uff32\uff45\uff44 Wolves") == ("Red Wolves", ())


def test_a_look_alike_is_refused_by_the_database_too(registry):
    registry.join("Red Wolves", "Ana")
    assert registry.join("R\u0435d Wolves", "Bo")[0].outcome == "name_taken"


# ---- members -----------------------------------------------------------------------


def test_members_accept_a_list_or_one_comma_or_line_separated_string():
    assert reg.parse_members(["Ana", "Bo"]).members == ("Ana", "Bo")
    assert reg.parse_members("Ana, Bo\n@chen").members == ("Ana", "Bo", "@chen")


def test_members_are_deduplicated_case_insensitively_and_blanks_dropped():
    assert reg.parse_members(["Ana", "ana", " ", "Bo"]).members == ("Ana", "Bo")


def test_members_refuse_emails():
    check = reg.parse_members(["ana@example.com"])
    assert not check.is_ok and "email" in check.problems[0]


def test_members_need_at_least_one_and_at_most_eight():
    assert not reg.parse_members([]).is_ok
    assert not reg.parse_members([f"P{number}" for number in range(9)]).is_ok
    assert reg.parse_members([f"P{number}" for number in range(8)]).is_ok


def test_member_names_are_length_capped():
    assert not reg.parse_members(["x" * 25]).is_ok
    assert reg.parse_members(["x" * 24]).is_ok


# ---- slots and join ----------------------------------------------------------------


def test_free_slots_skip_held_slots_and_keep_roster_order():
    teams = [team(1, "A team", "athens"), team(2, "B team", None)]
    assert reg.free_slots(SLOTS, teams)[:2] == ("rome", "sparta")


def test_choose_free_slot_uses_the_random_pick_among_free_slots():
    assert reg.choose_free_slot(("gaul", "persia"), lambda options: options[-1]) == "persia"
    assert reg.choose_free_slot((), first) is None


def test_join_assigns_a_free_slot():
    decision = reg.decide_join("Red Wolves", "Ana, Bo", [team(1, "A team", "rome")], SLOTS, first)
    assert decision.is_joined and decision.slot == "athens" and decision.members == ("Ana", "Bo")


def test_join_refuses_invalid_input_before_anything_else():
    decision = reg.decide_join("", [], [], SLOTS, first)
    assert decision.outcome == "invalid" and len(decision.problems) == 2


def test_join_refuses_a_taken_name():
    assert reg.decide_join("a TEAM", "Ana", [team(1, "A team", "rome")], SLOTS, first).outcome == "name_taken"


def test_join_refuses_when_every_slot_is_held():
    teams = [team(number, f"Team {number}", slot) for number, slot in enumerate(SLOTS, start=1)]
    decision = reg.decide_join("Late Team", "Ana", teams, SLOTS, first)
    assert decision.outcome == "arena_full" and "full" in decision.problems[0]


# ---- empty-slot setting ------------------------------------------------------------


def test_empty_slot_mode_defaults_to_the_starter_bot():
    assert reg.empty_slot_mode_from_settings({}) == "starter"
    assert reg.empty_slot_mode_from_settings({"empty_slot_mode": "bogus"}) == "starter"


def test_empty_slot_mode_accepts_sit_out():
    assert reg.parse_empty_slot_mode("sit-out") == "sit_out"
    assert reg.empty_slot_mode_from_settings({"empty_slot_mode": "sit_out"}) == "sit_out"


# ---- prompt ------------------------------------------------------------------------


def test_join_prompt_fills_the_key_and_server_into_the_rules_prompt():
    rules = "## Tell Claude Code:\n\n```text\nOur key is PASTE-YOUR-TEAM-KEY at {{ARENA_URL}}.\n```\n"
    assert reg.join_prompt(rules, "ccworkshop_gaul", "https://a.example/") == "Our key is ccworkshop_gaul at https://a.example.\n"


def test_public_team_json_never_carries_a_key():
    shown = reg.team_to_public_json(team(1, "A team", "rome"), {"rome": NATIONS[0]})
    assert shown["nation"] == "Rome" and "key" not in shown and "key_slug" not in shown


# ---- registry against a real database -----------------------------------------------


@pytest.fixture
def registry(tmp_path) -> TeamRegistry:
    return TeamRegistry(tmp_path / "arena.db", NATIONS, pick=first)


def test_reads_on_a_missing_database_create_nothing(tmp_path):
    empty = TeamRegistry(tmp_path / "none" / "arena.db", NATIONS)
    assert empty.slot_teams() == {} and empty.all_teams() == ()
    assert not (tmp_path / "none" / "arena.db").exists()
    assert empty.empty_slot_mode() == "starter"


def test_join_writes_a_team_holding_its_slot_key(registry):
    decision, joined = registry.join("Red Wolves", ["Ana", "Bo"])
    assert decision.is_joined and joined.slot == joined.key_slug == "rome"
    assert registry.slot_teams()["rome"].name == "Red Wolves"
    assert registry.team_for_slot("rome").members == ("Ana", "Bo")


def test_second_join_gets_another_slot_and_same_name_is_refused(registry):
    registry.join("Red Wolves", "Ana")
    assert registry.join("Blue Herons", "Bo")[1].slot == "athens"
    assert registry.join("RED wolves", "Cy")[0].outcome == "name_taken"


def test_ninth_team_is_refused_as_full(registry):
    for number in range(8):
        assert registry.join(f"Team {number}", "Ana")[1] is not None
    decision, joined = registry.join("Team Nine", "Ana")
    assert joined is None and decision.outcome == "arena_full"


def test_free_slot_keeps_the_team_and_opens_the_slot(registry):
    _, joined = registry.join("Red Wolves", "Ana")
    freed = registry.free_slot(joined.id)
    assert freed.slot is None and freed.id == joined.id and not freed.holds_key
    assert "rome" in registry.free_slots()
    assert registry.join("Blue Herons", "Bo")[1].slot == "rome"


def test_remove_frees_the_slot_and_releases_the_name(registry):
    _, joined = registry.join("Red Wolves", "Ana")
    removed = registry.remove(joined.id)
    assert removed.removed_at and removed.slot is None
    assert registry.join("Red Wolves", "Bo")[0].is_joined
    assert len(registry.all_teams()) == 2 and len(registry.all_teams(include_removed=False)) == 1


def test_rename_checks_names_and_uniqueness(registry):
    _, first_team = registry.join("Red Wolves", "Ana")
    registry.join("Blue Herons", "Bo")
    assert registry.rename(first_team.id, "Crimson Wolves").name == "Crimson Wolves"
    with pytest.raises(RegistryError) as taken:
        registry.rename(first_team.id, "blue herons")
    assert taken.value.http_status == 409
    with pytest.raises(RegistryError):
        registry.rename(first_team.id, "<b>")


def test_assign_moves_a_freed_team_into_a_free_slot_only(registry):
    _, first_team = registry.join("Red Wolves", "Ana")
    registry.join("Blue Herons", "Bo")
    registry.free_slot(first_team.id)
    with pytest.raises(RegistryError):
        registry.assign(first_team.id, "athens")
    moved = registry.assign(first_team.id, "gaul")
    assert moved.slot == moved.key_slug == "gaul"


def test_update_members_validates(registry):
    _, joined = registry.join("Red Wolves", "Ana")
    assert registry.update_members(joined.id, "Ana, Bo, Cy").members == ("Ana", "Bo", "Cy")
    with pytest.raises(RegistryError):
        registry.update_members(joined.id, "a@b.co")
    with pytest.raises(RegistryError) as missing:
        registry.update_members(999, "Ana")
    assert missing.value.http_status == 404


def test_empty_slot_mode_persists_next_to_the_database(registry, tmp_path):
    assert registry.set_empty_slot_mode("sit_out") == "sit_out"
    assert json.loads((tmp_path / reg.SETTINGS_FILE_NAME).read_text())["empty_slot_mode"] == "sit_out"
    assert TeamRegistry(tmp_path / "arena.db", NATIONS).empty_slot_mode() == "sit_out"
    with pytest.raises(RegistryError):
        registry.set_empty_slot_mode("robots")


def test_database_constraints_hold_one_key_per_slot(registry, tmp_path):
    registry.join("Red Wolves", "Ana")
    connection = sqlite3.connect(tmp_path / "arena.db")
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "INSERT INTO workshop_teams (name, name_folded, key_slug, slot) VALUES ('X team', 'x team', 'rome', 'rome')"
        )
    connection.close()
