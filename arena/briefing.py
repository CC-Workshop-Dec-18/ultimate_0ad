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
class BriefingPolicy:
    """Thresholds for hints. Shares and ratios are fractions (0.65 = 65 %)."""

    lopsided_share: float = LOPSIDED_SHARE
    efficiency_gap: float = EFFICIENCY_GAP
    efficiency_praise: float = 1.2
    stall_ratio: float = STALL_RATIO
    min_army_share: float = MIN_ARMY_SHARE


DEFAULT_POLICY = BriefingPolicy()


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
    """Mean of ``metric`` over ``results`` (0 when there are none)."""
    if not results:
        return 0.0
    return float(mean(getattr(result, metric) for result in results))


def collect_round(records: Sequence[MatchRecord], round_number: int) -> tuple[TeamRound, ...]:
    """Group ended matches of one round by team."""
    results: dict[str, list[TeamResult]] = {}
    series: dict[str, list[tuple[SeriesPoint, ...]]] = {}
    for record in records:
        if record.round != round_number or record.status != "ended":
            continue
        for result in record.results:
            results.setdefault(result.slug, []).append(result)
            series.setdefault(result.slug, []).append(tuple(record.series.get(result.slug, ())))
    return tuple(
        TeamRound(slug, team_results[0].name, tuple(team_results), tuple(series[slug]))
        for slug, team_results in sorted(results.items())
    )


def rank_of(value: float, values: Sequence[float], higher_better: bool) -> int:
    """1-based rank of ``value`` among ``values`` (ties share the better rank)."""
    better = sum(1 for other in values if (other > value if higher_better else other < value))
    return better + 1


def metric_rows(team: str, field: Sequence[TeamRound]) -> tuple[MetricRow, ...]:
    """``team``'s value, rank and the field median and leader for every metric."""
    mine = next(entry for entry in field if entry.slug == team)
    rows: list[MetricRow] = []
    for metric, label, higher in METRICS:
        values = {entry.slug: metric_value(entry.results, metric) for entry in field}
        pick = max if higher else min
        best_slug = pick(sorted(values), key=lambda slug: values[slug])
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
    """Fraction of all gathering that went to each resource."""
    totals = {
        resource: sum(getattr(result, resource) for result in results) for resource in RESOURCES
    }
    grand_total = sum(totals.values())
    return {
        resource: (totals[resource] / grand_total if grand_total else 0.0) for resource in RESOURCES
    }


def gather_per_pop(results: Sequence[TeamResult]) -> float:
    """Resources gathered per unit of peak population."""
    pop = sum(result.pop_peak for result in results)
    return sum(result.gathered for result in results) / pop if pop else 0.0


