---
name: arena-team-bot
description: Write or fix a legal Arena 0 A.D. team bot (strategy.py or HTTP agent). Use when the user works in factions/, asks about /api/state, /api/orders, sandbox limits, or workshop gotchas.
---

# Arena team bot

## Objective

Matches run **`conquest_units`**: eliminate every enemy’s **military units** and **civic centres** (civil centres). That is the only engine win — not score, map %, or resources alone. Read [AGENTS.md](../../AGENTS.md) § Objective.

## First read

1. [AGENTS.md](../../AGENTS.md) — contract, HTTP API, gotchas.
2. [docs/SPEC.md](../../docs/SPEC.md) — §4 contracts.
3. [docs/python-style.md](../../docs/python-style.md) — frozen dataclasses.

## Match bot checklist

- Implement `act(view: arena.View) -> list[arena.Order]` in `factions/<slug>/strategy.py`.
- Only order **own** unit/building ids from `view.units()` / `view.buildings()`.
- Strategy state: pure functions + `view.memory` (or frozen dataclass serialized to memory).
- ≤ 50 orders per tick; allowed command types per SPEC §4.3.
- Strategy should pursue **conquest_units** (destroy enemy army + civic centres).
- Participants ship by **prompt**: the team page `/team/<slug>` or `POST /api/prompt` (team, name, prompt); the team's engineer writes `strategy.py` from it (`factions/README.md`). No team keys.

## Choosing resource nodes

- `view.nodes(kind)`, `view.nearest(kind, point)`, `view.in_radius(kind, point, r)`, `view.richest(kind, point, radius)` return fogged `arena.ResourceNode` rows (`id`, `kind`, `x`, `z`, `amount`, `seen_t`, `visible`).
- `amount` is last seen and only updates while `visible`; check `seen_t`. Explored-but-never-seen nodes have `amount=None`.
- `arena.orders.gather(workers, node_or_id)`; unexplored, unknown, or depleted ids are rejected (that order only) onto your rejects feed. Re-pick when your target leaves `view.nodes()`.
- Full example: [AGENTS.md](../../AGENTS.md) § Choosing which tree, berry bush, or mine to gather.

## Watching (read-only, no key)

```text
GET  {BASE}/api/state?team={slug}
GET  {BASE}/api/errors?team={slug}&since={last_id}
```

Bots play only by upload: `POST /api/orders` answers 410. On silent failures, **poll errors** — do not guess.

## Gotchas (do not reintroduce)

| Issue | Fix |
|-------|-----|
| R28 Gaul wrong templates (`support_civilian`, etc.) | Use `arena/catalog.json` |
| `GetPlayerByID` for missing player | Only ids in match / `view.diplomacy` |
| Assuming full enemy positions | Fog — `view.enemies()` only |

## CI

Merged bot PRs must pass **`check`** — see `.github/workflows/check.yml` (run locally: `bash ops/repos/run-check.sh`). Do not modify `ops/repos/` in bot PRs.

## Template

Copy [factions/_template/](../../factions/_template/) into the team slug folder.