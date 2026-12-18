"""B6/B7 (night walk, Dec 18): a new tournament's round 1 must not show the previous tournament's prompts or
bots. Pins are kept per tournament (`<vault>/rounds/<id>/<n>/pins.json`, the shared `rounds/<n>/` still written
and read for older rounds); prompts are filtered by tournament; `?tournament=` picks which one."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from web import rounds as rd
from web import round_reveal as rv
from web.prompt_store import Generation, Prompt, PromptStore
from web.round_director import RoundDirector
from web.routes_prompts import round_prompt_rows, team_pins
from web.tests.test_round_reveal import tournament_app  # noqa: F401 - the shared fixture

OLD, NEW = "T20261218-052218", "T20261218-053411"


def prompt(team: str, tournament_id: str | None, stamp: str, name: str) -> Prompt:
    return Prompt(id=f"{stamp}-{team}", team=team, name=name, tournament_id=tournament_id, round=1, time=stamp, text=f"{name}'s plan", sha="s")


def write_pins(root: Path, tournament_id: str, teams: list[str]) -> None:
    director = SimpleNamespace(vault=SimpleNamespace(dirs=SimpleNamespace(root=root)), tournament=SimpleNamespace(id=tournament_id))
    pins = tuple(rd.Pin(team=team, sha=f"{tournament_id}-{team}", path="", source="starter", upload_id=None) for team in teams)
    RoundDirector.write_pins(director, 1, pins)  # type: ignore[arg-type]


def test_each_tournament_keeps_its_own_round_one_pins(tmp_path):
    write_pins(tmp_path, OLD, ["rome", "athens"])
    write_pins(tmp_path, NEW, ["rome", "athens", "sparta", "gaul"])  # the shared rounds/1 now holds NEW
    assert {p.team for p in rv.read_pins(tmp_path, 1, OLD)} == {"rome", "athens"}
    assert {p.team for p in rv.read_pins(tmp_path, 1, NEW)} == {"rome", "athens", "sparta", "gaul"}
    assert {p.team for p in rv.read_pins(tmp_path, 1)} == {"rome", "athens", "sparta", "gaul"}  # no id: the newest
    assert set(team_pins(tmp_path, OLD, "rome")) == {1} and team_pins(tmp_path, OLD, "sparta") == {}
    assert rv.read_pins(tmp_path, 1, "T-never") == ()  # the shared file says NEW: never another tournament's
    assert rv.tournament_pins_file(tmp_path, 1, "../x") is None and rv.tournament_pins_file(tmp_path, 1, "7") is None


def test_rounds_pinned_before_the_change_still_read_from_the_shared_file(tmp_path):
    shared = rv.shared_pins_file(tmp_path, 1)
    shared.parent.mkdir(parents=True)
    shared.write_text(json.dumps({"round": 1, "tournament_id": OLD, "pins": [{"team": "rome", "sha": "x", "path": "", "source": "starter"}]}))
    assert [p.team for p in rv.read_pins(tmp_path, 1, OLD)] == ["rome"] and rv.read_pins(tmp_path, 1, NEW) == ()
    assert set(team_pins(tmp_path, OLD, "rome")) == {1}


def test_round_prompts_are_only_the_shown_tournaments():
    prompts = [prompt("rome", OLD, "2026-12-18T05:23:00.000+00:00", "Ada"), prompt("athens", OLD, "2026-12-18T05:24:00.000+00:00", "Ben")]
    rows = {row["team"]: row for row in round_prompt_rows(1, [], prompts, [], ["rome", "athens", "sparta"], NEW)}
    assert all(row["prompt"] is None and row["by"] is None for row in rows.values())
    rows = {row["team"]: row for row in round_prompt_rows(1, [], prompts, [], ["rome", "athens"], OLD)}
    assert rows["rome"]["by"] == "Ada" and rows["athens"]["by"] == "Ben"


def test_the_round_api_shows_each_tournaments_own_round_one(tournament_app, settings):  # noqa: F811
    root = tournament_app.app.state.vault.dirs.root
    write_pins(root, OLD, ["rome", "athens"])
    write_pins(root, NEW, ["rome", "athens", "sparta"])
    store = PromptStore(settings.league_dir)
    store.record("rome", "Ada", "Old tournament plan.", OLD, 1)
    tournament_app.stand_in.through, tournament_app.stand_in.stage = 1, "review"
    for tournament_id, teams, ada in ((OLD, {"rome", "athens"}, "Ada"), (NEW, {"rome", "athens", "sparta"}, None)):
        bots = tournament_app.get(f"/api/rounds/1/bots?tournament={tournament_id}")
        assert bots.status_code == 200, bots.text
        assert {bot["slot"] for bot in bots.json()["bots"]} == teams and bots.json()["tournament_id"] == tournament_id
        prompts = tournament_app.get(f"/api/rounds/1/prompts?tournament={tournament_id}")
        assert prompts.status_code == 200, prompts.text
        rome = next(row for row in prompts.json()["teams"] if row["team"] == "rome")
        assert rome["by"] == ada
    script = (Path(__file__).resolve().parents[1] / "static" / "js" / "round.js").read_text(encoding="utf-8")
    assert "/api/rounds/${n}/prompts${tournamentQuery}" in script and "/api/rounds/${roundNo}/bots${tournamentQuery}" in script


def test_a_round_shows_only_its_own_prompts_and_says_why_a_late_one_did_not_play():
    """Edge test round 2: Gaul sent nothing new (its round 1 bot played again); Carthage's round 2 bot was ready
    61 s after the start, so the starter bot played."""
    gaul_one = Prompt("g1", "gaul", "Ada", NEW, 1, "2026-12-18T13:39:00Z", "cavalry at 8:00", "s")
    carthage_two = Prompt("c2", "carthage", "Bo", NEW, 2, "2026-12-18T14:25:00Z", "boom then towers", "s")
    generations = [Generation("g1", "gaul", 1, "ready", "2026-12-18T13:41:00Z", upload_id="u-gaul"),
                   Generation("c2", "carthage", 2, "writing", "2026-12-18T14:25:10Z"),
                   Generation("c2", "carthage", 2, "ready", "2026-12-18T14:26:01Z", upload_id="u-carthage")]
    pins = [{"team": "gaul", "source": "bot", "upload_id": "u-gaul", "sha": "a"}, {"team": "carthage", "source": "starter", "sha": "b"}]
    rows = {row["team"]: row for row in round_prompt_rows(2, pins, [gaul_one, carthage_two], generations, ["gaul", "carthage"], NEW)}
    assert rows["gaul"]["prompt"] is None and rows["gaul"]["played"] == "earlier prompt" and rows["gaul"]["bot_round"] == 1
    assert rows["gaul"]["prompt_bot"] is None
    assert rows["carthage"]["prompt"] == "boom then towers" and rows["carthage"]["played"] == "starter"
    assert rows["carthage"]["prompt_bot"] == {"status": "ready", "ready_at": "2026-12-18T14:26:01Z", "reason": None}
    one = {row["team"]: row for row in round_prompt_rows(1, pins[:1], [gaul_one], generations, ["gaul"], NEW)}
    assert one["gaul"]["played"] == "prompt" and one["gaul"]["bot_round"] == 1 and one["gaul"]["prompt_bot"] is None
