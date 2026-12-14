"""Round briefing: stats-only summary of how a team did against the field.

Input is `TeamResult` rows and series from ended matches. It never receives
code, prompts or strategy text, so it cannot repeat them.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from statistics import mean, median

from arena.history import RESOURCES, MatchRecord, SeriesPoint, TeamResult

# metric -> True when a higher value is better
METRICS: tuple[tuple[str, str, bool], ...] = (
    ("placement", "Placement", False),
    ("kills", "Kills", True),
    ("losses", "Units lost", False),
    ("gathered", "Resources gathered", True),
    ("pop_peak", "Peak population", True),
    ("army_peak", "Peak army", True),
    ("cc_destroyed", "Civic centres destroyed", True),
)

LOPSIDED_SHARE = 0.65
EFFICIENCY_GAP = 0.8
STALL_RATIO = 0.7
MIN_ARMY_SHARE = 0.12


@dataclass(frozen=True)
class MetricRow:
    metric: str
    label: str
    value: float
    field_median: float
    rank: int
    of: int
    best_slug: str
    best_value: float


@dataclass(frozen=True)
class Finding:
    kind: str  # "worked" | "didnt" | "hint"
    metric: str
    text: str


@dataclass(frozen=True)
class Briefing:
    team: str
    round: int
    matches: int
    wins: int
    mean_placement: float
    field_size: int
    rank: int
    metrics: tuple[MetricRow, ...]
    worked: tuple[Finding, ...]
    didnt: tuple[Finding, ...]
    hints: tuple[Finding, ...]
    summary: str


@dataclass(frozen=True)
class TeamRound:
    slug: str
    name: str
    results: tuple[TeamResult, ...]
    series: tuple[tuple[SeriesPoint, ...], ...]


def metric_value(results: Sequence[TeamResult], metric: str) -> float:
    if not results:
        return 0.0
    return float(mean(getattr(r, metric) for r in results))


def collect_round(records: Sequence[MatchRecord], round_n: int) -> tuple[TeamRound, ...]:
    """Group ended matches of one round by team."""
    results: dict[str, list[TeamResult]] = {}
    series: dict[str, list[tuple[SeriesPoint, ...]]] = {}
    for rec in records:
        if rec.round != round_n or rec.status != "ended":
            continue
        for r in rec.results:
            results.setdefault(r.slug, []).append(r)
            series.setdefault(r.slug, []).append(tuple(rec.series.get(r.slug, ())))
    return tuple(
        TeamRound(slug, rs[0].name, tuple(rs), tuple(series[slug]))
        for slug, rs in sorted(results.items())
    )


def rank_of(value: float, values: Sequence[float], higher_better: bool) -> int:
    better = sum(1 for v in values if (v > value if higher_better else v < value))
    return better + 1


def metric_rows(team: str, field: Sequence[TeamRound]) -> tuple[MetricRow, ...]:
    mine = next(t for t in field if t.slug == team)
    rows: list[MetricRow] = []
    for metric, label, higher in METRICS:
        values = {t.slug: metric_value(t.results, metric) for t in field}
        pick = max if higher else min
        best_slug = pick(sorted(values), key=lambda s: values[s])
        rows.append(
            MetricRow(
                metric=metric,
                label=label,
                value=round(values[mine.slug], 2),
                field_median=round(float(median(values.values())), 2),
                rank=rank_of(values[mine.slug], list(values.values()), higher),
                of=len(values),
                best_slug=best_slug,
                best_value=round(values[best_slug], 2),
            )
        )
    return tuple(rows)


def resource_share(results: Sequence[TeamResult]) -> Mapping[str, float]:
    totals = {r: sum(getattr(x, r) for x in results) for r in RESOURCES}
    grand = sum(totals.values())
    return {r: (totals[r] / grand if grand else 0.0) for r in RESOURCES}


def gather_per_pop(results: Sequence[TeamResult]) -> float:
    pop = sum(r.pop_peak for r in results)
    return sum(r.gathered for r in results) / pop if pop else 0.0


def late_stall(series: Sequence[tuple[SeriesPoint, ...]]) -> bool:
    """True when the gather rate over the last third fell well below the middle third."""
    stalls = 0
    for pts in series:
        if len(pts) < 6:
            continue
        n = len(pts)
        a, b, c = pts[n // 3], pts[2 * n // 3], pts[-1]
        mid = (b.gathered - a.gathered) / max(b.t - a.t, 1e-9)
        end = (c.gathered - b.gathered) / max(c.t - b.t, 1e-9)
        if mid > 0 and end < mid * STALL_RATIO:
            stalls += 1
    return stalls * 2 > len(series) if series else False


def findings(
    team: str, field: Sequence[TeamRound], rows: Sequence[MetricRow]
) -> tuple[tuple[Finding, ...], tuple[Finding, ...], tuple[Finding, ...]]:
    mine = next(t for t in field if t.slug == team)
    by_metric = {r.metric: r for r in rows}
    worked: list[Finding] = []
    didnt: list[Finding] = []
    hints: list[Finding] = []
    third = max(1, by_metric["placement"].of // 3)
    for row in rows:
        higher = next(h for m, _, h in METRICS if m == row.metric)
        ahead = row.value > row.field_median if higher else row.value < row.field_median
        behind = row.value < row.field_median if higher else row.value > row.field_median
        line = f"{row.label}: {row.value:g} vs field median {row.field_median:g} (rank {row.rank} of {row.of})"
        if row.rank <= third and ahead:
            worked.append(Finding("worked", row.metric, line))
        elif row.rank > row.of - third and behind:
            didnt.append(Finding("didnt", row.metric, line))

    share = resource_share(mine.results)
    top = max(share, key=lambda r: share[r])
    if share[top] >= LOPSIDED_SHARE:
        hints.append(
            Finding(
                "hint",
                "resource_mix",
                f"{share[top]:.0%} of your gathering was {top}. Spread workers across "
                f"resource types so upgrades and champions are not blocked.",
            )
        )
    for res in ("stone", "metal"):
        if share[res] == 0 and share["food"] + share["wood"] > 0:
            hints.append(
                Finding("hint", "resource_mix", f"You gathered no {res}; later techs and units may need it.")
            )
    mine_gpp = gather_per_pop(mine.results)
    field_gpp = [gather_per_pop(t.results) for t in field if t.slug != team]
    if field_gpp and median(field_gpp) > 0 and mine_gpp < median(field_gpp) * EFFICIENCY_GAP:
        hints.append(
            Finding(
                "hint",
                "efficiency",
                f"{mine_gpp:.1f} resources per peak citizen vs field median "
                f"{median(field_gpp):.1f}: check for idle workers and long walks to nodes.",
            )
        )
    elif field_gpp and mine_gpp > median(field_gpp) * 1.2:
        worked.append(
            Finding(
                "worked",
                "efficiency",
                f"Resource efficiency: {mine_gpp:.1f} per peak citizen vs field median {median(field_gpp):.1f}.",
            )
        )
    if late_stall(mine.series):
        hints.append(
            Finding(
                "hint",
                "stall",
                "Gathering slowed in the last third of your games: add new gatherers, "
                "move to fresh nodes, or spend the stockpile.",
            )
        )
    pop = sum(r.pop_peak for r in mine.results)
    army = sum(r.army_peak for r in mine.results)
    if pop and army / pop < MIN_ARMY_SHARE:
        hints.append(
            Finding("hint", "army", f"Army was {army / pop:.0%} of peak population; thin defence invites raids.")
        )
    kills = sum(r.kills for r in mine.results)
    losses = sum(r.losses for r in mine.results)
    if losses > kills and losses > 0:
        hints.append(
            Finding("hint", "trades", f"You lost {losses} units for {kills} kills: fight near your base or avoid even trades.")
        )
    return tuple(worked), tuple(didnt), tuple(hints)


def build_briefing(
    team: str, records: Sequence[MatchRecord], round_n: int
) -> Briefing | None:
    field = collect_round(records, round_n)
    if not any(t.slug == team for t in field):
        return None
    mine = next(t for t in field if t.slug == team)
    rows = metric_rows(team, field)
    placement = next(r for r in rows if r.metric == "placement")
    worked, didnt, hints = findings(team, field, rows)
    wins = sum(1 for r in mine.results if r.result == "win")
    summary = (
        f"Round {round_n}: {placement.rank} of {placement.of} by mean placement "
        f"({placement.value:g}), {wins} win(s) in {len(mine.results)} match(es)."
    )
    return Briefing(
        team=team,
        round=round_n,
        matches=len(mine.results),
        wins=wins,
        mean_placement=placement.value,
        field_size=placement.of,
        rank=placement.rank,
        metrics=rows,
        worked=worked,
        didnt=didnt,
        hints=hints,
        summary=summary,
    )


def latest_round(records: Sequence[MatchRecord]) -> int | None:
    rounds = [r.round for r in records if r.status == "ended" and r.round is not None]
    return max(rounds) if rounds else None
