"""Server-side fog and team filtering. Browsers never see a rival's numbers."""

from __future__ import annotations

from typing import Any

from web.deaths import drop_superseded_losses, fix_soldier_plural, is_kill_credit_line, is_loss_line, recase_team_names, sim_t
from web.fog import FOG_KEY, fold_fog, last_seen_for
from web.feed import is_rare_feed, rare_feed_items, team_may_see_feed
from web.events import FEED_KINDS, ArenaEvent, event_to_json, events_for_player
from web.labels import (
    collect_hq_badges,
    counted_force,
    counted_seen,
    force_to_json,
    legend_to_json,
    resource_labels_to_json,
)
from web.maps import map_name_of
from web.rejects import all_rejects, feed_item_for_reject, reject_to_json, team_rejects
from web.models import (
    AdminState,
    AdminTeam,
    BotStatus,
    Building,
    FeedItem,
    KillEvent,
    MapInfo,
    Me,
    Member,
    Resources,
    ScoreboardRow,
    SpectatorState,
    SpectatorTeam,
    Standing,
    TeamState,
    Unit,
    VisibleEnemy,
)


def _as_dict(snap: Any) -> dict[str, Any]:
    if hasattr(snap, "model_dump"):
        return snap.model_dump()
    return dict(snap)


def _teams(full: dict[str, Any]) -> list[dict[str, Any]]:
    return list(full.get("teams") or [])


def _team_state(team: dict[str, Any]) -> str:
    return str(team.get("state") or "active").lower()


def match_status(full: dict[str, Any]) -> str:
    """Runner end, a team won, or all-but-one defeated. A victory feed line is not enough."""
    teams = _teams(full)
    raw = str(full.get("status") or "").strip().lower()
    winners = [t for t in teams if _team_state(t) == "won"]
    defeated = [t for t in teams if _team_state(t) in ("defeated", "dead", "eliminated")]
    if raw in ("ended", "over", "finished", "complete"):
        return "ended"
    if winners:
        return "ended"
    if teams and defeated and len(teams) - len(defeated) <= 1:
        return "ended"
    if raw == "paused":
        return "paused"
    if raw == "lobby":
        return "lobby"
    return raw or "running"


def match_winner_name(full: dict[str, Any]) -> str:
    for t in _teams(full):
        if _team_state(t) == "won":
            return str(t.get("name") or t.get("team") or "").strip()
    for blob in (full.get("feed") or []), (full.get("events") or []):
        for e in blob:
            if not isinstance(e, dict) or str(e.get("kind") or "").lower() != "victory":
                continue
            name = str(e.get("team") or e.get("text") or "").strip()
            if name:
                return name.replace(" wins", "").replace(" won", "").strip()
    return ""


def _team(full: dict[str, Any], player: int) -> dict[str, Any] | None:
    for t in _teams(full):
        if int(t["player"]) == player:
            return t
    return None


def _vis_for(full: dict[str, Any], player: int) -> dict[str, str]:
    vis = full.get("visibility") or {}
    raw = vis.get(str(player))
    if raw is None:
        raw = vis.get(player)
    if not raw:
        return {}
    return {str(k): v for k, v in raw.items()}


def _military(team: dict[str, Any]) -> int:
    n = 0
    for u in team.get("units") or []:
        cls = u.get("cls") or []
        kind = u.get("kind") or ""
        if any(c in ("infantry", "cavalry", "siege", "ship", "ranged", "melee") for c in cls):
            n += 1
        elif kind in ("infantry", "cavalry", "siege"):
            n += 1
    return n


def _team_aliases(team: dict[str, Any]) -> set[str]:
    out = {
        str(team.get("team") or "").strip().lower(),
        str(team.get("name") or "").strip().lower(),
        str(team.get("civ") or "").strip().lower(),
        str(team.get("slug") or "").strip().lower(),
    }
    out.discard("")
    return out


