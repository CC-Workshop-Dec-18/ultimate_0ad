"""tools/submit.py: stdlib client for /api/submit, run against a real local server."""

from __future__ import annotations

import importlib.util
import socket
import sys
import threading
import time
from pathlib import Path

import pytest
import uvicorn

from web.app import create_app
from web.config import Settings
from web.keys import by_role

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("arena_submit_tool", ROOT / "tools" / "submit.py")
tool = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = tool  # dataclasses look their module up here
spec.loader.exec_module(tool)  # type: ignore[union-attr]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def server(settings: Settings, tmp_path):
    settings.league_dir = tmp_path / "league"
    port = free_port()
    srv = uvicorn.Server(uvicorn.Config(create_app(settings, ingest=False), host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not srv.started and time.monotonic() < deadline:
        time.sleep(0.02)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    thread.join(timeout=5)


def admin_key(settings: Settings) -> str:
    return by_role(settings, "admin").key


def test_submit_tool_accept_and_reject(server, settings, tmp_path, monkeypatch, capsys):
    good = tmp_path / "strategy.py"
    good.write_text("def act(view):\n    return []\n")
    bad = tmp_path / "broken.py"
    bad.write_text("def act(view)\n    return []\n")
    monkeypatch.setenv("ARENA_URL", server)
    monkeypatch.setenv("TEAM", "sparta")
    monkeypatch.setenv("NAME", "Ada")
    monkeypatch.setenv("ARENA_ADMIN_KEY", admin_key(settings))
    assert tool.main(["submit.py", str(good)]) == 0
    out = capsys.readouterr().out
    assert "ACCEPTED" in out and "Submitted by Ada" in out
    assert tool.main(["submit.py", str(bad)]) == 1
    out = capsys.readouterr().out
    assert "REJECTED" in out and "strategy.py:1:" in out


def test_submit_tool_takes_team_and_name_flags(server, settings, tmp_path, monkeypatch, capsys):
    good = tmp_path / "strategy.py"
    good.write_text("def act(view):\n    return [] # flags\n")
    monkeypatch.setenv("ARENA_URL", server)
    monkeypatch.delenv("TEAM", raising=False)
    monkeypatch.delenv("NAME", raising=False)
    monkeypatch.setenv("ARENA_ADMIN_KEY", admin_key(settings))
    assert tool.main(["submit.py", "--team", "sparta", "--name", "Grace", str(good)]) == 0
    assert "Submitted by Grace" in capsys.readouterr().out


def test_submit_tool_without_the_admin_key_is_refused(server, tmp_path, monkeypatch, capsys):
    good = tmp_path / "strategy.py"
    good.write_text("def act(view):\n    return []\n")
    monkeypatch.setenv("ARENA_URL", server)
    monkeypatch.setenv("TEAM", "sparta")
    monkeypatch.setenv("NAME", "Ada")
    monkeypatch.setenv("ARENA_ADMIN_KEY", "not-the-admin-key")
    assert tool.main(["submit.py", str(good)]) == 1
    assert "prompt" in capsys.readouterr().out


def test_submit_tool_usage(monkeypatch, tmp_path):
    for variable in ("TEAM", "NAME", "ARENA_ADMIN_KEY"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("ARENA_URL", "http://127.0.0.1:9")
    assert tool.main(["submit.py"]) == 2
    good = tmp_path / "strategy.py"
    good.write_text("def act(view):\n    return []\n")
    assert tool.main(["submit.py", str(good)]) == 2
    monkeypatch.setenv("TEAM", "rome")
    monkeypatch.setenv("NAME", "Ada")
    monkeypatch.setenv("ARENA_ADMIN_KEY", "k")
    assert tool.main(["submit.py", str(tmp_path / "missing.py")]) == 2


def test_verdict_lines_rate_limit():
    lines = tool.verdict_lines(429, {"errors": ["rate limit: try again in 9s"]}, {"Retry-After": "9"})
    assert lines[0].startswith("WAIT") and "9s" in lines[0]
