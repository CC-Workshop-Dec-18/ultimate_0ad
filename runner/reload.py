"""Hot reload: new git sha → contract-test on snapshots → atomic swap.

On failure the previous sandbox stays live and the error is logged.
"""

from __future__ import annotations

import hashlib
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from arena.bot_file import resolve_bot_file
from runner.config import MatchConfig, TeamConfig
from runner.orders import validate_orders
from runner.bot_io import Sandbox, maybe_ws3_open
from runner.store import MemoryStore
from runner.views import owned_entity_ids, visible_target_ids

ShaFn = Callable[[TeamConfig], str | None]
OpenFn = Callable[..., Sandbox]


@dataclass(frozen=True)
class ReloadOutcome:
    swapped: bool
    sha: str
    error: str | None = None
    kept_old: bool = False


def current_sha(team: TeamConfig, root: Path | None = None) -> str:
    """Best-effort sha for this team's bot files."""
    root = root or Path(__file__).resolve().parent.parent
    marker = root / "factions" / team.slug / ".botsha"
    if marker.is_file():
        return marker.read_text(encoding="utf-8").strip()[:40]
    location = Path(team.faction_dir or root / "factions" / team.slug)
    # faction_dir may be the folder (uploads, pins) or the file; strategy.py, or an old general.py
    strategy = resolve_bot_file(location if location.is_absolute() else root / location)
    if strategy is not None:
        folder = strategy.parent
        git_sha = _git_tree_sha(root, folder)
        if git_sha:
            return git_sha
        return hashlib.sha1(strategy.read_bytes()).hexdigest()
    return f"builtin:{team.bot}"


def _git_tree_sha(repo: Path, folder: Path) -> str | None:
    try:
        relative_path = folder.resolve().relative_to(repo.resolve())
    except ValueError:  # uploads live outside the repo; caller hashes the file instead
        return None
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), "log", "-1", "--format=%H", "--", str(relative_path)],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    sha = (proc.stdout or "").strip()
    return sha or None


def contract_test(
    sandbox: Sandbox,
    snapshots: list[dict[str, Any]],
    *,
    player_id: int,
    budget_ms: int = 150,
    raw_states: list[dict[str, Any]] | None = None,
) -> tuple[bool, str]:
    """Run the bot on up to 3 recent team views. Fail closed."""
    views = []
    for row in snapshots[-3:]:
        payload = row.get("json") if isinstance(row, dict) and "json" in row else row
        if isinstance(payload, dict):
            views.append(payload)
    if not views:
        # No history yet: a synthetic empty view still has to return a list.
        views = [
            {
                "match": "contract",
                "t": 0,
                "step": 0,
                "me": {"player": player_id, "team": "t", "civ": "athen", "res": {}},
                "diplomacy": {},
                "units": [],
                "buildings": [],
                "visible_enemies": [],
                "stats": {},
                "feed": [],
            }
        ]
    for i, view in enumerate(views):
        result = sandbox.act(view, budget_ms=budget_ms)
        if result.failed:
            return False, result.error or "contract act failed"
        owned = {int(u["id"]) for u in (view.get("units") or [])}
        owned.update(int(b["id"]) for b in (view.get("buildings") or []))
        if raw_states and i < len(raw_states):
            owned = owned_entity_ids(raw_states[i], player_id)
        visible = visible_target_ids(view) | owned
        _, drops = validate_orders(
            result.orders, owned_ids=owned, visible_ids=visible, player_id=player_id
        )
        if drops:
            return False, drops[0].reason
    return True, ""


def try_reload(
    team: TeamConfig,
    config: MatchConfig,
    current: Sandbox,
    store: MemoryStore,
    *,
    sha: str | None = None,
    open_fn: OpenFn | None = None,
) -> tuple[Sandbox, ReloadOutcome]:
    new_sha = sha or current_sha(team)
    if new_sha == current.sha:
        return current, ReloadOutcome(swapped=False, sha=new_sha)

    opener = open_fn or maybe_ws3_open
    try:
        candidate = opener(team, config, sha=new_sha)
    except Exception as exc:  # noqa: BLE001 — load failures must not stop the match
        store.record_bot_version(team.slug, new_sha, "rejected", str(exc))
        return current, ReloadOutcome(
            swapped=False, sha=new_sha, error=str(exc), kept_old=True
        )

    snaps = store.latest_snapshots(config.id, team.slug, n=3)
    ok, error = contract_test(candidate, snaps, player_id=team.player_id, budget_ms=config.bot_budget_ms)
    if not ok:
        candidate.shutdown()
        store.record_bot_version(team.slug, new_sha, "rejected", error)
        return current, ReloadOutcome(swapped=False, sha=new_sha, error=error, kept_old=True)

    old = current
    store.record_bot_version(team.slug, new_sha, "live", None)
    old.shutdown()
    return candidate, ReloadOutcome(swapped=True, sha=new_sha)
