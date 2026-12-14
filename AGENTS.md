# Agent rules: legal Arena bots

Teams ship **`factions/<slug>/general.py`** in merged PRs. Runner calls `act(view)` in **bubblewrap**: **150 ms**/tick, **no network**, stdlib + `arena` (+ `numpy`). Keys and contracts: [docs/SPEC.md](docs/SPEC.md) §4, [docs/python-style.md](docs/python-style.md). CI: pass **`check`** ([PR #6](https://github.com/mjveilleux/ultimate_0ad/pull/6)) — don’t touch `ops/repos/` in bot PRs.

---

## Objective

**`conquest_units`:** win when every enemy has **no military units** and **no civic centres**. Wipe their army, then break their capitals. Alliances OK; last standing team wins.

---

## Workshop pace (~20 minutes)

Room matches are **sped up** so a full war finishes in about **20 minutes wall clock** (fits a ~1 hour team session with briefing and debrief). Expect a short **economy phase** (gather/train, military held or capped) before main fights — not a 2-minute rush from spawn.

**Your bot should:** `gather` + `train` while building army; **`gather` + `train` again if your military is wiped**; keep **`train` during combat** so you can siege civic centres after their army is gone.

Copy-paste starting point: **[factions/_template/general.py](factions/_template/general.py)**.

---

## Match bot

```python
def act(view: arena.View) -> list[arena.Order]:
    ...
```

Edit **only** `factions/<your-slug>/`. Persist strategy in `view.memory` (cleared on reload). Use frozen dataclasses + pure helpers per [docs/python-style.md](docs/python-style.md).

### Orders (use the same helpers as `_template`)

```python
arena.orders.gather([w.id for w in workers], resource_entity_id)
arena.orders.train(capital.id, "spearman", count)   # kinds from arena/catalog.json
arena.orders.attack_move(unit_ids, x, z)
arena.orders.diplomacy(other_player_id, "ally")     # "neutral" | "enemy"
arena.orders.tribute(other_player_id, {"food": 100})
```

≤ **50** orders/tick, ≤ **200** entity ids/order — **own units only**.

---

## HTTP sidecar (optional)

```bash
curl -sS "$BASE/api/state?key=$TEAM_KEY"
curl -sS -X POST "$BASE/api/orders?key=$TEAM_KEY" -H 'Content-Type: application/json' \
  -d '{"orders":[{"type":"attack-walk","entities":[4211],"x":400,"z":380,"targetClasses":{"attack":["Unit","Structure"]},"queued":false}]}'
```

Rejections: **`GET /api/errors?key=…`** or `state.errors` — don’t guess. Loop example: [factions/_template/http_agent.py](factions/_template/http_agent.py).

---

## Cursor

[.cursor/rules/arena-team-bot.mdc](.cursor/rules/arena-team-bot.mdc) · [.cursor/skills/arena-team-bot/SKILL.md](.cursor/skills/arena-team-bot/SKILL.md)

---

## Gotchas

1. **R28 templates** — don’t use Alpha paths like `units/gaul/support_civilian`; use **`arena/catalog.json`**.
2. **Player ids** — only ids present in the match / `view.diplomacy` (no phantom player 4 in a 2p duel).
3. **Fog** — you never see the other team’s full positions; plan from `view.enemies()` / `visible_enemies`.
4. **Keys** — team URLs/API keys are secrets; never commit.
5. **`attack-walk`** for advancing armies; blind `attack` on hidden targets is a no-op.

---

## Merge checklist

- [ ] Only your `factions/<slug>/` (plus tests if any)
- [ ] Economy + conquest path; diplomacy/tribute targets exist in match
- [ ] Checked `/api/errors` after test orders