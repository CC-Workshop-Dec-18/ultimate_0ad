# Arena web (WS5)

Team page, projector spectator, and admin stubs. FastAPI + WebSocket.
Fog and rival numbers are stripped **on the server** before `/api/state` or `/ws`.

Each team has a **high-entropy secret**. The team key is the password (keep it to your team); the team page is `/t/<key>`.
Rivals cannot guess it (`demo-sparta` and team slugs are rejected). A team key cannot
open spectator/admin or another team's `/api/state`. Spectator and admin have their
own secrets. The index does not list keys or team URLs.

**Key modes.** `ARENA_KEY_MODE=workshop` (default) gives fixed team keys `ccworkshop_<slug>_<PIN>`
(`ARENA_KEY_PREFIX`), which are guessable by design: see docs/WORKSHOP_READINESS.md §2.
`ARENA_KEY_MODE=random` mints 24-char team keys. Spectator and admin are always random.

**Sending the key.** Machine clients send `X-Team-Key: <key>` (or `Authorization: Bearer <key>`)
on every `/api/*` route. `?key=` still works as a fallback for the human pages and `/ws`
(browsers can't set WebSocket headers). `/api/submit` is header-only.

**Edge hardening** (`web/security.py`): per-key token buckets on `/api/state|logs|whoami`
(5/s, burst 20), `/api/orders` (5/s, 20), `/api/errors|rejects` (2/s, 10), `/api/data/*` (1/s, 40),
`/api/history*|tournament|submissions` (2/s, 30), `/ws` connects (0.5/s, 10), admin (5/s, 40), and
bad keys per client IP (2/s, 20), answering `429` with `Retry-After`. `ARENA_RATE_LIMITS=off`,
`ARENA_RATE_SCALE=2` to tune. Body cap 64 KiB (orders 256 KiB). Security headers, `no-store` on
keyed responses, no CORS, and Swagger UI off (`/openapi.json` stays).

**HTTP orders.** `POST /api/orders` (`X-Team-Key`, body `{"orders": [...]}`) checks the key, the
team's player id in the live match, then SPEC §4.3 (≤50 orders, ≤200 ids, allowed types). It
forwards to `live/server_three.py` on loopback when `ARENA_ORDERS_URL=http://127.0.0.1:<port>` is
set (runner keys from `ARENA_RUNNER_KEYS_FILE`, default `/tmp/arena-duel-keys.json`). Without it
the route returns 503 and tells the team to upload instead.

WS0 may not have landed yet; this folder is self-contained. The runner (WS2)
publishes full snapshots on `ws://127.0.0.1:8100`. If nothing is listening there,
this process starts a **fake publisher** on that port and subscribes to it.

No public tunnels. HTTP binds `127.0.0.1:8000` by default. There is no GitHub or Linear poller.

## Run against fake snapshots

From the repo root:

```bash
python3 -m pip install -r web/requirements.txt
python3 -m web --fake
```

Startup prints one private URL per team, plus spectator and admin. Keys are stored in
`web/.local-keys.json` (gitignored) so QR cards stay valid across restarts. Scan the
admin QR, or paste the key on http://127.0.0.1:8000/ (Open my view).

`--fake` always starts the publisher on `127.0.0.1:8100`. The default
(`ARENA_FAKE=auto`) starts it only when that port is free. `--no-fake` waits
for a real runner.

```bash
python3 -m web --no-fake          # subscribe to an existing runner on :8100
python3 -m pytest web/tests -q    # filter + API tests, no 0 A.D. required
```

Env: `ARENA_WEB_HOST`, `ARENA_WEB_PORT`, `ARENA_RUNNER_WS` (default
`ws://127.0.0.1:8100`), `ARENA_FAKE=auto|always|never`, `ARENA_KEYS_FILE`.

## Bot upload

`POST /api/submit` (team key in `X-Team-Key`) takes a zip or a single `general.py`: multipart field `bot` (a `.zip`, a `.py`,
or plain text), or the raw body (any non-multipart body; zip if it starts with `PK`, else Python source). `GET /api/bot`
(team key) returns the live bot and the last uploads; `GET /api/bot/source` returns its `general.py`. `GET /api/submissions`
lists manifest rows. The team page has an **Upload bot** card (`static/js/upload.js`).

Public, no key: `/bot/AGENTS.md` (participant rules, `participant/AGENTS.md` with `{{ARENA_URL}}` filled from the request
host), `/bot/starter/general.py` (`factions/_template/general.py`) and `/bot/submit.py` (`tools/submit.py`).
Rules, response shape and the one-line curl are in [factions/README.md](../factions/README.md).
Code: `web/submissions.py` (pure validation and rate limit), `web/submit_store.py` (disk). Set `ARENA_LEAGUE_DIR` to move `league/`.

## Runner protocol (8100)

JSON text frames. A full snap looks like:

```json
{
  "type": "snap",
  "match": "A", "t": 104.0, "step": 520, "status": "running",
  "map": {"size": 320, "name": "…", "scenery": [{"x": 1, "z": 2, "k": "tree"}]},
  "teams": [{ "player": 1, "team": "sparta", "name": "Sparta", "civ": "spart", "color": "#D9561F",
              "res": {"food": 0, "wood": 0, "stone": 0, "metal": 0},
              "pop": 0, "popLimit": 50, "phase": "village", "diplomacy": {"2": "enemy"},
              "units": [{"id": 1, "kind": "swordsman", "cls": ["infantry","melee"], "x": 0, "z": 0, "hp": 1}],
              "buildings": [{"id": 2, "kind": "civic_centre", "x": 0, "z": 0, "hp": 1}],
              "stats": {"enemyUnitsKilled": 0, "unitsLost": 0, "percentMapControlled": 0},
              "state": "active", "bot": {"sha": "abc", "status": "live", "loaded_at": 0, "error": null, "budget_ms": 10, "budget_limit_ms": 150} }],
  "visibility": {"1": {"5120": "visible"}},
  "feed": [{"t": 0, "kind": "game", "text": "…", "player": 1, "team": "sparta"}],
  "kills": [{"t": 0, "killer": "sparta", "victim": "gaul", "text": "…"}]
}
```

### Resource nodes

`team_nodes` (`{"<player>": payload}`) holds that team's fogged nodes; `map.nodes` is the
spectator's full list. Payload: `{"full": bool, "rows": [...], "removed": [ids]}`. A row is
`{"id", "k": tree|berry|stone|metal|fish|game, "x", "z", "amount", "seen_t", "visible"}`.
`amount` is the last value seen (`null` if explored but never seen); it only updates while
`visible`. The store merges deltas and `/api/state` returns the rows as `map.scenery`
(team: own explored nodes only; spectator/admin: all). A depleted node is `removed`.
A team never gets rows from `map.scenery` in the snapshot.

A SPEC 4.4 object (`me`, `units`, `visible_enemies`, …) is also accepted and
merged. WS2's spectator envelope (`factions` + `mapSize`) is normalized into
`teams`. Browsers never receive `visibility` or rival `res` / pop / military.

Rejected **bot code** and **orders** show on that team's feed (red) and at
`GET /api/rejects?key=<team_key>` (frozen dataclass JSON: `source` is `bot` or
`order`, plus `error`). They are also on `GET /api/state` as `rejects`. A team
cannot read a rival's rejects. Spectator/admin keys see every team's. Linear
notify is later.

If a runner is already on `:8100` (WS2), start with `--no-fake` so this process
only subscribes.

## Screenshots

`web/screenshots/team.png` and `team-mobile.png` (legend, Food/Wood/Stone/Metal, army counts),
`spectator.png` and `spectator-mobile.png` (every team’s resources and force),
`team-rejected.png`, `admin.png`.

## History and retros

`ARENA_DB=/path/arena.db python3 -m web` serves `/history/<key>` (all ended games),
`/history/<key>/match/<id>` (retro: resources by type, army, kills, population, key events,
final standings) and `/history/<key>/team/<slug>` (a team across rounds). JSON:
`/api/history/{matches,match/<id>,team/<slug>,briefing}?key=`.

- Team keys see every team's results and stats once a match has ended (comparison view),
  never a live match, and never another team's bot hash/code/prompts/strategy until
  `arena history reveal`. Spectator and admin keys see everything.
- `/api/history/briefing?key=<team key>[&round=N]` is the stats-only round briefing for the
  team's agent (own team only). It also shows on `/t/<key>`. Spectator/admin pass `&team=`.
- Seed fixture data with `python3 -m arena history seed-demo --db /tmp/arena.db`.
- Screenshots: `docs`-free; see the Arena project store `media/history/`.

## Rounds and match control

The admin page has a **round panel** (per team: no upload, building, test passed, test failed, last update) fed by `/api/submit` rows.
When every team in `ARENA_ROUND_TEAMS` (default: the snapshot's teams) has a passing bot for the open round, a countdown
(`ARENA_ROUND_COUNTDOWN`, default 15 s) starts. **Cancel countdown** holds until a team uploads a different passing bot. **Start now** pins each team's
newest accepted bot (or the starter bot), locks uploads (HTTP 423), writes `league/rounds/<N>/pins.json`, and calls the live runner admin
(`ARENA_RUNNER_ADMIN`, e.g. `http://127.0.0.1:8200`, see `live/` on PR #20). Auto-next after a win is `ARENA_AUTO_NEXT` (default 10 s), set on the runner.
**Open next round** unlocks uploads. Without `ARENA_RUNNER_ADMIN` the buttons are stubs and the page says so.

Every action goes to the feed and the `arena.admin` log; a failed runner call shows a red banner with the error and the one-line CLI fallback.
Admin key only: `POST /api/admin/action/{pause,resume,restart,next,end,speed-N|up|down}`, `GET /api/admin/round`,
`POST /api/admin/round/{start,cancel,open,config}`.
