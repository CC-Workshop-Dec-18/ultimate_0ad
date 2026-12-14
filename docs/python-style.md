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