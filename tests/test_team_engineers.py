"""The team engineers' kit (tools/team_agents.py), the watcher's decisions (tools/team_watcher.py)
and the offline tester (tools/bot_writer/tester.py). No herdr, no model, no network."""

from __future__ import annotations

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


def test_a_session_may_write_only_general_py_and_run_only_the_tester():
    permissions = ta.settings_json()["permissions"]
    writes = [rule for rule in permissions["allow"] if rule.startswith(("Edit(", "Write("))]
    assert writes == ["Edit(./general.py)", "Write(./general.py)"]
    assert [rule for rule in permissions["allow"] if rule.startswith("Bash(")] == ["Bash(python3 tester.py)", "Bash(python3 tester.py general.py)"]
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
    bot = tmp_path / "general.py"
    bot.write_text(source)
    return subprocess.run([sys.executable, str(ROOT / "tools" / "bot_writer" / "tester.py"), str(bot)], capture_output=True, text=True, timeout=120, cwd=ROOT)


def test_the_tester_passes_the_starter_and_names_a_bad_unit_kind(tmp_path):
    starter = run_tester(tmp_path, (ROOT / "factions" / "_template" / "general.py").read_text())
    assert starter.returncode == 0 and "PASS" in starter.stdout, starter.stdout + starter.stderr
    bad = run_tester(tmp_path, "import arena\n\ndef act(view):\n    cc = view.capital()\n"
                               "    return [arena.orders.train(cc.id, 'dragon', 1)] if cc else []\n")
    assert bad.returncode != 0 and "dragon" in bad.stdout
