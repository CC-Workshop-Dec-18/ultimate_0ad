# Cloudflare Tunnel — workshop only, gated on Mason

> **Status (Dec 16, 2026): approved by Mason for the Dec 18 workshop.** Tunnel **`arena-workshop`**
> (`2740b0a7-41ee-44cb-be2c-7bf046339973`) serves `https://arena.gameplan-science.com` → web on `127.0.0.1:8000`.
> Day-of steps are in [docs/RUNBOOK.md](../../docs/RUNBOOK.md). Always pass `--config ~/.config/arena/cloudflared.yml`:
> the default `~/.cloudflared/config.yml` on the desktop belongs to a different tunnel.
>
> In cloudflare mode `arena-tunnel.service` (a oneshot) starts `cloudflared` as a transient user unit,
> **`arena-cloudflared.service`** (`Restart=always`). Logs: `journalctl --user -u arena-cloudflared -f`.
> `ops/status.sh` reports the connector state.

**Do not create a Cloudflare public tunnel from this repo, an agent, or `ops/up.sh`.**

Dev and rehearsal traffic stays on Mason's tailnet via `tailscale serve --bg 8000` (`arena-tunnel.service`). A Cloudflare hostname is a **public internet URL**. SPEC and the swarm rules treat that as Mason's decision (money / public links). Until he approves it in person or in the tracker, leave `ARENA_TUNNEL_MODE=tailscale`.

## Why it exists

Workshop players and phones on cellular need `https://<hostname>` without installing Tailscale. Named tunnel on Mason's Cloudflare domain is the planned prod path. Fallback after approval only: `cloudflared tunnel --url http://localhost:8000` (prints a `trycloudflare.com` link). Both are public.

## Gate

`ops/bin/run-tunnel.sh` starts `cloudflared` only when **all** of these are true:

1. `ARENA_TUNNEL_MODE=cloudflare` in `~/.config/arena/env`
2. File `~/.config/arena/cloudflare-approved` exists and contains the line:
   ```
   ARENA_CLOUDFLARE_APPROVED=yes
   ```
   Mason writes that file. Agents must not.
3. `cloudflared` is on PATH and `~/.config/arena/cloudflared.yml` exists.

Otherwise the unit fails closed and Tailscale remains the documented path.

## After Mason approves (desktop, not git)

These commands are for the **desktop after approval**. They are not run in CI or by WS10.

1. Install `cloudflared` (Arch: `cloudflared` package or upstream binary).
2. `cloudflared tunnel login` (browser, Mason's Cloudflare account).
3. `cloudflared tunnel create arena` — writes a credentials JSON. Move it to `~/.config/arena/cloudflared-credentials.json` (mode 600). **Never commit it.**
4. Copy `ops/cloudflare/config.example.yml` to `~/.config/arena/cloudflared.yml`. Fill tunnel UUID, credentials path, and hostname on Mason's domain. Route to `http://127.0.0.1:8000`.
5. DNS: `cloudflared tunnel route dns arena <hostname>`.
6. Write the approval file. Set `ARENA_TUNNEL_MODE=cloudflare`. `./ops/up.sh`.
7. Confirm from a phone **on cellular**, not on the tailnet.

Quick tunnel fallback (still approval-gated, still not the default unit):

```bash
cloudflared tunnel --url http://localhost:8000
```

## What this directory contains

| File | In git? |
|---|---|
| `README.md` (this file) | yes |
| `config.example.yml` (placeholders only) | yes |
| credentials JSON, cert.pem, `.cloudflared/` | **no** — `ops/.gitignore` |

No `cloudflared` ExecStart lives in `ops/systemd/`. The unit always calls `run-tunnel.sh`, which defaults to Tailscale.
