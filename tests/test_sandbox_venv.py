"""The bot sandbox starts an interpreter reached through links, as in a uv venv: `.venv/bin/python` ->
`cpython-3.14-<platform>/bin/python3.14`, where `cpython-3.14-<platform>` is itself a link to the real
`cpython-3.14.5-<platform>`. Binding only the resolved directory left the link path missing inside
bwrap ('execvp ... No such file or directory': every bot died with 'pipe closed')."""

import sys
from pathlib import Path

import pytest

from runner.sandbox.launcher import bwrap_available, interpreter_link_chain, venv_home
from runner.sandbox.supervisor import BotSandbox
from tests.test_contract import sample_state

PLAIN_BOT = """
def act(view):
    view.memory["ticks"] = int(view.memory.get("ticks") or 0) + 1
    return []
"""
INTERPRETER_NAME = f"python{sys.version_info.major}.{sys.version_info.minor}"


def uv_style_venv(root: Path) -> Path:
    """A venv like uv makes: its python links into a minor-version link to the real base prefix."""
    minor_link = root / "uv" / "python" / f"cpython-{sys.version_info.major}.{sys.version_info.minor}-test"
    minor_link.parent.mkdir(parents=True)
    minor_link.symlink_to(Path(sys.base_prefix).resolve(), target_is_directory=True)
    venv = root / "venv"
    (venv / "bin").mkdir(parents=True)
    (venv / "bin" / "python").symlink_to(minor_link / "bin" / INTERPRETER_NAME)
    (venv / "pyvenv.cfg").write_text(f"home = {minor_link / 'bin'}\ninclude-system-site-packages = false\n")
    return venv / "bin" / "python"


def test_the_link_chain_keeps_every_hop_unresolved(tmp_path):
    python = uv_style_venv(tmp_path)
    chain = interpreter_link_chain(str(python))
    assert chain[0] == python
    assert any("-test" in str(hop) for hop in chain)  # the minor-version link path itself, not resolved away
    assert venv_home(str(python.parent.parent)) == tmp_path / "uv" / "python" / f"cpython-{sys.version_info.major}.{sys.version_info.minor}-test" / "bin"
    assert venv_home(str(tmp_path)) is None


@pytest.mark.skipif(not bwrap_available(), reason="bwrap is not installed")
def test_a_bot_starts_under_bwrap_on_a_uv_style_venv(tmp_path):
    if not (Path(sys.base_prefix) / "bin" / INTERPRETER_NAME).exists():
        pytest.skip(f"no {INTERPRETER_NAME} in the base prefix")
    python = uv_style_venv(tmp_path / "python")
    faction = tmp_path / "bot"
    faction.mkdir()
    (faction / "strategy.py").write_text(PLAIN_BOT)
    with BotSandbox(faction, use_bwrap=True, python=str(python), budget_ms=2000, startup_timeout_s=10) as bot:
        result = bot.decide(sample_state())
        assert not result.dropped, result.reason
        assert bot.memory.get("ticks") == 1
