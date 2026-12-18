"""Team agents on the Agent SDK (tools/team_build.py) and the watcher's SDK runner (tools/team_watcher.py):
the options of a build, the result of a run, newest-wins cancellation, timeouts. No model, no network."""

from __future__ import annotations

import asyncio
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import team_agents as ta  # noqa: E402
import team_build as tb  # noqa: E402
import team_watcher as tw  # noqa: E402

PARENT_ENV = {"PATH": "/opt/x/bin:/usr/bin", "ARENA_ADMIN_KEY": "secret-admin", "DISPLAY": ":0", "HOME": "/home/me", "LANG": "C.UTF-8"}


def prompt(prompt_id: str, round_no: int = 2, text: str = "Boom, then rush.") -> dict:
    return {"id": prompt_id, "team": "rome", "name": "Ada", "round": round_no, "text": text}


# ---- options -------------------------------------------------------------------------------


def test_options_run_in_the_team_folder_with_only_the_writer_tools(tmp_path: Path) -> None:
    folder = ta.team_folder("rome", tmp_path)
    options = tb.options_kwargs(folder, "tok", PARENT_ENV)
    assert options["cwd"] == str(folder.path)
    assert options["setting_sources"] == ["project"]
    assert options["permission_mode"] == "dontAsk"  # never asks: anything not allowed is denied
    assert set(options["tools"]) == {"Read", "Glob", "Grep", "Edit", "Write", "Bash", "Skill"}
    assert {"WebFetch", "WebSearch", "Agent", "Task"} <= set(options["disallowed_tools"])
    allowed = options["allowed_tools"]
    assert "Write(./strategy.py)" in allowed and "Edit(./strategy.py)" in allowed
    assert [rule for rule in allowed if rule.startswith(("Write", "Edit"))] == ["Edit(./strategy.py)", "Write(./strategy.py)"]
    bash_rules = [rule for rule in allowed if rule.startswith("Bash")]
    assert bash_rules == [f"Bash({python} tester.py{argument})" for python in ("python3", "python") for argument in ("", " strategy.py", " ./strategy.py")]
    assert not any("*" in rule or ":" in rule for rule in bash_rules)  # no wildcard: only the tester, on strategy.py
    assert options["skills"] == ["arena-bot-writer"]
    assert options["mcp_servers"] == {} and options["strict_mcp_config"] is True
    assert options["verbatim_prompts"] is True
    assert options["max_turns"] == tb.MAX_TURNS and options["model"] == "sonnet"


def test_the_bash_sandbox_has_no_network_and_needs_allow_rules(tmp_path: Path) -> None:
    sandbox = tb.options_kwargs(ta.team_folder("rome", tmp_path), "tok", PARENT_ENV)["sandbox"]
    assert sandbox["enabled"] and sandbox["failIfUnavailable"]
    assert sandbox["network"]["allowedDomains"] == []
    assert sandbox["autoAllowBashIfSandboxed"] is False and sandbox["allowUnsandboxedCommands"] is False
    assert ta.settings_json()["sandbox"]["autoAllowBashIfSandboxed"] is False  # the herdr sessions too


def test_env_is_private_and_never_carries_the_admin_key(tmp_path: Path) -> None:
    folder = ta.team_folder("rome", tmp_path)
    env = tb.options_kwargs(folder, "tok-123", PARENT_ENV)["env"]
    assert env["ARENA_ADMIN_KEY"] == ""  # the SDK merges over the parent: blanked, not just left out
    assert env["DISPLAY"] == "" and env["WAYLAND_DISPLAY"] == ""
    assert env["HOME"] == str(folder.home)
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == "tok-123"
    assert env["LANG"] == "C.UTF-8" and env["PATH"].startswith("/opt/x/bin:/usr/bin")
    assert all(value == "" for key, value in env.items() if key in PARENT_ENV and key not in tb.KEPT_ENV and key != "HOME")


@pytest.mark.skipif(importlib.util.find_spec("claude_agent_sdk") is None, reason="claude-agent-sdk not installed (pip install -e '.[agents]')")
def test_the_sdk_takes_these_options(tmp_path: Path) -> None:
    from claude_agent_sdk import ClaudeAgentOptions

    options = ClaudeAgentOptions(**tb.options_kwargs(ta.team_folder("rome", tmp_path), "tok", PARENT_ENV))
    assert options.permission_mode == "dontAsk" and options.cwd == str(tmp_path / "rome")


# ---- the result of a run ---------------------------------------------------------------------


def judge(**overrides):
    base = dict(reply=None, timed_out=False, error=None, result=None, source=b"x = 1\n", elapsed_s=12.34, transcript=Path("/t.jsonl"), summary="")
    return tb.result_of(**{**base, **overrides})


def test_reply_parsing() -> None:
    assert tb.reply_of(["Wrote it.\n**DONE 1a2b3c4d**"]) == ("DONE", "1a2b3c4d")
    assert tb.reply_of(["FAILED the tester times out"]) == ("FAILED", "the tester times out")
    assert tb.reply_of(["still working"]) is None
    assert tw.reply_of is tb.reply_of  # one parser for both runners


