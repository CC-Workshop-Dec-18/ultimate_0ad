"""One headless Claude Agent SDK run per team prompt: the team's engineer, with a real result.

    build(team, message, folder, token=...) -> BuildResult    # async; the team watcher calls it

Each build is a fresh `query()` (claude-agent-sdk, pinned in pyproject's `agents` extra) in the
team's folder (~/.cache/arena-teams/<slug>, made by tools/team_agents.py prepare): the folder's
.claude/settings.json, CLAUDE.md and the arena-bot-writer skill load (setting_sources=["project"]).
Tools: Read/Glob/Grep in the folder, Edit/Write on strategy.py only, Bash only for
`python3 tester.py`, in Claude Code's Bash sandbox with no network; permission mode dontAsk, so
anything else is denied, never asked. No web, no agents, no MCP. The run gets a private HOME, the
team agent token and no display; every other variable of the watcher's environment is blanked (the
admin key never reaches it). A hard wall timeout (150 s) and a turn cap bound every build.

The result says ok | failed | timeout, the sha8 of strategy.py, why, and the cost and tokens from
the SDK's ResultMessage (not transcript scraping). Every message of the run is logged as one JSONL
file per team and round (transcript_path). The watcher (tools/team_watcher.py) does the rest: its
own upload check and tester in bubblewrap, the upload, one fix attempt, keeping the last good bot.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import hashlib
import json
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable, Mapping

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import team_agents  # noqa: E402

BUILD_TIMEOUT_S = float(os.environ.get("ARENA_BUILD_TIMEOUT_S") or 150)
MAX_TURNS = int(os.environ.get("ARENA_BUILD_MAX_TURNS") or 40)
MODEL = os.environ.get("ARENA_BUILD_MODEL") or "sonnet"
SKILL = "arena-bot-writer"
TOOLS = ("Read", "Glob", "Grep", "Edit", "Write", "Bash", "Skill")
DENIED_TOOLS = ("WebFetch", "WebSearch", "Agent", "Task", "NotebookEdit")
KEPT_ENV = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "TERM")  # from the watcher; the rest is blanked
HEALTH_TIMEOUT_S = 60.0


# ---- pure ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class BuildResult:
    status: str  # "ok" (replied DONE), "failed" (FAILED, no reply, an error) or "timeout"
    sha8: str  # of strategy.py after the run
    reason: str
    cost_usd: float
    tokens: Mapping[str, int] = field(default_factory=dict)
    duration_s: float = 0.0
    transcript_path: str = ""
    turns: int = 0
    session_id: str = ""
    summary: str = ""  # the run's last words, for the fix attempt


def reply_of(texts: Iterable[str]) -> tuple[str, str] | None:
    """("DONE", sha8) or ("FAILED", reason) from the replies, newest first."""
    for text in texts:
        for line in reversed([line.strip(" *`") for line in text.splitlines() if line.strip()]):
            word, _, rest = line.partition(" ")
            if word in ("DONE", "FAILED"):
                return word, rest.strip()
    return None


def sha8_of(source: bytes) -> str:
    return hashlib.sha256(source).hexdigest()[:8]


def tokens_of(usage: Mapping[str, Any] | None) -> dict[str, int]:
    """The ResultMessage's usage in the site's token names."""
    usage = usage or {}
    return {"input": int(usage.get("input_tokens") or 0), "output": int(usage.get("output_tokens") or 0),
            "cache_read": int(usage.get("cache_read_input_tokens") or 0),
            "cache_write": int(usage.get("cache_creation_input_tokens") or 0)}


def build_env(folder: team_agents.TeamFolder, token: str, parent: Mapping[str, str]) -> dict[str, str]:
    """The run's environment. The SDK merges this over the watcher's own, so every inherited variable
    not kept is set empty: no admin key, no display, nothing of the machine's session."""
    path = os.pathsep.join(p for p in dict.fromkeys([*(parent.get("PATH") or "").split(os.pathsep), "/usr/local/bin", "/usr/bin", "/bin"]) if p)
    blanked = {key: "" for key in parent if key not in KEPT_ENV}
    kept = {key: parent[key] for key in KEPT_ENV if key in parent}
    return {**blanked, **kept, **team_agents.session_env(folder, token, path)}


