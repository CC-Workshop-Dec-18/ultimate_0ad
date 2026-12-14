# Arena

A real-time [0 A.D.](https://play0ad.com) war fought by bots. Teams change strategy only through a merged PR. Source of truth: [`SPEC.md`](SPEC.md).

This repository is the WS0 skeleton: frozen contracts, the `arena` SDK, a fake match that replays recorded snapshots, and a placeholder page. It does **not** start 0 A.D.

## Quick start

Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
make test          # install deps from the lockfile and run the contract tests
make dev           # fake match + placeholder page (loopback only)
```

`make dev` prints team URLs. Open the spectator link or a team link:

| Who | URL |
|---|---|
| Spectator | http://127.0.0.1:8000/spectator/dev-spectator |
| Rome | http://127.0.0.1:8000/t/dev-rome |
| Gaul | http://127.0.0.1:8000/t/dev-gaul |

`dev-*` keys are for local work only. Workshop keys are hashed in the database (WS6) and never committed.

## Runner ↔ web pub/sub

Default (SPEC section 3): the **runner publishes snapshots to the web** over a local WebSocket:

- **Pub/sub:** `ws://127.0.0.1:8100` (loopback only; the web process listens, the runner connects)
- **HTTP / browser WebSocket:** `http://127.0.0.1:8000` and `/ws?key=…`

Do not bind these off loopback. Tunnels (Tailscale, Cloudflare) are WS10.

Wire messages from the runner: `hello`, `scenery`, `snap` (map of team slug → [team state](#team-state)), `event`. The web filters by team key before anything reaches a browser.

## How to play (bots)

One directory per faction: `factions/<slug>/general.py`.

```python
import arena
from arena import orders

def act(view: arena.View) -> list[arena.Order]:
    army = view.units(cls="infantry")
    enemies = view.enemies()
    if army and enemies:
        e = enemies[0]
        return [orders.attack_move(army, e.x, e.z)]
    return []
```

- Called every `decision_interval_steps` (default 5, one second of game time).
- Budget: 150 ms. Over budget, raises, or invalid orders: that call is dropped.
- Allowed imports: Python stdlib, `arena`, `numpy`. No network, no filesystem outside your folder, no subprocesses.
- `view.memory` is a dict that persists between calls and is wiped on reload.

Agents: edit **only** your faction folder. See [`CLAUDE.md`](CLAUDE.md). Run `make test` before you push.

### View

| Attribute / method | Meaning |
|---|---|
| `view.me` | `id`, `civ`, `resources{food,wood,stone,metal}`, `pop`, `pop_limit`, `phase` |
| `view.t` | Game seconds |
| `view.units(cls=None)` | Own units. `cls` in infantry, cavalry, ranged, melee, worker, siege, ship |
| `view.buildings(cls=None)` | Own buildings. `cls="civic"` is the civic centre |
| `view.capital()` | Civic centre |
| `view.idle_workers()` | Own workers |
| `view.enemies(cls=None)` | What this team can see; each has `.fogged` |
| `view.resources_near(kind, point, radius)` | Nearby map resources |
| `view.diplomacy` | `{player_id: "ally"\|"neutral"\|"enemy"}` |
| `view.stats` | This team's statistics only |
| `view.log(msg)` | Team feed (rate-limited) |
| `view.memory` | Persistent dict |

### Orders

`attack_move`, `walk`, `gather`, `train`, `build`, `stance`, `formation`, `retreat(units, capital)`, `diplomacy`, `tribute`.

`train(building, "spearman", 2)` uses `arena/catalog.json` on the runner to resolve the civ template. Direct `attack` is allowed only on **visible** targets; prefer `attack_move`.

At most 50 orders per tick, 200 entity ids per order. Every `entities` id must be owned by your player. Allow-listed commands only: `walk`, `attack-walk`, `attack`, `gather`, `train`, `construct`, `stance`, `formation`, `diplomacy`, `tribute`, `stop`, `garrison`, `ungarrison`.

### Diplomacy

Alliances, tribute, and betrayal are allowed from bot code (`orders.diplomacy`, `orders.tribute`). Rate limits land in WS9. The spectator sees every change.

## Team state

`GET /api/state?key=<team_key>` and the WebSocket `snap` message share the shape in SPEC 4.4 (frozen dataclass: `arena.models.TeamState`, JSON Schema: `arena/schemas/team_state.json`). Fog is applied **before** anything leaves the server. The spectator key gets every team.

Contracts are **frozen dataclasses** (`arena/models.py`). Updates are pure functions: last state in, next state out, no globals, settings as an argument. JSON Schema exports: `arena/schemas/` (`make schemas` regenerates them from the dataclasses).

## `/evaluate` is runner-only

The 0 A.D. RL HTTP API includes `/evaluate` (arbitrary JS in the simulation). **Bots, the SDK, and the web app must never call or expose it.** Only runner code uses it, wrapped in an IIFE. This is enforced by tests.

## Layout

```
arena/       SDK bots import (view, orders, catalog, frozen dataclass contracts)
runner/      fakegame.py (WS0) and, later, the real lockstep runner (WS2)
web/         FastAPI + placeholder page
sync/        GitHub + Linear pollers (WS7)
db/          SQLite migrations (SPEC 4.6)
ops/         systemd units and tunnel notes (WS10)
match/       match configs (maps, civs, teams, speed)
factions/    starter bots
tests/       contract tests and recorded snapshots
prototype/   Dec 13 runner that talked to a real 0 A.D. — later workstreams build on it
```

## What this workstream does not do

WS1 installs 0 A.D. Release 28. WS2 is the real runner. WS3 is the sandbox. WS4 is fog of war. WS5 is the full team/spectator/admin UI. Do not start `pyrogenesis` from this tree yet. Do not open a public tunnel.

## License and event

Workshop: "Agents on the Team", Fri Dec 18 2026, 5:00–5:52 PM Alaska time, LIB 307, UAA Consortium Library.
