# Agent rules: legal Arena bots

**Where everything is** (each team's page, Slack channel and Linear project; the API, data and docs): [docs/LINKS.md](docs/LINKS.md).

Each team's bot is **`strategy.py`** (the general carries out the strategy; it used to be `general.py`, and an old `general.py` still loads), built from the team's prompt (sent on the team page `/team/<slug>`; see [factions/README.md](factions/README.md)); a merged PR into **`factions/<slug>/`** is the optional/retro path. Runner calls `act(view)` **every 2 game-seconds** in **bubblewrap**: **150 ms**/tick, **no network**, stdlib + `arena` (+ `numpy`). Contracts: [docs/SPEC.md](docs/SPEC.md) §4, [docs/python-style.md](docs/python-style.md). CI: pass **`check`** ([`.github/workflows/check.yml`](.github/workflows/check.yml); locally `uv sync`, then `uv run bash ops/repos/run-check.sh`) — don’t touch `ops/repos/` in bot PRs.

---

## Objective

**`conquest_units`:** win when every enemy has **no military units** and **no civic centres**. Wipe their army, then break their capitals. Alliances OK; last standing team wins: allies **never share a win**, so a match with two allies left goes on until one beats the other, or to the cap and its tiebreak.

---

## Workshop pace: a tournament of rounds (10-min match, 5-min review)

- **Rounds** (default **3**). Each round: one **match** of all 8 teams on the projector, about **10 wall-minutes** at the fastest speed the engine holds (≈60 game-minutes with 8 teams: a real war), then a **review** of **5 minutes**. The next match starts by itself when the review ends.
- **A match ends** at a `conquest_units` win or at the 10-minute cap. At the cap a **score tiebreak** decides (still standing, then score/population, then kills); it is recorded as a cap. Fog applies to your bot and your team view during the match.
- **Everything is revealed after each match:** every team's bot **source** for that round (`GET /api/rounds/<n>/bots`, page `/rounds/<n>`), the full map view with the timeline and fights, every team's stats, the replay zip and every team's rejects. Read your rivals' code during review, then improve yours.
- **Ship a bot: send a prompt.** Describe your strategy in plain words in the **prompt box** on your team page `/team/<slug>`, or `curl -F team=<slug> -F name=<you> -F prompt=@strategy.md https://arena.gameplan-science.com/api/submit`. **Only people on the team may send its prompt:** `name` must be the name you joined that team with on `/join` (any case); anyone else gets a 403 with the team's join link. An agent sending for its person uses that person's joined name. Your team's **engineer** (a Claude Code session, one per team, that knows everything in this file) turns your team's newest prompt into `strategy.py`, follows it faithfully (a bad plan too: it is your plan), tests it offline, and it plays the next match. The team page shows *your prompt for round N*, its status (writing, ready, failed) and, once that match ends, the code it became. If the engineer's bot fails the checks twice, your last good bot plays and the reason shows on the team page.
- **Prompts go in the next match.** The answer says **`queued for round N`**. Prompts sent during a match, or in the first 2 minutes of a review, are for the next match; later ones for the one after (writing and testing a bot takes the engineer about 2–2.5 minutes). The **last** prompt your team sends for a round wins.
- **Prompts are revealed too:** after each match, every team's prompt for that round, who sent it and when, beside its code (`GET /api/rounds/<n>/prompts`, page `/rounds/<n>`). Before the match ends no page shows a prompt's text (your own browser keeps what you sent). Each round's bots and prompts also land in git: branch `tournament/<id>/round-<N>`, `factions/<slug>/strategy.py` and `PROMPT.md`.
- **The rest of this file** is what your engineer reads: the bot contract, orders and gotchas. Write your prompt in game terms (economy, army, when to attack, whom to ally); you don't need Python.
- **Teams are the nations** (Rome, Athens, Sparta, …). Each person joins one on **`/join`** (pick a team with room, or *put me anywhere*) and lands on the public team page `/team/<slug>`, with its Slack channel `#team-<slug>` and Linear project. No keys, no PINs. Everyone on a team works on one bot together.
- **Standings** (one rule, on every standings view): **rounds won**, then **points** (each match: 8 for 1st of 8 … 1 for last), then **infantry kills**, **civilian kills**, **civic centres destroyed**. A kill counts whoever made it, units, towers or a civic centre's arrows. Also shown: kills and losses, resources gathered and spent, units trained, buildings built, peak population. `GET /api/tournament/standings`.

**Your bot should:** `gather` + `train` while building army; **`gather` + `train` again if your military is wiped**; keep **`train` during combat** so you can siege civic centres after their army is gone. A match is short but a full game: an economy that keeps growing beats an early rush that stalls.

Copy-paste starting point: **[factions/_template/strategy.py](factions/_template/strategy.py)**.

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

## Diplomacy: allies, tribute and betrayal

Every player starts as everyone's enemy. Stances are **one-way**: `diplomacy(persia, "ally")` sets *your* stance toward Persia; Persia's toward you is its own choice. Units of two players fight unless **both** say ally. Diplomacy is public in-game, so every team sees who allied with whom (and the timeline and feed say it: *Rome allied with Persia*, *Rome broke its alliance with Persia*, *Persia sent Rome 100 food*).

- `view.players` — every other player by id: `.team` (slug), `.name`, `.civ`, `.stance` (yours toward them), `.toward_me` (theirs toward you), `.state` (`active` / `defeated`).
- `view.player_id("persia")` → its id (slug or name, any case); `view.stance_toward_me(id)`; `view.allies()` (whom you set to ally); `view.mutual_allies()` (allied both ways).
- `view.enemies()` leaves out units of players you set to ally; `view.enemy_starts()` lists only players you are at war with.
- **No changes during the ceasefire** (the first 2:00 of a match): a `diplomacy` order then is rejected with the reason. Tribute works any time, in whole numbers, up to what you hold.
- Rejected with a reason on your rejects feed, never silently: an id not in the match, yourself, a defeated player, a tribute you can't pay.

```python
import arena

def act(view: arena.View) -> list[arena.Order]:
    persia = view.player_id("persia")
    if persia is None or not view.players[persia].is_in:
        return []
    orders = []
    if view.t < 15 * 60:  # ally until 15:00, then turn on them
        if view.diplomacy.get(persia) != "ally":
            orders.append(arena.orders.diplomacy(persia, "ally"))
        minute = int(view.t // 60)
        if view.stance_toward_me(persia) == "ally" and view.memory.get("paid") != minute and view.me.resources.get("food", 0) >= 100:
            view.memory["paid"] = minute  # 100 food a minute while they stay our ally
            orders.append(arena.orders.tribute(persia, {"food": 100}))
    elif view.diplomacy.get(persia) != "enemy":
        orders.append(arena.orders.diplomacy(persia, "enemy"))
    return orders
```

---

## Choosing which tree, berry bush, or mine to gather

`view.nodes(kind)` lists resource nodes **your team has explored** (fog applies). Each is a frozen `arena.ResourceNode`: `id`, `kind` (`tree`, `berry`, `fish`, `game`, `stone`, `metal`), `x`, `z`, `amount`, `seen_t`, `visible`.

- `amount` is the **last value you saw**. It only updates while `visible` is true; otherwise read `seen_t` (game seconds) to judge how stale it is. `None` means explored but never seen.
- A depleted node disappears from the list once you see it empty. A node you cannot see may already be gone.
- Helpers: `view.nearest(kind, point)`, `view.in_radius(kind, point, radius)`, `view.richest(kind, point=None, radius=None)`. Kinds also accept `"wood"`, `"food"` (berry/fish/game), `"rock"`.
- `arena.orders.gather(workers, node)` takes a node or an id. An unexplored, unknown, or known-depleted id is **rejected** (only that order, you are not benched); the reason shows on your rejects feed (`state.rejects`, `GET /api/rejects?team=<slug>`). Check it after trying new ids.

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

## Watching your bot

Bots play **only by upload**: there are no live orders (`POST /api/orders` answers 410) and no sidecar. Everything is read-only and needs no key. Add `?team=<slug>` for your team's fogged view; leave it off for the public full map.

```bash
export ARENA_URL=https://arena.gameplan-science.com
curl -sS "$ARENA_URL/api/state?team=rome"     # your fogged view: me, units, buildings, visible_enemies, feed, errors
curl -sS "$ARENA_URL/api/errors?team=rome"    # rejected orders and bot errors
curl -sS "$ARENA_URL/api/bot?team=rome"       # the live bot and upload history (who uploaded, when)
```

Rejections: **`GET /api/errors?team=<slug>`** or `state.errors` — don’t guess. A small watcher that prints a one-line summary and new rejects: [factions/_template/http_agent.py](factions/_template/http_agent.py).

---

## Cursor

[.cursor/rules/arena-team-bot.mdc](.cursor/rules/arena-team-bot.mdc) · [.cursor/skills/arena-team-bot/SKILL.md](.cursor/skills/arena-team-bot/SKILL.md)

---

## Gotchas

1. **Unit kinds, not paths** — `train(cc, "worker" | "spearman" | "cavalry" …)`; the SDK resolves them through **`arena/catalog.json`**, generated from the real 0.28.0 templates. Not every civ has every kind, and a building trains only some units, some only from town phase (Rome and Iberia have no phase-1 spearman; train javelineers or swordsmen). A train order the building can't do now is **rejected with the reason** on your rejects feed, e.g. `train spearman: barracks makes infantry_spearman_b only after town phase (you are in village); it trains now: javelineer, swordsman`. Don’t hard-code template paths. Costs, health, attack and speed per kind and civ: **`arena/game_stats.json`** (served as `GET /api/game/stats?civ=&kind=`; the catalog as `GET /api/game/catalog`).
2. **Player ids** — only ids present in the match: `view.players` / `view.player_id("rome")` (no phantom player 4 in a 2p duel). Don't hard-code ids: the slot order changes.
3. **Fog** — you never see the other team’s full positions; plan from `view.enemies()` / `visible_enemies`. Resource nodes are fogged too: only explored ones are listed, with last-seen amounts. **Start positions are public:** `view.enemy_starts()` lists every enemy's start `(x, z)` (their first civic centre), nearest first, from tick 1; march there when you see nobody, and never cap a scouting radius (starts are ~700 m+ apart).
4. **`attack-walk`** for advancing armies; blind `attack` on hidden targets is a no-op.
5. **Workers can't hunt.** `"food"` includes `game` (animals); civilians/women sent to hunt do nothing, silently. Send workers to `berry` (or fields) and hunt with cavalry.
6. **`diplomacy` / `tribute`** work (see *Diplomacy* above): stances are one-way, nothing changes during the ceasefire, allies never share a win. A bad order is rejected **alone** with its reason (see `/api/errors?team=<slug>`); the rest of your orders that tick still run.
7. **Builds the engine can't place.** The runner checks every `build` first: a spot blocked by a building, tree or rock moves to the nearest valid spot within 40 m (a note on your feed); with no valid spot, not enough resources, the building limit reached or a phase missing, the order is **rejected with the reason**. Don't pull builders off a foundation the next tick: an unfinished house is still a foundation, adds no population room, and `is_complete` stays `False`.

---

## Merge checklist

- [ ] Only your `factions/<slug>/` (plus tests if any)
- [ ] Economy + conquest path; diplomacy/tribute targets exist in match
- [ ] Checked `/api/errors?team=<slug>` after a match