def sandbox_settings() -> dict[str, Any]:
    """Claude Code's Bash sandbox: on or the run fails, no network, nothing outside it, and a sandboxed
    command still needs an allow rule (only `python3 tester.py` has one)."""
    return {"enabled": True, "failIfUnavailable": True, "autoAllowBashIfSandboxed": False,
            "allowUnsandboxedCommands": False, "network": {"allowedDomains": []}}


def options_kwargs(folder: team_agents.TeamFolder, token: str, parent_env: Mapping[str, str], *,
                   model: str = MODEL, max_turns: int = MAX_TURNS, stderr: Callable[[str], None] | None = None) -> dict[str, Any]:
    """ClaudeAgentOptions for one build, as keyword arguments (a plain dict, so it is testable without the SDK)."""
    return {
        "cwd": str(folder.path),
        "setting_sources": ["project"],
        "tools": list(TOOLS),
        "allowed_tools": list(team_agents.settings_json()["permissions"]["allow"]),
        "disallowed_tools": list(DENIED_TOOLS),
        "skills": [SKILL],
        "permission_mode": "dontAsk",
        "system_prompt": {"type": "preset", "preset": "claude_code"},
        "mcp_servers": {},
        "strict_mcp_config": True,
        "sandbox": sandbox_settings(),
        "env": build_env(folder, token, parent_env),
        "model": model,
        "max_turns": max_turns,
        "verbatim_prompts": True,  # a team's prompt text is the public's: no @file expansion, no /commands
        "stderr": stderr,
    }


def result_of(*, reply: tuple[str, str] | None, timed_out: bool, error: str | None, result: Mapping[str, Any] | None,
              source: bytes, elapsed_s: float, transcript: Path, summary: str, timeout_s: float = BUILD_TIMEOUT_S) -> BuildResult:
    """Judge one run from what it said and what the SDK reported. Pure."""
    result = result or {}
    if timed_out:
        status, reason = "timeout", f"no answer within {timeout_s:.0f} s"
    elif error:
        status, reason = "failed", error
    elif reply and reply[0] == "DONE":
        status, reason = "ok", ""
    elif reply:
        status, reason = "failed", reply[1] or "the agent said FAILED"
    elif result.get("is_error") or str(result.get("subtype") or "success") != "success":
        status, reason = "failed", f"{result.get('subtype')}: {'; '.join(result.get('errors') or []) or 'run ended with an error'}"
    else:
        status, reason = "failed", "the agent ended without DONE or FAILED"
    return BuildResult(status=status, sha8=sha8_of(source), reason=reason[:300], cost_usd=round(float(result.get("total_cost_usd") or 0.0), 4),
                       tokens=tokens_of(result.get("usage")), duration_s=round(elapsed_s, 1), transcript_path=str(transcript),
                       turns=int(result.get("num_turns") or 0), session_id=str(result.get("session_id") or ""), summary=summary[-1500:])


def log_row(message: Any) -> dict[str, Any]:
    """One SDK message as a JSON-able row."""
    if dataclasses.is_dataclass(message) and not isinstance(message, type):
        return {"type": type(message).__name__, **json.loads(json.dumps(dataclasses.asdict(message), default=str))}
    return {"type": type(message).__name__, "repr": repr(message)[:2000]}


def texts_of(message: Any) -> list[str]:
    """The text blocks of an AssistantMessage (anything else: none)."""
    return [block.text for block in getattr(message, "content", None) or [] if isinstance(getattr(block, "text", None), str)]


# ---- impure: one run ----------------------------------------------------------------------