def _with_actor(raw: dict[str, Any], teams: list[dict[str, Any]]) -> dict[str, Any]:
    """Fill player/team from killer slug or leading name in the text."""
    row = dict(raw)
    roster = [t for t in teams if isinstance(t, dict)]
    hit: dict[str, Any] | None = None
    pid = row.get("player")
    if pid is not None:
        try:
            want = int(pid)
        except (TypeError, ValueError):
            want = None
        if want is not None:
            for t in roster:
                try:
                    if int(t["player"]) == want:
                        hit = t
                        break
                except (KeyError, TypeError, ValueError):
                    continue
    slug = str(row.get("team") or row.get("killer") or "").strip().lower()
    if hit is None and slug:
        for t in roster:
            if slug in _team_aliases(t):
                hit = t
                break
    text = str(row.get("text") or "").strip().lower()
    if hit is None and text:
        ranked = sorted(roster, key=lambda t: max((len(a) for a in _team_aliases(t)), default=0), reverse=True)
        for t in ranked:
            aliases = sorted(_team_aliases(t), key=len, reverse=True)
            if any(text.startswith(a) or text.startswith(a + " ") for a in aliases):
                hit = t
                break
    if hit is not None:
        if row.get("player") is None:
            try:
                row["player"] = int(hit["player"])
            except (KeyError, TypeError, ValueError):
                pass
        if not row.get("team"):
            row["team"] = hit.get("team") or hit.get("name")
    return row


def _feed_item(raw: dict[str, Any], teams: list[dict[str, Any]] | None = None) -> FeedItem:
    row = dict(raw)
    if teams is not None:
        row = _with_actor(row, teams)
    if row.get("text"):
        row["text"] = recase_team_names(fix_soldier_plural(str(row["text"])), teams)
    return FeedItem.model_validate(row)


def _is_victory_row(raw: dict[str, Any]) -> bool:
    kind = str(raw.get("kind") or "").lower()
    text = str(raw.get("text") or "").lower()
    return kind == "victory" or " wins" in f" {text}" or "victorious" in text


def _feed_key(raw: dict[str, Any]) -> tuple[Any, ...]:
    text = fix_soldier_plural(str(raw.get("text") or ""))
    if _is_victory_row(raw):
        return ("victory",)
    return (float(raw.get("t") or 0), text)


def _collapse_feed(items: list[Any]) -> list[dict[str, Any]]:
    """One row per key. Victory is a single slot; keep the latest t."""
    best: dict[tuple[Any, ...], dict[str, Any]] = {}
    order: list[tuple[Any, ...]] = []
    for e in items:
        if not isinstance(e, dict):
            continue
        key = _feed_key(e)
        prev = best.get(key)
        if prev is None:
            best[key] = e
            order.append(key)
            continue
        if float(e.get("t") or 0) >= float(prev.get("t") or 0):
            merged = dict(e)
            if prev.get("id") and not merged.get("id"):
                merged["id"] = prev["id"]
            best[key] = merged
        elif e.get("id") and not prev.get("id"):
            kept = dict(prev)
            kept["id"] = e["id"]
            best[key] = kept
    return [best[k] for k in order]


def _kill_as_feed(k: dict[str, Any]) -> dict[str, Any]:
    """Same kill credit on the feed, including the ledger id so the killfeed can dedupe."""
    return {
        "id": k.get("id") or "",
        "t": k.get("t") or 0,
        "kind": "kill",
        "text": k.get("text"),
        "team": k.get("killer") or k.get("team"),
        "player": k.get("player"),
        "killer": k.get("killer"),
        "victim": k.get("victim"),
        "step": k.get("step"),
    }


def _kill_item(raw: dict[str, Any]) -> KillEvent:
    row = dict(raw)
    if row.get("text"):
        row["text"] = fix_soldier_plural(str(row["text"]))
    return KillEvent.model_validate(row)


def _kills_for(full: dict[str, Any], player: int | None = None, slug: str = "", name: str = "") -> list[KillEvent]:
    out: list[KillEvent] = []
    for k in drop_superseded_losses(list(full.get("kills") or [])):
        if not isinstance(k, dict):
            continue
        row = dict(k)
        if player is not None:
            probe = dict(row)
            probe.setdefault("kind", "kill")
            if not team_may_see_feed(probe, player, slug, name, match_ended=match_status(full) == "ended"):
                continue
        out.append(_kill_item(row))
    return out[:40]


