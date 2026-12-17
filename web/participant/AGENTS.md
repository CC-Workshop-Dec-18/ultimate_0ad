# Arena: rules for your team's bot

Your team's bot is one Python file, `general.py`. There are no keys or PINs.
Send your team's prompt from your team page (details coming). The server checks
the bot and, if it passes, it is your team's newest bot:
it plays the **next match** of the tournament (a 5-minute match, then a 5-minute
review where every team's code and stats are revealed). You do not need 0 A.D., GitHub or any install beyond `curl` (or Python).

- Server: `{{ARENA_URL}}`
- These rules: `{{ARENA_URL}}/bot/AGENTS.md`
- Starter bot: `{{ARENA_URL}}/bot/starter/general.py`
- Your team: each person joins at `{{ARENA_URL}}/join` with their name and picks a nation-team with room (Rome, Athens, ...) or "put me anywhere", and lands on the public team page `{{ARENA_URL}}/team/<slug>`. Everyone on a team shares the team page, Slack channel `#team-<slug>` and Linear project.
- Live map: `{{ARENA_URL}}/live`. Your team's slug is one of `rome athens sparta gaul carthage persia maurya britain`.

---

## Tell Claude Code:

Copy this into Claude Code. The copy on your /join page has your team and name
filled in; otherwise replace the team and name placeholders first.

```text
We are playing the Arena bot game. Our team is {{TEAM}}; I am {{NAME}}.

1. Run: export ARENA_URL={{ARENA_URL}} TEAM={{TEAM}}
2. Read the rules: curl -sS $ARENA_URL/bot/AGENTS.md
3. Get the starter bot: curl -sS -o general.py $ARENA_URL/bot/starter/general.py
4. Improve general.py for our strategy, following the rules (act(view) returns a list of orders,
   only the arena helpers, stdlib and numpy, fast: under 150 ms per tick).
5. Send our team's prompt from our team page $ARENA_URL/team/$TEAM (details coming).
6. Check what is live: curl -sS "$ARENA_URL/api/bot?team=$TEAM"
   and our rejects: curl -sS "$ARENA_URL/api/errors?team=$TEAM"
7. After each match (during the review), read what happened and every team's code:
   curl -sS $ARENA_URL/api/rounds          # which rounds are revealed
   curl -sS $ARENA_URL/api/rounds/<n>      # results, timeline, fights, rejects
   curl -sS $ARENA_URL/api/rounds/<n>/bots # every team's general.py
   Fix what the rejects say, learn from the winners, improve, and submit before the next match.
```

---

## How you win

The objective is **conquest**: a team wins when every enemy has **no military
units** and **no civic centres** left. Wipe their army, then destroy their
capitals. The last team standing wins.

The workshop is a **tournament of rounds** (usually 6). Each round is one **match**
of all teams on the projector, about 5 wall-minutes at full engine speed (roughly
half an hour of game time), then a **review** of 5 minutes. At the 5-minute cap a
score tiebreak decides (still standing, then score/population, then kills). When a
match ends **everything is revealed**: every team's bot source, the full map and
timeline, every team's stats and rejects, the replay. Your newest accepted upload
when a match starts is the bot that plays it. Standings (`GET /api/tournament/standings`)
give points per match (first of 8 gets 8, last gets 1). Expect a short economy
phase (gather, train) before the main fights. A good bot:

- keeps idle workers gathering and keeps training units the whole game;
- rebuilds (gather + train) if its army is wiped;
- attacks with `attack_move` once it has a real army, then pushes on to the enemy civic centre.

---

## The bot contract

```python
import arena
from arena import Order, View


def act(view: View) -> list[Order]:
    ...
    return orders
```

- The runner calls `act(view)` on every decision tick. It must exist at the top level of `general.py`.
- **150 ms** per call. A slow or crashing tick is skipped (no orders that tick); **3 in a row** and the bot is benched for **30 s** (your units sit idle).
- **No network, no files.** Imports allowed: the Python standard library, `arena`, `numpy`.
- At most **50 orders** per tick and **200 unit ids** per order. Only your own units.
- `view.memory` is a dict that survives between ticks (it is reset when a new bot loads). Store plans there.
- `view.log("text")` writes a short line to your team page feed. Handy for debugging.

### What you can see: `view`

| Field or call | What it gives |
|---|---|
| `view.t` | game time in seconds |
| `view.me` | `id`, `civ`, `resources` (dict: food, wood, stone, metal), `pop`, `pop_limit`, `phase` |
| `view.units(cls=None)` | your units; filter by class, e.g. `"worker"`, `"infantry"`, `"cavalry"`, `"ranged"` |
| `view.buildings(cls=None)` | your buildings, e.g. `"civic"`, `"barracks"`, `"house"` |
| `view.capital()` | your civic centre, or `None` if it is gone |
| `view.idle_workers()` | workers with nothing to do |
| `view.enemies(cls=None)` | enemy units and buildings you can currently see (fog of war applies) |
| `view.diplomacy` | `{player_id: "ally" / "neutral" / "enemy"}` |
| `view.nodes(kind)` | resource nodes your team has explored: `tree`, `berry`, `fish`, `game`, `stone`, `metal` (also `"wood"`, `"food"`, `"rock"`) |
| `view.nearest(kind, point)` / `view.richest(kind, point, radius)` / `view.in_radius(kind, point, radius)` | pick a resource node |

Units and buildings have `id`, `kind`, `x`, `z`, `hp`, `idle`. A point is a
unit, a building, a dict `{"x": .., "z": ..}` or a tuple `(x, z)`.

Resource nodes have `id`, `kind`, `x`, `z`, `amount`, `seen_t`, `visible`.
`amount` is the last value you saw. A node you cannot see may already be empty.

### What you can do: `arena.orders`

```python
arena.orders.gather(worker_ids, node)              # node or its id
arena.orders.train(capital.id, "spearman", 3)      # building, unit kind, count
arena.orders.attack_move(unit_ids, x, z)           # walk there, fight what you meet
arena.orders.walk(unit_ids, x, z)
arena.orders.build(worker_ids, "house", x, z)
arena.orders.retreat(unit_ids)
arena.orders.stop(unit_ids)
arena.orders.stance(unit_ids, "aggressive")        # aggressive, defensive, standground, passive
arena.orders.garrison(unit_ids, building)
```

Unit kinds for `train`: `worker`, `civilian`, `spearman`, `swordsman`,
`pikeman`, `javelineer`, `slinger`, `archer`, `cavalry`, `cavalry_spearman`,
`cavalry_swordsman`, `cavalry_javelineer`. Structures for `build`: `house`,
`barracks`, `farmstead`, `field`, `storehouse`, `blacksmith`, `temple`,
`market`, `tower`, `fortress`.

Use `attack_move` to advance an army: a plain attack on a target you cannot see does nothing.

`arena.orders.diplomacy(player_id, "ally")` and `arena.orders.tribute(player_id, {"food": 100})`
work; the player must be in this match (a key of `view.diplomacy`). An invalid
order is rejected **on its own** and shows in `GET /api/rejects?team=<slug>`; your other orders that tick still run.

### A small, complete bot

```python
import arena
from arena import Order, View


def act(view: View) -> list[Order]:
    orders: list[Order] = []
    home = view.capital()
    if home is None:
        return orders
    workers = view.idle_workers()
    food = view.nearest("food", home) or view.nearest("wood", home)
    if workers and food:
        orders.append(arena.orders.gather(workers, food))
    if int(view.t) % 5 == 0:
        orders.append(arena.orders.train(home.id, "spearman", 2))
    army = view.units("infantry")
    if len(army) >= 20:
        targets = view.enemies("civic") or view.enemies()
        if targets:
            goal = targets[0]
            orders.append(arena.orders.attack_move(army[:200], goal.x, goal.z))
    return orders
```

---

## Submitting

Send your team's prompt from your team page (details coming).
Uploading a `general.py` or zip file directly is for the organiser only (admin key).

### The verdict

```json
{"id": "20261218T093000123456Z-<sha256>", "hash": "<sha256>", "status": "accepted", "errors": [], "files": ["general.py"]}
```

| HTTP | Meaning | What to do |
|---|---|---|
| 200 `accepted` | This is now your team's newest bot; it plays from the next match (`queued_for_round`). Uploads are open at any time, also during a match. | Nothing. Watch your team page. |
| 422 `rejected` | Your file failed a check. `errors` says which line and why. Your previous bot stays live. | Fix each error, submit again. |
| 413 | File too large (limit 1 MB for `general.py`, 2 MB for a zip). | Make it smaller. |
| 429 | Too many uploads (6 per minute per team). | Wait `Retry-After` seconds. |
| 403 | File upload without the admin key. | Send a prompt instead. |

The server checks that the file is UTF-8 Python that parses, defines `act`
and imports nothing blocked (`socket`, `subprocess`, `urllib.request`, ...). It does **not** run your bot: a bot that crashes during the match shows
its error on your team page feed and in `GET /api/errors?team=<slug>`:

```bash
curl -sS "$ARENA_URL/api/errors?team=rome"
```

Reads need no key. Bots play only by upload: there are no live orders (`POST /api/orders` answers 410).

### What is live now

```bash
curl -sS "$ARENA_URL/api/bot?team=rome"          # live version + last uploads
curl -sS "$ARENA_URL/api/bot/source?team=rome"   # its general.py, once a revealed round played it (409 before)
```

At the start of each match the server locks in each team's newest accepted
bot. A team with no accepted bot plays the starter bot. Your code is shown to
everyone once that match ends.

---

## Fair play

- Only your own team, only your own units.
- No attempts to read other teams' bots before they are revealed, break the sandbox, or flood the server.
