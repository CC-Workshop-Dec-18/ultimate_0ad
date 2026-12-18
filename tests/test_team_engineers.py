"""The team engineers' kit (tools/team_agents.py), the watcher's decisions (tools/team_watcher.py)
and the offline tester (tools/bot_writer/tester.py). No herdr, no model, no network."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import team_agents as ta  # noqa: E402
import team_watcher as tw  # noqa: E402

PROMPT = {"id": "P2", "team": "rome", "name": "Ada", "round": 3, "text": "Rush with cavalry."}


# ---- the session's lockdown ---------------------------------------------------------------------


def test_a_session_may_write_only_strategy_py_and_run_only_the_tester():
    permissions = ta.settings_json()["permissions"]
    writes = [rule for rule in permissions["allow"] if rule.startswith(("Edit(", "Write("))]
    assert writes == ["Edit(./strategy.py)", "Write(./strategy.py)"]
    bash_rules = [rule for rule in permissions["allow"] if rule.startswith("Bash(")]
    assert "Bash(python3 tester.py)" in bash_rules and "Bash(python tester.py strategy.py)" in bash_rules
    assert all(rule[len("Bash("):-1].split()[1] == "tester.py" and "*" not in rule for rule in bash_rules)  # the tester only
    assert {"WebFetch", "WebSearch", "Agent"} <= set(permissions["deny"]) and permissions["defaultMode"] == "dontAsk"
    assert ta.settings_json()["sandbox"]["network"]["allowedDomains"] == []
    args = ta.claude_args()
    assert args[args.index("--setting-sources") + 1] == "project" and "--strict-mcp-config" in args and "sonnet" in args


def test_a_session_has_a_private_home_and_no_display(tmp_path):
    folder = ta.team_folder("rome", tmp_path)
    env = ta.session_env(folder, "token", "/usr/bin")
    assert env["HOME"] == str(tmp_path / ".home" / "rome") and str(Path.home()) not in env["HOME"]
    assert env["DISPLAY"] == "" and env["WAYLAND_DISPLAY"] == "" and env["SDL_VIDEODRIVER"] == "dummy"
    assert "ARENA_ADMIN_KEY" not in env and not any(value.startswith("ccworkshop_") for value in env.values())
    assert "Rome" in ta.claude_md("rome") and "DONE" in ta.claude_md("rome")


@pytest.mark.parametrize("count", [1, 2, 3, 5, 8])
def test_the_grid_makes_one_pane_per_team(count):
    plan = ta.grid_splits(count)
    assert len(plan) == count - 1
    assert all(index < 1 + step for step, (index, _) in enumerate(plan))  # only split panes that exist


# ---- the watcher's decisions -------------------------------------------------------------------


def test_a_new_prompt_starts_or_waits_behind_the_running_one():
    assert tw.next_step({}, PROMPT) == tw.Step("start", PROMPT)
    busy = {"status": "writing", "prompt_id": "P1"}
    assert tw.next_step(busy, PROMPT) == tw.Step("queue", PROMPT)
    assert tw.next_step({**busy, "pending": PROMPT}, PROMPT) == tw.Step("progress")
    assert tw.next_step({"status": "ready", "done_prompt_id": "P1", "pending": PROMPT}, PROMPT).action == "start"
    assert tw.next_step({"status": "ready", "done_prompt_id": "P2"}, PROMPT) == tw.Step("none")
    newer = {**PROMPT, "id": "P3"}
    assert tw.next_step({**busy, "pending": PROMPT}, newer) == tw.Step("queue", newer)  # the newest one wins


def test_the_reply_and_the_cost_come_from_the_transcript():
    assert tw.reply_of(["Wrote it.\n**DONE 1a2b3c4d**"]) == ("DONE", "1a2b3c4d")
    assert tw.reply_of(["FAILED the tester times out at 150 ms"]) == ("FAILED", "the tester times out at 150 ms")
    assert tw.reply_of(["still working"]) is None
    rows = [
        {"type": "assistant", "timestamp": "2026-12-18T15:00:00Z", "message": {"id": "m0", "usage": {"input_tokens": 999}}},
        {"type": "assistant", "timestamp": "2026-12-18T15:01:00Z", "message": {"id": "m1", "usage": {
            "input_tokens": 1000, "output_tokens": 2000, "cache_read_input_tokens": 10000, "cache_creation_input_tokens": 3000,
            "cache_creation": {"ephemeral_1h_input_tokens": 1000}}}},
        {"type": "assistant", "timestamp": "2026-12-18T15:01:00Z", "message": {"id": "m1", "usage": {"input_tokens": 1000}}},  # same message again
    ]
    tokens = tw.usage_since(rows, "2026-12-18T15:00:30Z")
    assert tokens == {"input": 1000, "output": 2000, "cache_read": 10000, "cache_write_5m": 2000, "cache_write_1h": 1000}
    assert tw.cost_usd(tokens) == round((1000 * 2 + 2000 * 10 + 10000 * 0.1 + 2000 * 2.5 + 1000 * 4) / 1e6, 4)
    assert tw.context_tokens(rows) == 1000


def test_messages_carry_the_prompt_and_the_errors():
    message = tw.round_message(PROMPT, 2)
    assert "Round 3" in message and "Rush with cavalry." in message and "round 2's public reveal" in message
    assert "nothing" not in tw.fix_message(["tester: bad kind"]) and "- tester: bad kind" in tw.fix_message(["tester: bad kind"])
    assert tw.upload_name("Ada") == "Ada's prompt" and tw.upload_name("") == "engineer"
    assert tw.upload_name("A very long name for an upload x") == "engineer"


# ---- the tester -------------------------------------------------------------------------------


def run_tester(tmp_path: Path, source: str) -> subprocess.CompletedProcess:
    bot = tmp_path / "strategy.py"
    bot.write_text(source)
    return subprocess.run([sys.executable, str(ROOT / "tools" / "bot_writer" / "tester.py"), str(bot)], capture_output=True, text=True, timeout=120, cwd=ROOT)


def test_the_tester_passes_the_starter_and_names_a_bad_unit_kind(tmp_path):
    starter = run_tester(tmp_path, (ROOT / "factions" / "_template" / "strategy.py").read_text())
    assert starter.returncode == 0 and "PASS" in starter.stdout, starter.stdout + starter.stderr
    bad = run_tester(tmp_path, "import arena\n\ndef act(view):\n    cc = view.capital()\n"
                               "    return [arena.orders.train(cc.id, 'dragon', 1)] if cc else []\n")
    assert bad.returncode != 0 and "dragon" in bad.stdout


def test_each_round_costs_from_the_end_of_the_last_and_a_finished_session_is_compacted():
    assert tw.cost_window_start({"cost_since": "2026-12-18T15:10:00Z", "sent_iso": "2026-12-18T15:12:00Z"}) == "2026-12-18T15:10:00Z"
    assert tw.cost_window_start({"sent_iso": "2026-12-18T15:12:00Z"}) == "2026-12-18T15:12:00Z"  # the first round
    assert tw.should_compact(37_000) and not tw.should_compact(5_000)
    rows = [{"type": "assistant", "message": {"usage": {"input_tokens": 10, "cache_read_input_tokens": 90_000}}},
            {"type": "system", "subtype": "compact_boundary"}]
    assert tw.context_tokens(rows) == 0  # compacted: the next reply measures the summary


def test_a_finished_round_sends_compact_and_logs_it(monkeypatch, tmp_path):
    sent, notes = [], tmp_path / "notes.log"
    monkeypatch.setattr(tw, "NOTES_LOG", notes)
    monkeypatch.setattr(tw, "herdr", lambda *args, **kwargs: (sent.append(args), (0, {}))[1])
    state = {"round": 3}
    tw.compact("rome", state, 60_000)
    assert sent == [("agent", "prompt", "rome", "/compact")] and state["compacting_since"]
    assert "rome R3 /compact sent (context 60k)" in notes.read_text()
    monkeypatch.setattr(tw, "agent_status", lambda team: "working")
    monkeypatch.setattr(tw, "transcript_rows", lambda folder: [])
    assert tw.still_compacting("rome", state, tmp_path)  # the next prompt waits
    monkeypatch.setattr(tw, "agent_status", lambda team: "done")
    assert not tw.still_compacting("rome", state, tmp_path) and "/compact done" in notes.read_text()


def test_a_team_folder_from_before_the_rename_keeps_its_bot_as_strategy_py(tmp_path):
    folder = ta.team_folder("rome", tmp_path)
    folder.path.mkdir(parents=True)
    (folder.path / "general.py").write_text("# this round's bot\n")
    (folder.path / "previous_general.py").write_text("# last round's bot\n")
    (folder.path / "reference").mkdir()
    (folder.path / "reference" / "template_general.py").write_text("# old copy\n")
    ta.prepare(folder, "0")
    assert (folder.path / "strategy.py").read_text() == "# this round's bot\n"
    assert (folder.path / "previous_strategy.py").read_text() == "# last round's bot\n"
    assert not (folder.path / "general.py").exists() and not (folder.path / "reference" / "template_general.py").exists()
    assert (folder.path / "reference" / "template_strategy.py").is_file()
    assert "strategy.py" in (folder.path / ".claude" / "skills" / "arena-bot-writer" / "SKILL.md").read_text()


def test_the_tester_still_finds_an_old_general_py(tmp_path):
    kit = tmp_path / "kit"
    shutil.copytree(ROOT / "tools" / "bot_writer" / "states", kit / "states")
    shutil.copytree(ROOT / "arena", kit / "arena", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copyfile(ROOT / "tools" / "bot_writer" / "tester.py", kit / "tester.py")
    shutil.copyfile(ROOT / "factions" / "_template" / "strategy.py", kit / "general.py")
    done = subprocess.run([sys.executable, "-I", "tester.py"], cwd=kit, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0 and "PASS" in done.stdout, done.stdout + done.stderr


def test_a_team_folder_has_the_game_data_read_only_and_its_tester_passes(tmp_path):
    folder = ta.team_folder("gaul", tmp_path)
    ta.prepare(folder, "0")
    for name in ("game_stats.json", "catalog.json", "costs.py"):
        path = folder.path / "arena" / name
        assert path.is_file() and not path.stat().st_mode & 0o222, name
    claude_md = (folder.path / "CLAUDE.md").read_text()
    skill = (folder.path / ".claude" / "skills" / "arena-bot-writer" / "SKILL.md").read_text()
    for text in (claude_md, skill):
        assert "arena/game_stats.json" in text and "arena.soldier_kind(view.me.civ)" in text
    assert "## Game data" in (folder.path / "reference" / "api.md").read_text()
    done = subprocess.run([sys.executable, "-I", "tester.py"], cwd=folder.path, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0 and "PASS" in done.stdout, done.stdout + done.stderr


def test_the_tester_reports_missing_game_data(tmp_path):
    kit = tmp_path / "kit"
    shutil.copytree(ROOT / "tools" / "bot_writer" / "states", kit / "states")
    shutil.copytree(ROOT / "arena", kit / "arena", ignore=shutil.ignore_patterns("__pycache__", "game_stats.json"))
    shutil.copyfile(ROOT / "tools" / "bot_writer" / "tester.py", kit / "tester.py")
    shutil.copyfile(ROOT / "factions" / "_template" / "strategy.py", kit / "strategy.py")
    done = subprocess.run([sys.executable, "-I", "tester.py"], cwd=kit, capture_output=True, text=True, timeout=120)
    assert done.returncode == 1 and "game data:" in done.stdout, done.stdout + done.stderr