def _feed_for_player(full: dict[str, Any], player: int, slug: str) -> list[FeedItem]:
    """Kills, rejects, PRs, victory. Marching and other tick chatter stay off the feed."""
    out: list[FeedItem] = []
    seen: set[tuple[Any, Any]] = set()
    me_t = _team(full, player)
    name = str((me_t or {}).get("name") or "")
    roster = _teams(full)
    ended = match_status(full) == "ended"

    def add(raw: dict[str, Any]) -> None:
        key = _feed_key(raw)
        item = _feed_item(raw, roster)
        for i, prev in enumerate(out):
            if _feed_key({"t": prev.t, "text": prev.text, "kind": prev.kind}) == key:
                if item.t >= prev.t:
                    out[i] = item
                return
        seen.add(key)
        out.append(item)

    for item in team_rejects(full, player, slug).rejects:
        add(feed_item_for_reject(item))
    for raw in full.get("events") or []:
        if not isinstance(raw, dict):
            continue
        text = str(raw.get("text") or "")
        if (is_kill_credit_line(text) or str(raw.get("kind") or "") == "kill") and not is_loss_line(text):
            continue
        if str(raw.get("kind") or "") not in FEED_KINDS and not is_rare_feed(raw):
            continue
        if not team_may_see_feed(raw, player, slug, name, match_ended=ended):
            continue
        add(dict(raw))
    for raw in full.get("feed") or []:
        if not is_rare_feed(raw):
            continue
        text = str(raw.get("text") or "")
        if (is_kill_credit_line(text) or str(raw.get("kind") or "") == "kill") and not is_loss_line(text):
            continue
        if not team_may_see_feed(raw, player, slug, name, match_ended=ended):
            continue
        add(dict(raw))
    for k in full.get("kills") or []:
        if not isinstance(k, dict) or not k.get("text"):
            continue
        row = _kill_as_feed(k)
        if not team_may_see_feed(row, player, slug, name, match_ended=ended):
            continue
        add(row)
    collapsed = drop_superseded_losses(
        _collapse_feed([e.model_dump() if hasattr(e, "model_dump") else dict(e) for e in out])
    )
    items = [_feed_item(e, roster) for e in collapsed]
    items.sort(key=lambda e: (e.t, e.step or 0), reverse=True)
    return items[:80]


def team_scenery(full: dict[str, Any], player: int) -> list[dict[str, Any]]:
    """Resource nodes this team has explored, as the runner already fogged them.

    The runner publishes one list per team (`team_nodes`). The omniscient
    `map.scenery` is never used for a team, so a snapshot without per-team
    nodes shows a team no scenery rather than every node.
    """
    by_player = full.get("team_nodes") or {}
    payload = by_player.get(str(player))
    if payload is None:
        payload = by_player.get(player)
    rows = payload.get("rows") if isinstance(payload, dict) else payload
    return [dict(r) for r in rows or [] if isinstance(r, dict)]


def _map_public(
    full: dict[str, Any],
    scenery: bool,
    scenery_rows: list[dict[str, Any]] | None = None,
) -> MapInfo:
    m = full.get("map") if isinstance(full.get("map"), dict) else {}
    scenery_list = (m or {}).get("scenery") or full.get("scenery") or []
    if scenery_rows is not None:
        rows = scenery_rows
    else:
        rows = list(scenery_list) if scenery else []
    return MapInfo(
        size=float((m or {}).get("size") or full.get("mapSize") or 320),
        name=map_name_of(full) or str((m or {}).get("name") or ""),
        scenery=rows,
    )


def _errors_of(full: dict[str, Any], player: int | None = None, slug: str = "") -> list[dict[str, Any]]:
    if player is None:
        rows = [reject_to_json(r) for r in all_rejects(full).rejects]
    else:
        rows = [reject_to_json(r) for r in team_rejects(full, player, slug).rejects]
    return rows


