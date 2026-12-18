# Arena build spec (excerpt)

Full document is the workshop source of truth. This file carries **contracts (§4)** bot authors need; the complete spec (architecture, workstreams, acceptance tests) lives in the Project store and will fully land via WS0.

**Event:** Agents on the Team — Fri Dec 18, 2026, 5:00 PM Alaska, LIB 307 UAA.

---

## §4 Contracts (frozen first)

### 4.1 Bot contract

- Path: `factions/<slug>/strategy.py` (+ helpers **inside that folder only**).
- Entry: `def act(view: arena.View) -> list[arena.Order]`.
- Called every `decision_interval_steps` engine steps: **10** in the workshop's `match/eight.json` (every 2 game-seconds); 5 when a match file leaves it out.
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
view.diplomacy             # {player_id: "ally"|"neutral"|"enemy"}  (your stance; one-way)
view.players               # {player_id: PlayerInfo(team, name, civ, stance, toward_me, state)}
view.player_id("persia")   # -> int | None; view.stance_toward_me(id), view.allies(), view.mutual_allies()
view.stats
view.log(msg)
view.memory
```

Every value is a frozen dataclass: `arena.Entity` (`id`, `kind`, `cls`/`classes`, `x`, `z`, `hp`, `owner`, `fogged`, `idle`, `template`), `arena.ResourceNode`, `arena.Me`, `arena.Order`. Keep strategy in your own frozen dataclasses, decide with pure functions, and store only the fields you need in `view.memory` (see [python-style.md](python-style.md) and the example in [AGENTS.md](../AGENTS.md)).

Order helpers: `arena.orders.walk`, `attack_move`, `gather`, `train`, `build`, `stance`, `formation`, `retreat`, `diplomacy`, `tribute`, `stop`, `garrison`, `ungarrison`. Unit kinds resolve via `arena/catalog.json` (R28 templates).

### 4.3 Order validation (runner)

- Entities must be owned by the bot’s player.
- Allowed types: `walk`, `attack-walk`, `attack` (visible targets), `gather`, `train`, `construct`, `stance`, `formation`, `diplomacy`, `tribute`, `stop`, `garrison`, `ungarrison`.
  - `diplomacy`/`tribute` target must be another player in the match (and not defeated); no `diplomacy` during the ceasefire; tribute in whole numbers up to what the sender holds. Teams are unlocked with last man standing (allies never share a win). An invalid order is rejected on its own (rejects feed); valid orders in the same tick still run. Only crashes/timeouts count toward benching.
- ≤ 50 orders/tick, ≤ 200 entities/order.
- **`/evaluate` is runner-only** — never exposed to bots or HTTP clients.

Gather-by-id: the target must be an own entity or a resource node the team has explored and not seen depleted; otherwise only that order is rejected (rejects feed), not the tick.

### 4.4 Teams, upload and state API (no team secrets)

There are no team keys or PINs. **The admin link is the only secret.** People can't affect a running match (uploads count from the next match; bots have no network), so nothing about a match needs to be hidden from people, and everything about an ended match is public.

- **Join:** `/join` takes a person's name and a team (or "put me anywhere") and sends them to the public team page `/team/<slug>` (Slack channel and Linear project links).
- **Bots:** participants send their team's **prompt** (team page, or `POST /api/prompt` / `POST /api/submit` with `team`, `name`, `prompt`); the team's engineer (a headless Claude Agent SDK run per prompt, `tools/team_build.py`) writes the bot from the newest one, and `tools/team_watcher.py` uploads it. Prompts close 120 s into a review (`ARENA_PROMPT_CUTOFF_S`); a bot takes about 2–2.5 min. A direct file upload, `POST /api/submit` with `team=<slug>`, `name=<who>` and `bot=<strategy.py or zip>`, needs the **admin key** (403 "send a prompt instead" otherwise). The team's **last** accepted bot before a match starts plays it. 200 → `{id, hash, status: "accepted", errors: [], files, team, uploaded_by, queued_for_round, note}`; 422 rejected (previous bot still plays); 429 rate limited (`Retry-After`); 413 too large; 400 missing or unknown team, or a bad name.
- **Reads, no key:** `GET /api/state?team=<slug>` → that team's view: `me`, `units`, `buildings`, `visible_enemies`, `diplomacy`, `stats`, `feed`, `errors`, fog applied **before** the response. Without `team=` → the full live map (what `/live` shows). Same for `/api/rejects`, `/api/errors`, `/api/bot`, `/api/bot/source`, `/api/team`, `/api/scrimmages` with `?team=<slug>`. History, data/SQL, rounds and reveals, standings and replays are public.
- **Live orders are off:** `POST /api/orders` answers 410 and the WebSocket takes no orders. Bots play only by upload.
- **Back-compat:** old `/t/<key>` links redirect to `/team/<slug>`; an old `X-Team-Key` header (or a bare slug in it) still works.
- **Admin:** admin key as `Authorization: Bearer <key>` (or the admin link). More than 10 wrong admin keys in a minute from one address blocks it for 5 minutes.

### Engine facts (R28 target)

- Lockstep HTTP: `/reset`, `/step`, `/templates`, `/evaluate` (runner only).
- One step = **200 ms** game time.
- Use **`attack-walk`** to move and fight; blind `attack` on hidden targets is a no-op.
- Player cap **8** per match (engine limit).

See [AGENTS.md](../AGENTS.md) for order shapes and workshop gotchas.