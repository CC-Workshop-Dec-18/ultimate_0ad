"""In-memory latest snapshot, browser clients, and admin control stubs."""

from __future__ import annotations

import logging

import asyncio
import gzip
import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import WebSocket

from web.config import KeyRecord, Settings, default_deaths_file
from web.control import overlay_control
from web.deaths import (
    DeathBook,
    project_kill_ledger,
    build_kill_ledger,
    book_from_json,
    book_to_json,
    fix_soldier_plural,
    is_placeholder_match,
    kills_from_counts,
    match_id_of,
    merge_kills,
    union_kills,
    new_sim,
    recase_team_names,
    rewrite_unknown_kill,
    runner_run_id,
    soldiers_phrase,
    display_team_name,
    drop_superseded_losses,
    is_loss_line,
    resolve_killer_name,
    overlay_stats,
    parse_t,
    sim_t,
    snap_t,
    with_snapshot,
)
from web.events import EventBook, event_to_json, feed_from_events, with_snapshot as with_events
from web.fog import FOG_KEY, FogBook, fog_to_json, with_fog
from web.feed import is_rare_feed
from web.filter import admin_state, dump_admin, dump_spectator, dump_team, match_status, spectator_state, team_state
from web.maps import map_name_of
from web.keys import admin_record, spectator_record
from web.nodes import NodeBook, apply_to_snap, payloads_of, with_payloads
from web.models import Member


log = logging.getLogger("arena.web")
# /ws sends each client at most this many snapshots a second (newest wins); ARENA_WS_MAX_HZ.
WS_MAX_HZ = 4.0
VIEW_GZIP_LEVEL = 5
# Distinct viewer kinds cached per snapshot (public, admin, one per team): more are built per request.
MAX_CACHED_VIEWS = 64

class ControlBus:
    """Admin stubs share this with the in-process fake publisher."""

    def __init__(self) -> None:
        self.paused = False
        self.speed = 1.0
        self.benched: set[int] = set()
        self.status = "running"
        self.members: dict[int, list[Member]] = {}
        self.events: list[dict[str, Any]] = []

    def note(self, kind: str, text: str, t: float = 0, player: int | None = None, team: str | None = None) -> dict[str, Any]:
        ev = {"t": t, "kind": kind, "text": text, "player": player, "team": team}
        self.events.append(ev)
        self.events = self.events[-80:]
        return ev


@dataclass(frozen=True)
class ViewBody:
    """One viewer's live view of one snapshot, serialised once: the JSON text, its bytes and gzip, an ETag."""

    version: int
    text: str
    body: bytes
    gzip_body: bytes
    etag: str


def view_body_of(view: Mapping[str, Any], version: int) -> ViewBody:
    """Pure: the wire form of a view (the same compact JSON `send_json` and `JSONResponse` write)."""
    text = json.dumps(view, ensure_ascii=False, separators=(",", ":"), allow_nan=True)
    body = text.encode()
    return ViewBody(version, text, body, gzip.compress(body, VIEW_GZIP_LEVEL, mtime=0),
                    '"' + hashlib.blake2b(body, digest_size=12).hexdigest() + '"')


def view_cache_key(key_record: KeyRecord) -> tuple[str, str, int | None]:
    """Pure: viewers who get the same view share one entry (a team's fogged view is only ever its own)."""
    return (key_record.role, key_record.slug, key_record.player)


class ClientFeed:
    """Edge: one /ws client's sender. `wake` is set on each new snapshot; the pump sends the newest view."""

    def __init__(self, key_record: KeyRecord) -> None:
        self.key_record = key_record
        self.wake = asyncio.Event()
        self.loop = asyncio.get_running_loop()
        self.sent_version = -1
        self.task: asyncio.Task[None] | None = None

    def notify(self) -> None:
        self.loop.call_soon_threadsafe(self.wake.set)