def _events_json(full: dict[str, Any], player: int | None = None, slug: str = "") -> list[dict[str, Any]]:
    raw = list(full.get("events") or [])
    if player is None:
        return [dict(e) if isinstance(e, dict) else event_to_json(e) for e in raw][:240]

    parsed: list[ArenaEvent] = []
    for e in raw:
        if isinstance(e, ArenaEvent):
            parsed.append(e)
            continue
        if not isinstance(e, dict):
            continue
        try:
            pid = int(e["player"]) if e.get("player") is not None else None
        except (TypeError, ValueError):
            pid = None
        try:
            step = int(e["step"]) if e.get("step") is not None else None
        except (TypeError, ValueError):
            step = None
        data = dict(e.get("data") or {}) if isinstance(e.get("data"), dict) else {}
        if e.get("killer"):
            data.setdefault("killer", e.get("killer"))
        if e.get("victim"):
            data.setdefault("victim", e.get("victim"))
        parsed.append(
            ArenaEvent(
                id=str(e.get("id") or ""),
                match=str(e.get("match") or full.get("match") or ""),
                t=float(e.get("t") or 0),
                kind=str(e.get("kind") or ""),
                text=str(e.get("text") or ""),
                team=e.get("team") or e.get("killer"),
                player=pid,
                data=tuple((str(k), str(v)) for k, v in data.items()),
                step=step,
            )
        )
    me_t = _team(full, player) if player is not None else None
    name = str((me_t or {}).get("name") or "")
    return [
        event_to_json(e)
        for e in events_for_player(parsed, player, slug, name, match_ended=match_status(full) == "ended")
    ][:240]


def _bot(team: dict[str, Any]) -> BotStatus | None:
    raw = team.get("bot")
    if not raw:
        return None
    return BotStatus.model_validate(raw)


def _visible_enemy_from_mem(mem: Any, *, fogged: bool) -> VisibleEnemy:
    return VisibleEnemy(
        id=int(mem.id),
        owner=int(mem.owner),
        kind=mem.kind or "unknown",
        x=float(mem.x),
        z=float(mem.z),
        fogged=fogged,
        cls=list(mem.cls or []),
        hp=mem.hp,
        vx=0.0,
        vz=0.0,
        last_seen_t=float(mem.t or 0),
    )


