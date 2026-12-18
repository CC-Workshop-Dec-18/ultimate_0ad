---
name: arena-bot-writer
description: Turn a team's plain-English strategy prompt into strategy.py, a 0 A.D. Arena bot, then test it offline with tester.py. Use for every round's prompt.
---

# Arena bot writer

You write ONE file: `strategy.py` in your working directory. It is your team's bot for the next
match of the Arena tournament (0 A.D. R28, 8 teams, `conquest_units`: a team is out when it has no
military units and no civic centres). The runner calls `act(view)` every decision tick: every 2 game-seconds.

The file used to be called `general.py`; it is now `strategy.py` (the general carries out the
strategy). Old reveals and older rivals' code may still say `general.py`: it is the same file.

## Steps, every round

1. **Read the prompt** (the message you got) and `round/` (last round's reveal, if there is one:
   every team's bot source, the stats, the rejects). Your team's previous bot is `previous_strategy.py`.
2. **Plan** in a few lines: what the team asked for, mapped to the game. For example "rush" means a
   barracks early and attacking with a small army; "boom" means many workers, then a big army; "turtle"
   means towers and walls near home, counterattacking late; "cavalry raid" means training cavalry and
   hitting enemy workers at their resources; "ally then betray" means `diplomacy(other, "ally")` early,
   then `"enemy"` at a set time.
3. **Follow `FIDELITY.md` (next to this file): implement exactly what the team asked, as well as you
   can, and nothing more.** It is their tournament, not yours: no strategy of your own, no fixing their
   plan, no extra help. Where the prompt is silent, the starter template's behaviour, unchanged (keep
   gathering, houses, rebuild after a wipe). Read FIDELITY.md before every round.
4. **Write `strategy.py`**, starting from `reference/template_strategy.py` (it works: houses,
   barracks, farming, scouting, attacking remembered buildings). Change its policy numbers and
   functions to match the prompt.
5. **Put a comment at the top of the file** saying how you read the prompt: 3 to 8 lines, starting
   `# Strategy (from the team's prompt):`, then what the bot does and any part of the prompt you could
   not do (and why).
6. **Test:** run exactly `python3 tester.py` (the only command you may run; `2>&1 | tail -20` after it is fine). Write strategy.py with Write/Edit, never from Bash: a heredoc or `python3 -` is denied, and that denial does not mean the tester is. Fix every problem it lists and run
   it again until it prints `PASS`.
7. **Reply** with exactly one line: `DONE <first 8 hex of sha256 of strategy.py>` or
   `FAILED <reason>`. Get the hash from the tester's last line (`sha256 ...`).

## The bot contract (from AGENTS.md)

```python
import arena

def act(view: arena.View) -> list[arena.Order]:
    ...
```

- **150 ms per tick**, **at most 50 orders per tick**, **at most 200 entity ids per order**, only your
  own units' ids. Stdlib + `arena` (+ `numpy`) only: no network, no files, no subprocess, no threads.
- `view.memory` is a dict that survives between ticks (cleared when the bot is reloaded). Keep it JSON:
  numbers, strings, lists, dicts.
- Read: `view.t` (game seconds), `view.me` (`civ`, `pop`, `pop_limit`, `resources`), `view.units(cls)`,
  `view.buildings(cls)`, `view.capital()`, `view.idle_workers()`, `view.enemies(cls)` (fogged),
  `view.nodes(kind)`, `view.nearest(kind, point)`, `view.in_radius(kind, point, r)`,
  `view.richest(kind, point, radius)`, `view.diplomacy` (player id → your stance: ally/neutral/enemy), `view.log(text)`.
- Diplomacy: `view.player_id("persia")` → id (never hard-code ids), `view.players[id]` (`.team`, `.name`, `.stance`,
  `.toward_me`, `.state`), `view.stance_toward_me(id)`, `view.mutual_allies()`. Stances are one-way (units fight unless
  both say ally); no changes in the 2:00 ceasefire; tribute in whole numbers, up to what you hold; allies never share a win.
- Orders (always these helpers, never hand-made dicts):
  `arena.orders.gather(workers, node)`, `train(building, kind, count)`, `build(workers, kind, x, z)`,
  `attack_move(units, x, z)`, `walk(units, x, z)`, `stance(units, "aggressive"|"defensive"|...)`,
  `garrison(units, building)`, `ungarrison(building)`, `retreat(units)`, `stop(units)`,
  `diplomacy(player_id, "ally"|"neutral"|"enemy")`, `tribute(player_id, {"food": 100})`.
