"""Rows for arena.db from live game state: frozen dataclasses, pure functions. No sqlite, no engine.

Field mapping (what `arena.history` reads):
  stats.json     {enemyUnitsKilled, unitsLost, percentMapControlled, resourcesGathered:{food,wood,stone,metal}, pop, army, buildings}
  snapshots.json {me:{pop}, units:[{id,kind,cls,x,z,hp}], buildings:[{id,kind,x,z,hp}]}   (one team, own units only)
  events         kind in runner|bot|game|diplomacy|github|linear|admin; civic-centre loss is
                 kind 'game' data {"building":"civic_centre","by":"<killer slug>"}
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

CIVIC_CENTRE = "civic_centre"
try:
    from arena.history import MILITARY_CLASSES as MILITARY
except ImportError:  # arena package (PR #18) not on the path: same set, kept in sync by a test
    MILITARY = frozenset({"melee", "ranged", "siege", "champion", "cavalry", "hero"})
EVENT_KINDS = frozenset({"runner", "bot", "game", "diplomacy", "github", "linear", "admin"})
KIND_MAP = {"victory": "game", "engine": "runner", "rejected_order": "runner", "sandbox": "bot", "invalid_bot": "bot"}
RESOURCES = ("food", "wood", "stone", "metal")


@dataclass(frozen=True)
class TeamView:
    slug: str
    name: str
    pop: int
    units: tuple[Mapping[str, Any], ...]
    buildings: tuple[Mapping[str, Any], ...]
    res: Mapping[str, float] = field(default_factory=dict)
    engine_stats: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class Track:
    """Per-match running totals. Advanced once per sample; never mutated."""

    unit_ids: Mapping[str, frozenset[int]] = field(default_factory=dict)
    cc_ids: Mapping[str, frozenset[int]] = field(default_factory=dict)
    kills: Mapping[str, int] = field(default_factory=dict)
    losses: Mapping[str, int] = field(default_factory=dict)
    gathered: Mapping[str, Mapping[str, float]] = field(default_factory=dict)
    last_res: Mapping[str, Mapping[str, float]] = field(default_factory=dict)
    seeded: bool = False
    kills_logged: Mapping[str, int] = field(default_factory=dict)
    centres_destroyed: Mapping[str, int] = field(default_factory=dict)  # engine CivCentre kills seen so far
    lost_centres: tuple[tuple[str, str, int], ...] = ()  # (slug, name, id) lost, waiting for the next engine statistics
    has_engine_stats: bool = False


@dataclass(frozen=True)
class LossEvent:
    team: str
    kind: str
    text: str
    data: Mapping[str, Any]


@dataclass(frozen=True)
class StatRow:
    slug: str
    json: Mapping[str, Any]


@dataclass(frozen=True)
class SnapRow:
    slug: str
    json: Mapping[str, Any]


def is_military(cls: Sequence[str] | None) -> bool:
    return bool(cls) and any(c in MILITARY for c in cls or ())


RANGED_WORDS = ("archer", "slinger", "javelin", "skirmisher", "ranged", "crossbow", "bow")


def template_class_tokens(template: str) -> tuple[str, ...]:
    """Class tokens arena.history counts as army, from a unit template path. Workers get none."""
    lowered_template = template.lower()
    if "support_" in lowered_template or "female" in lowered_template or "civilian" in lowered_template:
        return ()
    out: list[str] = []
    for word in ("hero", "champion", "siege"):
        if word in lowered_template:
            out.append(word)
    if any(w in lowered_template for w in RANGED_WORDS):
        out.append("ranged")
    elif "infantry" in lowered_template or "cavalry" in lowered_template:
        out.append("melee")
    if "cavalry" in lowered_template:
        out.append("cavalry")
    return tuple(dict.fromkeys(out))


def should_sample(last_t: float | None, t: float, every_s: float) -> bool:
    """True on the first sample, after a rewind, and each `every_s` game-seconds."""
    return last_t is None or t < last_t or t - last_t >= every_s


def needs_engine_stats(last_t: float | None, t: float, every_s: float, won: bool) -> bool:
    """Fetch engine statistics on exactly the ticks that write a stats row."""
    return won or should_sample(last_t, t, every_s)


def map_event_kind(kind: str) -> str:
    kind = KIND_MAP.get(kind, kind)
    return kind if kind in EVENT_KINDS else "runner"


def _killer(slug: str, slugs: Sequence[str]) -> str | None:
    """Only a two-team match names the killer without guessing."""
    others = [s for s in slugs if s != slug]
    return others[0] if len(others) == 1 else None


def centre_killers(previous: Mapping[str, int], views: Sequence[TeamView]) -> tuple[dict[str, int], list[str]]:
    """Each team's engine count of enemy civic centres destroyed, and one entry per new destruction
    since `previous` (a team that destroyed two appears twice). Pure."""
    counts = dict(previous)
    killers: list[str] = []
    for v in views:
        count = (v.engine_stats or {}).get("civicCentresDestroyed")
        if count is None:
            continue
        new = int(count) - counts.get(v.slug, 0)
        if new > 0:
            killers.extend([v.slug] * new)
            counts[v.slug] = int(count)
    return counts, killers


def _ids(rows: Sequence[Mapping[str, Any]]) -> frozenset[int]:
    return frozenset(int(r["id"]) for r in rows if "id" in r)


def advance_track(prev: Track, views: Sequence[TeamView]) -> tuple[Track, tuple[LossEvent, ...]]:
    """Count units that vanished since the last sample as losses (and, for two teams, as the rival's kills).

    The first call only seeds the baseline."""
    slugs = [v.slug for v in views]
    unit_ids = {v.slug: _ids(v.units) for v in views}
    cc_ids = {v.slug: frozenset(int(b["id"]) for b in v.buildings if b.get("kind") == CIVIC_CENTRE and "id" in b) for v in views}
    kills = dict(prev.kills)
    losses = dict(prev.losses)
    gathered = {s: dict(prev.gathered.get(s, {})) for s in slugs}
    last_res = {v.slug: {k: float(v.res.get(k, 0) or 0) for k in RESOURCES} for v in views}
    events: list[LossEvent] = []
    has_stats = any(v.engine_stats for v in views)
    centres, centre_credit = centre_killers(prev.centres_destroyed, views)
    lost_centres = list(prev.lost_centres)
    if prev.seeded:
        for v in views:
            slug = v.slug
            gone = prev.unit_ids.get(slug, frozenset()) - unit_ids[slug]
            if gone:
                losses[slug] = losses.get(slug, 0) + len(gone)
                by = _killer(slug, slugs)
                if by:
                    kills[by] = kills.get(by, 0) + len(gone)
            for cc in sorted(prev.cc_ids.get(slug, frozenset()) - cc_ids[slug]):
                lost_centres.append((slug, v.name, cc))
            before = prev.last_res.get(slug, {})
            for k in RESOURCES:
                gained = last_res[slug][k] - float(before.get(k, last_res[slug][k]))
                if gained > 0:
                    gathered[slug][k] = gathered[slug].get(k, 0.0) + gained
    # A lost civic centre waits for a sample with engine statistics (read every few seconds): the team
    # whose CivCentre counter rose destroyed it. One handed to Gaia (its team defeated), or with no
    # counter that rose, is credited to nobody. With no engine statistics at all: the two-team guess.
    if has_stats or not (prev.has_engine_stats or has_stats):
        for slug, name, cc in lost_centres:
            if has_stats:
                by = next((killer for killer in centre_credit if killer != slug), None)
                if by is not None:
                    centre_credit.remove(by)
            else:
                by = _killer(slug, slugs)
            events.append(LossEvent(slug, "game", f"{name} lost a civic centre", {"building": CIVIC_CENTRE, "by": by, "id": cc}))
        lost_centres = []
    kills_logged = dict(prev.kills_logged)
    for v in views:
        total = (v.engine_stats or {}).get("enemyUnitsKilled")
        if total is None:
            continue
        new = int(total) - kills_logged.get(v.slug, 0)
        if new > 0:
            kills_logged[v.slug] = int(total)
            events.append(LossEvent(v.slug, "game", f"{v.name} killed {new}", {"kills": new, "units": new, "by": v.slug}))
    return (
        Track(unit_ids, cc_ids, kills, losses, gathered, last_res, True, kills_logged, centres, tuple(lost_centres),
              prev.has_engine_stats or has_stats),
        tuple(events),
    )


def _engine_or(engine: Mapping[str, Any] | None, key: str, fallback: Any) -> Any:
    if engine and engine.get(key) is not None:
        return engine[key]
    return fallback


def stat_rows(track: Track, views: Sequence[TeamView], map_share: Mapping[str, float] | None = None) -> tuple[StatRow, ...]:
    """One row per team. Engine statistics win when the engine gave them; otherwise our own counts."""
    out: list[StatRow] = []
    for v in views:
        eng = v.engine_stats
        mine = track.gathered.get(v.slug, {})
        eng_gathered = (eng or {}).get("resourcesGathered") or {}
        gathered = {k: round(float(eng_gathered[k] if k in eng_gathered else mine.get(k, 0))) for k in RESOURCES}
        army = sum(1 for u in v.units if is_military(u.get("cls")))
        out.append(
            StatRow(
                v.slug,
                {
                    "enemyUnitsKilled": int(_engine_or(eng, "enemyUnitsKilled", track.kills.get(v.slug, 0))),
                    "unitsLost": int(_engine_or(eng, "unitsLost", track.losses.get(v.slug, 0))),
                    "percentMapControlled": float(_engine_or(eng, "percentMapControlled", (map_share or {}).get(v.slug, 0.0))),
                    "resourcesGathered": gathered,
                    "pop": int(v.pop),
                    "army": army,
                    "buildings": len(v.buildings),
                },
            )
        )
    return tuple(out)


def snap_rows(views: Sequence[TeamView]) -> tuple[SnapRow, ...]:
    """Team-scoped state: only the team's own pop, units and buildings, nothing about rivals."""
    return tuple(
        SnapRow(
            v.slug,
            {
                "me": {"pop": int(v.pop)},
                "units": [
                    {"id": u.get("id"), "kind": u.get("kind"), "cls": list(u.get("cls") or []), "x": u.get("x"), "z": u.get("z"), "hp": u.get("hp", 1.0)}
                    for u in v.units
                ],
                "buildings": [{"id": b.get("id"), "kind": b.get("kind"), "x": b.get("x"), "z": b.get("z"), "hp": b.get("hp", 1.0)} for b in v.buildings],
            },
        )
        for v in views
    )


def views_from_snap(snap: Mapping[str, Any], engine_stats: Mapping[str, Mapping[str, Any]] | None = None) -> tuple[TeamView, ...]:
    """TeamViews from server_three's `snap["teams"]` rows."""
    stats = engine_stats or {}
    return tuple(
        TeamView(
            slug=str(t["slug"]),
            name=str(t.get("name") or t["slug"]),
            pop=int(t.get("pop") or 0),
            units=tuple(t.get("units") or ()),
            buildings=tuple(t.get("buildings") or ()),
            res=dict(t.get("res") or {}),
            engine_stats=stats.get(str(t["slug"])),
        )
        for t in snap.get("teams") or ()
    )

