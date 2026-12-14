# Arena: build spec

A real-time 0 A.D. war fought by bots that workshop teams improve through the agent path (Linear issue > branch > PR > check > approval > merge > hot reload).

- **Event:** "Agents on the Team" workshop, Fri Dec 18, 2026. The war runs 5:00 to 5:52 PM Alaska time, in LIB 307, UAA Consortium Library.
- **Owner:** Mason. **Host machine:** Mason's GPU desktop (Arch Linux), brought to the room and plugged into the projector.
- **Status of this doc:** source of truth for the build swarm. If code and this doc disagree, open a Linear issue; don't silently diverge.

---

## 0. Goals and non-goals

### Goals
1. **Up to about 20 people play at once.** Every person sees their own team's view live in a browser.
2. **Real 0 A.D.** runs on the desktop's GPU, with the full war on the projector.
3. **Bots only.** A team's strategy lives in code. The only way to change it is a merged PR, and a merged change goes live within about 10 seconds.
4. **Multiplayer rules.** Each team sees only its own data and what its units can see (fog of war, enforced on the server).
5. **Open diplomacy.** Alliances, tribute and betrayal are allowed, all done from bot code.
6. **Nothing breaks the room.** One bad bot can't crash, stall or cheat the match.
7. **Works on library Wi-Fi.** The desktop only makes outbound connections.

### Non-goals
- No human clicks in the game. No public internet matchmaking.
- No persistence across matches beyond the database and replays.
- No custom game art or models.

---

## 1. What we already know (tested Dec 13, 2026)

Tested in a cloud sandbox with 0 A.D. 0.26 (Debian package), 2 CPUs, software rendering. Re-verify on Release 28 on the desktop.

