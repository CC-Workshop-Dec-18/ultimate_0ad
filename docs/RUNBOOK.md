# Workshop runbook (Fri Dec 18, 2026)

One page for Mason. Public URL: **https://arena.gameplan-science.com** (Cloudflare tunnel `arena-workshop` → web app on `127.0.0.1:8000`).
Everything runs on the desktop. Teams only need a browser and Claude Code.

**History is kept forever.** Every ended match is archived permanently (`./ops/archive.sh`, see `db/RETENTION.md`).
Never run `--apply-retention`: `db/vacuum.sh` refuses it unless `ARENA_ALLOW_RETENTION=yes`, and the workshop DB must never get it.

Keys: **no team secrets** (Mason, Dec 17). People pick their team on `/join` and land on the public team page `/team/<slug>`; teams send prompts from the team page; a direct file upload (`POST /api/submit` or `tools/submit.py` with `team=<slug>`, `name=<who>`) needs the admin key. Live state, rejects and every ended match are public. **The admin link is the only secret** (admin key in `web/.local-keys.json`; more than 10 wrong admin keys in a minute from one address blocks it for 5 minutes). Old `/t/<key>` links redirect to `/team/<slug>`, and an old `X-Team-Key` header still works. **Only the admin key gets rotated.**

---

## Before the 18th

- [ ] **Merge** the worker branches (ops, platform, …) into `main`. On the desktop: `git pull` over HTTPS. Then run `uv sync --locked`, `uv run pytest -q tests web/tests` and `./ops/check.sh`; both must pass.
- [ ] **Engine** (persistent, survives reboot): `./ops/install-0ad.sh --write-env`. It should print `Pyrogenesis 0.28.0` and `PYROGENESIS=~/.local/opt/0ad-r28/squashfs-root/usr/bin/pyrogenesis`. Don't use `/tmp/0ad-squash`, because `/tmp` is wiped on reboot.
- [ ] **Env** `~/.config/arena/env` (mode 600; `up.sh` creates it from `ops/env.example`). Set:
  - `ARENA_TUNNEL_MODE=cloudflare`. If you leave it on `tailscale`, `up.sh` runs `tailscale serve --bg 8000` and replaces your current Serve mapping.
  - `ARENA_WEB_CMD`, `ARENA_RUNNER_CMD` and the web↔runner wiring are already filled in `ops/env.example` (web `127.0.0.1:8000`, runner publish `:8100`, admin and order intake `:8200`, match `match/eight.json`). If `python` is not on the systemd user PATH (mise/pyenv), replace `python` with the absolute interpreter path.
  - `./ops/install-0ad.sh` also copies the arena `user` mod (needed by `-mod=user`) into `~/.local/share/0ad/mods/user` if it is missing.
- [ ] **Dress rehearsal** on spare ports (engine :6020, runner :8140/:8240, web :8050, data in `~/.cache/arena-rehearsal`): `python tools/rehearse.py` (defaults `--rounds 3 --match-min 3 --review-min 1`). It uses these same wrappers and env commands: 12 people join the pre-named teams on `/join` (5 pick Rome, the rest *anywhere*; a 6th for Rome and a taken name are refused), every team uploads, the admin starts the tournament, each match runs at full speed to a win or the cap, an upload during match 1 is pinned for match 2, review 1 reveals every bot's source and exercises pause / +2 min / next match now, then it checks game-minutes per wall-minute, CPU, per-team stats, standings, data SQL, replays and archive. It stops everything it started.
- [ ] **Soak** (optional, ~60 min) on spare ports (engine :6320, runner :8321/:8322, web :8320, data in `~/.cache/arena-ops/soak`): `python tools/soak.py`. A full 6-round tournament at real timers: 30 people join on `/join` (pick, anywhere, a full team), poll state/team/rounds/standings/SQL, probe reveals, upload during matches and reviews; a `/ws` client plays the projector. Checks each upload played in exactly the next match, reveals 409 until their match ends, standings = sum of per-match rows, latency, 5xx, growth, `archive.sh --verify`, `status.sh` and `up.sh --dry-run`. Test engines are always headless (`ARENA_HEADLESS=1` or `-autostart-nonvisual`: no DISPLAY, `SDL_VIDEODRIVER=dummy`). Last run (Dec 17): all green; state p95 44 ms, 0 5xx in 99k requests, engine 2.4-2.8 GB (3.4 GB in one long match), disk ~0.2 GB/h archive included.
- [ ] **Tunnel config** `~/.config/arena/cloudflared.yml`. Not in git. Start from `ops/cloudflare/config.example.yml`:
  ```yaml
  tunnel: 2740b0a7-41ee-44cb-be2c-7bf046339973        # arena-workshop
  credentials-file: /home/mason/.cloudflared/2740b0a7-41ee-44cb-be2c-7bf046339973.json
  ingress:
    - hostname: arena.gameplan-science.com
      service: http://127.0.0.1:8000
    - service: http_status:404
  ```
  Then write the gate file: `echo ARENA_CLOUDFLARE_APPROVED=yes > ~/.config/arena/cloudflare-approved`.
  Always pass `--config`: the default `~/.cloudflared/config.yml` belongs to a different tunnel.
