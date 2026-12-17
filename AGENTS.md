# Agent rules: legal Arena bots

Teams ship **`general.py`** by keyed zip upload (`POST /api/submit`, see [factions/README.md](factions/README.md)); a merged PR into **`factions/<slug>/`** is the optional/retro path. Runner calls `act(view)` in **bubblewrap**: **150 ms**/tick, **no network**, stdlib + `arena` (+ `numpy`). Keys and contracts: [docs/SPEC.md](docs/SPEC.md) §4, [docs/python-style.md](docs/python-style.md). CI: pass **`check`** ([`.github/workflows/check.yml`](.github/workflows/check.yml); locally `bash ops/repos/run-check.sh`) — don’t touch `ops/repos/` in bot PRs.

---

## Objective

**`conquest_units`:** win when every enemy has **no military units** and **no civic centres**. Wipe their army, then break their capitals. Alliances OK; last standing team wins.

---

## Workshop pace: one real-time main game + fast practice games

- **Main game** (projector): all 8 teams in one match at **real time** (1x). Bots are pinned when the round starts. A safety limit (default **25 wall-minutes**) ends it; then the **highest score** wins (still standing, then population, then kills).
- **Uploads take effect next round.** Upload any time, also during the main game: the answer says **`queued for round N+1`** (`queued_for_round` in the JSON) and that bot plays from the next round.
- **Practice games** (scrimmages): a second, headless engine plays 8-team matches back to back at max speed (~8x) with every team's **newest** upload, so you see the effect of a change within minutes. Your results and your own rejects/errors: your team page or `GET /api/scrimmages` (with `X-Team-Key`).
- Stats count per **team of people** (the name you chose on `/join`), not per nation: the nation (and civ) you play is just this match's slot.

**Your bot should:** `gather` + `train` while building army; **`gather` + `train` again if your military is wiped**; keep **`train` during combat** so you can siege civic centres after their army is gone. A real-time game is slow at the start: an economy that keeps growing beats an early rush that stalls.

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
arena.orders.gather(workers, node)                  # a ResourceNode or its id
arena.orders.train(capital.id, "spearman", count)   # kinds from arena/catalog.json
arena.orders.attack_move(unit_ids, x, z)
arena.orders.diplomacy(other_player_id, "ally")     # "neutral" | "enemy"
arena.orders.tribute(other_player_id, {"food": 100})
```

≤ **50** orders/tick, ≤ **200** entity ids/order — **own units only**.

---

## Choosing which tree, berry bush, or mine to gather

`view.nodes(kind)` lists resource nodes **your team has explored** (fog applies). Each is a frozen `arena.ResourceNode`: `id`, `kind` (`tree`, `berry`, `fish`, `game`, `stone`, `metal`), `x`, `z`, `amount`, `seen_t`, `visible`.

- `amount` is the **last value you saw**. It only updates while `visible` is true; otherwise read `seen_t` (game seconds) to judge how stale it is. `None` means explored but never seen.
- A depleted node disappears from the list once you see it empty. A node you cannot see may already be gone.
- Helpers: `view.nearest(kind, point)`, `view.in_radius(kind, point, radius)`, `view.richest(kind, point=None, radius=None)`. Kinds also accept `"wood"`, `"food"` (berry/fish/game), `"rock"`.
- `arena.orders.gather(workers, node)` takes a node or an id. An unexplored, unknown, or known-depleted id is **rejected** (only that order, you are not benched); the reason shows on your rejects feed (`state.rejects`, `GET /api/rejects` with `X-Team-Key`). Check it after trying new ids.

```python
from dataclasses import dataclass, replace

import arena


@dataclass(frozen=True)
class WoodPlan:
    node_id: int | None = None


def pick_wood(plan: WoodPlan, view: arena.View, home) -> WoodPlan:
    live = {n.id for n in view.nodes("wood")}
    if plan.node_id in live:
        return plan
    best = view.richest("wood", home, radius=120) or view.nearest("wood", home)
    return replace(plan, node_id=best.id if best else None)


def act(view: arena.View) -> list[arena.Order]:
    home = view.capital()
    workers = view.idle_workers()
    if home is None or not workers:
        return []
    plan = pick_wood(WoodPlan(view.memory.get("wood_node")), view, home)
    view.memory["wood_node"] = plan.node_id
    if plan.node_id is None:
        return []
    return [arena.orders.gather(workers, plan.node_id)]
```

---

## HTTP sidecar (optional)

Send the key in the **`X-Team-Key`** header, not the URL (URLs end up in proxy logs and shell history):

```bash
curl -sS -H "X-Team-Key: $TEAM_KEY" "$BASE/api/state"
curl -sS -X POST "$BASE/api/orders" -H "X-Team-Key: $TEAM_KEY" -H 'Content-Type: application/json' \
  -d '{"orders":[{"type":"attack-walk","entities":[4211],"x":400,"z":380,"targetClasses":{"attack":["Unit","Structure"]},"queued":false}]}'
```

`?key=$TEAM_KEY` still works everywhere except `POST /api/submit` (header only), and is what the current live runner (`live/server_three.py`) needs until it reads the header; `http_agent.py` sends the header and falls back to `?key=` when a server refuses it.

Rejections: **`GET /api/errors`** (with `X-Team-Key`) or `state.errors` — don’t guess. Loop example: [factions/_template/http_agent.py](factions/_template/http_agent.py).

---

## Cursor

[.cursor/rules/arena-team-bot.mdc](.cursor/rules/arena-team-bot.mdc) · [.cursor/skills/arena-team-bot/SKILL.md](.cursor/skills/arena-team-bot/SKILL.md)

---

## Gotchas

1. **Unit kinds, not paths** — `train(cc, "worker" | "spearman" | "cavalry" …)`; the SDK resolves them through **`arena/catalog.json`**, generated from the real 0.28.0 templates. Not every civ has every kind, and a building trains only some units, some only from town phase (Rome and Iberia have no phase-1 spearman; train javelineers or swordsmen). A train order the building can't do now is **rejected with the reason** on your rejects feed, e.g. `train spearman: barracks makes infantry_spearman_b only after town phase (you are in village); it trains now: javelineer, swordsman`. Don’t hard-code template paths.
2. **Player ids** — only ids present in the match / `view.diplomacy` (no phantom player 4 in a 2p duel).
3. **Fog** — you never see the other team’s full positions; plan from `view.enemies()` / `visible_enemies`. Resource nodes are fogged too: only explored ones are listed, with last-seen amounts.
4. **Keys** — team URLs/API keys are secrets; never commit. Send them as `X-Team-Key`, not `?key=`, in scripts.
5. **`attack-walk`** for advancing armies; blind `attack` on hidden targets is a no-op.
6. **Workers can't hunt.** `"food"` includes `game` (animals); civilians/women sent to hunt do nothing, silently. Send workers to `berry` (or fields) and hunt with cavalry.
7. **One key per team** — the web app (`arena.gameplan-science.com`) is the only key holder; use your team key for state, orders, upload and data. Prefer the `X-Team-Key` header over `?key=`.
8. **`diplomacy` / `tribute`** work; the target must be another player in this match (`view.diplomacy` keys). A bad order is rejected **alone** (see `/api/errors`); the rest of your orders that tick still run.

---

## Merge checklist

- [ ] Only your `factions/<slug>/` (plus tests if any)
- [ ] Economy + conquest path; diplomacy/tribute targets exist in match
- [ ] Checked `/api/errors` after test orders