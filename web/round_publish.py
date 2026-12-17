"""Start the round publisher (ARENA_ROUND_PUBLISH_CMD) when a tournament match ends, without waiting for it.

The command runs in the background with ARENA_TOURNAMENT_ID and ARENA_ROUND set; its output goes to
round-publish.log next to the league folder. It never blocks or stops the tournament: a failure is
logged, and the next round's run publishes every round still missing (tools/publish_round.py).
"""

from __future__ import annotations

import logging
import os
import shlex
import subprocess
import threading
from pathlib import Path

log = logging.getLogger("arena.admin")
ROOT = Path(__file__).resolve().parent.parent


def publish_command() -> list[str]:
    """The command as argv; empty (the default) means off."""
    return shlex.split(os.environ.get("ARENA_ROUND_PUBLISH_CMD", "").strip())


def launch(tournament_id: str | None, round_no: int, log_path: Path, argv: list[str] | None = None) -> threading.Thread | None:
    """Run the publisher in the background; return the thread that waits for it (None when off or failed to start)."""
    argv = publish_command() if argv is None else argv
    if not argv or not tournament_id:
        return None
    env = {**os.environ, "ARENA_TOURNAMENT_ID": tournament_id, "ARENA_ROUND": str(round_no)}
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        output = open(log_path, "ab")
        process = subprocess.Popen(argv, cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
    except OSError as exc:
        log.warning("round publish for round %s could not start (%s); the next round retries", round_no, exc)
        return None

    def wait() -> None:
        code = process.wait()
        output.close()
        if code == 0:
            log.info("round publish for round %s done", round_no)
        else:
            log.warning("round publish for round %s failed (exit %s, see %s); the next round retries", round_no, code, log_path)

    waiter = threading.Thread(target=wait, name=f"round-publish-{round_no}", daemon=True)
    waiter.start()
    return waiter
