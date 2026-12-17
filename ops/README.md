# Arena ops (WS10)

Systemd **user** units, Tailscale Serve for development, match-time SQLite backups, and the room network checklist.

Day-of checklist for Mason: [docs/RUNBOOK.md](../docs/RUNBOOK.md).

## Install the engine (0 A.D. R28)

```bash
./ops/install-0ad.sh --write-env
```

This extracts the official `0ad-0.28.0-x86_64.AppImage` to **`~/.local/opt/0ad-r28/squashfs-root`**
and sets `PYROGENESIS=~/.local/opt/0ad-r28/squashfs-root/usr/bin/pyrogenesis` in `~/.config/arena/env`.
It uses `~/Applications/0ad-0.28.0-x86_64.AppImage` if that file exists. Otherwise it downloads the AppImage from
`releases.wildfiregames.com` into `~/.cache/arena-ops/`. It checks the official sha256 before extracting.
If a working 0.28.0 install is already there, it does nothing; pass `--force` to re-extract.
`--force` moves the old tree aside and never deletes it.

Do not run the engine from `/tmp/0ad-squash`: `/tmp` is a tmpfs, so it is gone after a reboot.
Check the install: `~/.local/opt/0ad-r28/squashfs-root/usr/bin/pyrogenesis --version` → `Pyrogenesis 0.28.0`.

## Bring the stack up

On Mason's GPU desktop, after a graphical login (not as root):

```bash
cd /path/to/ultimate_0ad          # this repo
cp ops/env.example ~/.config/arena/env   # first time only; then edit commands/tokens
# fill ARENA_WEB_CMD / ARENA_RUNNER_CMD / ARENA_SYNC_CMD once WS0/WS2/WS5/WS7 land
./ops/up.sh
./ops/status.sh
```

That is the cold-boot command. It installs unit files under `~/.config/systemd/user/`, points `~/.config/arena/bin` at `ops/bin/`, and starts:

| Unit | Role |
|---|---|
| `arena-game@A.service` | `$PYROGENESIS -rl-interface=127.0.0.1:6000 -mod=public $ARENA_GAME_ARGS` (windowed; default args add `-mod=user` and 1920×1080) |
| `arena-runner@A.service` | Step loop, bots, fog, DB, hot reload |
| `arena-web.service` | FastAPI on `127.0.0.1:8000` |
| `arena-sync.service` | GitHub + Linear pollers (outbound only) |
| `arena-tunnel.service` | `tailscale serve --bg 8000` |
| `arena-backup.timer` | WAL-safe `arena.db` snapshot every 5 minutes while a match is running |

Second match: set `ARENA_MATCHES="A B"` in `~/.config/arena/env`. Port is `6000 + (letter - A)` so B is `:6001`.

```bash
./ops/down.sh          # stop everything, turn Tailscale Serve off
./ops/up.sh --web-only # web + sync + tunnel + backup timer, no pyrogenesis
./ops/up.sh --dry-run  # print the plan
./ops/check.sh         # syntax / unit / no-secrets checks (no desktop required)
```

Logs: `journalctl --user -u arena-web -u 'arena-game@*' -f`

Tokens stay in `~/.config/arena/env` (mode 600) or systemd credentials. Never in git.

## Dev tunnel: Tailscale Serve

Default. The desktop and Mason's laptop are on Mason's tailnet.

```bash
# done by arena-tunnel.service; equivalent by hand:
tailscale serve --bg 8000
tailscale serve status
```

HTTPS in the tailnet:

`https://<desktop>.<tailnet>.ts.net`

Agents post that URL in PRs and Linear. The web process itself must bind **loopback** (`127.0.0.1:8000`), not `0.0.0.0`.

Needs on the desktop (see below): Tailscale installed, logged into Mason's tailnet, HTTPS certificates enabled for the tailnet. Serve will prompt if HTTPS is not on yet.

