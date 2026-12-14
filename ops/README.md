# Ops (WS10)

Systemd user units and tunnel config live here. WS0 only sketches the layout.

- **Dev:** `tailscale serve --bg 8000` on the desktop. Do not open a public tunnel until WS10 is approved.
- **Prod:** Cloudflare Tunnel (`cloudflared`), outbound only.
- **Game:** `pyrogenesis -rl-interface=127.0.0.1:6000 -mod=public` (single dash, never as root, windowed).

Runner → web pub/sub is a local WebSocket on `127.0.0.1:8100`. HTTP for browsers is `127.0.0.1:8000` until a tunnel is attached.

`/evaluate` is runner-only. It is not a systemd-exposed port.