| Fact | Detail |
|---|---|
| Latest release | **0 A.D. Release 28 "Boiorix" (0.28.0), Feb 2026.** First release without the Alpha label. Adds a German faction and gendered civilians (replacing female citizens). Official Linux AppImage. **Target R28 on the desktop.** |
| Control interface | Start with `pyrogenesis -rl-interface=127.0.0.1:6000`. Use a **single dash**; the double-dash form did not start it. It's plain **HTTP POST**: `/reset` (scenario JSON), `/step` (commands, newline-separated `player;json`), `/templates`, `/evaluate` (arbitrary JS in the simulation). No WebSocket. |
| Lockstep | The game advances only when `/step` is called. **One step = 200 ms of game time.** The runner owns the pace. |
| Must not run as root | The game exits as root. Run it as a normal user. |
| Headless mode | `-autostart-nonvisual` with `-rl-interface` hit an engine assertion (`mgContext`) on 0.26 and hung. **Workaround:** run windowed (real display on the desktop; `xvfb-run` in CI or dev). Re-test on R28. |
| Speed (sandbox) | Windowed 640x480, low graphics, 2 players: **6 to 7 steps/s (about 1.3x real time)**. 1280x720: 2 steps/s. A GPU will be much faster; measure on the desktop. |
| `/evaluate` scope | Scripts share one global scope. **`let x` twice fails silently and returns `None`.** Always wrap in an IIFE: `(function(){ ...; return o; })()`. |
| Commands | Any raw engine command passes through. Tested: `walk`, `attack-walk`, `train` (it spent resources). **A direct `attack` on a target the unit can't see does nothing.** Use `attack-walk` to move and fight. |
| Units fight back | Default stance: armies engage on contact. |
| State per step | `entities{id: {template, position[x,z], angle, owner}}`, `players[]` (resourceCounts, popCount, popLimit, popMax, phase, team, isAlly, isEnemy, isNeutral, isMutualAlly, teamsLocked, sharedLos, typeCountsByClass, barterPrices, researchedTechs, state …), `timeElapsed` (ms), `events`, `mapSize`. |
| Visibility | `Engine.QueryInterface(SYSTEM_ENTITY, IID_RangeManager).GetLosVisibility(ent, player)` returns `"visible"`, `"fogged"` or `"hidden"`. **Fog of war works and is already in the prototype.** |
| Statistics | `IID_StatisticsTracker.GetStatistics()` per player: units and buildings trained, lost, killed (and their value), resources gathered, used, sold, bought, tributes sent and received, trade income, percentMapExplored, percentMapControlled, successfulBribes, failedBribes, and more. |
| Unit stats | Templates: e.g. a spearman has 100 health, walk speed 9, costs 50 food + 50 wood, trains in 10 s, deals 3 hack + 2.5 pierce melee every 1 s at range 4, armor 5/5, vision 80. Live elite units have more (242 health seen). |
| Player cap | **8 players per match, hardcoded in C++** (`source/simulation2/helpers/Player.h`). A 16-player patch was attempted upstream (D1662, ticket #4004) and is non-trivial: GUI, random maps and data structures assume 8. **LOS masks use 2 bits per player in a u32, so 16 is the ceiling without deeper changes.** |
| Battle pace | 4 v 4 starting armies crossed most of a 2-player map and one side was wiped out in about 108 s of game time. |

---

## 2. Player-count decision

Target is up to about 20 people. Plan in this order:

1. **Default: teams of 2 or 3 per faction, 8 factions, one match.** 20 people = 4 teams of 3 + 4 teams of 2. This is also the best workshop shape: pair review inside a team.
2. **Fallback: multiple matches.** The match manager runs N game processes (ports 6000, 6001, …), each with 2 to 8 factions. The projector cycles between matches, or shows a grid. Required anyway for rehearsal and CI.
3. **Stretch (research spike only, not on the critical path):** a 0 A.D. fork with `MAX_NUM_PLAYERS = 16`. Time-box it to 1 day. Ship only if a 12+ player match runs for 40 minutes on the desktop without errors.

The system must not hardcode 8 anywhere outside `match.json` validation.

---

## 3. Architecture

```
                         ┌──────────── Mason's desktop (in the room) ────────────┐
 projector  ◄── HDMI ─── │ pyrogenesis (match A, :6000)   pyrogenesis (match B, :6001)│
                         │        ▲  HTTP lockstep              ▲                    │
                         │        │                             │                    │
                         │  runner A ── bot sandboxes      runner B ── bot sandboxes │
                         │        │                             │                    │
                         │        └──────► arena.db (SQLite WAL) ◄─────┘             │
                         │                      ▲                                    │
                         │   integrations poller (GitHub, Linear) ──► events          │
                         │   web (FastAPI + WebSocket): team pages, spectator, API     │
                         └───────────────▲──────────────────────────────────────────┘
                                         │ outbound only
            dev: Tailscale (tailscale serve)   │   prod: Cloudflare Tunnel (cloudflared)
                                         ▼
         players' browsers (team page, private key)   players' agents (GET /api/state?key=…)
```

Process model (systemd user units on the desktop):

| Unit | What it is |
|---|---|
| `arena-game@A.service` | `pyrogenesis -rl-interface=127.0.0.1:6000 -mod=public`, one per match |
| `arena-runner@A.service` | Steps match A, runs bots, applies fog, writes the DB, hot-reloads bots |
| `arena-web.service` | Web server: pages, WebSocket, state API, admin |
| `arena-sync.service` | Polls GitHub (merges, PRs, checks) and Linear (issues) every 10 s; writes events |
| `arena-tunnel.service` | `tailscale serve` in dev, `cloudflared` in prod |

Runner and web talk through the database plus a local pub/sub (Unix socket or Redis-free in-process queue via SQLite `NOTIFY`-style polling). **Pick one in WS0 and document it.** Default: the runner publishes snapshots to the web over a local WebSocket on `127.0.0.1:8100`.

---

## 4. Contracts (WS0 freezes these first; everyone builds against them)

### 4.1 Bot contract
- One directory per faction: `factions/<slug>/general.py` (plus any helper modules inside that folder).
- Entry point: `def act(view: arena.View) -> list[arena.Order]`.
- **Decision tick:** bots are called every `decision_interval_steps` steps (default 5, so once per second of game time), not every step.
- **Budget:** 150 ms wall clock per call. Over budget, raises, or returns invalid orders: that call is dropped, the army keeps its last orders, and an event is logged. Three crashes in a row: the bot is benched for 30 s.
- **Imports allowed:** Python standard library, `arena`, `numpy`. No network, no filesystem outside its folder (read-only), no subprocesses.
- **Memory:** a `view.memory` dict persists between calls and is wiped on reload.

### 4.2 The `arena` SDK (what bots import)
```python
view.me            # player: id, civ, resources{food,wood,stone,metal}, pop, pop_limit, phase
view.t             # game seconds
view.units(cls=None)          # own units; cls in {"infantry","cavalry","ranged","melee","worker","siege","ship"}
view.buildings(cls=None)      # own buildings; "civic" = civic centre
view.capital()
view.idle_workers()
view.enemies(cls=None)        # only what this team can see; each has .fogged
view.resources_near(kind, point, radius)
view.diplomacy                # {player_id: "ally"|"neutral"|"enemy"}
view.stats                    # this team's StatisticsTracker numbers only
view.log(msg)                 # shows in the team feed (rate-limited)
view.memory                   # persistent dict

orders.attack_move(units, x, z)
orders.walk(units, x, z)
orders.gather(workers, resource_entity)
orders.train(building, unit_kind, count)       # unit_kind resolved per civ, e.g. "spearman"
orders.build(workers, structure_kind, x, z, angle=0)
orders.stance(units, "aggressive"|"defensive"|"standground"|"passive")
orders.formation(units, name)
orders.retreat(units)                          # to capital
orders.diplomacy(player_id, "ally"|"neutral"|"enemy")
orders.tribute(player_id, {"food": 100})
```
Unit-kind names map to per-civ templates through `arena/catalog.json`, generated from `/templates` for every civ in R28.

### 4.3 Order validation (runner side)
- Every entity in an order must be owned by the bot's player at execution time.
- Only these command types are allowed: `walk`, `attack-walk`, `attack` (visible targets only), `gather`, `train`, `construct`, `stance`, `formation`, `diplomacy`, `tribute`, `stop`, `garrison`, `ungarrison`. Everything else is rejected.
- At most 50 orders per decision tick, and at most 200 entity ids per order.
- **`/evaluate` is never reachable from bots or players.** Only runner code uses it.

### 4.4 Team state (`GET /api/state?key=<team_key>` and the WebSocket `snap` message)
```json
{
  "match": "A", "t": 612.4, "step": 3062,
  "me": {"player": 3, "team": "rome", "civ": "rome", "res": {"food": 220, "wood": 540, "stone": 0, "metal": 100},
         "pop": 34, "popLimit": 50, "phase": "village"},
  "diplomacy": {"1": "enemy", "2": "ally", "4": "neutral"},
  "units":   [{"id": 4211, "kind": "swordsman", "cls": ["infantry","melee"], "x": 402, "z": 388, "hp": 0.4}],
  "buildings": [{"id": 301, "kind": "civic_centre", "x": 300, "z": 310, "hp": 1.0}],
  "visible_enemies": [{"id": 5120, "owner": 1, "kind": "cavalry_spearman", "x": 380, "z": 410, "fogged": false}],
  "stats": {"enemyUnitsKilled": 11, "unitsLost": 23, "percentMapControlled": 14},
  "feed": [{"t": 588, "kind": "game", "text": "lost 6 swordsmen near (380, 410)"}]
}
```
Fog is applied **before** anything leaves the server. The spectator key gets everything.

### 4.5 Events (one table, one shape)
`{id, match, t_game, t_wall, team, kind, text, data_json}`. `kind` is one of `runner`, `bot`, `game`, `diplomacy`, `github`, `linear`, `admin`.

### 4.6 Database (SQLite, WAL mode, `arena.db`)
| Table | Key columns |
|---|---|
| `matches` | id, status (lobby/running/ended), map, size, seed, speed, started_at, ended_at, winner_team |
| `teams` | id, slug, name, color, civ, match_id, player_id, key_hash, repo_url, linear_team_key |
| `members` | id, team_id, name, github_login |
| `bot_versions` | id, team_id, git_sha, loaded_at, status (live/benched/rejected), error |
| `events` | as in 4.5 |
| `snapshots` | match_id, t_game, team_id (null = spectator), json (every 10 s, for replay and tests) |
| `stats` | match_id, t_game, team_id, json (every 10 s) |
| `orders_log` | match_id, step, team_id, json (sampled, for debugging) |
| `prs` | team_id, number, title, author, state, check_state, merged_at, linear_issue |
| `issues` | team_id, identifier, title, state, updated_at |

Migrations live in `db/migrations/*.sql`, applied by `arena db migrate`. After a match, `arena export --duckdb` writes Parquet files for analysis.

---

## 5. Repository layout

```
arena/                        # public to the room
  README.md                   # how to play: the bot contract, SDK, rules, diplomacy
  CLAUDE.md                   # rules for agents (edit only your faction folder, run make test)
  match/                      # match configs: maps, civs, teams, speed (JSON)
  runner/                     # match manager, stepping, sandboxes, fog, hot reload
  arena/                      # the SDK bots import (view, orders, catalog)
  web/                        # FastAPI app + static pages
  sync/                       # GitHub + Linear pollers
  db/                         # schema, migrations
  ops/                        # systemd units, tailscale/cloudflared config, setup scripts
  tests/
    snapshots/                # recorded team states for bot tests
    test_contract.py          # every bot: imports, budget, valid orders, ownership
  factions/<slug>/general.py  # starter bots; in the workshop, see 5.1
```

### 5.1 Open decision: are team bots private?
- **Option A (default for the build):** monorepo; CODEOWNERS gives each team its folder. Anyone can read rival code.
- **Option B (matches "only see your own stuff"):** one private repo per team (`arena-team-<slug>`), created from a template. The runner pulls each with a read-only token. The public `arena` repo holds the SDK, runner and rules.

**WS8 implements B behind a config flag. Mason decides before Thursday.**

---

## 6. Workstreams

Each workstream has one lead agent, its own worktree and branch prefix, and its own Linear label. Contracts in section 4 are owned by WS0; propose changes through a Linear issue tagged `contract`.

### WS0: Contracts and skeleton (first, half a day; blocks everything)
- Repo skeleton from section 5, `pyproject.toml` (Python 3.12+, uv), `make test`, `make dev`.
- Pydantic models for the state, orders and events in section 4, plus JSON Schema exports.
- The `arena` SDK interface with stub implementations and docstrings.
- A fake game (`runner/fakegame.py`) that replays recorded snapshots, so WS3, WS4 and WS5 can work without 0 A.D. running.
- **Done when:** `make test` passes on a clean clone, and a fake match streams snapshots to a placeholder page.

### WS1: Engine (0 A.D. R28 on the desktop)
- Install R28 (AppImage or package). Build or extract the Python client from `source/tools/rlclient/python` at the matching tag.
- Re-test every fact in section 1 on R28: flags, headless mode, `/evaluate`, the command list, visibility, statistics, and the gendered-civilian template names.
- Benchmark on the desktop GPU: steps/s for 2, 4 and 8 players at 1080p, plus the cost of the fog query per step. Produce a table.
- Graphics settings for the projector (`-conf=` flags or `local.cfg`).
- **Spike:** a 16-player build (branch only, time-boxed to 1 day, see section 2).
- **Done when:** `ops/install-0ad.sh` reproduces the setup, and `docs/engine.md` has the verified facts and benchmarks.

### WS2: Runner and match manager
- Load `match/*.json` (map, size, civs, teams locked or unlocked, victory conditions, starting resources, ceasefire, speed multiplier, `decision_interval_steps`).
- Start or attach to a game process, `/reset`, then a step loop paced at the configured speed, with no drift and catch-up limited.
- Call bots through WS3 sandboxes. Validate orders (4.3) and step.
- **Hot reload:** on a new git sha for a team, load into a fresh sandbox, run the contract test on 3 recent real snapshots, then swap atomically. On failure: keep the old bot and log the error.
- Admin controls: pause, resume, speed, restart, end match, bench a team, swap a team's bot to the starter.
- Multiple matches: N runners, one per game port.
- Write snapshots, stats, events and orders_log to the DB.
- **Done when:** an 8-bot match runs 40 game minutes on the desktop with no runner errors, and a bad merge doesn't stop the war.

### WS3: Bot sandbox and SDK
- Each team's bot runs in its own long-lived subprocess, launched with **bubblewrap**: no network, read-only bind of its folder, tmpfs home, CPU and memory limits (`prlimit` or systemd scope), and a non-root user.
- Protocol: length-prefixed JSON over stdin/stdout. The runner sends the team view and gets orders back.
- Enforce the 150 ms budget with a hard kill and respawn after repeated timeouts.
- Implement the SDK in 4.2 on top of the team view. Generate `arena/catalog.json` per civ from templates.
- Starter bots: `starter_economy` (gather, train, defend), `starter_rush`, `starter_turtle`. One must win against "do nothing" every time.
- **Done when:** a fuzz test with 1,000 random or hostile bots (infinite loop, `import socket`, huge output, `os.system`) never affects the match.

### WS4: Fog of war and team state
- Compute per-team visibility each decision tick with one batched `/evaluate` (an IIFE returning `{player: {entity: "visible"|"fogged"}}`). Remember last-seen positions for fogged buildings.
- Build the team state (4.4) and the spectator state. Apply allied shared vision only if the engine reports `sharedLos`.
- Unit tests prove a team can never receive an enemy entity marked hidden.
- **Done when:** the property test (randomized matches, 10,000 snapshots) finds zero leaks, and the fog query costs under 15% of step time with 8 players.

### WS5: Web: team pages and spectator
- FastAPI app, WebSocket push, **all filtering server-side** (reuse WS4).
- **Team page** `/t/<key>`: live minimap (a terrain image rendered from the map, plus units and buildings with fog overlay), team scoreboard (own numbers; others "?"), team feed (bot logs, game events, GitHub and Linear), bot status (live sha, last reload, errors, budget use), diplomacy panel.
- **Spectator page** `/spectator/<key>` for the projector: every team, scoreboard with standings, combined feed, kill ticker, match clock. Large type, readable from the back of the room.
- **Admin page** `/admin/<key>`: lobby (create teams, assign people, print keys as QR codes), match controls (WS2), bench and restore.
- Mobile-friendly. Handles 40 concurrent viewers. Reconnects automatically.
- **Done when:** 40 simulated browsers hold a live match with under 500 ms of latency on the desktop, and screenshots of all three pages are in `docs/`.

### WS6: Data
- Schema and migrations (4.6), retention, nightly vacuum, `arena export --duckdb`.
- Replays: save 0 A.D.'s own replay (`saveReplay` on reset) plus our snapshots, so the share-out can rewatch the war.
- **Done when:** a finished match can be fully reconstructed from the DB for the share-out timeline.

### WS7: Integrations (GitHub, Linear, Slack)
- Poll GitHub every 10 s with a fine-grained token: new commits on each team's default branch (which triggers reload), PRs opened, check results, approvals and merges. Write `prs` and events.
- Poll Linear's GraphQL API every 15 s for each team's issues (identifier, title, state). Write `issues` and events. Link a PR to an issue through "Fixes XXX-123".
- Optional Slack: post merges and big battle events to `#arena` through an incoming webhook (outbound only).
- **No inbound webhooks:** the desktop is behind library Wi-Fi.
- **Done when:** merging a PR shows up in the team feed and reloads the bot within 15 s, end to end.

### WS8: Repos, check and rules
- GitHub org or repo setup script: template repo for teams, CODEOWNERS, ruleset (1 approval from someone outside the author, the required `check` status, empty bypass list, Copilot approvals off), and an Actions workflow.
- `check`: install the SDK, run `tests/test_contract.py` against the team bot (imports, 200 recorded snapshots, budget, valid orders, own units only), plus the team's own tests. It must run in under 60 s on GitHub-hosted runners **without 0 A.D.**
- Optional second check on the desktop: a 60-second headless-display test battle against `starter_economy` (self-hosted runner, behind Tailscale).
- Implement Option A and Option B (5.1) behind a flag.
- **Done when:** a fresh team repo created by the script rejects a bad bot and accepts a good one.

### WS9: Diplomacy and treachery
- Verify on R28 which commands work through the interface: `diplomacy` (ally, neutral, enemy), `tribute`, shared vision, and locked versus unlocked teams. Write the results to `docs/diplomacy.md`.
- Expose them in the SDK (4.2). Rate-limit diplomacy changes (one per team per 60 s) so the map isn't chaotic.
- Events for every diplomacy change and tribute, shown to the teams involved, and to the spectator.
- **Done when:** a scripted match shows two bots allying, trading tribute, then one betraying the other, with correct fog changes for each.

### WS10: Ops and networking
- **Dev (now): Tailscale.** The desktop and Mason's laptop are on Mason's tailnet. `tailscale serve --bg 8000` exposes the web app at `https://<desktop>.<tailnet>.ts.net`. Agents post those links in their PRs and in Linear.
- **Prod (workshop): Cloudflare Tunnel.** A named tunnel with `cloudflared`, mapped to a hostname on Mason's Cloudflare domain. Fallback: a quick tunnel (`cloudflared tunnel --url http://localhost:8000`) that prints a `trycloudflare.com` link.
- systemd user units for everything in section 3, with logs to journald, `ops/up.sh`, `ops/down.sh` and `ops/status.sh`.
- Backups of `arena.db` every 5 minutes during a match.
- **Network checklist for the room:** git over HTTPS only, phone hotspot fallback, everything outbound.
- **Done when:** a cold boot of the desktop brings the whole stack up with one command, and the public link works from a phone on cellular data.

### WS11: Projector and director camera
- Investigate a 0 A.D. GUI mod that moves the main camera: follow the largest battle, or cycle teams every 30 s. Controlled from the admin page (follow team X, auto, free).
- Hide in-game UI clutter for the projector. Show team colors and names clearly.
- **Done when:** a 10-minute match on the projector is watchable without anyone touching the desktop.

### WS12: Playtest, balance and rehearsal
- Choose maps that work for 6 to 8 factions with short travel times. Starting armies, resource multipliers or the "fast actions" modifiers, ceasefire length (suggest 2 minutes), and game speed so a 36-minute war has decisive moments.
- Scoring: last capital standing; otherwise highest `percentMapControlled` at the end; tiebreak by merged PRs. Implemented in the runner and shown on the spectator page.
- Run a full rehearsal with 8 starter bots plus 3 "agent-driven" teams (a Claude Code session per team following the README) to measure the real loop time from state to reload.
- **Done when:** two full rehearsals end with a clear winner and no manual intervention.

---

## 7. Milestones (Alaska time)

| When | Milestone |
|---|---|
| Sun Dec 13 night | WS0 contracts merged. Linear project and issues created. |
| Mon Dec 14 | WS1 R28 verified and benchmarked. WS2 runs 2 bots against the real game. WS3 sandbox works. WS5 shows a team page over Tailscale. |
| Tue Dec 15 | 8-faction match end to end: fog, DB, GitHub reload. WS9 diplomacy verified. WS8 check live. |
| Wed Dec 16 | Rehearsal 1 with agent-driven teams. Fix list. Cloudflare Tunnel live. |
| Thu Dec 17 | Rehearsal 2 on the desktop, in the projector configuration. Code freeze 8 PM. Decide Option A or B. |
| Fri Dec 18 | 3:00 PM setup in LIB 307. 4:50 PM final check. 5:00 PM war. |

---

## 8. Acceptance tests for the whole system
1. 20 browser sessions (8 team keys + spectator + admin), with an 8-faction match running at the target speed for 40 game minutes, from the desktop over the tunnel.
2. Every team view passes the fog leak test the whole time.
3. A PR merged on GitHub is live in the match within 15 s and visible in that team's feed.
4. A hostile bot (infinite loop, network call, crash) is contained; the match continues.
5. Ally, tribute, then betrayal works between two bots and shows correctly to both teams and the spectator.
6. Pulling the network cable for 60 s: the match continues; sync resumes when the network returns.
7. The share-out view reconstructs the timeline from the DB.

---

## 9. Risks

| Risk | Mitigation |
|---|---|
| R28 breaks the RL interface or headless mode | WS1 tests day one; pin a version that works; run windowed |
| 8 factions too slow to step with fog | Lower the decision rate, batch fog per tick, shrink the map, lower graphics |
| More than 8 teams needed | Teams of 2 or 3; multiple matches; the 16-player fork only if proven |
| Library network blocks the tunnel | Phone hotspot for the desktop; Tailscale Funnel as a second tunnel |
| GitHub API rate limits | One authenticated token, conditional requests (ETags), poll at 10 s |
| A bot cheats through `/evaluate` or another team's units | Sandbox, allow-listed commands, ownership check, `/evaluate` runner-only |
| Room confusion | Printed QR cards per team with the team link and repo; starter bots that already play |

---

## 10. References
- 0 A.D. home and downloads: https://play0ad.com
- Release 28 "Boiorix" announcement: https://play0ad.com/new-release-0-a-d-release-28-boiorix/
- Source (Gitea): https://gitea.wildfiregames.com/0ad/0ad (GitHub mirror: https://github.com/0ad/0ad)
- Python control client: `source/tools/rlclient/python` in the repo
- Getting started with the RL interface: https://trac.wildfiregames.com/wiki/GettingStartedReinforcementLearning
- Original RL interface review: https://code.wildfiregames.com/D2199
- Example RL project with scenario maps: https://github.com/brollb/simple-0ad-example
- Player limit discussion: https://wildfiregames.com/forum/topic/107437-more-than-8-players-in-one-match/
- 16-player patch attempt: https://code.wildfiregames.com/D1662 and ticket https://trac.wildfiregames.com/ticket/4004
- Tailscale serve: https://tailscale.com/kb/1312/serve
- Cloudflare Tunnel: https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/
- Bubblewrap: https://github.com/containers/bubblewrap
- GitHub REST API: https://docs.github.com/en/rest ; rulesets: https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets
- Linear API: https://linear.app/developers
- Prototype in this bundle: `prototype/server.py` and `prototype/web/index.html` (runner, fog, team keys, spectator, `/api/state`), with screenshots