def test_result_of_a_run() -> None:
    sdk = {"subtype": "success", "is_error": False, "total_cost_usd": 0.17523, "num_turns": 16, "session_id": "s1",
           "usage": {"input_tokens": 18, "output_tokens": 2869, "cache_read_input_tokens": 155613, "cache_creation_input_tokens": 32717}}
    done = judge(reply=("DONE", "0652b94e"), result=sdk)
    assert (done.status, done.cost_usd, done.turns, done.session_id) == ("ok", 0.1752, 16, "s1")
    assert done.tokens == {"input": 18, "output": 2869, "cache_read": 155613, "cache_write": 32717}
    assert done.sha8 == tb.sha8_of(b"x = 1\n") and done.duration_s == 12.3
    assert judge(reply=("FAILED", "no barracks kind"), result=sdk).reason == "no barracks kind"
    assert judge(result={**sdk, "subtype": "error_max_turns", "is_error": True}).status == "failed"
    assert "without DONE or FAILED" in judge(result=sdk).reason
    assert judge(error="CLIConnectionError: no token").status == "failed"


def test_timeout_is_its_own_status() -> None:
    late = judge(timed_out=True, timeout_s=150, reply=("DONE", "abc"))
    assert late.status == "timeout" and late.reason == "no answer within 150 s"


# ---- the watcher's SDK runner ------------------------------------------------------------------


def test_sdk_plan_newest_wins_and_resumes_a_stopped_build() -> None:
    assert tw.sdk_plan({}, prompt("P1"), is_running=False) == "start"
    busy = {"status": "writing", "prompt_id": "P1", "prompt": prompt("P1")}
    assert tw.sdk_plan(busy, prompt("P2"), is_running=True) == "start"  # cancels P1's build
    assert tw.sdk_plan(busy, prompt("P1"), is_running=True) == "none"
    assert tw.sdk_plan(busy, prompt("P1"), is_running=False) == "resume"  # the last pass stopped it
    assert tw.sdk_plan({"status": "ready", "prompt_id": "P1", "done_prompt_id": "P1"}, prompt("P1"), is_running=False) == "none"
    assert tw.sdk_plan({"built": ["P1"]}, prompt("P1"), is_running=False) == "none"
    assert tw.resume_prompt(busy, None) == prompt("P1")


def test_heartbeat_agent_and_health_schedule() -> None:
    assert tw.sdk_agent_status({"ok": True}, is_running=True) == "working"
    assert tw.sdk_agent_status({"ok": True}, is_running=False) == "idle"
    assert tw.sdk_agent_status({"ok": False}, is_running=False) == "missing"
    assert tw.sdk_agent_status(None, is_running=False) == "missing"
    assert tw.is_health_due(None, 1000) and tw.is_health_due({"ok": True, "time": 0}, 400) and not tw.is_health_due({"ok": True, "time": 200}, 400)
    assert tw.is_health_due({"ok": False, "time": 300}, 400) and not tw.is_health_due({"ok": False, "time": 350}, 400)  # down: retried each minute


def test_build_log_path_and_unchanged_bot() -> None:
    assert tw.build_log(Path("/d"), "T1", 3, "rome") == Path("/d/builds/T1/3/rome.jsonl")
    timeout = tb.BuildResult("timeout", "a", "no answer within 150 s", 0.1)
    assert "did not change strategy.py" in tw.unchanged_problem(timeout, b"old", b"old")
    assert tw.unchanged_problem(timeout, b"new", b"old") is None
    assert tw.unchanged_problem(tb.BuildResult("ok", "a", "", 0.1), b"old", b"old") is None  # "keep our bot" is a real answer
    assert "first attempt ended with" in tw.fix_message(["tester: x"], "DONE abc", prompt("P1")).lower()


class FakeSite:
    def __init__(self) -> None:
        self.reports: list[tuple[str, str, dict]] = []
        self.uploads: list[tuple[str, bytes]] = []

    def report(self, team, state, status, **extra):
        self.reports.append((str(state.get("prompt_id")), status, extra))

    def upload(self, team, name, source):
        self.uploads.append((team, source))
        return 200, {"status": "accepted", "id": f"U{len(self.uploads)}", "hash": "f" * 64}

    def call(self, *args, **kwargs):
        return 404, b""

    def json(self, *args, **kwargs):
        return 404, None