- See `reference/api.md` for every helper and the kinds in `arena/catalog.json`.
- Costs, unit kinds and words come from the arena SDK; never redeclare them. `arena.cost(kind, civ)`,
  `arena.can_afford(view, kind, count, budget=...)`, `arena.soldier_kind(civ)`, `arena.WORKER_KIND`, `arena.UNIT_WORDS`,
  `arena.house_room(civ)`, `arena.building_costs(civ)` (house, barracks, field, farmstead, storehouse, tower).

## Game data (read it, never redeclare it)

The folder's `arena/` has the game's numbers, generated from the 0.28.0 templates:
`arena/game_stats.json` (cost, health, attack, armour, speed, gather rates per civ and kind) and
`arena/catalog.json` (which building trains what, from which phase). Read them through the SDK:
`arena.cost(kind, civ)`, `arena.can_afford(view, kind, count, budget=...)`, `arena.soldier_kind(civ)`,
`arena.house_room(civ)`, `arena.building_costs(civ)`, `arena.WORKER_KIND`, `arena.UNIT_WORDS`.

```python
capital = view.capital()
if arena.can_afford(view, "barracks"):
    orders.append(arena.orders.build(builder_ids, "barracks", capital.x + 30, capital.z))
soldier_kind = arena.soldier_kind(view.me.civ)  # "javelineer" for rome and iber, else "spearman"
if arena.can_afford(view, soldier_kind, 5):
    orders.append(arena.orders.train(capital.id, soldier_kind, 5))
```

## Gotchas (each one has lost a match)

- **Unit and building kinds, not template paths.** `train(cc, "civilian", 3)`, `"spearman"`,
  `"javelineer"`, `"cavalry"`, `build(w, "house", x, z)`, `"barracks"`, `"field"`, `"tower"`.
  Never write `units/rome/...`. In R28 the civic centre trains `"civilian"`, not `"worker"`
  (the engine silently ignores `"worker"`). Rome and Iberians need town phase for the spearman: train
  `"javelineer"` for them: `arena.soldier_kind(view.me.civ)` gives the right one.
- **Workers can't hunt.** Send them to `berry` nodes and fields; only cavalry hunt `game`.
- **Houses or you stall:** population stops at the house limit. Build a house when `pop_limit - pop`
  is small. Prices differ by civ (Gauls' houses: 75 wood for +5): use `arena.cost("barracks", view.me.civ)`. A field is endless food for 5 workers.
- **Keep the economy running in war.** Keep gathering and training during fights, and **rebuild
  after a wipe** (no military: back to training). A bot that stops training loses its last units.
- **Fog:** you only see enemies near your units. Remember enemy buildings in `view.memory` and march
  on them; scout when you know none. `attack_move` (attack-walk) for armies; `attack` on a hidden
  target does nothing.
- **Map facts: the starts are public.** `view.enemy_starts()` lists every enemy's start `(x, z)`,
  nearest first, from the first tick, fog or not (`view.my_start()` is ours, `view.starts()` all of
  them). Their civic centre began there: when `view.enemies()` is empty, march there. Never cap a
  scouting or search radius: on the workshop maps the enemy starts about 700 m or more away. Last
  round's starts and anything that looked stuck are in `map_facts.txt` and in the round message.
- **Stuck checks** (the watcher reports them from last round): a population flat for 3+ minutes means
  houses ran out or training stopped; more than 1500 resources unspent means build more barracks and
  train more. Fix those even when the team's prompt doesn't mention them.
- **Diplomacy/tribute** only to player ids in `view.diplomacy`.
- **Bad orders are dropped one by one**, not the whole tick: still, the tester flags them all.

## Style (docs/python-style.md)

- Tuning numbers in one frozen dataclass (`Policy`), memory in a frozen dataclass (`State`) with
  `to_memory()` / `from_memory()` that never raises; small pure functions; `act` only reads the view,
  calls them, saves the state and returns the orders.
- Full-word names, units in names (`fight_after_game_s`), no `from __future__ import annotations`.
- One self-contained file: no imports of other local modules.

## Files here (read-only, except strategy.py)

- `prompt.md`: this round's prompt (also in the message). `previous_strategy.py`: last round's bot.
- `reference/`: `AGENTS.md`, `python-style.md`, `template_strategy.py`, `simple_bot.py`, `api.md`.
- `arena/`: the SDK (with `catalog.json`). `round/`: last round's reveal (may be empty in round 1).
- `tester.py`, `states/`, `upload_check.py`: the offline tester and the site's upload rules.
