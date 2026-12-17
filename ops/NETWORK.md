# Room network checklist (LIB 307)

The desktop only makes **outbound** connections. Players reach the web app through Tailscale Serve (dev / tailnet) or, after Mason approves, a Cloudflare Tunnel (workshop). SPEC section 9: if the library network blocks the tunnel, use a phone hotspot; Tailscale Funnel is a second public fallback and also needs Mason's approval.

Print this for setup at 3:00 PM.

## Before leaving the house

- [ ] Desktop joins Mason's tailnet (`tailscale status` shows the laptop).
- [ ] `ops/up.sh` has been run once at home; `ops/status.sh` is green for web + tunnel.
- [ ] Git remotes on the desktop are **HTTPS**, not SSH:
  - `git remote -v` → `https://github.com/CC-Workshop-Dec-18/ultimate_0ad.git`
  - If it is `git@github.com:` or `ssh://`:
    ```bash
    git remote set-url origin https://github.com/CC-Workshop-Dec-18/ultimate_0ad.git
    git config --global url.https://github.com/.insteadOf ssh://git@github.com/
    git config --global url.https://github.com/.insteadOf git@github.com:
    ```
- [ ] `gh` / git credentials work over HTTPS (PAT or GitHub CLI). Port 22 will not be available.
- [ ] Phone hotspot is tested: desktop can `curl -I https://github.com` and `tailscale ping` the laptop through the hotspot.
- [ ] No inbound ports forwarded on the home router; none needed in the room either.

## In the room

1. Plug HDMI into the projector. Confirm the 0 A.D. window is on that display.
2. Join **library Wi-Fi** first. Confirm outbound HTTPS:
   ```bash
   curl -I https://github.com
   curl -I https://api.github.com
   tailscale status
   ```
3. If Tailscale, GitHub, or (later) Cloudflare cannot connect: **phone hotspot**, USB tethering preferred over Wi-Fi if the library AP is hostile. Re-run `tailscale status`.
4. Start the stack: `./ops/up.sh` then `./ops/status.sh`.
5. From Mason's laptop (on the tailnet): open `https://<desktop>.<tailnet>.ts.net`.
6. Sync must keep working after a 60 s unplug (SPEC section 8.6). The match does not use the internet; only GitHub/Linear pollers do. They retry.

## Outbound only (allow-list in your head)

| Destination | Why |
|---|---|
| `https://github.com` / `api.github.com` | git fetch, PR/check poller |
| Linear GraphQL | issue poller (WS7) |
| Tailscale coordination / DERP | Serve + mesh |
| Cloudflare `*.cloudflare.com:443` and tunnel UDP/TCP **7844** | workshop tunnel only, after approval |
| Slack incoming webhook (optional) | outbound POST |

No inbound webhooks. No `git://`. No SSH to GitHub. No port forwards. Web binds `127.0.0.1:8000`. Game RL ports `127.0.0.1:6000+` stay on loopback.

## If the public workshop link is dead

1. Hotspot (above).
2. Still tailnet-only? Players' laptops need Tailscale, or Mason approves Cloudflare / Funnel (see `ops/cloudflare/README.md`).
3. Do not open a `trycloudflare.com` quick tunnel or Funnel from an agent session. That is a public link; Mason decides.

## After the match

- `./ops/down.sh` (drops Serve / does not start Cloudflare).
- Confirm `~/.local/share/arena/backups/` has snapshots covering the war.
- Disconnect hotspot; no change to git remotes required.
