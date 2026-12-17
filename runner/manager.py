"""N match runners, one game port each (6000, 6001, …)."""

from __future__ import annotations

import threading
from dataclasses import replace
from pathlib import Path
from typing import Any, Iterable

from runner.admin import AdminAPI, start_admin
from runner.config import MatchConfig, load_match
from runner.loop import MatchRunner
from runner.publish import SnapshotHub, start_publisher
from runner.store import MemoryStore, open_store


class MatchManager:
    def __init__(
        self,
        configs: Iterable[MatchConfig],
        *,
        force_fake: bool = False,
        store: MemoryStore | None = None,
        base_game_port: int = 6000,
        base_publish_port: int = 8100,
        assign_ports: bool = True,
        enable_publish: bool = False,
        enable_admin: bool = False,
        admin_port: int = 8200,
    ):
        self.store = store or open_store()
        self.force_fake = force_fake
        self.runners: dict[str, MatchRunner] = {}
        self.hubs: dict[str, SnapshotHub] = {}
        self._threads: dict[str, threading.Thread] = {}
        self._servers: list[Any] = []
        self.admin_api: AdminAPI | None = None

        configs = list(configs)
        for i, config in enumerate(configs):
            if assign_ports:
                config = replace(
                    config,
                    game_port=base_game_port + i,
                    publish_port=base_publish_port + i,
                )
            hub = SnapshotHub()
            runner = MatchRunner(
                config, store=self.store, hub=hub, force_fake=force_fake
            )
            self.runners[config.id] = runner
            self.hubs[config.id] = hub
            if enable_publish:
                _, server, _ = start_publisher("127.0.0.1", config.publish_port, hub)
                self._servers.append(server)

        if enable_admin:
            api, server, _ = start_admin(self, "127.0.0.1", admin_port)
            self.admin_api = api
            self._servers.append(server)

    def get(self, match_id: str) -> MatchRunner | None:
        return self.runners.get(match_id)

    def status(self) -> list[dict[str, Any]]:
        return [r.status() for r in self.runners.values()]

    def run_all(self, max_steps: int | None = None, join: bool = True) -> list[dict[str, Any]]:
        results: dict[str, dict[str, Any]] = {}

        def go(runner: MatchRunner) -> None:
            results[runner.config.id] = runner.run(max_steps=max_steps)

        if len(self.runners) == 1:
            runner = next(iter(self.runners.values()))
            return [runner.run(max_steps=max_steps)]

        for match_id, runner in self.runners.items():
            thread = threading.Thread(target=go, args=(runner,), daemon=True, name=f"match-{match_id}")
            self._threads[match_id] = thread
            thread.start()
        if join:
            for thread in self._threads.values():
                thread.join()
            return [results[k] for k in self.runners]
        return []

    def close(self) -> None:
        for runner in self.runners.values():
            runner.end_match()
        for server in self._servers:
            try:
                server.shutdown()
            except Exception:
                pass


def configs_from_paths(paths: Iterable[str | Path]) -> list[MatchConfig]:
    return [load_match(p) for p in paths]


def configs_from_dir(folder: str | Path) -> list[MatchConfig]:
    folder = Path(folder)
    files = sorted(folder.glob("*.json"))
    return [load_match(p) for p in files]