class Store:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._full: dict[str, Any] | None = None
        self.version = 0
        self._views: dict[tuple[str, str, int | None], ViewBody | None] = {}
        self.control = ControlBus()
        self.clients: dict[WebSocket, KeyRecord] = {}
        self.feeds: dict[WebSocket, ClientFeed] = {}
        self.ws_min_gap_s = 1.0 / max(0.1, float(getattr(settings, "ws_max_hz", WS_MAX_HZ) or WS_MAX_HZ))
        self.lock = asyncio.Lock()
        self.deaths_path = Path(getattr(settings, "deaths_path", None) or default_deaths_file())
        self._persisted_kills: list[dict[str, Any]] = []
        self._deaths_from_disk = False
        self.deaths = self._load_deaths()
        self.chronicle = EventBook()
        self.nodes = NodeBook()
        self.fog = FogBook()
        self._kill_covered: dict[int, int] = {}

    @property
    def full(self) -> dict[str, Any] | None:
        return self._full

    @full.setter
    def full(self, value: dict[str, Any] | None) -> None:
        """A new snapshot: every serialised view of the old one is dropped (built again on first use)."""
        self._full = value
        self.version += 1
        self._views = {}

    def view_body(self, key_record: KeyRecord) -> ViewBody | None:
        """`view_for` serialised once per snapshot and viewer kind, shared by every request and socket."""
        cache_key = view_cache_key(key_record)
        version = self.version
        views = self._views
        if key_record.role == "admin":  # also shows pause, speed and benches, which change between snapshots
            view = self.view_for(key_record)
            return view_body_of(view, version) if view is not None else None
        if cache_key in views:
            return views[cache_key]
        view = self.view_for(key_record)
        body = view_body_of(view, version) if view is not None else None
        if len(views) < MAX_CACHED_VIEWS:
            views[cache_key] = body
        return body

    def player_keys(self) -> dict[int, str]:
        """Player id -> that team's key, by the CURRENT snapshot's seating (not the keys' stored players)."""
        seated = seats(self.full)
        return {seated[r.slug]: r.key for r in self.settings.keys.values() if r.role == "team" and r.slug in seated}

    def apply_snap(self, msg: dict[str, Any]) -> dict[str, Any]:
        """Accept a full spectator snap (`teams` or WS2 `factions`) or a SPEC 4.4 object (`me`)."""
        msg = _normalize_runner_snap(msg)
        if msg.get("me") and not msg.get("teams"):
            # Per-team push from WS4: stash under teams[player] and rebuild a full snap.
            me = msg["me"]
            player = int(me["player"])
            full = dict(self.full or {"match": msg.get("match", "A"), "t": 0, "step": 0, "teams": [], "feed": [], "kills": [], "visibility": {}, "map": {}})
            teams = [t for t in full.get("teams") or [] if int(t["player"]) != player]
            teams.append(
                {
                    "player": player,
                    "team": me.get("team"),
                    "name": me.get("team"),
                    "civ": me.get("civ"),
                    "color": "#888",
                    "res": me.get("res") or {},
                    "pop": me.get("pop") or 0,
                    "popLimit": me.get("popLimit") or 0,
                    "phase": me.get("phase") or "village",
                    "diplomacy": msg.get("diplomacy") or {},
                    "units": msg.get("units") or [],
                    "buildings": msg.get("buildings") or [],
                    "stats": msg.get("stats") or {},
                    "state": "active",
                    "bot": msg.get("bot"),
                }
            )
            t = snap_t(msg) or sim_t(full)
            full.update({"t": t, "step": msg.get("step", full.get("step")), "match": msg.get("match", full.get("match")), "teams": teams})
            if msg.get("feed"):
                full["feed"] = msg["feed"]
            if msg.get("rejects"):
                kept = [r for r in (full.get("rejects") or []) if r.get("player") != player]
                kept.extend(list(msg["rejects"]))
                full["rejects"] = kept[-80:]
            vis = dict(full.get("visibility") or {})
            vis[str(player)] = {
                str(e["id"]): ("fogged" if e.get("fogged") else "visible") for e in msg.get("visible_enemies") or []
            }
            full["visibility"] = vis
            self.full = self._fold_deaths(full)
            return self.full
        snap = dict(msg)
        snap.pop("type", None)
        prev = self.full
        clock = snap_t(snap)
        incoming_match = match_id_of(snap) or str(snap.get("match") or (prev or {}).get("match") or "")
        step_n = parse_t(snap["step"]) if snap.get("step") is not None else None
        rewind = prev is not None and new_sim(
            str(self.deaths.match or prev.get("match") or ""),
            parse_t((prev or {}).get("t")),
            incoming_match,
            clock,
            book_step=parse_t((prev or {}).get("step")) or self.deaths.step,
            step=step_n,
        )
        if rewind:
            self._persisted_kills = []
            self.chronicle = EventBook()
            self.nodes = NodeBook()
            self.fog = FogBook()
            self._kill_covered = {}
            if clock > 0:
                snap["t"] = clock
            else:
                snap["t"] = sim_t(snap)
        elif clock > 0:
            snap["t"] = clock
        else:
            snap["t"] = max(sim_t(snap), sim_t(prev))
        self.nodes = with_payloads(self.nodes, payloads_of(snap))
        snap = apply_to_snap(snap, self.nodes)
        same_run = prev is not None and (
            is_placeholder_match(incoming_match)
            or is_placeholder_match(str(prev.get("match") or ""))
            or incoming_match == str(prev.get("match") or "")
        )
        if prev and not rewind and same_run:
            if not snap.get("kills") and (prev.get("kills") or self._persisted_kills):
                snap["kills"] = list(prev.get("kills") or self._persisted_kills)
            if not snap.get("rejects") and prev.get("rejects"):
                snap["rejects"] = list(prev["rejects"])
            if not snap.get("errors") and prev.get("errors"):
                snap["errors"] = list(prev["errors"])
            prev_feed = list(prev.get("feed") or [])
            if prev_feed:
                feed = list(snap.get("feed") or [])
                seen = {(e.get("t"), e.get("text")) for e in feed}
                for e in prev_feed:
                    key = (e.get("t"), e.get("text"))
                    if key in seen:
                        continue
                    seen.add(key)
                    feed.append(e)
                snap["feed"] = feed[:120]
        if self.control.events:
            feed = list(snap.get("feed") or [])
            for ev in self.control.events:
                if ev not in feed:
                    feed.insert(0, ev)
            snap["feed"] = feed[:120]
        if self.control.paused:
            snap["status"] = "paused"
        elif self.control.status:
            snap.setdefault("status", self.control.status)
        self.full = self._fold_deaths(snap)
        if self.full is not None:
            st = match_status(self.full)
            if self.control.paused and st != "ended":
                st = "paused"
            self.full["status"] = st
        return self.full

    def apply_event(self, msg: dict[str, Any]) -> dict[str, Any]:
        """Fold a runner `type:event` (or kill/reject frame) into kills, rejects, and feed."""
        ev = dict(msg.get("event") or msg)
        ev.pop("type", None)
        kind = str(ev.get("kind") or msg.get("kind") or "runner").lower()
        event_t = parse_t(ev["t"] if ev.get("t") is not None else ev.get("t_game"))
        prev_t = sim_t(self.full)
        t = event_t if event_t > 0 else prev_t
        text = str(ev.get("text") or "")
        player = ev.get("player")
        team = ev.get("team")
        full = dict(
            self.full
            or {
                "match": ev.get("match") or "A",
                "t": t,
                "step": 0,
                "teams": [],
                "feed": [],
                "kills": [],
                "rejects": [],
                "errors": [],
            }
        )
        if t > 0:
            full["t"] = max(parse_t(full.get("t")), t)
        feed_item: dict[str, Any] = {"t": t, "kind": kind, "text": text, "player": player, "team": team}
        if kind in ("kill", "killed") or ev.get("killer"):
            feed_item["kind"] = "kill"
            teams = list(full.get("teams") or [])
            text = recase_team_names(rewrite_unknown_kill(text), teams)
            victim_name = display_team_name(teams, str(ev.get("victim") or ""))
            killer_name = resolve_killer_name(
                teams,
                killer=str(ev.get("killer") or ""),
                victim=str(ev.get("victim") or victim_name or ""),
                team=str(team or ""),
                player=player if player is not None else None,
            )
            if killer_name and (not text or is_loss_line(text)):
                text = f"{killer_name} killed {soldiers_phrase(1, victim_name or 'a soldier')}"
            elif not text:
                text = f"{soldiers_phrase(1, victim_name)} lost"
            feed_item["text"] = text
            kill = {
                "t": t,
                "killer": killer_name,
                "victim": victim_name or str(ev.get("victim") or ""),
                "text": text,
                "player": player,
                "team": team,
            }
            rest = [k for k in (full.get("kills") or []) if k.get("text") != kill["text"] or k.get("t") != t]
            full["kills"] = drop_superseded_losses([kill, *rest])[:40]
        if (
            kind in ("reject", "rejected")
            or ev.get("rejected")
            or ev.get("source") in ("bot", "order")
        ):
            feed_item["kind"] = "reject"
            feed_item["rejected"] = True
            feed_item["source"] = ev.get("source") or "order"
            feed_item["error"] = ev.get("error") or text
            if not feed_item["text"]:
                feed_item["text"] = str(feed_item["error"])
            item = {
                "t": t,
                "source": feed_item["source"],
                "error": feed_item["error"],
                "team": team,
                "player": player,
                "sha": ev.get("sha"),
                "step": ev.get("step"),
            }
            rest = [
                r
                for r in (full.get("rejects") or [])
                if not (r.get("player") == player and r.get("error") == item["error"])
            ]
            full["rejects"] = [item, *rest][:80]
            full["errors"] = list(full["rejects"])
        rest_feed = [
            e for e in (full.get("feed") or []) if (e.get("t"), e.get("text")) != (feed_item["t"], feed_item["text"])
        ]
        if feed_item.get("text"):
            full["feed"] = drop_superseded_losses([feed_item, *rest_feed])[:120]
        if full.get("kills"):
            self._persisted_kills = list(full["kills"])[:40]
        return self.apply_snap(full)

    def _load_deaths(self) -> DeathBook:
        self._persisted_kills = []
        path = self.deaths_path
        if not path.exists():
            return DeathBook()
        try:
            raw = json.loads(path.read_text())
            loaded: list[dict[str, Any]] = []
            for k in raw.get("kills") or []:
                row = dict(k)
                if row.get("text"):
                    row["text"] = fix_soldier_plural(str(row["text"]))
                if str(row.get("killer") or "").lower() in ("unknown", "someone"):
                    row["killer"] = ""
                loaded.append(row)
            self._persisted_kills = loaded
            book = book_from_json(raw)
            self._deaths_from_disk = bool(book.t or book.counts or book.dead_ids or self._persisted_kills)
            return book
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            self._persisted_kills = []
            self._deaths_from_disk = False
            return DeathBook()

    def _save_deaths(self) -> None:
        path: Path = self.deaths_path
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            blob = book_to_json(self.deaths)
            blob["kills"] = self._persisted_kills
            path.write_text(json.dumps(blob) + "\n")
        except OSError:
            pass

    def _fold_deaths(self, snap: dict[str, Any]) -> dict[str, Any]:
        """Standings killed/lost come from vanished units, not leftover 0 stats."""
        teams = list(snap.get("teams") or [])
        if not teams:
            return snap
        prev = self.deaths
        t = sim_t(snap)
        match = match_id_of(snap) or str(snap.get("match") or "")
        from_disk = self._deaths_from_disk
        step_n = parse_t(snap["step"]) if snap.get("step") is not None else None
        reset = new_sim(
            prev.match,
            prev.t,
            match,
            t,
            from_disk=from_disk,
            book_step=prev.step,
            step=step_n,
        )
        self.deaths = with_snapshot(
            self.deaths,
            teams,
            match,
            t=t,
            from_disk=from_disk,
            step=step_n,
            kills=list(snap.get("kills") or []),
        )
        self._deaths_from_disk = False
        if reset:
            self._persisted_kills = []
            self.chronicle = EventBook()
            self.fog = FogBook()
            self._kill_covered = {}
        out = dict(snap)
        self.fog = with_fog(self.fog, out)
        out[FOG_KEY] = fog_to_json(self.fog)
        rid = runner_run_id(snap)
        if rid:
            out["run_id"] = rid
        else:
            out.pop("run_id", None)
        map_size = float((out.get("map") or {}).get("size") or out.get("mapSize") or 320)
        ranked = overlay_stats(teams, self.deaths, kills=out.get("kills"), feed=out.get("feed"))
        out["teams"] = overlay_control(ranked, map_size)
        incoming = list(out.get("kills") or [])
        if reset:
            incoming = [k for k in incoming if float(k.get("t") or 0) + 0.05 >= t]
            self._kill_covered = {}
        elif self._persisted_kills:
            incoming = union_kills(self._persisted_kills, incoming)
        elif not incoming:
            incoming = list(self._persisted_kills)
        kills = merge_kills(incoming, self.deaths.last_events, out["teams"], t)
        if not any(str(k.get("text") or "").strip() for k in kills):
            kills = kills_from_counts(self.deaths, out["teams"], t)
        loss_rows = [k for k in kills if is_loss_line(str(k.get("text") or ""))]
        ledger = build_kill_ledger(
            kills,
            out["teams"],
            t,
            fill_gaps=not self.deaths.pending,
        )
        kills = ledger.kills() + loss_rows
        covered: dict[int, int] = {}
        for ln in ledger.lines:
            if ln.player is None:
                continue
            pid = int(ln.player)
            covered[pid] = covered.get(pid, 0) + int(ln.n)
        self._kill_covered = covered
        if kills:
            self._persisted_kills = kills[:40]
        else:
            kills = list(self._persisted_kills)
        out["kills"] = kills
        self.chronicle = with_events(self.chronicle, out, self.deaths.last_events)
        ev_json = [event_to_json(e) for e in self.chronicle.events]
        out["events"] = ev_json
        extra_feed = feed_from_events(self.chronicle.events)

        def _fk(e: dict[str, Any]) -> tuple[float, str]:
            return (float(e.get("t") or 0), fix_soldier_plural(str(e.get("text") or "")))

        seen = {_fk(e) for e in (out.get("feed") or []) if isinstance(e, dict)}
        feed = [e for e in (out.get("feed") or []) if isinstance(e, dict) and is_rare_feed(e)]
        collapsed: list[dict[str, Any]] = []
        keep: set[tuple[float, str]] = set()
        for e in feed:
            key = _fk(e)
            if key in keep:
                continue
            keep.add(key)
            collapsed.append(e)
        feed = collapsed
        seen = set(keep)
        for e in extra_feed:
            if not is_rare_feed(e):
                continue
            key = _fk(e)
            if key in seen:
                continue
            seen.add(key)
            feed.append(e)
        for k in out.get("kills") or []:
            if not isinstance(k, dict) or not str(k.get("text") or "").strip():
                continue
            row = {
                "id": k.get("id") or "",
                "t": k.get("t") or 0,
                "kind": str(k.get("kind") or "kill"),
                "text": k.get("text"),
                "team": k.get("killer") or k.get("team"),
                "player": k.get("player"),
                "killer": k.get("killer"),
                "victim": k.get("victim"),
            }
            if not is_rare_feed(row):
                continue
            key = _fk(row)
            if key in seen:
                continue
            seen.add(key)
            feed.append(row)
        if reset:
            feed = [e for e in feed if float(e.get("t") or 0) + 0.05 >= t]
        feed, kills, ev_json = project_kill_ledger(
            feed,
            out.get("kills"),
            ev_json,
            out["teams"],
            t,
            match=str(out.get("match") or ""),
            fill_gaps=not self.deaths.pending,
        )
        out["feed"] = feed[:120]
        out["kills"] = kills[:40]
        out["events"] = ev_json
        if out.get("kills"):
            self._persisted_kills = list(out["kills"])[:40]
        from web.rejects import all_rejects, reject_to_json

        errs = [reject_to_json(r) for r in all_rejects(out).rejects]
        seen_err = {(e.get("t"), e.get("error")) for e in errs}
        for e in self.chronicle.events:
            if e.kind != "reject":
                continue
            data = dict(e.data)
            blob = {
                "t": e.t,
                "source": data.get("source") or "order",
                "error": data.get("error") or e.text,
                "team": e.team,
                "player": e.player,
                "step": e.step,
            }
            key = (blob["t"], blob["error"])
            if key in seen_err:
                continue
            seen_err.add(key)
            errs.append(blob)
        out["errors"] = errs
        out["rejects"] = list(out.get("rejects") or errs)
        m = dict(out.get("map") or {})
        label = map_name_of(out)
        if label:
            m["name"] = label
        if m:
            out["map"] = m
        if (
            self.deaths.counts != prev.counts
            or self.deaths.dead_ids != prev.dead_ids
            or self.deaths.match != prev.match
            or kills
        ):
            self._save_deaths()
        return out

    def view_for(self, key_record: KeyRecord) -> dict[str, Any] | None:
        full = self.full
        if not full:
            return None
        if key_record.role == "spectator":
            return {"type": "snap", "role": "spectator", **dump_spectator(spectator_state(full))}
        if key_record.role == "admin":
            spec = spectator_record(self.settings)
            return {
                "type": "snap",
                "role": "admin",
                **dump_admin(
                    admin_state(
                        full,
                        keys=self.player_keys(),
                        spectator_key=spec.key if spec else "",
                        members=self.control.members,
                        benched=self.control.benched,
                        paused=self.control.paused,
                        speed=self.control.speed,
                    )
                ),
            }
        if key_record.role == "team":
            player = seat_of(full, key_record.slug, key_record.player)
            if player is None:
                return None  # this team is not playing in the current match
            return {"type": "snap", "role": "team", **dump_team(team_state(full, player))}
        return None

    def is_seated(self, slug: str, stored_player: int | None = None) -> bool:
        return seat_of(self.full, slug, stored_player) is not None

    async def register(self, websocket: WebSocket, key_record: KeyRecord) -> None:
        """Send the current view, then start this client's pump (it sends each newer snapshot)."""
        self.clients[websocket] = key_record
        feed = ClientFeed(key_record)
        self.feeds[websocket] = feed
        body = self.view_body(key_record)
        if body is not None:
            feed.sent_version = body.version
            await websocket.send_text(body.text)
        feed.task = asyncio.create_task(self._pump(websocket, feed), name="ws-pump")

    def drop(self, websocket: WebSocket) -> None:
        self.clients.pop(websocket, None)
        feed = self.feeds.pop(websocket, None)
        if feed is not None and feed.task is not None and feed.task is not asyncio.current_task():
            feed.task.cancel()

    async def _pump(self, websocket: WebSocket, feed: ClientFeed) -> None:
        """Newest view only, at most `ws_max_hz` a second: a slow client skips frames and never holds
        up ingest or the other clients (the old broadcast awaited every send in turn)."""
        try:
            while websocket in self.feeds:
                await feed.wake.wait()
                feed.wake.clear()
                body = self.view_body(feed.key_record)
                if body is None or body.version == feed.sent_version:
                    continue
                feed.sent_version = body.version
                await websocket.send_text(body.text)
                await asyncio.sleep(self.ws_min_gap_s)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — a closed socket: forget the client
            self.drop(websocket)

    async def broadcast(self) -> None:
        """Wake every client's pump; each sends the newest snapshot when it is ready. Never waits on a send."""
        for feed in list(self.feeds.values()):
            feed.notify()


