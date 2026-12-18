# Workshop readiness audit (Dec 18, 2026)

Audit done Dec 16, 2026 on branch `docs/workshop-readiness-audit`. This was a read-only audit plus doc fixes.
Nothing was deployed, pushed, or changed on Cloudflare, Tailscale, or the running stack.
Items marked **[verify]** come from reading the source and have not been run on the real stack.

Decision already made (Mason): everything runs on **one PC** (the desktop), exposed by Cloudflare Tunnel or Tailscale Funnel.

---

## 0. Summary of gaps (do these first)

| # | Gap | Severity | Fix | Effort | Status |
|---|---|---|---|---|---|
| G1 | `live/server_three.py` serves **`GET /api/keys` with no auth**. It returns every team key plus the spectator key. | **Critical if :8000 is reachable from outside** | Delete the route, or put it behind the admin key | 5 min | **Fixed** (88cb46d): route removed. |
| G2 | `live/server_three.py` binds **`0.0.0.0:8000`** (every interface, LAN included). Web and ops docs assume loopback. | High (library Wi-Fi) | `host="127.0.0.1"` (or read `ARENA_WEB_HOST`) | 5 min | **Fixed** (88cb46d): `ARENA_RUNNER_BIND`, default 127.0.0.1. `runner.service` binds loopback only. |
| G3 | **Two key systems.** The web app (`web/config.py`, 24-char keys in `web/.local-keys.json`) and the runner (`server_three.py`, 11-char `token_urlsafe(8)` keys in `/tmp/arena-duel-keys.json`, world-readable `/tmp`) mint keys separately. A team needs the web key for `/t/`, `/api/submit` and `/api/data`, and the runner key for `/api/orders`. | High (confusing; weak runner keys) | Runner reads `ARENA_KEYS_FILE` (the web file) and maps slug→player | 1–2 h | **Fixed** for the workshop runner: `runner.service` holds no keys (web is the only key holder); `server_three` reads `ARENA_KEYS_FILE` (deprecated). |
| G4 | **Port clash and unclear ingress.** Both web (`ARENA_WEB_PORT` default 8000) and runner (`PORT` default 8000) default to :8000. `docs/e2e-walkthrough.md` runs web on :8003. The tunnel docs point at :8000. As written, the public hostname would expose the **runner** (which has `/api/keys`), not the web app. | High | Pick one public origin (recommended: web), put the runner on loopback :8100/:8000 internal only, and proxy `/api/orders` through web (G5) | 1 h | **Decided:** web is the only public origin (:8000 via tunnel); runner publish :8100 / admin :8200 on loopback. |
| G5 | The **web app has no `POST /api/orders`**. HTTP sidecars (`factions/_template/http_agent.py`, AGENTS.md) can only order through the runner port. | Medium–High if sidecars are allowed | Add `/api/orders` to web, forwarding to the runner with the team's player id, or tell teams "upload only, no sidecars" | 1–2 h, or 0 h by decision | **Web half done** (wt/security): `POST /api/orders` checks key → player → schema, forwards to the runner loopback intake (§7) when `ARENA_ORDERS_URL` is set, else 503 "use /api/submit". |
| G6 | Runner `ALLOWED_TYPES` **lacks `diplomacy` and `tribute`**, but SPEC §4.3, AGENTS.md and `_template/strategy.py` use them. The template's diplomacy order makes the whole POST fail with `disallowed type` (it returns `[]` for the whole batch). | Medium | Add both types to `ALLOWED_TYPES`, or drop them from the docs and template | 10 min, plus a test | **Fixed** (6d7a4fe): diplomacy/tribute validated by target; a bad order rejects only itself. Verified live. |
| G7 | **Uploaded bots are not run by the live runner.** `server_three.py` never imports `factions/*/strategy.py` or `league/active/*`. Today it is driven by external HTTP agents (`agent_three.py` processes). The bubblewrap sandbox lives in `runner/` (WS2/WS3), which is a separate entrypoint (`python -m runner`). `docs/e2e-walkthrough.md` open item 3 says the same. | **Blocking for "upload a bot"** | Decide which runner is the Dec 18 runner (see D1) | 2–4 h to wire pins into `server_three`, or a rehearsal of `python -m runner` on the real engine | **Fixed + verified e2e** (89deff8, d651177): upload → round pins → sandboxed bot plays on 0.28.0. |
| G8 | `match/eight.json` uses `"victory": ["conquest"]`, not `conquest_units` (the docs' objective). Its slugs `maurya` and `briton` differ from web `TEAM_DEFS` (`mauryas`, `britons`). | Medium (wrong objective/name mismatch in 8-team rounds) | Edit the match JSON | 5 min | **Fixed** (88cb46d, e18472d): conquest_units; eight.json is the single roster source (§7). Final slugs are place names: `maurya`, `britain` (Dec 16 sweep). |
| G9 | **Keys travel in URLs** (`?key=`, `/t/<key>`). The web app redacts them in its own logs (`RedactKeysFilter`), but Cloudflare logs, browser history and `Referer` still see them. `server_three.py` has no redaction. `agent_three.py` puts keys on the command line (visible in `ps`). | Medium | Accept `X-Team-Key` / `Authorization: Bearer` everywhere (submit and data already do), document the header form, and keep `/t/<key>` only for the human page | 1–2 h | **Done (web)** (wt/security): every web route takes `X-Team-Key`/Bearer, page JS sends headers, `Referrer-Policy: no-referrer`, redaction covers `uvicorn.error`. `server_three` is deprecated. |
| G10 | **No rate limit** on `/api/state`, `/api/errors`, `/ws`, or runner `/api/orders`. Only `/api/submit` (6/min/team) and `/api/data/*` (30 queries/min/key) are limited. | Medium | Cloudflare WAF rate-limiting rule per path, plus a small token bucket per key in web | 30 min (CF rule) / 1 h (code) | **Done (web)** (wt/security): per-key token buckets on state/errors/data/history/orders/ws/admin, 429 + `Retry-After`. Cloudflare rule optional. |
| G11 | A token-mode `cloudflared` runs as **root** with `--token …` on its command line, so any local user can read the tunnel token in `ps`. Its ingress is configured remotely (dashboard), so this audit could not see where it points. | Medium | Check its public hostname → origin in the CF dashboard. Optionally move the token to `TUNNEL_TOKEN` in a root-only env file. **Do not paste the token anywhere.** | 15 min (Mason, dashboard) | Mason / ops (dashboard check). |
| G12 | `ops/env.example` still says "WS0/WS2 fill these"; `ARENA_*_CMD` are empty. The systemd units cannot start web or runner without hand edits. The live stack is started by hand (`setsid …`, `/tmp/0ad-squash/…`). | Low–Medium | Fill the real commands in `~/.config/arena/env`, or write down the hand-start sequence | 30 min | Ops worker (env + runbook); runner command in §7. |
| G13 | The live runner does **not save replays** (`g.reset(cfg)` → `save_replay=False`). | Medium (blocks replay download, §3) | `g.reset(cfg, save_replay=True)` | 5 min, plus a 30 min test | **Fixed + verified**: replays saved, indexed, served as zip, play back in stock 0.28.0. |

---

## 1. Docs consistency (done in this branch)

Fixed:

- **CI references.** README, AGENTS.md, `.cursor/rules/arena-team-bot.mdc`, and `.cursor/skills/arena-team-bot/SKILL.md` pointed at "PR #6". They now point at `.github/workflows/check.yml` and give the local command.
- **How a bot gets in.** AGENTS.md said teams ship via merged PRs. README and `factions/README.md` say the main path is a keyed zip upload. AGENTS.md, the Cursor rule and skill, and `_template/README.md` now give the upload path first.
- **Known runner gaps** (G3, G6) are noted in AGENTS.md Gotchas and SPEC §4.3, so teams don't burn time on them.
- `docs/e2e-walkthrough.md` "No CI is configured" is marked as since fixed.

Checked and consistent: 150 ms budget (SPEC, AGENTS, `runner/sandbox/supervisor.py`), ≤50 orders and ≤200 ids per order (SPEC and both validators), catalog kinds (`spearman` etc. exist in `arena/catalog.json`, 15 civs), and the `conquest_units` objective (AGENTS, skill, `match/two.json`). The exception is `match/eight.json` (G8).

Still contradictory, needs a decision rather than a doc edit: G3 (keys), G5 (sidecar orders), G7 (which runner runs uploads).
Also note `arena/catalog.json` is an **R28 stub** ("Generated without /templates"). Regenerate it from the live engine's `/templates` before the workshop if possible.

Tests run locally on this branch (same as CI):

```
bash ops/repos/run-check.sh                 -> check passed
python -m pytest web/tests                  -> 260 passed
python -m pytest tests                      -> 235 passed, 1 skipped
python -m runner --fake --steps 30 --config match/two.json --no-http   -> runs, exit 0
```

(`run-check.sh` does `uv pip install --system -e .`, so running it locally installs the `arena` package into the active Python.)

---

## 2. Exposure and team security

### How it is exposed today (observed Dec 16)

- **Engine:** `pyrogenesis` 0.28.0 (AppImage extracted to `/tmp/0ad-squash/`), `-rl-interface=127.0.0.1:6000 -mod=mod -mod=public -mod=user`, windowed. Loopback only. Good.
- **Runner** `live/server_three.py`: FastAPI on **`0.0.0.0:8000`** (G2), admin on `127.0.0.1:8200` (loopback, no auth, which is fine on loopback). It was not running at audit time.
- **Web** `python -m web`: binds `127.0.0.1` by default. Its port is unclear (G4).
- **Tunnels running:** a user `cloudflared tunnel run` with `~/.cloudflared/config.yml`, which routes only `app.gameplan-science.com → :3000` (unrelated). And a root token-mode `cloudflared` whose ingress lives in the dashboard (G11). Tailscale is up (tailnet IP serves :443, which is `tailscale serve`).
- **Repo docs** (`ops/cloudflare/README.md`) still describe Cloudflare as "not approved, gated by `~/.config/arena/cloudflare-approved`". Reality has moved past that: a tunnel exists. Update the doc once the hostname is final.

### How keys work today

- **Web:** `web/config.py` `TEAM_DEFS` is a fixed roster of 8 teams (sparta, gaul, rome, carthage, persia, athens, britain, maurya → players 1–8). `load_or_mint_keys` mints `secrets.token_urlsafe(18)` keys (24 chars, about 144 bits) for each team plus spectator and admin, and stores them in `ARENA_KEYS_FILE` or `web/.local-keys.json` (mode 600). `python -m web` prints the team URLs and QR codes. Lookup is constant-time (`web/keys.py`). Keys shorter than 20 chars, `demo-*` keys, and slug-like keys are refused. Roles:
  - team → `/t/<key>`, own fogged `/api/state`, own `/api/errors`, own `/api/submissions`, `POST /api/submit`, own briefing; read access to history/data/tournament (ended-match stats for all teams, by design).
  - spectator → full state; admin → admin pages and round control.
- **Runner:** its own 11-char keys (G3). Team key → own player for `/api/state`, `/api/errors`, `/api/orders`. Spectator key → full state. Plus the unauthenticated `/api/keys` (G1).

### Workshop team keys are guessable by design (Mason's decision, Dec 16)

`ARENA_KEY_MODE=workshop` (the default) makes every team key `ccworkshop_<slug>` with the
roster slugs (`ccworkshop_rome`, `ccworkshop_gaul`, `ccworkshop_britain`, …). `ARENA_KEY_PREFIX`
changes the prefix. `ARENA_KEY_MODE=random` brings back 24-char random team keys for later events.
The **spectator and admin keys are always random** 24-char secrets and can never follow the pattern
(`web/config.py` `privileged_ok`; a pattern-like admin key in the keys file is replaced on start).

What this means on the day:

- **Anyone who knows the roster can act as any team.** They can read that team's fogged live state,
  rejects and briefing, upload a bot for it (`POST /api/submit`), and post HTTP orders for its units
  if sidecar orders are on. The keys only stop accidents, not a determined rival.
- Per-team isolation still holds *per key*: `ccworkshop_rome` only ever sees Rome's fog, and a team
  key can never open spectator/admin views, admin actions, QR cards or other teams' submissions.
- Rate limits are per key, so a rival using your key also spends your request budget.
- Uploads are visible on the admin round panel, and each team sees its own submission history.
  If a team says "we didn't upload that", that is the place to check. The fix is social (it's a
  workshop), or switch to `random` keys and reprint the cards.
- The admin URL is the only real secret. Keep it on the desktop (or block `/admin*` at Cloudflare).

### Target state (plan)

1. **One public origin = the web app only.** The tunnel routes `https://<host>` to `http://127.0.0.1:<web port>`. Runner, admin (:8200) and engine (:6000) stay on loopback. Nothing else on the desktop gets an ingress rule (`http_status:404` catch-all).
2. **One key per team** (the web key file). The runner loads the same file, or the runner stops being public and web forwards orders (G5).
3. **Team can only read its own state and post its own orders.** This already holds in web (`store.view_for(rec)`) and in runner order validation (entities must be owned). Keep `tests/test_fog_leaks.py` green.
4. **Keys out of URLs for machine clients.** Accept `X-Team-Key` or `Authorization: Bearer` on `/api/state`, `/api/errors`, `/api/orders`, `/ws` (subprotocol or first message), and update `http_agent.py` and AGENTS.md to use headers. The human team page `/t/<key>` can stay (it is the "password"), but add `Referrer-Policy: no-referrer`.
5. **Rate limits:** a Cloudflare rate-limiting rule (e.g. 20 req/s per IP on `/api/*`, 2 req/s on `/api/submit`), plus the existing app-level limits.
6. **Admin key never leaves the desktop.** Optionally block `/admin/*` and `/api/admin/*` at Cloudflare (WAF rule) and use the admin page only via `http://127.0.0.1`.
7. **Cloudflare Access is not needed.** The keys are the auth. Adding Access would break `curl` clients without service tokens.
8. **Rotate** the admin and spectator keys after the rehearsal (delete the keys file and restart web) so nothing used in testing is valid on the day. Workshop-mode team keys are fixed and do not rotate.

---

## 3. Spectating in real 0 A.D.

Goal: participants watch the real match in their own 0 A.D. 0.28.0 (R28), because streaming the window is too laggy.

### 3.1 Can the RL-driven process also be a multiplayer host?

**No, not with a stock engine.** In `source/rlinterface/RLInterface.cpp` (local source tree `/tmp/0adsrc`, trunk close to R28):

- `Reset` creates `new CGame(saveReplay)` and calls `StartGame` directly. It never creates a `CNetServer`/`CNetClient`. `CGame` starts with a `CLocalTurnManager` ("this will get replaced if we're a net server/client").
- `Step` does `static_cast<CLocalTurnManager*>(g_Game->GetTurnManager())->PostCommand(playerID, cmd)`. Commands are injected into the **local** turn manager for any player id. In an MP game the turn manager is a `CNetClientTurnManager`, so this cast would be invalid (undefined behaviour), and MP clients only send commands for their own assigned player anyway.
- `-autostart-host` is a separate autostart path. It does not combine with `-rl-interface` driving `/reset`.

So one pyrogenesis cannot be both the RL target and an MP host that observers join.

**Alternatives, in effort order:**

| Option | How | Effort | Verdict for Dec 18 | Status |
|---|---|---|---|---|
| **A. Post-match replays** (recommended) | Runner saves a replay; web serves `replays/<match>.zip`; participants unzip it into their replays folder and open it from *Replays*. Stock 0.28.0, no mod. | 2–3 h total | **Do this** |
| B. Relay host mod | A JS/GUI mod in a separate **MP host** 0 A.D. that polls the runner for each turn's commands and re-issues them. Stock MP only lets a client command its own player, so this needs either one headless client per player (8 processes, each a "relay" mod) or an engine patch that lets the host inject commands for any player into `CNetServerTurnManager`. Observers then join that host. The two sims must stay deterministic with the RL sim, or the relay host *becomes* the sim and the runner reads state from it. | 2–5 days, engine/mod work, high risk | Not for Dec 18 |
| C. Patched engine: RL interface on top of `CNetServer` | Change `RLInterface.cpp` to start the game through `CNetServer` + a host `CNetClient`, and post RL commands through a server-side injector. Participants still run a stock 0.28.0 client (the network protocol is unchanged), but Mason runs a custom build. | 2–4 days plus testing | Not for Dec 18 |
| D. Live "tail" of the replay | A visual replay (`-replay-visual`) reads `commands.txt` once at load (`CGame::LoadVisualReplayData`), so it cannot follow a growing file. | Engine change | No |

### 3.2 Network path (only matters for B/C)

- 0 A.D. MP is **UDP 20595** (ENet).
- **Cloudflare Tunnel** public hostnames carry HTTP(S) and WebSockets. Arbitrary TCP needs `cloudflared access` on each client, and UDP needs WARP plus Zero Trust private networking. That is not practical for 20 walk-in laptops. **Tailscale Funnel** is TCP only (ports 443/8443/10000), so **no UDP**. Neither carries 0 A.D. MP.
- **Tailnet share/invite:** works (UDP inside WireGuard), but each laptop needs Tailscale installed and an account, and Mason must invite about 20 people. That is around 10 min per person on the day. Library Wi-Fi may block Tailscale UDP, though DERP relays over 443 still work (slower).
- **Official lobby** (XMPP + STUN hole-punching, password-protected game): needs a lobby account per participant (registration in-game) and outbound UDP from the library network. It is fragile on guest Wi-Fi with client isolation and symmetric NAT.
- **UDP port-forward:** impossible from a library network.
- **If B/C were built:** use the tailnet, with the host and observers all on Tailscale, and the official lobby as backup. On library Wi-Fi with ~20 laptops, expect several failures.

### 3.3 Lockstep, bandwidth, slow observers, speed

- **Lockstep: confirmed.** Clients receive only the turn command batches (`CNetServerTurnManager`) and run the simulation locally. Bandwidth is a few KB/s, but every observer machine must be able to simulate the full 8-player game.
- **Slow observers do not stall the host by default.** In `CNetServerTurnManager::CheckClientsReady`, observers are skipped when `network.observermaxlag` is −1, which is the default in `default.cfg` ("-1 means never wait for observers"). `network.lateobservers = everyone` lets observers join mid-game, and they replay the backlog to catch up.
- **Speed:** MP game speeds go up to 20× (`game_speeds.json`: 0.1…20). The arena's speed-up is different: the runner paces `/step` calls itself, and `Engine.SetSimRate` is ignored by the RL interface (`live/README.md`). Under B/C the MP host's sim rate would set the pace instead.
- **Replays:** the replay viewer has its own speed control (up to 20×), so a 20-minute match can be skimmed in a few minutes.

### 3.4 Replays from the RL-driven game (recommended path)

- **Supported by the engine.** `/reset?saveReplay=1` → `new CGame(true)` → `CReplayLogger`. Every turn's commands go through `CTurnManager::Update` → `m_Replay.Turn(...)`, including RL-posted ones. The logger writes `commands.txt`, and on game end `metadata.json` (engine version and enabled mods, `ps/Replay.cpp`). It writes to `~/.local/share/0ad/replays/0.28.0/<timestamp>/`.
- **Not switched on today** (G13). `server_three.py` calls `g.reset(cfg)`, and zero_ad's default is `save_replay=False`. `runner/game.py` supports `save_replay` and `match/eight.json` sets `"save_replay": true`, but that is the other runner (G7).
- **Stock-client compatibility [verify]:** the replay menu checks engine version and play-compatible mods (`isReplayCompatible`, `Mod::AreModsPlayCompatible`). The live engine runs the stock 0.28.0 AppImage with `mod` + `public` + `user`. `user` is the per-user mod folder and should not count for compatibility, so a stock 0.28.0 client should open it. Test once: copy one replay folder to a second machine or a clean profile and open it.
- **Determinism [verify]:** `metadata.json` is written when `CGame` is destroyed (`EndGame`). Make sure the runner ends the game (next `/reset`) before zipping, or `metadata.json` will be missing. `arena/replay.py` (`inspect_engine_replay`, `db/README.md` `arena replay ingest`) already knows the folder layout and can hash or ingest it.
- **Publish plan:** after each match, zip `replays/0.28.0/<stamp>/` to `data/replays/<match_id>.zip`. Serve it at `GET /api/replays/<match_id>.zip` (any valid key; ended matches only), and link it from the history page. Files are small (`commands.txt` for a 20-min game is typically well under 1 MB).

**Recommendation:** ship replays (option A) for Dec 18. Live spectating stays on the web UI and projector. **Effort:** about 2–3 h (5 min to switch on, 1 h for zip+endpoint+link, 1 h for a cross-machine test). Live real-0 A.D. observers (B/C) are a post-workshop project at 2–5 days.

### 3.5 Existing docs on running the game (and staleness)

| Doc | Status |
|---|---|---|
| `ops/README.md` | **Partly stale.** Says WS0/WS2 haven't landed and units need `ARENA_*_CMD`. Engine command lacks `-mod=mod -mod=user` and windowed flags used live. "WS1 owns `ops/install-0ad.sh`" doesn't exist. |
| `ops/NETWORK.md` | Mostly valid as a room checklist. Assumes Tailscale Serve is the player path and that Cloudflare is not yet approved, which is stale per Mason's decision. |
| `ops/cloudflare/README.md` | **Stale gate.** Describes an approval file and `config.example.yml → :8000`. A tunnel already runs (token mode). Port :8000 is ambiguous (G4). |
| `docs/e2e-walkthrough.md` | Accurate for the fake-engine rehearsal; open items 2–3 (real engine, pinned bots) are still open (G7). The CI note is fixed in this branch. |
| `live/README.md` | Current for `server_three.py`, its admin on :8200, and speed pacing. Doesn't mention replays or the `/api/keys` route. |
| `ops/camera/README.md` | Current. Describes the live flags (`/tmp/0ad-squash` AppImage, `user` mod camera script). Note that it relies on `/tmp`, which is lost on reboot. |
| `web/README.md` | Says the runner publishes on :8100 and web listens on :8000. The live stack uses runner :8000 (`ARENA_RUNNER_WS=ws://127.0.0.1:8000/ws?key=…`). Stale ports. |

---

## 4. Running 0 A.D. locally (participants)

Engine: **0 A.D. Release 28, version 0.28.0** (live: `0ad-0.28.0-x86_64.AppImage`). No custom mod is needed for watching. The camera script in `user` is projector-only.

Options:

1. **Watch replays** (recommended; needs G13 + endpoint). Install stock 0.28.0, download `<match>.zip`, unzip into the replays folder, then *Main menu → Replays*.
2. **Run a local match with the arena harness.** `python -m runner --config match/two.json` drives a local `pyrogenesis -rl-interface=127.0.0.1:6000`, and your bot runs in-process. bubblewrap does not exist on Mac/Windows, so this is a *debug loop*, not the sandbox. `--fake` works with no 0 A.D. at all (verified above). **[verify]** on Mac/Windows: that the release binaries accept `-rl-interface` (it is compiled into Linux releases; check `pyrogenesis -help`).
3. Live observer of the hosted match: not possible on Dec 18 (§3.1).

Install:

| OS | Steps |
|---|---|---|
| macOS (Apple Silicon or Intel) | Download the 0.28.0 `.dmg` from <https://play0ad.com/download/mac/> (or `brew install --cask 0-ad`, **[verify]** that the cask is at 0.28.0). Drag to Applications. First launch: right-click → Open (Gatekeeper). Replays folder: `~/Library/Application Support/0ad/replays/0.28.0/`. Binary for `-rl-interface`: `"/Applications/0 A.D..app/Contents/MacOS/pyrogenesis"`. |
| Windows 10/11 | Download the 0.28.0 installer from <https://play0ad.com/download/win/>. Replays folder: `%USERPROFILE%\Documents\My Games\0ad\replays\0.28.0\` **[verify]**. |
| Linux | AppImage from <https://play0ad.com/download/linux/> (same as the desktop), or Flatpak `com.play0ad.zeroad`. Replays: `~/.local/share/0ad/replays/0.28.0/`. |

All downloads are also at <https://releases.wildfiregames.com/>. Check that the version shown in the main menu is **0.28.0**, because a replay from another version shows as incompatible.

Draft scripts (**untested**): `scripts/setup-mac.sh`, `scripts/setup-windows.ps1`. They check for or install 0 A.D. 0.28.0, create the replays folder, and optionally fetch and unpack one match replay given `ARENA_URL`, `TEAM_KEY`, and a match id. The replay endpoint does not exist yet (§3.4), so that step is a placeholder.

---

## 5. Data and API for team dashboards

All on the web app, authenticated by a valid key. **Ended-match** data is visible to every team (comparison by design). **Live** state is fogged to your own team.

| Endpoint | Auth | What |
|---|---|---|---|
| `GET /api/state?key=` | team/spec/admin | Live fogged state: `me`, units, buildings, visible enemies, `map.scenery` (your explored resource nodes), feed, errors |
| `GET /api/errors?key=` · `/api/rejects?key=` | same | Your rejected orders / bot errors |
| `GET /api/logs?key=` | same | Events, feed, kills, standings for the current match |
| `WS /ws?key=` | same | Push stream of the same fogged view |
| `GET /api/health` | none | Match id, status, sim time, map. **Public; it leaks only match status.** |
| `GET /api/whoami?key=` | any | role, slug |
| `GET /api/history/tournament` · `/matches` · `/match/{id}` · `/team/{slug}` | any | Ended matches, per-team results (`arena.db`) |
| `GET /api/history/briefing?key=&round=` | team (own) | Round briefing JSON for your agent |
| `GET /api/tournament?key=` (or Bearer) | any | Leaderboard, head-to-head, versions, rounds |
| `POST /api/data/sql` `{"sql": "...", "format": "json"\|"csv"}` · `GET /api/data/query?q=` | key or `Authorization: Bearer` | **Read-only SQLite SQL** over `data/arena_public.db`. SELECT only, no ATTACH/PRAGMA, 3 s timeout, 50k rows, 30 queries/min/key, one at a time |
| `GET /api/data/schema` · `/api/data/revision` | same | Table list and columns; revision number bumps when new data lands (poll this) |
| `GET /api/data/export/<table>.csv` · `.parquet` | same | Whole-table download, for DuckDB/pandas/Excel |
| `/data/<key>` | page | Browser SQL page |
| `GET /api/submissions` (`X-Team-Key`) | team (own) | Your upload history |

Public tables: `meta`, `tournaments_public`, `matches_public`, `team_results` (kills, losses, resources gathered, pop/army peaks, CCs destroyed/lost), `team_series` (time series per match), `version_summary`, `head_to_head`, `leaderboard`, `leaderboard_history`, `tournament_rounds_public`.

The SQL endpoint is **SQLite**, not DuckDB. DuckDB is used client-side: `notebooks/arena_starter.ipynb` reads the Parquet exports, and `arena/export.py` / `db/README.md` cover organiser-side exports. A team dashboard is: poll `/api/data/revision`, then pull `/api/data/export/team_series.parquet` into DuckDB, plus `/ws` for live.

---

## 6. Open decisions for Mason

- **D1 Runner for Dec 18:** `live/server_three.py` (proven on the real engine, but doesn't run uploaded bots) or `python -m runner` (sandboxed bots, not rehearsed on the real engine)? This decides whether "upload your bot" works at all (G7).
- **D2 Public origin:** web app only behind the tunnel, with the runner on loopback and orders proxied (recommended)? Or expose the runner too?
- **D3 HTTP sidecars allowed?** If not, drop `/api/orders` and `http_agent.py` from the participant docs. If yes, build G5.
- **D4 Cloudflare Tunnel vs Tailscale Funnel** for the public URL. Both are HTTPS-only, and either works for the web UI. Cloudflare gives WAF and rate-limit rules (G10). Which hostname?
- **D5 Replays:** approve switching on `save_replay` and a `/api/replays/<match>.zip` endpoint (about 2–3 h)?
- **D6 Diplomacy/tribute:** allow them in the runner (G6), or remove them from the docs and template?
- **D7 Key distribution:** printed QR cards from `python -m web` startup, one key file, rotated after rehearsal?
- **D8** Regenerate `arena/catalog.json` from the live engine's `/templates`, or keep the stub?

## 7. Runner contracts (Dec 18 runner = `python -m runner.service`)

**Start.** `python -m runner.service --config match/eight.json --game-port 6000 --publish-port 8100 --admin-port 8200 --db data/arena.db --public-db data/arena_public.db` with `PYROGENESIS=~/.local/opt/0ad-r28/squashfs-root/usr/bin/pyrogenesis` (headless, `-rl-interface`). Web: `ARENA_RUNNER_ADMIN=http://127.0.0.1:8200`, `ARENA_RUNNER_WS=ws://127.0.0.1:8100`. The service refuses to start (exit 3) if its match file disagrees with the roster. At boot it closes matches a killed runner left `running` (ended, no winner).

**Roster (one source of truth).** Slug → player id lives in `match/eight.json` (`ARENA_ROSTER` overrides). `web.config.TEAM_DEFS` is loaded from it; `tests/test_roster.py` checks every `match/*.json` against it; the web returns no team state when a runner snapshot puts another slug at the key's player id. A slug rename is one edit there (plus key file / league dirs); engine civ codes do not change.

**Order intake (loopback only).** `POST http://127.0.0.1:8200/orders`, body `{"team": "<slug>" | "player": <id>, "orders": [...], "note": "..."}` →
`200 {"ok": true, "queued": n, "dropped": m, "player": id, "note": ...}`; `409` no match running; `400` bad body; `404` unknown team. At most 50 orders per tick are queued (the rest are `dropped`). Orders are validated at the next decision tick exactly like bot orders (own units, ≤200 ids, diplomacy/tribute target in match); each invalid order is rejected alone and shows in the team's rejects/errors feed. External orders still run when the bot is benched or crashed.

**Replays.** The runner resets with `saveReplay`; on match end it writes `data/replays/index.json` (`ARENA_REPLAY_INDEX`): `{match_id: {"dir", "ended", "engine": "0.28.0"}}`. `GET http://127.0.0.1:8200/replays` returns the same. Web: `GET /api/replays` (list) and `GET /api/replays/<match>.zip` (any valid key, ended matches only, 409 while running). Verified: R2-M1 zip → `pyrogenesis -replay=…/commands.txt` exit 0, no errors, stock mods. `metadata.json` is only written by the engine at the next reset, so the newest zip may hold only `commands.txt` (the in-game Replays menu still lists it after the next match).

**Verified end to end (Dec 16, own ports, real 0.28.0 headless).** Upload (`POST /api/submit`, field `bot`) for two teams → admin opens/starts round → both pinned to the upload sha → bots gather berries and train in the bwrap sandbox → mixed batch (bad diplomacy target + tribute + train) → only the diplomacy order rejected, tribute moved food, train ran → admin end → `arena.db` ended → `/api/history/matches` → `arena_public.db` rebuilt → replay zip plays back.

**Known, open.** Team keys `ccworkshop_<slug>` are guessable by anyone who knows the slug list: fine only if the tunnel is up only during the session and keys are never used for anything else. Crash bench triggers after 4 consecutive failures (spec says 3). Displayed bot sha is a sha1 of `strategy.py`, not the upload's sha256.


## 8. Dress rehearsal (Dec 17, final code: integrate + fixes below)

Re-run any time: `python tools/rehearse.py` (engine :6020 headless via `ops/bin/run-game.sh U`, runner :8140/:8240 via `run-runner.sh`, web :8050 via `run-web.sh`, all with the `ops/env.example` commands under a private HOME in `~/.cache/arena-rehearsal`; it stops everything it started). Report in `~/.cache/arena-rehearsal/report.json`.

| Step | Result |
|---|---|
| 1 stack from env.example commands, workshop keys (8 × `ccworkshop_<slug>`) | PASS |
| 2 eight uploads (`X-Team-Key`, starter + 3 starter_* bots) → open → start, all 8 pinned to uploads | PASS |
| 4a fog: carthage + gaul `/api/state` sampled every minute all match; enemies only within line of sight | PASS (0 leaks, 23 samples) |
| 4b `/api/orders`: bad diplomacy target → 400 at web; mixed batch → 200, runner rejects only the bad gather, shown in `/api/errors` | PASS |
| 4c `/api/submit` mid-match → 423 | PASS |
| 3 real win under conquest_units | **FAIL: stalemate with the starter bots** (below) |
| 5 history row, `/api/data/sql` (`matches_public`), replay zip, `ops/archive.sh --list/--verify`, nothing deleted | PASS |
| 6 round 2: one changed upload is pinned (hash = pin) | PASS |
| 7 `ops/status.sh` against the stack (via its env) | PASS |

**Timing.** Stack up in seconds; 8-player mainland generates in ~1 s. At `speed-16x` the engine sustains **~8.7× real time** (CPU-bound, 8 players): ~525 game-seconds per wall minute. Three teams were wiped out by ~74 game-min (~8.5 wall min); after that the five survivors stalemated (~190 game-min, 22 wall min, no change). So a war does **not** finish in 20 min wall with the starter bots at any speed, and at 1× a 20-minute session is only 20 game-minutes (barely past the ceasefire and economy phase).

**Why it stalls (factions/, not runner).** No starter bot builds houses, so everyone is capped at the civic centre's 20 pop. The rush bot only attacks enemies it can see right now and otherwise parks at a fixed offset from home; nobody scouts or marches on remembered enemy buildings, so remaining civic centres are never attacked. Fix in the starters: march on the nearest fogged/last-seen enemy structure when nothing is in sight, and build houses.

**Bugs found and fixed in this rehearsal** (branch `docs/workshop-readiness-audit`):
1. `match/eight.json` (random map) crashed the real engine on every reset: RL `/reset` needs `attribs.script`, `Biome`, `PlayerPlacement` that the game-setup GUI normally fills (runner/config.py).
2. Web `/api/orders` only spoke to the deprecated `server_three` runner; every sidecar order was 503 with `runner.service` (web/orders.py `ServiceRunnerSink`).
3. Team pages and `/api/state` never showed enemies with `runner.service`: the runner now publishes its per-team engine visibility (`visibility`, shared LOS applied) and the web filters with it. A first attempt that used the spectator envelope's per-player lists would have leaked (they are omniscient); the rehearsal's fog check caught it before commit.
4. `ops/env.example` had empty `ARENA_WEB_CMD`/`ARENA_RUNNER_CMD` (the wrappers refused to start); now filled and quoted.
5. Nothing installed the vendored `user` mod that `-mod=user` needs; `install-0ad.sh` now copies it when missing (never overwrites).

## 9. Two lanes and teams of people (rehearsal, Dec 17)

`python tools/rehearse.py --main-min 6` on spare ports (engines :6020 main + :6021 practice, runner :8140/:8240, web :8050): **21/21 steps pass**.

- **Join:** 8 teams joined on `/join` and got random nations and `ccworkshop_<slug>` keys. A taken name and a 9th team (arena full, lists the teams) both answered 409.
- **Main game:** one 8-team match at 1x with all 8 uploads pinned. Measured speed was **1.0** with the practice lane running beside it. The 6-minute limit ended it and the highest score won (`ended_by='cap'`).
- **Next-round uploads:** an upload during the main game answered 200 `queued for round 2`, and round 2 pinned it.
- **Practice lane:** 8-team scrimmages with the newest uploads run at **6.8–6.9x** measured. A starter-bot scrimmage takes about 30 game-min (~4.5 wall-min), so there are **~1.6 scrimmages per 10 minutes** (fewer if they hit the 6-min limit). Pause and resume from the admin API work.
- **CPU, on one 16-core desktop:**

  | Process | CPU |
  |---|---|
  | Main engine | ~1 core |
  | Practice engine (nice 10) | ~1.1 cores |
  | Runner + 24 bot processes | ~0.6 core; the practice bots are niced (24 of 25) |
  | Whole machine | ~35% busy; load average ≤ 6.1 |

  One desktop carries both lanes with room to spare.
- **Stats by team:** each team has live and scrimmage results under its stable id. `team_records` and `team_version_records` in `/api/data/sql` show team names and members. `/api/scrimmages` returns a team's own results. Replays for both kinds are indexed, zipped and archived, and nothing was deleted.
- **Bugs the rehearsal found and fixed:**
  - Two engines starting together raced on mkdir, and one aborted. `run-game.sh` now creates the dirs first.
  - Join times (`…43Z`) were compared to upload times (`…43.711+00:00`) as text, so joined teams got the starter bot. They now compare as instants.
- **Not covered:** fog showed no enemies in sight within 6 min at 1x (no contact yet). Leak checks passed, but run 6 (16x) is still the non-vacuous fog evidence. The 25-min limit itself was not run; 6 min was used.

## 10. Tournament of rounds and pre-named teams (rehearsal, Dec 17)

Format (Mason, Dec 17): `ARENA_ROUNDS` matches of `ARENA_MATCH_MIN` (5) wall-minutes at full speed, each followed by an `ARENA_REVIEW_MIN` (5) review where everything is revealed; the practice lane is off. Teams are the nations; people join one by one (§ RUNBOOK). `python tools/rehearse.py` (3 rounds, 3-min matches, 1-min reviews, real engine, :6020/:8140/:8240/:8050): **21/21 pass**.

- **Join:** 12 people joined (5 picked Rome, 7 *anywhere*, one per remaining team); a 6th for Rome (`team_full`) and a taken name answered 409. Keys `ccworkshop_<slug>`; the team view names `#team-<slug>`.
- **Speed:** requested 16x, measured **6.2–6.3x** with 8 starter-type bots (≈9x early, ≈5x once armies grow). **≈31 game-minutes per 5 wall-minutes**, short of the 35–40 hoped for.
- **Endings:** all 3 matches hit the cap (`ended_by='cap'`, score tiebreak). The 3-minute matches (≈18.5 game-min) saw no kills yet; the earlier 50-min soak showed first wipe-outs around 74 game-min, so 5-minute matches will very likely all end at the cap with these bots.
- **Reveal:** `/api/rounds/1/bots` answered 409 before and during match 1, then 200 with all 8 sources in review 1. Pause froze the countdown, +2 min added 120 s, *next match now* started match 2. The upload made during match 1 was pinned for match 2.
- **Stats:** 24 `team_match_results` rows (8 teams × 3), all with points, trained, built, gathered/spent per resource, peak population; `/api/tournament/standings` and `tournament_standings` in `/api/data/sql` list all 8 teams with their people.
- **CPU:** engine ~1.2 cores, runner + bots ~0.5 core, machine 16% of 16 cores, load average ≤ 2.6.
