"""Impure side of rounds: reads uploads, calls the runner admin, writes pins, logs every action.

The rules are in `web.rounds`. A runner call that fails is never swallowed: it becomes a
`Reply` with `ok=False` and a plain error that the admin page and the logs both show.
"""

from __future__ import annotations

import collections
import json
import logging
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Callable

from web import rounds as rd
from web.config import TEAM_DEFS, Settings
from web.store import Store
from web.submit_store import SubmitVault

log = logging.getLogger("arena.admin")

CONTROL_ACTIONS = {"pause", "resume", "restart", "next", "end"}
CLI_HINTS = {
    "start": "python3 live/ctl.py start",
    "next": "python3 live/ctl.py next",
    "restart": "python3 live/ctl.py restart",
    "end": "python3 live/ctl.py end",
    "speed": "python3 live/ctl.py speed 2",
    "pause": "python3 live/ctl.py pause",
    "resume": "python3 live/ctl.py resume",
}


@dataclass(frozen=True)
class Reply:
    ok: bool
    status: int
    payload: dict[str, Any]
    error: str | None = None
    stub: bool = False


class RunnerClient:
    """HTTP to the live runner admin (loopback :8200). Empty base URL means stub mode."""

    def __init__(self, base: str, timeout: float = 15.0) -> None:
        self.base = base.rstrip("/")
        self.timeout = timeout

    @property
    def is_stub(self) -> bool:
        return not self.base

    def call(self, method: str, path: str, body: dict[str, Any] | None = None) -> Reply:
        if self.is_stub:
            return Reply(True, 200, {"stub": True, "message": "stub: no runner admin configured"}, None, True)
        data = json.dumps(body or {}).encode() if method == "POST" else None
        request = urllib.request.Request(self.base + path, data=data, method=method, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                payload = json.loads(response.read() or b"{}")
                return Reply(bool(payload.get("ok", True)), response.status, payload)
        except urllib.error.HTTPError as exc:
            try:
                payload = json.loads(exc.read() or b"{}")
            except json.JSONDecodeError:
                payload = {}
            return Reply(False, exc.code, payload, str(payload.get("error") or f"runner answered HTTP {exc.code}"))
        except (urllib.error.URLError, OSError, TimeoutError, json.JSONDecodeError) as exc:
            return Reply(False, 0, {}, f"runner admin unreachable at {self.base}: {getattr(exc, 'reason', exc)}")


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class RoundDirector:
    def __init__(
        self,
        settings: Settings,
        vault: SubmitVault,
        store: Store,
        client: RunnerClient,
        clock: Callable[[], float] = time.monotonic,
        now_iso: Callable[[], str] = iso_now,
    ) -> None:
        self.settings = settings
        self.vault = vault
        self.store = store
        self.client = client
        self.clock = clock
        self.now_iso = now_iso
        self.state = rd.RoundState(
            countdown_s=settings.round_countdown_s,
            auto_next_s=settings.round_auto_next_s,
            opened_at=now_iso(),
        )
        self.building: set[str] = set()
        self.actions: collections.deque[dict[str, Any]] = collections.deque(maxlen=60)
        self._lock = threading.RLock()

    @property
    def locked(self) -> bool:
        return self.state.locked

    def teams(self) -> list[tuple[str, str]]:
        if self.settings.round_teams:
            names = {td.slug: td.name for td in TEAM_DEFS}
            return [(slug, names.get(slug, slug)) for slug in self.settings.round_teams]
        full = self.store.full or {}
        rows = [(str(t.get("slug") or t.get("team")), str(t.get("name") or t.get("slug"))) for t in full.get("teams") or [] if t.get("slug") or t.get("team")]
        return rows or [(td.slug, td.name) for td in TEAM_DEFS]

    def mark_building(self, slug: str, on: bool) -> None:
        with self._lock:
            (self.building.add if on else self.building.discard)(slug)

    def panel(self) -> tuple[rd.TeamRound, ...]:
        with self._lock:
            return rd.round_panel(self.vault.rows(), self.teams(), opened_at=self.state.opened_at, building=self.building)

    def log_action(self, action: str, ok: bool, text: str) -> dict[str, Any]:
        entry = {"at": self.now_iso(), "action": action, "ok": ok, "text": text}
        self.actions.appendleft(entry)
        (log.info if ok else log.error)("admin action=%s ok=%s %s", action, ok, text)
        game_s = float((self.store.full or {}).get("t") or 0)
        self.store.control.note("admin" if ok else "reject", text if ok else f"ADMIN ERROR {action}: {text}", game_s)
        return entry

    def failure_text(self, action: str, reply: Reply) -> str:
        hint = CLI_HINTS.get(action.split("-")[0], "python3 live/ctl.py status")
        return f"{reply.error or 'failed'} | manual fallback on the runner machine: {hint}"

    def forward(self, action: str, path: str, body: dict[str, Any], label: str) -> Reply:
        """One admin action that must reach the game. Logs success or the failure either way."""
        reply = self.client.call("POST", path, body)
        if reply.ok:
            self.log_action(action, True, f"{label}{' (stub: no runner admin)' if reply.stub else ''}")
        else:
            self.log_action(action, False, self.failure_text(action, reply))
        return reply

    def control(self, action: str) -> Reply:
        return self.forward(action, f"/{action}", {}, {
            "pause": "match paused", "resume": "match resumed", "restart": "match reset now",
            "next": "next match", "end": "match ended",
        }[action])

    def speed(self, body: dict[str, Any], label: str) -> Reply:
        return self.forward("speed", "/speed", body, label)

    def start_round(self, source: str = "admin") -> Reply:
        with self._lock:
            if self.state.phase != "open":
                reply = Reply(False, 409, {}, f"round {self.state.round_no} is already {self.state.phase}")
                self.log_action("start", False, self.failure_text("start", reply))
                return reply
            rows = self.vault.rows()
            slugs = [s for s, _ in self.teams()]
            paths = {r.id: str(self.vault.dirs.team_dir(r.team) / r.id / "bot") for r in rows if r.status == "accepted"}
            pins = rd.pins_for(rows, slugs, paths, **self.slot_rules())
            panel = self.panel()
            self.state = rd.begin_start(self.state, pins, self.now_iso())
            round_no = self.state.round_no
            auto_next = self.state.auto_next_s
        self.write_pins(round_no, pins)
        body = {"round": round_no, "pins": {p.team: rd.pin_to_json(p) for p in pins}}
        reply = self.client.call("POST", "/config", {"auto_next_s": auto_next})
        if reply.ok:
            reply = self.client.call("POST", "/start", body)
        with self._lock:
            if reply.ok:
                self.state = rd.start_succeeded(self.state)
                bots = ", ".join(f"{p.team}={'starter' if p.source == 'starter' else p.sha[:8]}" for p in pins)
                self.log_action("start", True, f"round {round_no} started ({source}); pinned {bots}")
            else:
                text = self.failure_text("start", reply)
                self.state = rd.start_failed(self.state, text, panel)
                self.log_action("start", False, f"round {round_no} did not start: {text}")
        return reply

    def slot_rules(self) -> dict[str, Any]:
        """Joined teams and the empty-slot setting from the team registry (web/team_registry.py), if wired."""
        registry = getattr(self, "registry", None)
        if registry is None:
            return {}
        try:
            teams = registry.slot_teams()
            return {"joined_at": {slot: team.created_at for slot, team in teams.items()}, "empty_slot_mode": registry.empty_slot_mode()}
        except Exception as exc:  # noqa: BLE001 — a broken registry must not stop a round
            log.warning("team registry unavailable; every slot plays its newest upload: %s", exc)
            return {}

    def scrimmage_pins(self) -> dict[str, Any]:
        """Each slot's NEWEST accepted upload, for the fast practice lane (no round pinning)."""
        rows = self.vault.rows()
        paths = {r.id: str(self.vault.dirs.team_dir(r.team) / r.id / "bot") for r in rows if r.status == "accepted"}
        rules = self.slot_rules()
        pins = rd.pins_for(rows, [s for s, _ in self.teams()], paths, **rules)
        return {p.team: rd.pin_to_json(p) for p in pins}

    def push_scrimmage_pins(self) -> None:
        """Send the practice lane its pins when they change. Cheap: one POST per change."""
        try:
            pins = self.scrimmage_pins()
        except Exception as exc:  # noqa: BLE001
            log.warning("scrimmage pins unavailable: %s", exc)
            return
        if pins == getattr(self, "_scrimmage_pins_sent", None):
            return
        reply = self.client.call("POST", "/scrimmage/pins", {"pins": pins})
        if reply.ok or reply.stub:
            self._scrimmage_pins_sent = pins

    def write_pins(self, round_no: int, pins: tuple[rd.Pin, ...]) -> None:
        try:
            path = self.vault.dirs.root / "rounds" / str(round_no)
            path.mkdir(parents=True, exist_ok=True)
            (path / "pins.json").write_text(json.dumps({"round": round_no, "pins": [rd.pin_to_json(p) for p in pins]}, indent=2) + "\n")
        except OSError as exc:
            log.warning("could not write pins for round %s: %s", round_no, exc)

    def cancel_countdown(self) -> bool:
        with self._lock:
            had = self.state.countdown_deadline is not None
            self.state = rd.cancel_countdown(self.state, self.panel())
        self.log_action("countdown-cancel", True, "auto-start countdown cancelled" if had else "auto-start held until a new bot passes")
        return had

    def open_next(self) -> None:
        with self._lock:
            self.state = rd.open_next_round(self.state, self.now_iso())
        self.log_action("round-open", True, f"round {self.state.round_no} open; submissions unlocked")

    def configure(self, *, auto_start: bool | None, countdown_s: float | None, auto_next_s: float | None) -> Reply:
        with self._lock:
            state = self.state
            if auto_start is not None:
                state = replace(state, auto_start=auto_start)
            if countdown_s is not None:
                state = replace(state, countdown_s=max(1.0, min(600.0, countdown_s)))
            if auto_next_s is not None:
                state = replace(state, auto_next_s=max(0.0, min(600.0, auto_next_s)))
            self.state = state
        reply = Reply(True, 200, {})
        if auto_next_s is not None:
            reply = self.client.call("POST", "/config", {"auto_next_s": state.auto_next_s})
        text = f"auto-start {'on' if state.auto_start else 'off'}, countdown {state.countdown_s:g}s, auto-next {state.auto_next_s:g}s"
        if reply.ok:
            self.log_action("config", True, text)
        else:
            self.log_action("config", False, self.failure_text("config", reply))
        return reply

    def tick(self) -> None:
        """Called every second. Arms, disarms or fires the auto-start countdown."""
        with self._lock:
            plan = rd.plan_round(self.state, self.panel(), self.clock())
            armed = self.state.countdown_deadline is None and plan.state.countdown_deadline is not None
            self.state = plan.state
        self.push_scrimmage_pins()
        if armed:
            self.log_action("countdown", True, f"every team has a passing bot; round starts in {plan.state.countdown_s:g}s unless cancelled")
        if plan.start:
            self.start_round("auto")

    def runner_status(self) -> dict[str, Any]:
        reply = self.client.call("GET", "/status")
        if reply.stub:
            return {"ok": True, "stub": True}
        if not reply.ok:
            return {"ok": False, "error": reply.error}
        return reply.payload

    def to_json(self) -> dict[str, Any]:
        with self._lock:
            panel = self.panel()
            out = rd.state_to_json(self.state, panel, self.clock())
        out["runner"] = self.runner_status()
        out["stub"] = self.client.is_stub
        out["actions"] = list(self.actions)[:20]
        return out
