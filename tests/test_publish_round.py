"""tools/publish_round.py: pins to a file plan and a commit message; one local end-to-end run (no network)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import publish_round as pr  # noqa: E402

from web import round_publish  # noqa: E402

SHA = "29b342d078c4872a3ed911653009fbfee9c4901f433583a26baaf5b58db47ef1"


def pin(team: str, source: str = "bot", path: str = "/vault/x/bot", upload_id: str | None = "U1", sha: str = SHA) -> pr.Pin:
    return pr.Pin(team, sha if source == "bot" else "", path if source == "bot" else "", source, upload_id)


# ---- pure ---------------------------------------------------------------------------------


def test_pins_from_json_reads_the_round_directors_file():
    raw = {"round": 1, "pins": [{"team": "rome", "sha": SHA, "path": "/p/bot", "source": "bot", "upload_id": "U1"},
                                {"team": "gaul", "sha": "", "path": "", "source": "starter", "upload_id": None}]}
    assert pr.pins_from_json(raw) == (pr.Pin("rome", SHA, "/p/bot", "bot", "U1"), pr.Pin("gaul", "", "", "starter", None))


def test_file_plan_replaces_each_uploading_teams_folder():
    folders, copies = pr.file_plan(
        [pin("rome", path="/v/rome/bot"), pin("athens", path="/v/athens/bot")],
        {"rome": ["strategy.py"], "athens": ["strategy.py", "helpers/plan.py"]},
    )
    assert folders == ("factions/rome", "factions/athens")
    assert copies == (
        pr.FileCopy(Path("/v/rome/bot/strategy.py"), "factions/rome/strategy.py"),
        pr.FileCopy(Path("/v/athens/bot/helpers/plan.py"), "factions/athens/helpers/plan.py"),
        pr.FileCopy(Path("/v/athens/bot/strategy.py"), "factions/athens/strategy.py"),
    )


def test_a_single_file_pin_becomes_strategy_py():
    _, copies = pr.file_plan([pin("rome", path="/v/rome/upload.py")], {"rome": ["strategy.py"]})
    assert copies == (pr.FileCopy(Path("/v/rome/upload.py"), "factions/rome/strategy.py"),)


def test_starter_and_idle_teams_change_nothing():
    assert pr.file_plan([pin("rome", "starter"), pin("gaul", "idle")], {"rome": ["strategy.py"]}) == ((), ())


@pytest.mark.parametrize("team", ["../etc", "_template", "Rome", "", "a/b"])
def test_odd_slugs_are_never_written(team):
    assert pr.file_plan([pin(team)], {team: ["strategy.py"]}) == ((), ())


def test_unsafe_or_cache_paths_are_dropped():
    _, copies = pr.file_plan([pin("rome")], {"rome": ["strategy.py", "../escape.py", "/abs.py", "__pycache__/x.pyc"]})
    assert [copy.target for copy in copies] == ["factions/rome/strategy.py"]


def test_commit_message_names_round_match_sha8_and_uploader():
    message = pr.commit_message(2, "R2-M1", "T1", [pin("rome", upload_id="U1"), pin("athens", upload_id="U2"), pin("gaul", "starter")], {"U1": "Ada"})
    subject, _, body = message.partition("\n\n")
    assert subject == f"Round 2 (match R2-M1): rome {SHA[:8]} by Ada, athens {SHA[:8]}, gaul starter"
    assert f"rome: upload U1 sha256 {SHA}" in body and "gaul: starter (no upload)" in body


@pytest.mark.parametrize("row, name", [
    ({"id": "U1", "uploader": "Ada"}, "Ada"),
    ({"id": "U1", "uploaded_by": {"name": "Ben"}}, "Ben"),
    ({"id": "U1", "person": "  Cy "}, "Cy"),
    ({"id": "U1"}, None),
    ({"id": "U1", "name": ""}, None),
])
def test_uploader_comes_from_the_manifest_row(row, name):
    assert pr.uploader_of(row) == name
    assert pr.uploaders_by_upload_id([row]) == ({"U1": name} if name else {})


def test_rounds_to_publish_only_revealed_and_untagged():
    assert pr.rounds_to_publish(revealed_through=3, rounds_with_pins=[1, 2, 3, 4], tagged=[1], only_round=None) == (2, 3)
    assert pr.rounds_to_publish(3, [1, 2, 3, 4], [], only_round=4) == ()  # match 4 still running: its source is secret
    assert pr.rounds_to_publish(3, [1, 2, 3], [1, 2, 3], only_round=2) == (2,)  # backfill asks for it explicitly
    assert pr.rounds_to_publish(0, [1], [], None) == ()


def test_names():
    assert pr.tag_name("T20261218-090000", 3) == "T20261218-090000-round-3"
    assert pr.branch_name("T20261218-090000", 3) == "tournament/T20261218-090000/round-3"
    assert pr.start_point(1, [], "origin/main", "T1") == "origin/main"
    assert pr.start_point(3, [1, 2, 4], "origin/main", "T1") == "tournament/T1/round-2"


def test_prompt_md_only_for_a_generated_upload():
    prompts = pr.prompts_by_upload_id(
        [{"id": "P1", "team": "rome", "name": "Ada", "time": "2026-12-18T10:00:00Z", "round": 2, "text": "Rush with cavalry."}],
        [{"prompt_id": "P1", "status": "writing"}, {"prompt_id": "P1", "status": "ready", "upload_id": "U2"}],
    )
    pins = (pr.Pin("rome", "2" * 64, "/x", "bot", "U2"), pr.Pin("gaul", "3" * 64, "/y", "bot", "U9"))
    writes = pr.prompt_writes(pins, ["factions/rome", "factions/gaul"], prompts, 2)
    assert [w.target for w in writes] == ["factions/rome/PROMPT.md"]
    assert "Rush with cavalry." in writes[0].text and "from Ada" in writes[0].text
    assert pr.is_valid_tournament_id("T20261218-090000") and not pr.is_valid_tournament_id("../x") and not pr.is_valid_tournament_id("")


# ---- end to end on local repos (a bare "origin" in tmp_path) -------------------------------


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def make_league(tmp_path: Path, revealed_through: int) -> Path:
    league = tmp_path / "league"
    for round_no, text in ((1, "# round one\n"), (2, "# round two\n")):
        bot = league / "submissions" / "rome" / f"U{round_no}" / "bot"
        bot.mkdir(parents=True)
        (bot / "strategy.py").write_text(text)
        pins = {"round": round_no, "pins": [{"team": "rome", "sha": f"{round_no}" * 64, "path": str(bot), "source": "bot", "upload_id": f"U{round_no}"},
                                            {"team": "gaul", "sha": "", "path": "", "source": "starter", "upload_id": None}]}
        (league / "rounds" / str(round_no)).mkdir(parents=True)
        (league / "rounds" / str(round_no) / "pins.json").write_text(json.dumps(pins))
    (league / "submissions" / "manifest.jsonl").write_text(json.dumps({"id": "U1", "team": "rome", "uploader": "Ada"}) + "\n")
    (league / "prompts").mkdir()
    (league / "prompts" / "manifest.jsonl").write_text(json.dumps({"id": "P2", "team": "rome", "name": "Bo", "time": "t", "round": 2, "text": "Turtle."}) + "\n")
    (league / "prompts" / "generations.jsonl").write_text(json.dumps({"prompt_id": "P2", "team": "rome", "round": 2, "status": "ready", "upload_id": "U2"}) + "\n")
    (league / "tournament.json").write_text(json.dumps({"id": "T1", "stage": "review", "round": 2, "revealed_through": revealed_through}))
    return league


@pytest.fixture
def repos(tmp_path: Path) -> tuple[Path, Path]:
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    server = tmp_path / "server"
    git(tmp_path, "clone", "-q", str(origin), str(server))
    git(server, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "base")
    git(server, "push", "-q", "origin", "main")
    return origin, server


def test_publishes_each_revealed_round_once_in_its_own_worktree(tmp_path, repos, capsys):
    origin, server = repos
    league = make_league(tmp_path, revealed_through=1)
    args = ["--league-dir", str(league), "--db", str(tmp_path / "none.db"), "--repo", str(server),
            "--worktree-root", str(tmp_path / "wt"), "--push"]
    assert pr.main(args) == 0
    worktree = tmp_path / "wt" / "T1"
    assert (worktree / "factions" / "rome" / "strategy.py").read_text() == "# round one\n"
    assert git(origin, "log", "-1", "--format=%s", "tournament/T1/round-1") == f"Round 1 (match R1-M?): rome {'1' * 8} by Ada, gaul starter"
    assert not (worktree / "factions" / "rome" / "PROMPT.md").exists()
    assert git(origin, "tag", "--list") == "T1-round-1"
    assert git(server, "status", "--porcelain") == "" and git(server, "branch", "--show-current") == "main"
    assert git(origin, "log", "-1", "--format=%s", "main") == "base"

    tournament = json.loads((league / "tournament.json").read_text())
    (league / "tournament.json").write_text(json.dumps({**tournament, "revealed_through": 2}))
    assert pr.main(args) == 0  # round 1 is not redone; round 2 is added
    assert (worktree / "factions" / "rome" / "strategy.py").read_text() == "# round two\n"
    assert "Turtle." in (worktree / "factions" / "rome" / "PROMPT.md").read_text()
    assert sorted(git(origin, "tag", "--list").split()) == ["T1-round-1", "T1-round-2"]
    assert git(origin, "rev-list", "--count", "tournament/T1/round-1") == "2"
    assert git(origin, "rev-list", "--count", "tournament/T1/round-2") == "3"  # round 2 grows from round 1
    assert git(origin, "merge-base", "tournament/T1/round-1", "tournament/T1/round-2") == git(origin, "rev-parse", "tournament/T1/round-1")
    assert "Bo's prompt" in git(origin, "log", "-1", "--format=%s", "tournament/T1/round-2")
    assert "refs/heads/tournament/T1\n" not in git(origin, "for-each-ref", "--format=%(refname)") + "\n"  # no bare tournament/<id> branch


def test_dry_run_changes_nothing(tmp_path, repos, capsys):
    _, server = repos
    league = make_league(tmp_path, revealed_through=2)
    assert pr.main(["--league-dir", str(league), "--db", str(tmp_path / "none.db"), "--repo", str(server),
                    "--worktree-root", str(tmp_path / "wt"), "--dry-run", "--push"]) == 0
    out = capsys.readouterr().out
    assert "Round 1 (match R1-M?): rome 11111111 by Ada" in out and "Round 2 (match R2-M?)" in out
    assert not (tmp_path / "wt").exists() and git(server, "tag", "--list") == ""


def test_an_unrevealed_round_is_refused(tmp_path, repos):
    _, server = repos
    league = make_league(tmp_path, revealed_through=1)
    assert pr.main(["--league-dir", str(league), "--repo", str(server), "--round", "2", "--dry-run"]) == 1


# ---- the web hook ----------------------------------------------------------------------------


def test_hook_is_off_without_a_command(monkeypatch, tmp_path):
    monkeypatch.delenv("ARENA_ROUND_PUBLISH_CMD", raising=False)
    assert round_publish.launch("T1", 1, tmp_path / "log") is None


def test_hook_runs_in_the_background_with_the_round(tmp_path):
    out = tmp_path / "seen"
    argv = [sys.executable, "-c", f"import os; open({str(out)!r}, 'w').write(os.environ['ARENA_TOURNAMENT_ID'] + ' ' + os.environ['ARENA_ROUND'])"]
    waiter = round_publish.launch("T1", 3, tmp_path / "round-publish.log", argv)
    waiter.join(10)
    assert out.read_text() == "T1 3"


def test_hook_failure_is_logged_not_raised(tmp_path, caplog):
    waiter = round_publish.launch("T1", 3, tmp_path / "round-publish.log", [sys.executable, "-c", "import sys; print('boom'); sys.exit(4)"])
    waiter.join(10)
    assert "failed (exit 4" in caplog.text and "boom" in (tmp_path / "round-publish.log").read_text()
    assert round_publish.launch("T1", 3, tmp_path / "log", ["/no/such/command"]) is None


def test_an_old_general_py_upload_lands_as_strategy_py():
    _, copies = pr.file_plan([pin("rome", path="/v/rome/bot")], {"rome": ["general.py", "notes.md"]})
    assert copies == (
        pr.FileCopy(Path("/v/rome/bot/general.py"), "factions/rome/strategy.py"),
        pr.FileCopy(Path("/v/rome/bot/notes.md"), "factions/rome/notes.md"),
    )


def test_a_general_py_beside_a_strategy_py_keeps_its_name():
    _, copies = pr.file_plan([pin("rome", path="/v/rome/bot")], {"rome": ["general.py", "strategy.py"]})
    assert [copy.target for copy in copies] == ["factions/rome/general.py", "factions/rome/strategy.py"]
