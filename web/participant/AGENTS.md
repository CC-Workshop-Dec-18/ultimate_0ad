# Arena: rules for your team's bot

You write one Python file, `general.py`, and send it to the Arena server with
your team key. The server checks it and, if it passes, it is your newest bot:
the fast practice games (scrimmages) play it within minutes, and the main game
on the projector picks it up at the **next round**. You do not need 0 A.D., GitHub or any install beyond `curl` (or Python).

- Server: `{{ARENA_URL}}`
- These rules: `{{ARENA_URL}}/bot/AGENTS.md`
- Starter bot: `{{ARENA_URL}}/bot/starter/general.py`
- Your team: create it once at `{{ARENA_URL}}/join` (team name + members). The game assigns your nation and shows your key.
- Your team key: shown when you join (the part after `/t/` in your team page URL). Keep it secret. Never paste it into a file you share.

---

## Tell Claude Code:

Copy this into Claude Code, after replacing `PASTE-YOUR-TEAM-KEY` with your key:

```text
We are playing the Arena bot game. Our team key is PASTE-YOUR-TEAM-KEY.
Do NOT write the key into any file; keep it in the TEAM_KEY shell variable.

1. Run: export ARENA_URL={{ARENA_URL}} TEAM_KEY=PASTE-YOUR-TEAM-KEY
2. Read the rules: curl -sS $ARENA_URL/bot/AGENTS.md
3. Get the starter bot: curl -sS -o general.py $ARENA_URL/bot/starter/general.py
4. Improve general.py for our strategy, following the rules (act(view) returns a list of orders,
   only the arena helpers, stdlib and numpy, fast: under 150 ms per tick).
5. Submit it: curl -sS -H "X-Team-Key: $TEAM_KEY" --data-binary @general.py $ARENA_URL/api/submit
6. Read the JSON verdict. If "status" is "rejected", fix every line in "errors" and submit again.
   If HTTP 429, wait the Retry-After seconds. An accepted upload during a live round is
   "queued_for_round": it joins the main game at the next round.
7. Check what is live: curl -sS -H "X-Team-Key: $TEAM_KEY" $ARENA_URL/api/bot
8. A few minutes later, read our practice games and our own rejected orders there:
   curl -sS -H "X-Team-Key: $TEAM_KEY" $ARENA_URL/api/scrimmages
   Fix what the errors say, improve, and submit again.
```

---

## How you win

The objective is **conquest**: a team wins when every enemy has **no military
units** and **no civic centres** left. Wipe their army, then destroy their
capitals. The last team standing wins.

Two kinds of games run at once. The **main game** on the projector plays in real
time (one 8-team match per round); bots are pinned when a round starts, so an
upload counts from the next round. The **practice lane** plays fast headless
games back to back with every team's newest upload; read them with
`GET /api/scrimmages`. Stats count for your team of people, main game and
practice separately. Expect a short economy phase (gather, train) before the main fights. A good bot:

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
order is rejected **on its own** and shows in `GET /api/rejects`; your other orders that tick still run.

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

One file, one command. Any of these work:

```bash
# raw body (simplest)
curl -sS -H "X-Team-Key: $TEAM_KEY" --data-binary @general.py $ARENA_URL/api/submit

# as a file field
curl -sS -H "X-Team-Key: $TEAM_KEY" -F bot=@general.py $ARENA_URL/api/submit

# with Python, no curl: download {{ARENA_URL}}/bot/submit.py, then
TEAM_KEY=... ARENA_URL={{ARENA_URL}} python submit.py general.py
```

You can also paste the code into the **Upload bot** box on your team page.
A zip with `general.py` at the top (plus `.md`, `.json`, `.txt` notes) still works.

### The verdict

```json
{"id": "20261218T093000123456Z-<sha256>", "hash": "<sha256>", "status": "accepted", "errors": [], "files": ["general.py"]}
```

| HTTP | Meaning | What to do |
|---|---|---|
| 200 `accepted` | This is now your team's newest bot: practice games use it within minutes, the main game from `queued_for_round`. Uploads are open at any time, also during a live round. | Watch `/api/scrimmages`. |
| 422 `rejected` | Your file failed a check. `errors` says which line and why. Your previous bot stays live. | Fix each error, submit again. |
| 413 | File too large (limit 1 MB for `general.py`, 2 MB for a zip). | Make it smaller. |
| 429 | Too many uploads (6 per minute per team). | Wait `Retry-After` seconds. |
| 403 | Missing or wrong team key. | Check `X-Team-Key`. |

The server checks that the file is UTF-8 Python that parses, defines `act`
and imports nothing blocked (`socket`, `subprocess`, `urllib.request`, ...). It does **not** run your bot: a bot that crashes during the match shows
its error on your team page feed and in `GET /api/errors`:

```bash
curl -sS -H "X-Team-Key: $TEAM_KEY" $ARENA_URL/api/errors
```

Always send your key in the `X-Team-Key` header (or `Authorization: Bearer <key>`), as every
command here does. `?key=` in the URL still works for reading (`/api/bot`, `/api/errors`, ...),
but never for `/api/submit`, and URLs end up in logs and shell history.

### What is live now

```bash
curl -sS -H "X-Team-Key: $TEAM_KEY" $ARENA_URL/api/bot          # live version + last uploads
curl -sS -H "X-Team-Key: $TEAM_KEY" $ARENA_URL/api/bot/source   # the live general.py
```

At the start of each round the organisers pin each team's newest accepted
bot. A team with no accepted bot plays the starter bot. Each game in
`GET /api/scrimmages` names the upload it played in `bot_hash` (the `hash` your upload returned).

---

## Fair play

- Only your own team key, only your own units.
- No attempts to read other teams' bots, break the sandbox, or flood the server.
- Keys are secrets: never commit them, post them, or put them in `general.py`.