def _normalize_runner_snap(msg: dict[str, Any]) -> dict[str, Any]:
    """WS2 publishes spectator envelopes with `factions` + `mapSize`."""
    out = dict(msg)
    out.pop("type", None)
    if isinstance(out.get("players"), dict) and out["players"] and not out.get("teams") and not out.get("factions"):
        # `python -m runner` (runner/publish.py) sends {"players": {"<pid>": SPEC 4.4 view}}.
        from web.config import TEAM_DEFS

        roster = {d.slug: d for d in TEAM_DEFS}
        factions = []
        for pid, view in sorted(out["players"].items(), key=lambda kv: int(kv[0])):
            view = dict(view or {})
            me = view.get("me") or {}
            slug = me.get("team") or ""
            d = roster.get(slug)
            factions.append({
                **view,
                "player": int(pid),
                "slug": slug,
                "name": view.get("name") or (d.name if d else slug),
                "color": view.get("color") or (d.color if d else "#888888"),
                "civ": me.get("civ") or (d.civ if d else ""),
            })
        out["factions"] = factions
    if out.get("factions") and not out.get("teams"):
        teams = []
        for f in out["factions"]:
            me = f.get("me") or {}
            teams.append(
                {
                    "player": f.get("player") or me.get("player"),
                    "team": f.get("slug") or f.get("team") or me.get("team"),
                    "name": f.get("name") or f.get("slug") or me.get("team"),
                    "civ": f.get("civ") or me.get("civ") or "",
                    "color": f.get("color") or "#888888",
                    "res": me.get("res") or f.get("res") or {},
                    "pop": me.get("pop") or f.get("pop") or 0,
                    "popLimit": me.get("popLimit") or f.get("popLimit") or 0,
                    "phase": me.get("phase") or f.get("phase") or "village",
                    "diplomacy": f.get("diplomacy") or {},
                    "units": f.get("units") or [],
                    "buildings": f.get("buildings") or [],
                    "stats": f.get("stats") or me.get("stats") or {},
                    "state": f.get("state") or "active",
                    "bot": f.get("bot"),
                    "rejects": f.get("rejects") or [],
                }
            )
        out["teams"] = teams
        if "map" not in out:
            out["map"] = {
                "size": out.get("mapSize") or 320,
                "name": out.get("mapName") or "",
                "scenery": out.get("scenery") or [],
            }
    if out.get("errors") and not out.get("rejects"):
        out["rejects"] = list(out["errors"])
    elif out.get("rejects") and not out.get("errors"):
        out["errors"] = list(out["rejects"])
    m = out.get("map")
    if isinstance(m, dict):
        label = map_name_of(out)
        if label:
            m = dict(m)
            m["name"] = label
            out["map"] = m
    t = snap_t(out)
    if t > 0:
        out["t"] = t
    return out


def seats(full: Mapping[str, Any] | None) -> dict[str, int]:
    """Pure: team slug -> player id in THIS snapshot. Seating changes between matches (Rome is player 3 of 8,
    then player 1 of 2), so this, never a key record's stored player, says which player a team is."""
    out: dict[str, int] = {}
    for t in (full or {}).get("teams") or []:
        slug = str(t.get("team") or t.get("slug") or "")
        try:
            player = int(t.get("player"))
        except (TypeError, ValueError):
            continue
        if slug and slug not in out:
            out[slug] = player
    return out


def seat_of(full: Mapping[str, Any] | None, slug: str, stored_player: int | None = None) -> int | None:
    """Pure: the team's player in this snapshot, or None when it is not playing. Only a snapshot that names no
    slugs at all (an old runner) falls back to the stored player, and only if that player is in it."""
    seated = seats(full)
    if seated:
        return seated.get(slug)
    players = {int(t["player"]) for t in (full or {}).get("teams") or [] if str(t.get("player", "")).lstrip("-").isdigit()}
    return stored_player if stored_player in players else None
