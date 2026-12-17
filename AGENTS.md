# Agent rules: legal Arena bots

Teams ship **`general.py`** by keyed zip upload (`POST /api/submit`, see [factions/README.md](factions/README.md)); a merged PR into **`factions/<slug>/`** is the optional/retro path. Runner calls `act(view)` in **bubblewrap**: **150 ms**/tick, **no network**, stdlib + `arena` (+ `numpy`). Keys and contracts: [docs/SPEC.md](docs/SPEC.md) §4, [docs/python-style.md](docs/python-style.md). CI: pass **`check`** ([`.github/workflows/check.yml`](.github/workflows/check.yml); locally `bash ops/repos/run-check.sh`) — don’t touch `ops/repos/` in bot PRs.

---

## Objective

**`conquest_units`:** win when every enemy has **no military units** and **no civic centres**. Wipe their army, then break their capitals. Alliances OK; last standing team wins.

---

## Workshop pace: a tournament of rounds (5-min match, 5-min review)

- **Rounds** (default **6**). Each round: one **match** of all 8 teams on the projector, about **5 wall-minutes** at the fastest speed the engine holds (≈35–40 game-minutes: a real war), then a **review** of **5 minutes**. The next match starts by itself when the review ends.
- **A match ends** at a `conquest_units` win or at the 5-minute cap. At the cap a **score tiebreak** decides (still standing, then score/population, then kills); it is recorded as a cap. Fog applies to your bot and your team view during the match.
- **Everything is revealed after each match:** every team's bot **source** for that round (`GET /api/rounds/<n>/bots`, page `/rounds/<n>`), the full map view with the timeline and fights, every team's stats, the replay zip and every team's rejects. Read your rivals' code during review, then improve yours.
- **Upload** with one command: `curl -H "X-Team-Key: $TEAM_KEY" -F bot=@general.py https://arena.gameplan-science.com/api/submit` (or the **Upload bot** box at the top of your team page).
- **Uploads go in the next match.** Upload any time; the answer says **`queued for round N`** (`queued_for_round` in the JSON). Your newest accepted upload when a match starts is the bot that plays it.
- **Teams are the nations** (Rome, Athens, Sparta, …). Each person joins one on **`/join`** (pick a team with room, or *put me anywhere*) and gets the team's key `ccworkshop_<slug>_<PIN>`, team page, Slack channel `#team-<slug>` and Linear project. Everyone on a team shares the key and works on one bot together.
- **Standings** count per team: points per match (8 for first of 8 … 1 for last), wins, kills and losses, resources gathered and spent, units trained, buildings built, peak population. `GET /api/tournament/standings`.

**Your bot should:** `gather` + `train` while building army; **`gather` + `train` again if your military is wiped**; keep **`train` during combat** so you can siege civic centres after their army is gone. A match is short but a full game: an economy that keeps growing beats an early rush that stalls.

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