@pytest.fixture()
def watcher(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    folder = ta.team_folder("rome", tmp_path)
    folder.path.mkdir(parents=True)
    (folder.path / "previous_strategy.py").write_text("old = 1\n")
    monkeypatch.setattr(tw, "STATE_FILE", tmp_path / "state.json")
    monkeypatch.setattr(tw, "NOTES_LOG", tmp_path / "notes.log")
    monkeypatch.setattr(tw, "round_inputs", lambda *args: ([], []))
    site = FakeSite()
    return tw.SdkWatcher(site, {"teams": {}}, tmp_path, "tok", data_dir=tmp_path / "data"), site, folder


def fake_build(script):
    """A stand-in for team_build.build: each call takes (seconds, writes, status) from the script."""
    calls = []

    async def build(team, message, folder, **kwargs):
        seconds, writes, status = script[len(calls)]
        calls.append(message)
        if kwargs.get("on_start"):
            kwargs["on_start"]()
        await asyncio.sleep(seconds)
        if writes is not None:
            (folder.path / "strategy.py").write_text(writes)
        return tb.BuildResult(status, "s", "no answer within 150 s" if status == "timeout" else "", 0.25, {"output": 10}, seconds)

    return build, calls


def test_a_newer_prompt_cancels_the_running_build(watcher, monkeypatch) -> None:
    sdk, site, folder = watcher
    build, calls = fake_build([(30, "first = 1\n", "ok"), (0.01, "second = 1\n", "ok")])
    monkeypatch.setattr(tb, "build", build)
    monkeypatch.setattr(tw, "check_bot", lambda folder, source: [])

    async def go():
        await sdk.launch("rome", prompt("P1"), why="a newer prompt")
        await asyncio.sleep(0.05)
        await sdk.launch("rome", prompt("P2", text="Turtle."), why="a newer prompt")
        await sdk.tasks["rome"]

    asyncio.run(go())
    assert len(calls) == 2 and "Turtle." in calls[1]
    assert site.uploads == [("rome", b"second = 1\n")]  # only the newest prompt's bot
    assert ("P1", "failed") in [(p, s) for p, s, _ in site.reports]
    state = sdk.state["teams"]["rome"]
    assert state["status"] == "ready" and state["done_prompt_id"] == "P2" and "P1" in state["built"]
    assert state["delivered_iso"] and state["picked_iso"]
    assert sdk.state["health"]["ok"]  # a build that answered says the agent is online


def test_timeouts_go_to_one_fix_attempt_then_keep_the_last_good_bot(watcher, monkeypatch) -> None:
    sdk, site, folder = watcher
    build, calls = fake_build([(0.01, None, "timeout"), (0.01, None, "timeout")])
    monkeypatch.setattr(tb, "build", build)
    monkeypatch.setattr(tw, "check_bot", lambda folder, source: [])

    async def go():
        await sdk.launch("rome", prompt("P1"), why="a newer prompt")
        await sdk.tasks["rome"]

    asyncio.run(go())
    assert len(calls) == 2 and "did not change strategy.py" in calls[1]  # the fix attempt says why
    assert site.uploads == []  # the last good bot stays
    state = sdk.state["teams"]["rome"]
    assert state["status"] == "failed" and state["reason"].startswith("timed out; ")
    assert state["usd"] == 0.5 and state["tokens"] == {"output": 20}
    final = site.reports[-1]
    assert final[1] == "failed" and final[2]["runner"] == "sdk" and final[2]["finished_at"]


def test_a_failing_check_gets_one_fix_attempt(watcher, monkeypatch) -> None:
    sdk, site, folder = watcher
    build, calls = fake_build([(0.01, "bad = 1\n", "ok"), (0.01, "good = 1\n", "ok")])
    monkeypatch.setattr(tb, "build", build)
    monkeypatch.setattr(tw, "check_bot", lambda folder, source: ["tester: act() raised"] if source == b"bad = 1\n" else [])

    async def go():
        await sdk.launch("rome", prompt("P1"), why="a newer prompt")
        await sdk.tasks["rome"]

    asyncio.run(go())
    assert "- tester: act() raised" in calls[1]
    assert site.uploads == [("rome", b"good = 1\n")]
    assert sdk.state["teams"]["rome"]["attempt"] == 2 and sdk.state["teams"]["rome"]["status"] == "ready"


def test_each_round_starts_from_the_live_bot(watcher, monkeypatch) -> None:
    sdk, site, folder = watcher
    (folder.path / "strategy.py").write_text("broken from last time\n")
    seen = []

    async def build(team, message, folder, **kwargs):
        seen.append((folder.path / "strategy.py").read_text())
        return tb.BuildResult("ok", "s", "", 0.0)

    monkeypatch.setattr(tb, "build", build)
    monkeypatch.setattr(tw, "check_bot", lambda folder, source: [])
    asyncio.run(sdk.run_team("rome", prompt("P1")))
    assert seen == ["old = 1\n"]


def test_no_token_fails_with_the_reason(watcher, monkeypatch) -> None:
    sdk, site, folder = watcher
    sdk.token = ""
    asyncio.run(sdk.run_team("rome", prompt("P1")))
    assert "no team agent token" in sdk.state["teams"]["rome"]["reason"]


def test_every_message_states_the_exact_tester_command() -> None:
    first, fix = tw.round_message(prompt("P1"), 0), tw.fix_message(["tester: x"], "", prompt("P1"))
    for message in (first, fix):
        assert "exactly `python3 tester.py`" in message and "Write/Edit" in message
    assert "exactly `python3 tester.py`" in (ROOT / "tools" / "bot_writer" / "skill" / "SKILL.md").read_text()
