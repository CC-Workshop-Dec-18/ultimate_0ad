# Python style: frozen dataclasses, pure functions

Default for Arena bot code and contract helpers.

- **Frozen dataclasses** (`@dataclass(frozen=True)`) hold strategy state. Use numpy arrays inside when the data is numeric.
- **Pure functions** take previous state (+ inputs) and return **new** state. No DB, no module-level mutation. Policy/config is an argument.
- Names should encode rules (`is_moved_later`, `last_change_dt`).
- Easy to test, replay, and hot-reload.

```python
from dataclasses import dataclass
from collections.abc import Mapping

import numpy as np


@dataclass(frozen=True)
class MarchState:
    last_target: tuple[float, float]
    idle_ticks: int


def next_march(
    previous: MarchState,
    capital: tuple[float, float],
    tick: int,
) -> tuple[MarchState, tuple[float, float] | None]:
    if previous.idle_ticks > 10:
        target = (capital[0] + 40.0, capital[1])
        return MarchState(last_target=target, idle_ticks=0), target
    return MarchState(previous.last_target, previous.idle_ticks + 1), None
```

Match bots: store the dataclass fields you need in `view.memory` (JSON-serializable dict), or rebuild small frozen structs from `view.memory` at the start of `act()`.
## Naming

Names say what a value *is*, in full words. A reader should know the rule from the name.

- **No abbreviations or single letters** outside short comprehensions and math, where `i`, `x` and `z` are fine:
  - `mil` → `military_units`
  - `cap` → `capital`
  - `rec` → `key_record`
  - `w` → `worker`
  - `d` → `decision`
  - `cfg` → `config_path`
  - `t` → `game_seconds` (the public `view.t` stays, for compatibility)
- **Booleans** read as yes/no questions: `is_ready_to_fight`, `has_passing_bot`, `uploads_open`.
- **Units in names** when a number has one: `retry_after_s`, `max_zip_bytes`, `fight_after_game_s`.
- **Functions** are verbs that say what they return or decide: `choose_attack_target`, `validate_orders_body`, `next_bucket`.
- **Policy objects** hold tuning numbers instead of module globals: `StarterPolicy(fight_at_military=28, fight_after_game_s=600.0)`.
- **Team slugs** are the place: the city or state, not the people: `rome`, `athens`, `sparta`, `gaul`, `carthage`, `persia`, `maurya`, `britain`. Team keys are `ccworkshop_<slug>_<PIN>`, for example `ccworkshop_gaul_4821`. Engine civ codes (`athen`, `spart`, `maur`, `brit`, …) are a different thing and don't change.

## Where the style applies

- **Decision logic** (bots, validation, rate limits, rounds, scoring, fog, orders): frozen dataclasses in, frozen dataclasses out, pure functions, policy as an argument.
- **Edges** (FastAPI handlers, sockets, subprocesses, disk, clocks): thin, imperative wrappers that read inputs, call the pure core and write the result. Keep them small. Pass the clock and I/O in rather than reaching for globals.
- **Public contracts stay stable**: the `arena.View` API, HTTP routes, and JSON field names. Rename internals freely.