def team_state(full: dict[str, Any], player: int) -> TeamState:
    """SPEC 4.4 view for one player. Rival pop/military/resources are stripped."""
    me_t = _team(full, player)
    if me_t is None:
        raise KeyError(f"no team for player {player}")
    vis = _vis_for(full, player)
    fog = fold_fog(full)
    memory = last_seen_for(fog, player)
    now_t = sim_t(full)
    enemies: list[VisibleEnemy] = []
    scoreboard: list[ScoreboardRow] = []
    served: set[int] = set()
    for other in _teams(full):
        pid = int(other["player"])
        hidden = pid != player
        row = ScoreboardRow(
            player=pid,
            team=other.get("team") or other.get("slug") or f"p{pid}",
            name=other.get("name") or f"Player {pid}",
            color=other.get("color") or "#888",
            hidden=hidden,
            pop=None if hidden else int(other.get("pop") or 0),
            military=None if hidden else _military(other),
            phase=None if hidden else other.get("phase"),
            state=None if hidden else other.get("state"),
        )
        scoreboard.append(row)
        if pid == player:
            continue
        entities = list(other.get("units") or []) + list(other.get("buildings") or [])
        present: set[int] = set()
        for u in entities:
            try:
                present.add(int(u["id"]))
            except (KeyError, TypeError, ValueError):
                continue
            mark = vis.get(str(u.get("id")))
            if mark == "visible":
                uid = int(u["id"])
                enemies.append(
                    VisibleEnemy(
                        id=uid,
                        owner=pid,
                        kind=u.get("kind") or "unknown",
                        x=float(u.get("x") or 0),
                        z=float(u.get("z") or 0),
                        fogged=False,
                        cls=list(u.get("cls") or []),
                        hp=u.get("hp"),
                        vx=float(u.get("vx") or 0),
                        vz=float(u.get("vz") or 0),
                        last_seen_t=now_t,
                    )
                )
                served.add(uid)
            elif mark == "fogged":
                uid = int(u["id"])
                mem = memory.get(uid)
                if mem is None:
                    continue
                enemies.append(_visible_enemy_from_mem(mem, fogged=True))
                served.add(uid)
        for uid, mem in memory.items():
            if mem.owner != pid or uid in served:
                continue
            mark = vis.get(str(uid))
            if mark == "visible":
                continue
            if mark == "fogged" or uid not in present:
                enemies.append(_visible_enemy_from_mem(mem, fogged=True))
                served.add(uid)
    me = Me(
        player=player,
        team=me_t.get("team") or me_t.get("slug") or f"p{player}",
        civ=me_t.get("civ") or "",
        res=Resources.model_validate(me_t.get("res") or {}),
        pop=int(me_t.get("pop") or 0),
        popLimit=int(me_t.get("popLimit") or 0),
        phase=me_t.get("phase") or "village",
    )
    stats = dict(me_t.get("stats") or {})
    seen_counts, fogged_n = counted_seen(enemies)
    return TeamState(
        match=str(full.get("match") or "A"),
        t=sim_t(full),
        step=int(full.get("step") or 0),
        status=match_status(full),
        me=me,
        diplomacy={str(k): v for k, v in (me_t.get("diplomacy") or {}).items()},
        units=[Unit.model_validate(u) for u in me_t.get("units") or []],
        buildings=[Building.model_validate(b) for b in me_t.get("buildings") or []],
        visible_enemies=enemies,
        stats=stats,
        feed=_feed_for_player(full, player, me.team),
        rejects=_errors_of(full, player, me.team),
        errors=_errors_of(full, player, me.team),
        events=_events_json(full, player, me.team),
        kills=_kills_for(full, player, me.team, str(me_t.get("name") or "")),
        bot=_bot(me_t),
        scoreboard=scoreboard,
        map=_map_public(full, scenery=False, scenery_rows=team_scenery(full, player)),
        force=force_to_json(counted_force(me_t.get("units") or [], me_t.get("buildings") or [])),
        seen=force_to_json(seen_counts),
        fogged=fogged_n,
        legend=legend_to_json(),
        resource_labels=resource_labels_to_json(),
        hq_badges=collect_hq_badges(_teams(full), player=player),
    )


def _standings(full: dict[str, Any]) -> list[Standing]:
    rows: list[Standing] = []
    teams = _teams(full)
    def score(t: dict[str, Any]) -> tuple[int, float, int]:
        state = t.get("state") or "active"
        alive = 0 if state in ("defeated", "won") and state != "won" else 1
        if state == "won":
            alive = 2
        stats = t.get("stats") or {}
        return (alive, float(stats.get("percentMapControlled") or 0), int(stats.get("enemyUnitsKilled") or 0))

    ranked = sorted(teams, key=score, reverse=True)
    for i, t in enumerate(ranked, start=1):
        stats = t.get("stats") or {}
        rows.append(
            Standing(
                rank=i,
                player=int(t["player"]),
                team=t.get("team") or "",
                name=t.get("name") or "",
                color=t.get("color") or "#888",
                percentMapControlled=float(stats.get("percentMapControlled") or 0),
                enemyUnitsKilled=int(stats.get("enemyUnitsKilled") or 0),
                unitsLost=int(stats.get("unitsLost") or 0),
                pop=int(t.get("pop") or 0),
                phase=t.get("phase") or "",
                state=t.get("state") or "active",
            )
        )
    return rows


