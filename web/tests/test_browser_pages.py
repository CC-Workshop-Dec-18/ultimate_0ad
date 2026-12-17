"""Pages in a real headless browser (chromium --headless --dump-dom), no display. Skipped without chromium."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import threading
import time

import pytest
import uvicorn

from web.app import create_app
from web.keys import by_slug

CHROMIUM = shutil.which("chromium") or shutil.which("chromium-browser") or shutil.which("google-chrome")
pytestmark = pytest.mark.skipif(CHROMIUM is None, reason="needs chromium for --headless --dump-dom")


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
def live_server(settings, tmp_path):
    settings.history_db = str(tmp_path / "arena.db")
    settings.public_db = str(tmp_path / "arena_public.db")
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(create_app(settings, ingest=False), host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=5)


def dump_dom(url: str, profile) -> str:
    environment = {name: value for name, value in os.environ.items() if name not in ("DISPLAY", "WAYLAND_DISPLAY")}
    result = subprocess.run(
        [CHROMIUM, "--headless=new", "--disable-gpu", "--no-sandbox", f"--user-data-dir={profile}",
         "--virtual-time-budget=5000", "--dump-dom", url],
        capture_output=True, text=True, timeout=90, env=environment,
    )
    return result.stdout


def test_the_rounds_tab_uses_the_key_in_its_url_and_never_asks(live_server, settings, tmp_path):
    key = by_slug(settings, "rome").key
    dom = dump_dom(f"{live_server}/t/{key}/rounds", tmp_path / "chrome")
    assert '<form class="card keyform" id="rp-keyform" hidden=""' in dom
    assert f'value="{key}"' in dom  # the key box, if ever shown, is already filled
    assert "Paste your team key" not in dom and "No round has finished yet" in dom


def test_the_projector_renders_without_a_key(live_server, tmp_path):
    dom = dump_dom(f"{live_server}/spectate", tmp_path / "chrome")
    assert "<title>Arena: live</title>" in dom and 'id="sp-stage">Waiting for round 1' in dom
    assert "Ranked by rounds won, then points" in dom
