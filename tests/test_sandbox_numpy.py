"""A bot that imports numpy loads and plays under the sandbox's memory cap (512 MB address space).

Without single-threaded maths libraries, OpenBLAS sizes a buffer per core at import and, on a many-core
machine, cannot allocate them under the cap: every numpy bot died before act() ran."""

from pathlib import Path

import pytest

from runner.sandbox.launcher import SINGLE_THREAD_MATH_ENV, bwrap_available, build_fallback_command
from runner.sandbox.supervisor import BotSandbox
from tests.test_contract import sample_state

NUMPY_BOT = """
import numpy


def act(view):
    view.memory["total"] = int(numpy.arange(10).sum())
    return []
"""

SANDBOX_KINDS = [False] + ([True] if bwrap_available() else [])


def write_numpy_bot(folder: Path) -> Path:
    folder.mkdir(parents=True)
    (folder / "strategy.py").write_text(NUMPY_BOT)
    return folder


@pytest.mark.parametrize("is_bwrap", SANDBOX_KINDS, ids=lambda is_bwrap: "bwrap" if is_bwrap else "fallback")
def test_a_numpy_bot_loads_and_plays_under_the_memory_cap(tmp_path, is_bwrap):
    pytest.importorskip("numpy")  # the bots' one extra package; missing where only `arena` is installed
    folder = write_numpy_bot(tmp_path / "numpy_bot")
    with BotSandbox(folder, use_bwrap=is_bwrap, budget_ms=2000, startup_timeout_s=10) as bot:
        result = bot.decide(sample_state())
        assert not result.dropped, result.reason
        assert bot.memory.get("total") == 45


def test_the_fallback_runs_the_maths_libraries_on_one_thread(tmp_path):
    _, environment, _ = build_fallback_command(faction_dir=tmp_path, python="python3")
    assert SINGLE_THREAD_MATH_ENV["OPENBLAS_NUM_THREADS"] == "1"
    assert all(environment[name] == "1" for name in SINGLE_THREAD_MATH_ENV)