def late_stall(
    series: Sequence[tuple[SeriesPoint, ...]], stall_ratio: float = STALL_RATIO
) -> bool:
    """True when the gather rate over the last third fell well below the middle third."""
    stalls = 0
    for points in series:
        if len(points) < 6:
            continue
        count = len(points)
        start, middle, end = points[count // 3], points[2 * count // 3], points[-1]
        middle_rate = (middle.gathered - start.gathered) / max(middle.t - start.t, 1e-9)
        end_rate = (end.gathered - middle.gathered) / max(end.t - middle.t, 1e-9)
        if middle_rate > 0 and end_rate < middle_rate * stall_ratio:
            stalls += 1
    return stalls * 2 > len(series) if series else False


def findings(
    team: str,
    field: Sequence[TeamRound],
    rows: Sequence[MetricRow],
    policy: BriefingPolicy = DEFAULT_POLICY,
) -> tuple[tuple[Finding, ...], tuple[Finding, ...], tuple[Finding, ...]]:
    """What worked, what didn't (top/bottom third vs the median) and hints from ``policy``."""
    mine = next(entry for entry in field if entry.slug == team)
    by_metric = {row.metric: row for row in rows}
    worked: list[Finding] = []
    didnt: list[Finding] = []
    hints: list[Finding] = []
    third = max(1, by_metric["placement"].of // 3)
    for row in rows:
        higher = next(is_higher for metric, _, is_higher in METRICS if metric == row.metric)
        ahead = row.value > row.field_median if higher else row.value < row.field_median
        behind = row.value < row.field_median if higher else row.value > row.field_median
        line = f"{row.label}: {row.value:g} vs field median {row.field_median:g} (rank {row.rank} of {row.of})"
        if row.rank <= third and ahead:
            worked.append(Finding("worked", row.metric, line))
        elif row.rank > row.of - third and behind:
            didnt.append(Finding("didnt", row.metric, line))

    share = resource_share(mine.results)
    top = max(share, key=lambda resource: share[resource])
    if share[top] >= policy.lopsided_share:
        hints.append(
            Finding(
                "hint",
                "resource_mix",
                f"{share[top]:.0%} of your gathering was {top}. Spread workers across "
                f"resource types so upgrades and champions are not blocked.",
            )
        )
    for resource in ("stone", "metal"):
        if share[resource] == 0 and share["food"] + share["wood"] > 0:
            hints.append(
                Finding("hint", "resource_mix", f"You gathered no {resource}; later techs and units may need it.")
            )
    my_efficiency = gather_per_pop(mine.results)
    field_efficiency = [gather_per_pop(entry.results) for entry in field if entry.slug != team]
    if (
        field_efficiency
        and median(field_efficiency) > 0
        and my_efficiency < median(field_efficiency) * policy.efficiency_gap
    ):
        hints.append(
            Finding(
                "hint",
                "efficiency",
                f"{my_efficiency:.1f} resources per peak citizen vs field median "
                f"{median(field_efficiency):.1f}: check for idle workers and long walks to nodes.",
            )
        )
    elif field_efficiency and my_efficiency > median(field_efficiency) * policy.efficiency_praise:
        worked.append(
            Finding(
                "worked",
                "efficiency",
                f"Resource efficiency: {my_efficiency:.1f} per peak citizen vs field median {median(field_efficiency):.1f}.",
            )
        )
    if late_stall(mine.series, policy.stall_ratio):
        hints.append(
            Finding(
                "hint",
                "stall",
                "Gathering slowed in the last third of your games: add new gatherers, "
                "move to fresh nodes, or spend the stockpile.",
            )
        )
    pop = sum(result.pop_peak for result in mine.results)
    army = sum(result.army_peak for result in mine.results)
    if pop and army / pop < policy.min_army_share:
        hints.append(
            Finding("hint", "army", f"Army was {army / pop:.0%} of peak population; thin defence invites raids.")
        )
    kills = sum(result.kills for result in mine.results)
    losses = sum(result.losses for result in mine.results)
    if losses > kills and losses > 0:
        hints.append(
            Finding("hint", "trades", f"You lost {losses} units for {kills} kills: fight near your base or avoid even trades.")
        )
    return tuple(worked), tuple(didnt), tuple(hints)


def build_briefing(
    team: str,
    records: Sequence[MatchRecord],
    round_number: int,
    policy: BriefingPolicy = DEFAULT_POLICY,
) -> Briefing | None:
    """``team``'s stats-only briefing for one round, or ``None`` if it did not play."""
    field = collect_round(records, round_number)
    if not any(entry.slug == team for entry in field):
        return None
    mine = next(entry for entry in field if entry.slug == team)
    rows = metric_rows(team, field)
    placement = next(row for row in rows if row.metric == "placement")
    worked, didnt, hints = findings(team, field, rows, policy)
    wins = sum(1 for result in mine.results if result.result == "win")
    summary = (
        f"Round {round_number}: {placement.rank} of {placement.of} by mean placement "
        f"({placement.value:g}), {wins} win(s) in {len(mine.results)} match(es)."
    )
    return Briefing(
        team=team,
        round=round_number,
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
    """Highest round number among ended matches, or ``None``."""
    rounds = [
        record.round for record in records if record.status == "ended" and record.round is not None
    ]
    return max(rounds) if rounds else None
