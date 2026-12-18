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

from web import round_publish
from web import rounds as rd
from web import tournament_flow as tf
from web import tournament_plan as tp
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
        self.wall_clock: Callable[[], float] = time.time
        self.tournament = self.load_tournament()
        self._last_runner_status: dict[str, Any] = {}

    @property
    def locked(self) -> bool:
        return self.state.locked

    def teams(self) -> list[tuple[str, str]]:
        names = {td.slug: td.name for td in TEAM_DEFS}
        if self.settings.round_teams:
            return [(slug, names.get(slug, slug)) for slug in self.settings.round_teams]
        registry = getattr(self, "registry", None)
        if registry is not None:  # pre-named teams: the first N of the fixed order play
            return [(slug, names.get(slug, slug)) for slug in registry.playing_teams()]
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
            plan = self.current_plan() if source == "tournament" else None
            # The tournament maker: the last group's bots never play for the next group (a team with no
            # upload since 'New tournament' gets the house bot, or sits out).
            rows = [r for r in self.vault.rows() if tp.is_upload_for_plan(r.time, plan)]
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
        """Round n's pins, in this tournament's own folder (rounds/<tournament id>/<n>/) and in the shared
        rounds/<n>/ (the newest tournament's, for older readers): a new tournament never overwrites an old one's."""
        from web.round_reveal import shared_pins_file, tournament_pins_file

        try:
            tournament_id = getattr(self.tournament, "id", None)
            body = {"round": round_no, "tournament_id": tournament_id, "pins": [rd.pin_to_json(p) for p in pins]}
            text = json.dumps(body, indent=2) + "\n"
            root = self.vault.dirs.root
            for path in (tournament_pins_file(root, round_no, tournament_id), shared_pins_file(root, round_no)):
                if path is not None:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(text)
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

    # --- tournament of rounds (rules in web.tournament_flow) ---------------------------------

    @property
    def is_tournament_mode(self) -> bool:
        return int(getattr(self.settings, "tournament_rounds", 0) or 0) > 0

    def tournament_path(self):
        return self.vault.dirs.root / "tournament.json"

    def load_tournament(self) -> tf.Tournament:
        try:
            raw = json.loads(self.tournament_path().read_text())
            tournament = tf.from_disk(raw, self.clock(), time.time())
            if tf.is_running(tournament):
                self.state = replace(self.state, round_no=tournament.round + (1 if tournament.stage == "review" else 0),
                                     phase="live" if tournament.stage == "match" else "open")
            return tournament
        except (OSError, ValueError, TypeError, AttributeError):
            return tf.Tournament(rounds_total=int(getattr(self.settings, "tournament_rounds", 3) or 3),
                                 review_s=float(getattr(self.settings, "review_s", 300.0)))

    def save_tournament(self) -> None:
        try:
            path = self.tournament_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(tf.to_disk(self.tournament, self.clock(), self.wall_clock()), indent=2) + "\n")
            tmp.replace(path)
        except OSError as exc:
            log.warning("could not save tournament state: %s", exc)

    def set_tournament(self, tournament: tf.Tournament) -> None:
        was_finished = self.tournament.stage == "finished" if hasattr(self, "tournament") else True
        self.tournament = tournament
        self.save_tournament()
        if tournament.stage == "finished" and not was_finished:
            self.mark_plan("finished_at")

    # --- the tournament maker (web.tournament_plan, docs/TOURNAMENT.md) ------------------------

    def current_plan(self) -> tp.TournamentPlan | None:
        """The plan of the current (or last) tournament, None for one started from the env alone."""
        plans = getattr(self, "plans", None)
        if plans is None or not getattr(self, "tournament", None) or not self.tournament.id:
            return None
        try:
            return plans.get(self.tournament.id)
        except Exception as exc:  # noqa: BLE001 — a broken plan store must not stop a round
            log.warning("tournament plans unavailable: %s", exc)
            return None

    def mark_plan(self, milestone: str) -> None:
        plans = getattr(self, "plans", None)
        if plans is None or not self.tournament.id:
            return
        try:
            plans.mark(self.tournament.id, milestone)
        except Exception as exc:  # noqa: BLE001
            log.warning("could not mark tournament %s %s: %s", self.tournament.id, milestone, exc)

    def is_manual_next_round(self) -> bool:
        plan = self.current_plan()
        return plan is not None and plan.next_round == "manual"

    def match_limit_min(self) -> float:
        plan = self.current_plan()
        return float(plan.match_min) if plan is not None else float(getattr(self.settings, "match_min", 10.0))

    def new_tournament(self, raw: dict[str, Any]) -> Reply:
        """Set up the next tournament from the form: only in Setup or Finished. Teams, team size and empty
        slots apply now (so /join shows them); rounds and the match and review minutes apply at Start."""
        plans = getattr(self, "plans", None)
        registry = getattr(self, "registry", None)
        if plans is None or registry is None:
            return Reply(False, 503, {}, "the tournament maker needs the team registry and the plan store")
        with self._lock:
            if tf.is_running(self.tournament):
                reply = Reply(False, 409, {}, f"a tournament is running (round {self.tournament.round}, {self.tournament.stage}); end it first")
                self.log_action("tournament-new", False, reply.error or "")
                return reply
            moment = datetime.now(timezone.utc)
            # Replacing a plan nobody has played yet keeps its id and time: the people who joined it stay in it
            # (membership is per tournament) and its uploads still count. After a played one, a new id.
            previous = self.current_plan() if self.tournament.stage == "idle" else None
            is_same = previous is not None and not previous.started_at and not previous.finished_at and not previous.hidden_at
            if is_same:
                tournament_id, created_at = previous.id, previous.created_at
            else:
                tournament_id = tp.unique_tournament_id(tp.new_tournament_id(moment), plans.get)
                created_at = moment.strftime("%Y-%m-%dT%H:%M:%SZ")
            plan = tp.parse_plan(raw, registry.slot_order, tournament_id, created_at)
            if isinstance(plan, tp.PlanRefusal):
                return Reply(False, plan.http_status, {}, plan.error)
            if not is_same:
                # A new tournament: save it first, so it is the registry's current one (people belong to a tournament:
                # the last one's people stay with it and never block the new one's teams).
                plans.save(plan)
            largest = max(registry.sizes().values(), default=0)
            if largest > plan.team_size:
                return Reply(False, 409, {}, f"a team already has {largest} people: pick a team size of at least {largest}, or clear the teams")
            try:
                registry.set_playing_teams(plan.teams)
                registry.set_team_size_max(plan.team_size)
                registry.set_empty_slot_mode(plan.empty_slots)
            except Exception as exc:  # RegistryError carries the reason
                if not is_same:
                    plans.hide(plan.id)  # never left behind as an open tournament
                return Reply(False, int(getattr(exc, "http_status", 409)), {}, str(exc))
            plans.save(plan)
            self.state = replace(self.state, phase="open", round_no=1, countdown_deadline=None)
            self.set_tournament(tf.Tournament(id=plan.id, stage="idle", rounds_total=plan.rounds, review_s=plan.review_s))
        self.log_action("tournament-new", True, f"tournament {plan.id} set up: {', '.join(plan.teams)}; {plan.rounds} rounds of "
                        f"{plan.match_min:g} + {plan.review_min:g} min; empty slots {plan.empty_slots}; up to {plan.team_size} per team")
        return Reply(True, 200, {"plan": plan.to_json()})

    def send_tournament_to_runner(self, tournament_id: str) -> Reply:
        """Every match: the tournament id and its match time cap. An older runner ignores the cap: say so."""
        limit = self.match_limit_min()
        reply = self.client.call("POST", "/tournament", {"id": tournament_id, "match_limit_min": limit})
        if reply.ok and not reply.stub and reply.payload.get("match_limit_min") != limit:
            self.log_action("tournament-cap", False, f"the runner did not take the {limit:g}-min match cap (it keeps "
                            f"{self._last_runner_status.get('match_limit_min', '?')} min): restart the runner with this version")
        return reply

    def game_speed(self) -> float:
        """The current plan's game speed, else the env's (ARENA_MATCH_SPEED; 16 = Max)."""
        plan = self.current_plan() if getattr(self, "plans", None) is not None else None
        return float(plan.game_speed) if plan is not None else float(getattr(self.settings, "match_speed", 16.0))

    def send_speed_to_runner(self) -> Reply:
        speed = self.game_speed()
        reply = self.client.call("POST", "/speed", {"speed": speed})
        if not reply.ok:
            self.log_action("tournament-speed", False, f"the runner did not take game speed {speed:g}: {self.failure_text('speed', reply)}")
        return reply

    def tournament_json(self) -> dict[str, Any]:
        with self._lock:
            out = tf.to_json(self.tournament, self.clock())
            match_started_at = self.tournament.match_started_at if self.tournament.stage == "match" else None
            elapsed_s = None if match_started_at is None else max(0.0, self.clock() - match_started_at)
        status = self._last_runner_status
        plan = self.current_plan()
        out["name"] = plan.name if plan is not None else ""
        out["next_round_mode"] = plan.next_round if plan is not None else "auto"
        out["match_id"] = status.get("match_id") or status.get("match")
        out["match_min"] = plan.match_min if plan is not None else float(getattr(self.settings, "match_min", 10.0))
        out["match_speed"] = self.game_speed()
        out["rounds_planned"] = plan.rounds if plan is not None else int(getattr(self.settings, "tournament_rounds", 0) or 0)
        out["runner_match_limit_min"] = status.get("match_limit_min")
        # The match's time cap left, for the admin countdown (approximate: a pause during the match is not taken off).
        out["match_left_s"] = None if elapsed_s is None else round(max(0.0, out["match_min"] * 60.0 - elapsed_s), 1)
        out["plan"] = plan.to_json() if plan is not None else None
        return out

    def revealed_through(self) -> int:
        with self._lock:
            return self.tournament.revealed_through

    def start_tournament(self) -> Reply:
        with self._lock:
            if tf.is_running(self.tournament):
                reply = Reply(False, 409, {}, f"a tournament is already running (round {self.tournament.round}, {self.tournament.stage})")
                self.log_action("tournament-start", False, reply.error or "")
                return reply
            # The plan made with 'New tournament' (if any) gives the id, rounds and times; else the env.
            plan = self.current_plan() if self.tournament.stage == "idle" else None
            plan = plan if plan is not None and not plan.started_at and not plan.finished_at else None
            tournament_id = plan.id if plan is not None else "T" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
            rounds_total = plan.rounds if plan is not None else int(self.settings.tournament_rounds)
            review_s = plan.review_s if plan is not None else float(self.settings.review_s)
            self.state = replace(self.state, phase="open", round_no=1, countdown_deadline=None)
        limit = plan.match_min if plan is not None else float(getattr(self.settings, "match_min", 10.0))  # env-only start: the env's cap
        reply = self.client.call("POST", "/tournament", {"id": tournament_id, "match_limit_min": limit})
        if reply.ok:
            reply = self.client.call("POST", "/config", {"auto_next_s": 0})
        if not reply.ok:
            self.log_action("tournament-start", False, self.failure_text("start", reply))
            return reply
        with self._lock:
            self.set_tournament(tf.started(tournament_id, rounds_total, review_s))
        if plan is not None:
            self.mark_plan("started_at")
        self.log_action("tournament-start", True, f"tournament {tournament_id}: {rounds_total} rounds, match cap "
                        f"{self.match_limit_min():g} min, review {review_s / 60:g} min")
        return self.start_tournament_match(1)

    def start_tournament_match(self, round_no: int) -> Reply:
        with self._lock:
            if self.state.phase != "open":
                self.state = replace(self.state, phase="open")
            self.state = replace(self.state, round_no=round_no, auto_next_s=0.0)
            self.set_tournament(tf.match_began(self.tournament, round_no, self.clock()))
        self.send_tournament_to_runner(self.tournament.id)  # every match: the runner may have restarted; carries the time cap
        self.send_speed_to_runner()  # every match too: a web or runner restart between rounds lost it (T20261218-133939 round 2 ran at 1x)
        reply = self.start_round("tournament")
        if not reply.ok:
            with self._lock:  # back to review with no time left: the next tick retries
                self.set_tournament(replace(self.tournament, stage="review", round=round_no - 1, review_deadline=self.clock() + 10.0))
        return reply

    def pause_tournament(self) -> Reply:
        with self._lock:
            stage = self.tournament.stage
            self.set_tournament(tf.paused(self.tournament, self.clock()))
        if stage == "match":
            return self.control("pause")
        self.log_action("tournament-pause", True, f"tournament paused ({stage})")
        return Reply(True, 200, {})

    def resume_tournament(self) -> Reply:
        with self._lock:
            stage = self.tournament.stage
            self.set_tournament(tf.resumed(self.tournament, self.clock()))
        if stage == "match":
            return self.control("resume")
        self.log_action("tournament-resume", True, f"tournament resumed ({stage})")
        return Reply(True, 200, {})

    def extend_review(self, seconds: float = tf.EXTEND_S) -> Reply:
        with self._lock:
            if self.tournament.stage != "review":
                reply = Reply(False, 409, {}, f"no review running (stage {self.tournament.stage})")
                self.log_action("tournament-extend", False, reply.error or "")
                return reply
            self.set_tournament(tf.extended(self.tournament, self.clock(), seconds))
            left = tf.review_left(self.tournament, self.clock()) or 0.0
        self.log_action("tournament-extend", True, f"review extended by {seconds:g}s; {left:.0f}s left")
        return Reply(True, 200, {})

    def next_match_now(self) -> Reply:
        with self._lock:
            if self.tournament.stage != "review":
                reply = Reply(False, 409, {}, f"the next match starts from a review (stage {self.tournament.stage}); to stop a running match use End match")
                self.log_action("tournament-next", False, reply.error or "")
                return reply
            self.set_tournament(tf.review_skipped(self.tournament, self.clock()))
            round_no = tf.next_round(self.tournament)
        self.log_action("tournament-next", True, f"review skipped; match {round_no} starting now")
        return self.start_tournament_match(round_no)

    def end_tournament(self) -> Reply:
        with self._lock:
            stage = self.tournament.stage
            if not tf.is_running(self.tournament):
                reply = Reply(False, 409, {}, f"no tournament running (stage {stage})")
                self.log_action("tournament-end", False, reply.error or "")
                return reply
            self.set_tournament(tf.finished(self.tournament))
        if stage == "match":
            self.control("end")
        self.log_action("tournament-end", True, f"tournament {self.tournament.id} ended by admin after round {self.tournament.round}")
        return Reply(True, 200, {})

    def tick_tournament(self) -> None:
        """Every second while a tournament runs: notice the end of the match, run the review countdown."""
        status = self.client.call("GET", "/status")
        if status.ok and not status.stub:
            self._last_runner_status = status.payload
        with self._lock:
            tournament = self.tournament
            runner_round = int(status.payload.get("round") or 0) if status.ok else -1
            if tournament.stage == "match" and status.ok and status.payload.get("phase") == "ended" and runner_round == tournament.round:
                self.set_tournament(tf.match_ended(tournament, self.clock()))
                self.state = rd.open_next_round(self.state, self.now_iso())
                ended = self.tournament
            else:
                ended = None
            step = tf.next_step(self.tournament, self.clock())
            if step == "start_match" and self.is_manual_next_round():
                step = "none"  # manual mode: the review waits for the admin's 'Start round N' (POST /api/admin/tournament/next)
            round_no = tf.next_round(self.tournament)
        if ended is not None:
            round_publish.launch(ended.id, ended.round, self.vault.dirs.root.parent / "round-publish.log")  # in the background
            winner = status.payload.get("winner")
            if ended.stage == "finished":
                self.log_action("tournament-finished", True, f"round {ended.round} over (winner {winner or 'none'}); tournament finished")
            else:
                self.log_action("round-review", True, f"round {ended.round} over (winner {winner or 'none'}); everything revealed; "
                                f"match {round_no} starts in {ended.review_s:g}s")
        if step == "start_match":
            self.start_tournament_match(round_no)

    def tick(self) -> None:
        """Called every second. Runs the tournament, or (no tournament) the legacy auto-start countdown."""
        if (self._last_runner_status.get("scrimmage") or {}).get("enabled"):
            self.push_scrimmage_pins()
        if self.is_tournament_mode and tf.is_running(self.tournament):
            self.tick_tournament()
            return
        if self.is_tournament_mode:
            return  # the admin starts the tournament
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
        out["tournament"] = self.tournament_json()
        return out
