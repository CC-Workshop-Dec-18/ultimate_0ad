"""Poll GitHub every 10 s (WS7). Tokens live in .env / systemd credentials, never in git."""

from __future__ import annotations


def poll_once() -> None:
    raise NotImplementedError("WS7: GitHub poller")