`down.sh` runs `tailscale serve --https=443 off` so this handler does not stay advertised. It does **not** run `tailscale serve reset` (that would wipe unrelated Serve config).

Do **not** use Tailscale Funnel (public) unless Mason approves a public link. Funnel is a last-resort fallback if library Wi-Fi blocks Cloudflare; same approval bar as Cloudflare.

## Prod tunnel: Cloudflare (workshop only, gated)

A public Cloudflare Tunnel is **not** created in this repo and is **not** started by `up.sh`.

It is workshop-only, for the LIB 307 room, and is gated on **Mason's approval** (a public hostname spends money / creates a public link). Read `ops/cloudflare/README.md` before touching `cloudflared`.

To even attempt it, all of these must be true:

1. Mason wrote `~/.config/arena/cloudflare-approved` containing exactly `ARENA_CLOUDFLARE_APPROVED=yes`
2. `ARENA_TUNNEL_MODE=cloudflare` in `~/.config/arena/env`
3. A local `~/.config/arena/cloudflared.yml` (from the example; credentials JSON is not in git)

Until then, `run-tunnel.sh` refuses Cloudflare.

## Backups

`arena-backup.timer` fires 30s after start, then every 5 minutes. The oneshot runs `ops/bin/backup-arena-db.sh`, which:

- skips unless a `arena-game@*.service` is active **or** `matches.status='running'` in the DB (or `--force`)
- uses `sqlite3 .backup` (safe with WAL; do not `cp arena.db`)
- writes `~/.local/share/arena/backups/arena-YYYYMMDD-HHMMSS.db` (mode 600)
- keeps the newest `ARENA_BACKUP_KEEP` files (default 36 ≈ 3 hours); these rolling snapshots are for crash recovery only
- first runs `ops/archive.sh`: the **permanent** per-match archive, `~/.local/share/arena/archive/<date>/<match_id>/`
  (`arena.db` backup, replay folder, `manifest.json` with sha256s). Idempotent, never deletes. `./ops/archive.sh --list`,
  `./ops/archive.sh --verify`. Policy: keep every game forever (`db/RETENTION.md`).

## What still needs the desktop

This PR cannot finish SPEC WS10's "done when" line from a cloud agent. Remaining work is on Mason's Arch GPU machine:

1. **Engine** — done: `./ops/install-0ad.sh --write-env` (R28 in `~/.local/opt/0ad-r28`). Re-test the windowed RL interface through `arena-game@A` before the day.
2. **WS0 / WS2 / WS5 / WS7** — real `ARENA_WEB_CMD`, `ARENA_RUNNER_CMD`, `ARENA_SYNC_CMD`. Until those exist, web/runner/sync units fail with a pointer to `env.example`.
3. **Tailscale** — install, `tailscale up` on Mason's tailnet, enable HTTPS, confirm `https://<desktop>.<tailnet>.ts.net` from the laptop and a phone **on the tailnet** (Serve is not public).
4. **Graphical session** — pyrogenesis is windowed on `:0`. `up.sh` skips game/runner if `/tmp/.X11-unix/X0` is missing.
5. **User bus** — `systemctl --user` needs `XDG_RUNTIME_DIR=/run/user/$UID`. Optional: `loginctl enable-linger $USER` so the user bus exists over SSH; still run `up.sh` after the display is up (units are not enabled for boot, on purpose).
6. **Phone-on-cellular public link** — that is Cloudflare (or Funnel), **after Mason approves**. Not enabled here.
7. **Room dress rehearsal** — library Wi-Fi outbound, git HTTPS, hotspot fallback (`ops/NETWORK.md`).

## Layout

```
ops/
  up.sh down.sh status.sh check.sh backup-arena-db.sh install-0ad.sh archive.sh archive.py
  env.example lib.sh NETWORK.md
  bin/          # unit ExecStart wrappers
  systemd/      # user units copied to ~/.config/systemd/user/
  cloudflare/   # docs + example config only; no tunnel
```
