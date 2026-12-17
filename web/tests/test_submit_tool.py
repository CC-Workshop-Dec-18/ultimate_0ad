"""tools/submit.py: stdlib client for /api/submit, run against a real local server."""

from __future__ import annotations

import importlib.util
import socket
import threading
import time
from pathlib import Path

import pytest
import uvicorn

from web.app import create_app
from web.config import Settings

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("arena_submit_tool", ROOT / "tools" / "submit.py")
tool = importlib.util.module_from_spec(spec)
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


def team_key(settings: Settings) -> str:
    return next(r.key for r in settings.keys.values() if r.slug == "sparta")


def test_submit_tool_accept_and_reject(server, settings, tmp_path, monkeypatch, capsys):
    good = tmp_path / "general.py"
    good.write_text("def act(view):\n    return []\n")
    bad = tmp_path / "broken.py"
    bad.write_text("def act(view)\n    return []\n")
    monkeypatch.setenv("ARENA_URL", server)
    monkeypatch.setenv("TEAM_KEY", team_key(settings))
    assert tool.main(["submit.py", str(good)]) == 0
    assert "ACCEPTED" in capsys.readouterr().out
    assert tool.main(["submit.py", str(bad)]) == 1
    out = capsys.readouterr().out
    assert "REJECTED" in out and "general.py:1:" in out
    monkeypatch.setenv("TEAM_KEY", "wrong")
    assert tool.main(["submit.py", str(good)]) == 1
    assert "team key" in capsys.readouterr().out


def test_submit_tool_usage(monkeypatch, tmp_path):
    monkeypatch.delenv("TEAM_KEY", raising=False)
    assert tool.main(["submit.py"]) == 2
    assert tool.main(["submit.py", str(tmp_path / "x.py")]) == 2


def test_verdict_lines_rate_limit():
    lines = tool.verdict_lines(429, {"errors": ["rate limit: try again in 9s"]}, {"Retry-After": "9"})
    assert lines[0].startswith("WAIT") and "9s" in lines[0]
