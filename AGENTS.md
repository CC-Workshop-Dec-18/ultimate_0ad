# Agent rules: legal Arena bots

Workshop teams ship strategy in **merged PRs**. The runner loads `factions/<your-slug>/general.py` in a **bubblewrap** sandbox: **150 ms** wall clock per `act()` call, **no network**, read-only bot folder, stdlib + `arena` (+ `numpy` when enabled).

**Source of truth:** [docs/SPEC.md](docs/SPEC.md) (contracts, section 4). **Python shape:** [docs/python-style.md](docs/python-style.md). **PR gate:** [PR #6](https://github.com/mjveilleux/ultimate_0ad/pull/6) (`check` job) — do not edit `ops/repos/` or that workflow in bot PRs.

---

## Objective (what “winning” means)

Workshop matches use the engine victory condition **`conquest_units`** (`VictoryConditions` in `match/*.json`, script `ConquestUnits.js`).

**You win when every enemy team has no military units left and no civic centres** (civil centres). Wipe their army and destroy their capitals — economy-only play or map control without eliminating those targets does **not** end the match.

Plan for: scout under fog, `attack-walk` armies into fights, and target enemy `civic_centre` / military. Allied diplomacy is allowed, but only one team (or alliance) is left standing at conquest.

---

## Two ways to play

| Mode | Where code lives | How it runs |
|------|------------------|-------------|
| **Match bot** | `factions/<slug>/general.py` in this repo | Runner calls `act(view)` each decision tick |
| **HTTP agent** (dev / sidecar) | Your machine or team repo | Poll state, POST orders with **team key** |

Both obey the same rules: **only your units**, **fog-limited vision**, **allowed order types only**.

---

## Match bot (what you merge)

```python
# factions/<slug>/general.py
from __future__ import annotations

import arena
from arena import Order, View


def act(view: View) -> list[Order]:
    """Pure decision: View in → orders out. Use view.memory for state between ticks."""
    units = [u.id for u in view.units(cls="infantry")]
    if not units:
        return []
    cap = view.capital()
    if cap is None:
        return []
    return [arena.orders.attack_move(units, cap.x + 40, cap.z)]
```

Copy [factions/_template/](factions/_template/) to `factions/<slug>/` and edit only **your** folder.

### Imports and sandbox

- **Allowed:** Python 3.12+ stdlib, `arena`, `numpy`.
- **Forbidden:** network, subprocess, writing outside your faction dir, importing other teams’ code.
- Over budget or crash: tick dropped; repeated failures → bot **benched** (see team page / errors API).

### Decision logic style

Use **frozen dataclasses** and **pure functions** for strategy state (see [docs/python-style.md](docs/python-style.md)). Persist scratch data in `view.memory` (cleared on hot reload).

### Orders (SDK)

```python
arena.orders.walk(units, x, z)
arena.orders.attack_move(units, x, z)   # prefer over bare attack for moving armies
arena.orders.gather(workers, entity_id)
arena.orders.train(building_id, "spearman", count)  # kinds from arena/catalog.json
arena.orders.build(workers, "house", x, z)
arena.orders.stance(units, "aggressive")
arena.orders.diplomacy(player_id, "ally")
arena.orders.tribute(player_id, {"food": 100})
```

Limits: ≤ **50** orders per tick, ≤ **200** entity ids per order. Every entity must be **owned by your player** at execution time.

---

## HTTP agent (poll + POST)

Use the **secret team key** from the admin page (never commit it). Base URL is the room tailnet / tunnel host.

```bash
# State (fogged for your team only)
curl -sS "$BASE/api/state?key=$TEAM_KEY" | jq '.me, .units | length'

# Orders (JSON body)
curl -sS -X POST "$BASE/api/orders?key=$TEAM_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"orders":[{"type":"attack-walk","entities":[4211],"x":400,"z":380,"targetClasses":{"attack":["Unit","Structure"]},"queued":false}],"note":"rush"}'
```

**Allowed `type` values:** `walk`, `attack-walk`, `attack`, `gather`, `train`, `construct`, `stance`, `formation`, `stop`, `garrison`, `ungarrison`.

On **400**, read the error — do not retry the same payload blindly:

```bash
curl -sS "$BASE/api/errors?key=$TEAM_KEY&since=0" | jq '.errors[:5]'
```

`GET /api/state?key=…` also includes an `errors` array. Kinds include `rejected_order`, `invalid_bot`, `sandbox`, `engine`.

Minimal loop (stdlib): see [factions/_template/http_agent.py](factions/_template/http_agent.py).

---

## Cursor / Claude on your team

- Project rules: [.cursor/rules/arena-team-bot.mdc](.cursor/rules/arena-team-bot.mdc)
- Skill (optional): [.cursor/skills/arena-team-bot/SKILL.md](.cursor/skills/arena-team-bot/SKILL.md)
- Edit **only** `factions/<your-slug>/` unless fixing shared docs with coordinator approval.
- Before opening a PR: `make test` when available; your PR must pass **`check`** ([PR #6](https://github.com/mjveilleux/ultimate_0ad/pull/6)).

---

## Gotchas (live match, Dec 13 2026)

These burned us once; don’t repeat them.

1. **R28 Gaul template names** — Paths like `units/gaul/support_civilian`, `javelineer`, `spearman`, `cavalry`, `house`, `civil_centre`, `fortress` failed to load on **0.28**. Use **`arena/catalog.json`** / `/templates` for Release 28; don’t copy Alpha-era names from old wikis.
2. **Player ids in the match** — `GetPlayerByID: no player defined for id '4'` when the duel had **only players 1–2**. Never hard-code diplomacy or queries for slots that aren’t in `match.json` / your `view.diplomacy` keys.
3. **Rejected orders** — The server records why (`entity not owned`, `disallowed type`, etc.). Read **`GET /api/errors?key=…`** or `state["errors"]`; don’t guess from silent no-ops.
4. **Fog of war** — `GET /api/state` and the team WebSocket are **filtered server-side**. You do **not** get the other team’s full army off-screen; `visible_enemies` / fogged units only. Spectator keys are separate.
5. **Secret keys** — Team page `/t/<key>` and `?key=` on APIs are **unguessable secrets**. Don’t paste keys into public chat, screenshots, or git. `dev-*` keys in tests are not for production.
6. **Movement** — Direct `attack` on unseen targets does nothing; use **`attack-walk`** for advancing armies ([SPEC.md](docs/SPEC.md) §1).
7. **Native GUI noise** — Under `-rl-interface`, the window may stay on a loading tip while the sim runs; trust runner health / API, not the splash screen alone.

---

## Checklist before merge

- [ ] Only `factions/<your-slug>/` changed (plus your tests if any).
- [ ] `act()` returns valid orders; no network/filesystem escape patterns.
- [ ] Strategy uses catalog kinds, not hand-rolled R26 template paths.
- [ ] Diplomacy/tribute targets exist in the current match player list.
- [ ] You’ve read recent `errors` after a test POST.