- [ ] **Admin key**: start web once so `web/.local-keys.json` exists and holds a random `"admin"` key.
- [ ] **Cards**: `python3 tools/qr_cards.py`, then open `~/.cache/arena-ops/cards.html` and print at 100% on Letter (4 per sheet). The JOIN card goes at the door; no team cards are needed (don't pass `--per-slot`). Keep the red **DO NOT SHARE** admin card in your pocket. Never commit the HTML. The admin page also shows QR codes for `/join` and `/live`.
- [ ] **Linear invite**: invite the participants or the team leads to the workshop project.
- [ ] **Email**: send participants the time, room, "bring a laptop with Claude Code signed in", and the public URL. Teams need no keys; never email the admin link.
- [ ] **Rehearsal** (Thu 17th, full loop):
  1. `./ops/up.sh`, then `./ops/status.sh`. Web should be `200` and the connector `UP`.
  2. From a phone **on cellular**, scan the JOIN card, join a team. The team page `/team/<slug>` should load.
  3. Submit the template bot (`TEAM=rome NAME=test ARENA_ADMIN_KEY=<admin key> python tools/submit.py factions/_template/strategy.py`). It should appear in the admin round panel as *test passed*.
  4. Open a round, start it, then pause, resume, restart, and swap a bot to the starter (see below). Let auto-next run once.
  5. `./ops/down.sh`, reboot, `./ops/up.sh`. The engine should come back from `~/.local/opt`.
  6. **Rotate the admin key** (it was used during the rehearsal). Generate one with `python3 -c "import secrets; print(secrets.token_urlsafe(18))"`, put it in the `"admin"` field of `web/.local-keys.json`, restart web with `systemctl --user restart arena-web`, and reprint the admin card (`python3 tools/qr_cards.py`).

## Day of

```bash
cd ~/Documents/git/ultimate_0ad
./ops/up.sh --dry-run     # optional: prints the units it will start
./ops/up.sh               # game + runner + web + tunnel + backup timer (needs the graphical session)
./ops/status.sh           # units, web 200, tunnel connector UP, /tmp + home free space, last backup, archive count
```

**Tunnel.** In cloudflare mode, `up.sh` starts it as the user unit `arena-cloudflared` (it restarts itself; logs: `journalctl --user -u arena-cloudflared -f`). To run it by hand instead (stop the unit first: `systemctl --user stop arena-tunnel`), in a spare terminal:

```bash
cloudflared tunnel --config ~/.config/arena/cloudflared.yml run arena-workshop
```

Check it: `cloudflared tunnel --config ~/.config/arena/cloudflared.yml info arena-workshop`, then `curl -sI https://arena.gameplan-science.com/api/health`.

**Projector.** Engines run **headless** by default (`ARENA_ENGINE_HEADLESS=1`: no `DISPLAY`/`WAYLAND_DISPLAY`, `SDL_VIDEODRIVER=dummy`, `-autostart-nonvisual`), so put the web page `/live` (or `/spectate`) on the projector. Only `ARENA_ENGINE_HEADLESS=0` opens a 0 A.D. window (with `ARENA_GAME_ARGS`). Rehearsal, soak and test engines are always headless.
- The 0 A.D. window (`arena-game@A`, 1920×1080, `-mod=user` camera script) goes on the projector display.
- If you'd rather show the web map, open `https://arena.gameplan-science.com/live` (public, no key; scan its QR on the admin page) and go fullscreen with F11.
- Camera follow and the engine watchdog are in `ops/camera/README.md`. `cam_writer.py` needs `ARENA_SPECTATOR_KEY=<spectator key>` in its environment; the key is no longer in the code.

**Match format** (Mason, Dec 17: a tournament of rounds; replaces main game + practice lane):
- **Tournament**: `ARENA_ROUNDS` rounds (default 3; the Create form's defaults are the workshop's: 3 rounds, 10-min matches at Max, 5-min reviews, the admin starts each round; dev and stage keep short `ARENA_*` values). Each round is a **match** then a **review**; the next match starts by itself when the review ends. The admin starts it; nothing starts on its own before that.
- **Match**: one 8-team game on the projector and `/live`, fog on for bots and team views, run at the tournament's **Game speed** (1x, 2x, 4x, 8x or Max = 16, as fast as the engine sustains: about 6x with 8 teams, 9x with 3, 11x with 2; without a plan `ARENA_MATCH_SPEED`), sent to the runner at **every** match start. Time cap: the tournament's Match min (`ARENA_MATCH_MIN`, default 10 unpaused wall-minutes). It ends at a `conquest_units` win or at the cap; at the cap the score tiebreak wins (still standing, then score/population, then kills), recorded `ended_by = 'cap'`.
- **Review**: `ARENA_REVIEW_MIN` (default 5). From the moment the match ends **everything about it is revealed** to everyone: every team's bot source (`/api/rounds/<n>/bots`, page `/rounds/<n>`), the omniscient post-match view (timeline, armies and fights map, per-team stats), the replay zip, every team's rejects. Never earlier. The round page counts down to the next match.
- **Uploads** are accepted any time and play in the **next** match: the newest accepted upload of each team when a match starts is pinned (`league/rounds/<N>/pins.json`).
- **Stats** per team, per match and per tournament: `team_match_results` (points, kills/losses of units and buildings, gathered/spent per resource, trained, built, peak population, elimination time, score, bot sha) and the view `tournament_standings`; `GET /api/tournament/standings`; `/standings`, `/live`, admin and team pages. Kept forever.
- **Practice lane** (`ARENA_PRACTICE=1`, off by default): the old fast headless lane on a second engine. Not part of the workshop flow; the code is kept.
- **Public pages, no key:** `/join`, `/team/<slug>` (that team's fogged view, rejects, bot status and upload history), `/live` (the full live map), `/rounds/<n>`, `/standings` (standings, stage, countdown, revealed rounds) and `/spectate`, the projector ("Arena: live": stage, a big countdown, the points table, the game clock during a match, and the last revealed round's map and timeline beside it once the match ends). Both are linked from the home page (`GET /api/public/tournament`, `/api/public/live`, `/api/public/rounds/<n>`; no people's names, no bot sources, nothing of a match still playing beyond its clock).
- **Kills and losses** in the standings and round views come from the recorded snapshots (`live/snapshot_deaths.py`) whenever the engine's counters say 0, which they did all match in the Dec 17 rehearsals. For matches stored before that: `python tools/backfill_deaths.py data/arena.db` (only fills kill and loss columns that are 0 or empty; safe to rerun, safe while the site runs).
- **History is never deleted:** a match id the database already has (a runner restart reusing R1-M1) gets a fresh one (R1-M1-2, ...) in `live/history_sink.py`. During a match the team page shows the fogged live view; before round 1 and between matches it shows "Waiting for round N" and the team's queued upload. In workshop mode the fake demo publisher never starts.
- **Teams are pre-named: the nations.** `ARENA_TEAM_COUNT` (default 8) plays the first N of rome athens sparta gaul carthage persia maurya britain. Each **person** joins on `/join` (one QR card at the door): their name, then a team with room (`ARENA_TEAM_SIZE_MAX`, default 5; full teams are greyed out) or *put me anywhere* (the team with the fewest people). They land on the public team page `/team/<slug>`, with its Slack channel `#team-<slug>` and Linear project `<Nation>` (Rome, Athens, ...), both as links (`ARENA_SLACK_URL`; the per-team Linear project URLs are one table in `web/config.py`, overridable with `ARENA_LINEAR_PROJECT_URLS`). No keys or PINs: the team's last accepted bot before a match starts plays (no confirm step). A team nobody is on is played by the house starter bot (or sits out: the empty-slot setting). The admin page lists teams and their people: move or remove a person, and change the team count before the tournament starts.

**Tournament flow** (admin page: scan the admin card, or open `http://127.0.0.1:8000/admin/<admin key>` on the desktop):
1. Teams join and upload. The team panel shows *no upload → building → test passed/failed*.
2. **Start tournament**: match 1 starts with each team's newest passing bot (a team without one gets the starter bot).
3. During a match: **Pause** pauses the game. **End match** (the match buttons below) ends it early; it goes to review like any other.
4. During a review: **Pause** freezes the countdown, **+2 min** extends it, **Next match now** skips the rest of it.
5. **End tournament** stops after the current match (a running match is ended and, like every ended match, revealed). After the last round the stage is *finished*.

The director's state is in `league/tournament.json`; a web restart resumes the review countdown. Admin API (admin key, hidden from `/docs`): `POST /api/admin/tournament/start` · `/pause` · `/resume` · `/extend` · `/next` · `/end`; `GET /api/admin/round` has `tournament: {id, stage, round, rounds_total, review_left_s, is_paused, revealed_through, next_match_round, match_id}`.
Runner loopback: `POST :8200/tournament {"id"}` (the web sends it; every match is recorded with that `tournament_id`); `GET :8200/status` has `tournament`, `match_id` and `match_limit_min`.

**Teams admin API** (admin key as `Authorization: Bearer`; hidden from the public `/docs`, like every `/api/admin/` route). Public endpoints (`/api/join`, `/api/team?team=<slug>`) are in `/docs`; tables in `docs/DATA.md`.

| Call | Body | Answer |
|---|---|---|
| `GET /api/admin/teams` | — | `{teams:[{slug,nation,people:[{id,name,...}],size,size_max,is_full,slack_channel,linear_project}], team_count, can_change_team_count, size_max, empty_teams, empty_slot_mode, records, versions}` (no keys) |
| `POST /api/admin/people/{id}/move` | `{"team"}` | `{ok, person, text}` (the admin may go past the size limit) |
| `POST /api/admin/people/{id}/remove` | — | `{ok, person, text}`; the row is kept (`removed_at`) |
| `POST /api/admin/team-count` | `{"count"}` | `{ok, team_count, teams}`; 409 once the tournament started, or while people are on a team it would drop |
| `POST /api/admin/team-size` | `{"size"}` | `{ok, size_max, text}`; any time (raise it when every open team is full); 409 below a team's headcount |
| `POST /api/admin/empty-slot-mode` | `{"mode": "starter" \| "sit_out"}` | stored in `<dir of ARENA_DB>/workshop_settings.json` (with `team_count`) |
| `POST /api/admin/scrimmage/pause` · `/resume` | — | practice lane only (`ARENA_PRACTICE=1`) |

Runner loopback (`127.0.0.1:8200`, no keys): `GET /scrimmage` → `{enabled, paused, match, played, last, pinned}`; `POST /scrimmage/pins {"pins": {slot: {sha, path, source}}}` (the web pushes each slot's newest upload when it changes); `GET /status` includes `scrimmage` and `round_limit_min`.

**Pause, restart, swap.** Use the admin page buttons first; every action shows on the feed. Loopback fallbacks:

| Action | Admin API (web, admin key) | Runner admin `127.0.0.1:8200` (`python -m runner`) |
|---|---|---|
| Pause / resume | `POST /api/admin/action/pause` · `/resume` (admin key as `Authorization: Bearer`) | `curl -XPOST :8200/matches/<id>/pause` · `/resume` |
| Restart match | `POST /api/admin/action/restart` | `curl -XPOST :8200/matches/<id>/restart` |
| End match | `POST /api/admin/action/end` | `curl -XPOST :8200/matches/<id>/end` |
| Bad bot → starter | — | `curl -XPOST :8200/matches/<id>/swap-starter -d '{"team":"gaul"}'` |
| Bench a bot | — | `curl -XPOST :8200/matches/<id>/bench -d '{"team":"gaul","seconds":60}'` |

`<id>` comes from `curl -s 127.0.0.1:8200/matches`. If the live runner is `live/server_three.py`, use `python3 live/ctl.py pause|resume|restart|end|status` instead. A swapped team uploads a fixed bot, and it is pinned at the next **Open round** / **Start**.

## After

```bash
./ops/backup-arena-db.sh --force      # final WAL-safe snapshot + archive of any match not archived yet
./ops/archive.sh --list               # every ended match: ~/.local/share/arena/archive/<date>/<match_id>/
./ops/archive.sh --verify             # re-hash every archived file against its manifest.json (must say 0 failed)
./ops/down.sh                         # stops game, runner, web, tunnel, backup timer
```

Then copy **`~/.local/share/arena/archive/`** (the permanent record: per-match `arena.db`, replay, manifest), `data/arena.db`, `league/` (submissions and pins) and `~/.local/share/0ad/replays/0.28.0/` to the backup disk. Never delete anything under `archive/`. Rotate the admin key again if it left the room.

## If X breaks

| Symptom | Check | Fix |
|---|---|---|
| **Wi-Fi**: participants can't load the URL | Phone on cellular: does `https://arena.gameplan-science.com` load? | If it loads on cellular, the room network is the problem: tables use phone hotspots. If the desktop has no internet, tether the desktop to a phone (USB). The tunnel reconnects by itself (`ops/NETWORK.md`). |
| **Tunnel**: browser shows Cloudflare **530/1033** | `./ops/status.sh` → connector `DOWN` | `systemctl --user restart arena-tunnel`, or run it by hand with `--config` (above). If it's still down, use `cloudflared tunnel --url http://127.0.0.1:8000` (a temporary `trycloudflare.com` URL). Write it on the board; teams add `/join` or `/team/<slug>`. |
| Cloudflare **502** | Connector `UP`, but local web is not `200` in status | Web is down: `systemctl --user restart arena-web`, then `journalctl --user -u arena-web -n 50` |
| **Engine crash** (0 A.D. window gone, runner logs connection refused on :6000) | `systemctl --user status arena-game@A` | `arena-game@A` restarts itself (`Restart=on-failure`). Then restart the match from admin, or `systemctl --user restart arena-runner@A`. Engine at `~/.local/opt/0ad-r28/…`; reinstall with `./ops/install-0ad.sh --force` |
| **Bot stuck** (a team never moves, red errors on its feed) | Team page feed / `GET /api/rejects?team=<slug>` | Swap it to the starter or bench it (table above). The team fixes it and re-uploads for the next round |
| Whole match frozen | `curl -s 127.0.0.1:8200/matches` | Admin **Restart**. Last resort: `systemctl --user restart arena-runner@A` |
| **Disk full** | `./ops/status.sh` → `disk:` (`/tmp` is a 24 GB tmpfs and also holds sandboxes) | `/tmp`: delete stale `/tmp/arena-*` logs. Home: `ls ~/.local/share/arena/backups` (lower `ARENA_BACKUP_KEEP`), `~/.cache/arena-*`, old `~/.local/opt/0ad-r28.old-*`. **Never** prune `~/.local/share/arena/archive/` or run `--apply-retention`; move the archive to another disk instead |

Logs: `journalctl --user -u arena-web -u 'arena-game@*' -u 'arena-runner@*' -u arena-tunnel -u arena-cloudflared -f`
