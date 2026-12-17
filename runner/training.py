"""Which unit a `train` order really makes, or why it cannot (rejects feed, never a silent no-op).

The engine ignores a train command for a unit the building cannot make (wrong building, a later
phase, a missing technology): the bot waited forever. `arena/catalog.json` now carries, from the
0.28.0 templates (tools/gen_catalog.py, arena/templates.py):

- `trainers`: {building template: {"phase", "trains": {unit template: phase or "tech:<name>"}}}
- `unit_candidates`: {kind: {civ: [unit templates, phase-1 first]}}

Pure functions; the runner passes each own building's template and the player's phase.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from arena.templates import phase_rank

FOUNDATION_PREFIX = "foundation|"


@dataclass(frozen=True)
class TrainChoice:
    template: str | None
    problem: str = ""


def civ_of(template: str) -> str:
    parts = template.split("/")
    return parts[1] if len(parts) > 2 else ""


def short_name(template: str) -> str:
    return template.rsplit("/", 1)[-1]


def kind_label(catalog: Mapping[str, Any], civ: str, template: str) -> str:
    """The SDK kind that names this unit for this civ ("worker", "spearman"), else its template name."""
    for kind, by_civ in (catalog.get("units") or {}).items():
        if by_civ.get(civ) == template:
            return kind
    return short_name(template)


def is_ready(unit_phase: str, player_phase: str) -> bool:
    return not unit_phase.startswith("tech:") and phase_rank(unit_phase) <= phase_rank(player_phase or "village")


def wanted_templates(catalog: Mapping[str, Any], civ: str, kind: str | None, template: str | None) -> list[str]:
    candidates = ((catalog.get("unit_candidates") or {}).get(kind or "") or {}).get(civ) or []
    if candidates:
        return list(candidates)
    return [template] if template and template.startswith("units/") else []


def choose_training(
    catalog: Mapping[str, Any],
    building_template: str | None,
    player_phase: str,
    kind: str | None,
    template: str | None,
) -> TrainChoice:
    """The unit this building makes now for `kind` (or the explicit `template`), or a clear reason."""
    asked = kind or short_name(template or "?")
    if not building_template:
        return TrainChoice(None, f"train: entity is not one of your buildings (asked for {asked})")
    if building_template.startswith(FOUNDATION_PREFIX):
        return TrainChoice(None, f"train {asked}: {short_name(building_template)} is still a foundation; train once it is built")
    trainers = catalog.get("trainers") or {}
    table = trainers.get(building_template)
    building = short_name(building_template)
    civ = civ_of(building_template)
    if not table:
        return TrainChoice(None, f"train {asked}: {building} does not train units")
    trains: Mapping[str, str] = table["trains"]
    wanted = wanted_templates(catalog, civ, kind, template)
    for unit in wanted:
        if unit in trains and is_ready(trains[unit], player_phase):
            return TrainChoice(unit)
    now = sorted({kind_label(catalog, civ, unit) for unit, phase in trains.items() if is_ready(phase, player_phase)})
    later = [unit for unit in wanted if unit in trains]
    if later:
        need = trains[later[0]]
        what = f"the {need[5:]} technology" if need.startswith("tech:") else f"{need} phase (you are in {player_phase or 'village'})"
        return TrainChoice(None, f"train {asked}: {building} makes {short_name(later[0])} only after {what}; it trains now: {', '.join(now) or 'nothing'}")
    elsewhere = sorted(
        short_name(other) for other, other_table in trainers.items()
        if civ_of(other) == civ and other != building_template
        and any(unit in other_table["trains"] and is_ready(other_table["trains"][unit], player_phase) for unit in wanted)
    )
    hint = f"; train it at: {', '.join(elsewhere)}" if elsewhere else ("" if wanted else f"; {civ} has no {asked}")
    return TrainChoice(None, f"train {asked}: {building} cannot make it now; it trains: {', '.join(now) or 'nothing yet'}{hint}")