def append_log(path: Path, row: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as log:
        log.write(json.dumps({"time": time.time(), **row}, default=str) + "\n")


async def build(team: str, message: str, folder: team_agents.TeamFolder, *, token: str, log_path: Path,
                timeout_s: float = BUILD_TIMEOUT_S, model: str = MODEL, max_turns: int = MAX_TURNS,
                on_start: Callable[[], Awaitable[None] | None] | None = None, attempt: int = 1) -> BuildResult:
    """One fresh headless run in the team's folder; never raises except CancelledError (newest wins)."""
    from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, query

    began = time.monotonic()
    stderr_lines: list[str] = []
    options = ClaudeAgentOptions(**options_kwargs(folder, token, os.environ, model=model, max_turns=max_turns,
                                                  stderr=lambda line: stderr_lines.append(line[-500:])))
    append_log(log_path, {"type": "build", "team": team, "attempt": attempt, "model": model, "max_turns": max_turns,
                          "timeout_s": timeout_s, "message": message})
    texts: list[str] = []
    result: dict[str, Any] | None = None
    timed_out, error, started = False, None, False
    try:
        async with asyncio.timeout(timeout_s):
            async with contextlib.aclosing(query(prompt=message, options=options)) as stream:
                async for item in stream:
                    append_log(log_path, log_row(item))
                    if not started:
                        started = True
                        if on_start and (pending := on_start()) is not None:
                            await pending
                    texts.extend(texts_of(item))
                    if isinstance(item, ResultMessage):
                        result = dataclasses.asdict(item)
                        if item.result:
                            texts.append(item.result)
    except TimeoutError:
        timed_out = True
    except asyncio.CancelledError:
        append_log(log_path, {"type": "cancelled", "seconds": round(time.monotonic() - began, 1)})
        raise
    except Exception as exc:  # the CLI could not start, the token was refused, …: a failed build with the reason
        error = f"{type(exc).__name__}: {str(exc)[:200]}" + (f" ({stderr_lines[-1][:160]})" if stderr_lines else "")
    strategy = folder.path / "strategy.py"
    source = strategy.read_bytes() if strategy.exists() else b""
    built = result_of(reply=reply_of(reversed(texts)), timed_out=timed_out, error=error, result=result, source=source,
                      elapsed_s=time.monotonic() - began, transcript=log_path, summary="\n".join(texts[-3:]), timeout_s=timeout_s)
    append_log(log_path, {"type": "build_result", **dataclasses.asdict(built), "tokens": dict(built.tokens)})
    return built


async def health(token: str, home: Path, *, model: str = MODEL, timeout_s: float = HEALTH_TIMEOUT_S) -> tuple[bool, str]:
    """A 1-turn run with no tools: is `claude` there and does the token work? (ok, detail)."""
    if not token:
        return False, "no team agent token (ARENA_TEAM_AGENT_TOKEN or ~/.config/arena/team-agent-token)"
    try:
        from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, query
    except ImportError as exc:  # also a dependency missing from this interpreter (installed only in a user site)
        return False, f"claude-agent-sdk cannot be imported ({exc}): PYTHONNOUSERSITE=1 pip install -e '.[agents]'"
    home.mkdir(parents=True, exist_ok=True)
    folder = team_agents.TeamFolder("_health", home, home)
    options = ClaudeAgentOptions(cwd=str(home), setting_sources=[], tools=[], max_turns=1, model=model, strict_mcp_config=True,
                                 system_prompt="Answer with the single word OK.", env=build_env(folder, token, os.environ))
    try:
        async with asyncio.timeout(timeout_s):
            async with contextlib.aclosing(query(prompt="OK?", options=options)) as stream:
                async for item in stream:
                    if isinstance(item, ResultMessage):
                        return (not item.is_error), f"{item.subtype}, ${float(item.total_cost_usd or 0):.4f}"
    except TimeoutError:
        return False, f"no answer within {timeout_s:.0f} s"
    except Exception as exc:
        return False, f"{type(exc).__name__}: {str(exc)[:200]}"
    return False, "no result"


def sdk_available() -> bool:
    try:
        import claude_agent_sdk  # noqa: F401
    except ImportError:
        return False
    return True
