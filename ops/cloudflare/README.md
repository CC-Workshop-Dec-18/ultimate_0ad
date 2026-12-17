# Cloudflare Tunnel: `arena-workshop` (workshop only, Mason's switch)

The public workshop URL is **https://arena.gameplan-science.com**. It reaches the **web app only**
(`http://127.0.0.1:8000`) through the named tunnel `arena-workshop`
(`2740b0a7-41ee-44cb-be2c-7bf046339973`). The runner, its admin port (:8200) and the
engine (:6000) stay on loopback. Every other hostname or path the tunnel sees gets `404`.

> **Status (Dec 16, 2026): approved by Mason for the Dec 18 workshop.** Tunnel **`arena-workshop`**
> (`2740b0a7-41ee-44cb-be2c-7bf046339973`) serves `https://arena.gameplan-science.com` → web on `127.0.0.1:8000`.
> Day-of steps are in [docs/RUNBOOK.md](../../docs/RUNBOOK.md). Always pass `--config ~/.config/arena/cloudflared.yml`:
> the default `~/.cloudflared/config.yml` on the desktop belongs to a different tunnel.
>
> In cloudflare mode `arena-tunnel.service` (a oneshot) starts `cloudflared` as a transient user unit,
> **`arena-cloudflared.service`** (`Restart=always`). Logs: `journalctl --user -u arena-cloudflared -f`.
> `ops/status.sh` reports the connector state.


Agents do not start the tunnel. Mason does, on the desktop.

## Always pass `--config`

`cloudflared` reads `~/.cloudflared/config.yml` when you give it no `--config`. On this
desktop that file is a **different tunnel** (`app.gameplan-science.com → :3000`). So every
command here names the arena config explicitly:

```bash
cloudflared tunnel --config ~/.config/arena/cloudflared.yml ingress validate
cloudflared tunnel --config ~/.config/arena/cloudflared.yml run
```

`ops/bin/run-tunnel.sh` does the same. It also refuses to start when:

- the approval file is missing (below),
- the config is `~/.cloudflared/config.yml` or a link to it,
- the config is readable by anyone other than you (it must be mode 600),
- the config has no `http_status:404` catch-all, or `ingress validate` fails.

`ARENA_CLOUDFLARED_CONFIG` overrides the path (default `~/.config/arena/cloudflared.yml`).

## Install the config (once)

```bash
install -D -m 600 ops/cloudflare/arena-workshop.yml.example ~/.config/arena/cloudflared.yml
sed -i "s|~/.cloudflared/|$HOME/.cloudflared/|" ~/.config/arena/cloudflared.yml   # absolute credentials path
cloudflared tunnel --config ~/.config/arena/cloudflared.yml ingress validate
cloudflared tunnel --config ~/.config/arena/cloudflared.yml ingress rule https://arena.gameplan-science.com/
```

The credentials JSON (`~/.cloudflared/2740b0a7-….json`) is the tunnel's secret. It never
goes in git and never gets pasted anywhere. The tunnel UUID and hostname in the example
are not secrets.

DNS: `arena.gameplan-science.com` must be a CNAME to `2740b0a7-41ee-44cb-be2c-7bf046339973.cfargotunnel.com`
(`cloudflared tunnel route dns 2740b0a7-41ee-44cb-be2c-7bf046339973 arena.gameplan-science.com`, which Mason runs once).

## Switch it on (workshop day)

1. Web app running on `127.0.0.1:8000` (`python -m web --no-fake`, or `arena-web.service`).
2. `~/.config/arena/cloudflare-approved` contains the line `ARENA_CLOUDFLARE_APPROVED=yes`. Mason writes this file. Agents must not.
3. `ARENA_TUNNEL_MODE=cloudflare` in `~/.config/arena/env`, then `./ops/up.sh` (or `ops/bin/run-tunnel.sh` in a terminal).
4. Check from a phone **on cellular**: `https://arena.gameplan-science.com/api/health` answers, and
   `https://arena.gameplan-science.com/api/state` with no key answers `403`.

Off: stop `arena-tunnel.service` (or Ctrl-C), set `ARENA_TUNNEL_MODE=tailscale`, remove the approval file.

## What the web app does at the edge

The web app is the only public origin, so it carries the hardening itself (see `web/security.py`):

- Keys go in `X-Team-Key` or `Authorization: Bearer`. `?key=` and `/t/<key>` still work for the human pages and the WebSocket.
- Access and WebSocket logs redact keys. Cloudflare's own logs still see URLs, so machine clients should use the header.
- Per-key token-bucket rate limits on state, errors, data, history, orders, WebSocket connects and admin. They answer `429` with `Retry-After`.
- Body caps, `Referrer-Policy: no-referrer`, CSP with `frame-ancestors 'none'`, `nosniff`, and `Cache-Control: no-store` on keyed pages and APIs (so Cloudflare never caches a team's view).

Optional extras in the Cloudflare dashboard: a rate-limiting rule (e.g. 20 req/s per IP on `/api/*`),
and a WAF rule that blocks `/admin/*` and `/api/admin/*` from outside, so the admin page is used only via `http://127.0.0.1:8000`.

## Files

| File | In git? |
|---|---|
| `README.md` (this file) | yes |
| `arena-workshop.yml.example` (the real tunnel UUID and hostname, no credentials) | yes |
| `config.example.yml` (generic placeholders) | yes |
| credentials JSON, `cert.pem`, `~/.cloudflared/` | **no** |

No `cloudflared` ExecStart lives in `ops/systemd/`. The unit always calls `run-tunnel.sh`, which defaults to Tailscale.
