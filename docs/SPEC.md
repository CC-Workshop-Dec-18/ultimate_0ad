# Arena build spec (excerpt)

Full document is the workshop source of truth. This file carries **contracts (§4)** bot authors need; the complete spec (architecture, workstreams, acceptance tests) lives in the Project store and will fully land via WS0.

**Event:** Agents on the Team — Fri Dec 18, 2026, 5:00 PM Alaska, LIB 307 UAA.

---

## §4 Contracts (frozen first)

### 4.1 Bot contract

- Path: `factions/<slug>/general.py` (+ helpers **inside that folder only**).
- Entry: `def act(view: arena.View) -> list[arena.Order]`.
- Called every `decision_interval_steps` (default **5** engine steps ≈ 1 s game time).
- **150 ms** wall clock per call; over budget or crash → that tick is dropped; 3 in a row → benched 30 s. Invalid orders are rejected one by one (not the tick).
- Imports: stdlib, `arena`, `numpy`. No network, no FS outside folder, no subprocess.
- `view.memory`: persistent dict between calls; cleared on reload.

### 4.2 SDK (`import arena`)

```python
view.me            # player id, civ, resources, pop, pop_limit, phase (population, population_limit are aliases)
view.t             # game seconds (view.game_seconds is an alias)
view.units(cls=None)       # own units
view.buildings(cls=None)
view.capital()
view.idle_workers()
view.enemies(cls=None)     # visible only; .fogged when last-seen
view.resources_near(kind, point, radius)
view.nodes(kind=None)      # explored resource nodes: id, kind, x, z, amount (last seen), seen_t, visible
view.nearest(kind, point)  # also in_radius(kind, point, r), richest(kind, point=None, radius=None)
view.diplomacy             # {player_id: "ally"|"neutral"|"enemy"}
view.stats
view.log(msg)
view.memory
```

Every value is a frozen dataclass: `arena.Entity` (`id`, `kind`, `cls`/`classes`, `x`, `z`, `hp`, `owner`, `fogged`, `idle`, `template`), `arena.ResourceNode`, `arena.Me`, `arena.Order`. Keep strategy in your own frozen dataclasses, decide with pure functions, and store only the fields you need in `view.memory` (see [python-style.md](python-style.md) and the example in [AGENTS.md](../AGENTS.md)).

Order helpers: `arena.orders.walk`, `attack_move`, `gather`, `train`, `build`, `stance`, `formation`, `retreat`, `diplomacy`, `tribute`, `stop`, `garrison`, `ungarrison`. Unit kinds resolve via `arena/catalog.json` (R28 templates).

### 4.3 Order validation (runner)

- Entities must be owned by the bot’s player.
- Allowed types: `walk`, `attack-walk`, `attack` (visible targets), `gather`, `train`, `construct`, `stance`, `formation`, `diplomacy`, `tribute`, `stop`, `garrison`, `ungarrison`.
  - `diplomacy`/`tribute` target must be another player in the match. An invalid order is rejected on its own (rejects feed); valid orders in the same tick still run. Only crashes/timeouts count toward benching.
- ≤ 50 orders/tick, ≤ 200 entities/order.
- **`/evaluate` is runner-only** — never exposed to bots or HTTP agents.

Gather-by-id: the target must be an own entity or a resource node the team has explored and not seen depleted; otherwise only that order is rejected (rejects feed), not the tick.

### 4.4 Team state API

`GET /api/state` with header `X-Team-Key: <team_key>` (`?key=` also works for reads) → JSON including `me`, `units`, `buildings`, `visible_enemies`, `diplomacy`, `stats`, `feed`, `errors`. Fog applied **before** response.

Spectator key → full match (projector only).

### Engine facts (R28 target)

- Lockstep HTTP: `/reset`, `/step`, `/templates`, `/evaluate` (runner only).
- One step = **200 ms** game time.
- Use **`attack-walk`** to move and fight; blind `attack` on hidden targets is a no-op.
- Player cap **8** per match (engine limit).

See [AGENTS.md](../AGENTS.md) for HTTP order shapes and workshop gotchas.