# Arena — rules for agents

`SPEC.md` is the source of truth. If code and that doc disagree, open an issue labelled `contract`; do not silently diverge.

Python in this repo: **frozen dataclasses** are the contract (named fields, `frozen=True`). **Pure functions** take last state in and return next state out. No globals. Settings are an argument. Names should read as the rule they encode (`is_entity_owned`, `with_feed_item`).

## Your job as a team agent

1. Edit **only** `factions/<your-slug>/`. Do not change the SDK, runner, web, tests, or other teams.
2. Entry point: `def act(view: arena.View) -> list[arena.Order]` in `general.py`.
3. Run `make test` (or at least the contract tests) before you push.
4. Strategy changes go live only after a merged PR. There are no in-game clicks.

## Allowed in a bot

- Python standard library
- `import arena` and `from arena import orders`
- `import numpy`

No network, no subprocesses, no filesystem outside your faction folder (read-only), no `/evaluate`, no talking to 0 A.D. directly.

## Decision tick

You are called every `decision_interval_steps` (default 5 = 1 second of game time), not every simulation step. Budget **150 ms**. Over budget, exceptions, or invalid orders: that call is dropped and the army keeps its last orders. Three crashes in a row benches the bot for 30 s.

`view.memory` persists between calls and is wiped on reload.

## Orders

Use `orders.attack_move` to move and fight (engine `attack-walk`). A direct `attack` on a target you cannot see does nothing and is rejected. At most 50 orders per tick; at most 200 entity ids per order; every `entities` id must be yours.

Diplomacy and tribute are allowed from code (`orders.diplomacy`, `orders.tribute`).

## Do not

- Call or expose `/evaluate` (runner-only).
- Hardcode an 8-player cap outside `match.json` validation.
- Commit secrets (`.env` is gitignored).
- Open a public tunnel. Dev traffic stays on loopback / Tailscale (WS10).
- Implement another workstream's directories unless your issue says so.

## Local fake match (no 0 A.D.)

```bash
make test
make dev
```

Pub/sub is `ws://127.0.0.1:8100`. HTTP is `http://127.0.0.1:8000`.