def spectator_state(full: dict[str, Any]) -> SpectatorState:
    teams: list[SpectatorTeam] = []
    for raw in _teams(full):
        row = SpectatorTeam.model_validate(raw)
        teams.append(
            row.model_copy(
                update={
                    "force": force_to_json(counted_force(raw.get("units") or [], raw.get("buildings") or []))
                }
            )
        )
    kills = _kills_for(full)
    feed_raw = [
        e
        for e in rare_feed_items(full.get("feed"))
        if is_loss_line(str(e.get("text") or ""))
        or (
            not is_kill_credit_line(str(e.get("text") or ""))
            and str(e.get("kind") or "") != "kill"
        )
    ]
    seen = {_feed_key(e) for e in feed_raw if isinstance(e, dict)}
    for e in full.get("events") or []:
        if not isinstance(e, dict):
            continue
        text = str(e.get("text") or "")
        if (is_kill_credit_line(text) or str(e.get("kind") or "") == "kill") and not is_loss_line(text):
            continue
        if str(e.get("kind") or "") not in FEED_KINDS and not is_rare_feed(e):
            continue
        key = _feed_key(e)
        if key in seen:
            continue
        seen.add(key)
        feed_raw.append(e)
    for k in full.get("kills") or []:
        if not isinstance(k, dict) or not k.get("text"):
            continue
        key = _feed_key(k)
        if key in seen:
            continue
        seen.add(key)
        feed_raw.append(_kill_as_feed(k))
    feed_raw = drop_superseded_losses(_collapse_feed(feed_raw))
    feed_raw.sort(key=lambda e: (float(e.get("t") or 0), int(e.get("step") or 0)), reverse=True)
    errs = _errors_of(full)
    return SpectatorState(
        match=str(full.get("match") or "A"),
        run_id=str(full.get("run_id") or ""),
        t=sim_t(full),
        step=int(full.get("step") or 0),
        status=match_status(full),
        teams=teams,
        standings=_standings(full),
        feed=[_feed_item(e, _teams(full)) for e in feed_raw][:120],
        rejects=errs,
        errors=errs,
        events=_events_json(full),
        kills=kills[:40],
        map=_map_public(full, scenery=True),
        legend=legend_to_json(),
        resource_labels=resource_labels_to_json(),
        hq_badges=collect_hq_badges(_teams(full)),
    )


def admin_state(full: dict[str, Any], *, keys: dict[int, str], spectator_key: str, members: dict[int, list[Member]], benched: set[int], paused: bool, speed: float) -> AdminState:
    teams: list[AdminTeam] = []
    for t in _teams(full):
        pid = int(t["player"])
        teams.append(
            AdminTeam(
                player=pid,
                team=t.get("team") or "",
                name=t.get("name") or "",
                civ=t.get("civ") or "",
                color=t.get("color") or "#888",
                key=keys.get(pid, ""),
                members=list(members.get(pid) or []),
                bot=_bot(t),
                state=t.get("state") or "active",
                benched=pid in benched,
                units=[Unit.model_validate(u) for u in t.get("units") or []],
                buildings=[Building.model_validate(b) for b in t.get("buildings") or []],
            )
        )
    spec = spectator_key
    inferred = match_status(full)
    if inferred == "ended":
        status = "ended"
    elif paused or inferred == "paused":
        status = "paused"
    else:
        status = str(full.get("status") or "lobby")
    return AdminState(
        match=str(full.get("match") or "A"),
        t=sim_t(full),
        step=int(full.get("step") or 0),
        status=status,
        speed=speed,
        paused=paused,
        teams=teams,
        spectator_key=spec,
        spectator_path=f"/spectator/{spec}",
        feed=[_feed_item(e, _teams(full)) for e in rare_feed_items(full.get("feed"))][:40],
        rejects=_errors_of(full),
        errors=_errors_of(full),
        events=_events_json(full),
        map=_map_public(full, scenery=True),
    )


def _dump(state: Any) -> dict[str, Any]:
    blob = state.model_dump(mode="json")
    blob.pop(FOG_KEY, None)
    return blob


def dump_team(state: TeamState) -> dict[str, Any]:
    return _dump(state)


def dump_spectator(state: SpectatorState) -> dict[str, Any]:
    return _dump(state)


def dump_admin(state: AdminState) -> dict[str, Any]:
    return _dump(state)
