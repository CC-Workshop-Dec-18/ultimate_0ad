# Arena web (WS5)

Team page, projector spectator, and admin stubs. FastAPI + WebSocket.
Fog and rival numbers are stripped **on the server** before `/api/state` or `/ws`.

**No team secrets.** Every page and read is public: the team page is `/team/<slug>` (the
team's fogged view), `/live` is the full live map, and the read APIs take `?team=<slug>`
(`/api/state`, `/api/errors`, `/api/rejects`, `/api/bot`, ...). The **admin key** is the only
secret: admin pages and routes, and bot *file* uploads (participants send prompts). Old team
keys (`ccworkshop_<slug>_<PIN>`) still work where a slug goes, and `/t/<key>` redirects to
`/team/<slug>`. `web/keys.py` `viewer_of` turns a key or slug into the viewer.

**Sending the admin key.** `Authorization: Bearer <key>` (or `X-Team-Key: <key>`) on `/api/*`;
`/admin/<key>` for the page. `/api/submit` never reads `?key=`.

**Edge hardening** (`web/security.py`): token buckets per key, else per client IP (a whole room
shares one address, so the keyless bucket is room-sized), answering `429` with `Retry-After`;
replay downloads are limited per IP. Wrong **admin** keys: 10 a minute per IP, then a 5-minute
block on admin paths. `ARENA_RATE_LIMITS=off`, `ARENA_RATE_SCALE=2` to tune. Body cap 64 KiB.
Security headers, `no-store` on live pages and APIs, no CORS, and Swagger UI off (`/openapi.json` stays).

**Orders are off.** `POST /api/orders` answers `410` (bots play only by upload) and `/ws` takes no orders.

WS0 may not have landed yet; this folder is self-contained. The runner (WS2)
publishes full snapshots on `ws://127.0.0.1:8100`. If nothing is listening there,
this process starts a **fake publisher** on that port and subscribes to it.

No public tunnels. HTTP binds `127.0.0.1:8000` by default. There is no GitHub or Linear poller.

## Run against fake snapshots

From the repo root:

```bash
uv sync                   # once: .venv from uv.lock (Python 3.14, every group)
uv run python -m web --fake
```

Startup prints the admin URL. Keys are stored in `web/.local-keys.json` (gitignored) so the
admin link stays valid across restarts. Team pages are `/team/<slug>`; the live map is `/live`.

`--fake` always starts the publisher on `127.0.0.1:8100`. The default
(`ARENA_FAKE=auto`) starts it only when that port is free. `--no-fake` waits
for a real runner.

```bash
uv run python -m web --no-fake    # subscribe to an existing runner on :8100
uv run pytest web/tests -q        # filter + API tests, no 0 A.D. required
```

Env: `ARENA_WEB_HOST`, `ARENA_WEB_PORT`, `ARENA_RUNNER_WS` (default
`ws://127.0.0.1:8100`), `ARENA_FAKE=auto|always|never`, `ARENA_KEYS_FILE`.

## Bot upload

`POST /api/submit` with a file needs the **admin key** (participants send prompts; anyone else gets 403 "send a prompt
instead"), plus `team=<slug>` and an optional `name` (form fields or query). It takes a zip or a single `strategy.py`:
multipart field `bot` (a `.zip`, a `.py`, or plain text), or the raw body (zip if it starts with `PK`, else Python source).
No lock-in: the reply's `note` says "Submitted by Ada at 12:41. This is your team's bot for round N unless someone on your
team submits again before it starts." `uploaded_by` is kept in the history and on the round reveal. Limits: 6 a minute per
team, and per address. `GET /api/bot?team=<slug>` returns the live bot and the last uploads; `GET /api/bot/source?team=`
returns its `strategy.py`. `GET /api/submissions` lists manifest rows.

Public, no key: `/bot/AGENTS.md` (participant rules, `participant/AGENTS.md` with `{{ARENA_URL}}` filled from the request
host), `/bot/starter/strategy.py` (`factions/_template/strategy.py`) and `/bot/submit.py` (`tools/submit.py`).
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
`GET /api/rejects?team=<slug>` (frozen dataclass JSON: `source` is `bot` or
`order`, plus `error`). They are also on `GET /api/state` as `rejects`. With no
`?team=` you get every team's.

If a runner is already on `:8100` (WS2), start with `--no-fake` so this process
only subscribes.

## Screenshots

`web/screenshots/team.png` and `team-mobile.png` (legend, Food/Wood/Stone/Metal, army counts),
`spectator.png` and `spectator-mobile.png` (every team’s resources and force),
`team-rejected.png`, `admin.png`.

## History and retros

`ARENA_DB=/path/arena.db python3 -m web` serves `/history/<anything>` (all ended games),
`/history/<anything>/match/<id>` (retro: resources by type, army, kills, population, key events,
final standings) and `/history/<anything>/team/<slug>` (a team across rounds). JSON:
`/api/history/{matches,match/<id>,team/<slug>,briefing}`. All public.

- Everyone sees every team's results and stats once a match has ended (comparison view),
  never a live match.
- `/api/history/briefing?team=<slug>[&round=N]` is the stats-only round briefing for a team's agent.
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
