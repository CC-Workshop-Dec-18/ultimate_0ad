# Prototype (13 Dec 2026)

The runner and live dashboard that already talked to 0 A.D. 0.26, computed fog of war, and served team pages.

Later workstreams (especially WS2, WS4, WS5) should **build on this**, not start over.

- `server.py` — lockstep runner, two stand-in bots, `/evaluate` fog query (IIFE), team keys, spectator, `GET /api/state`
- `web/index.html` — minimap, scoreboard, feed
- `spectator.png`, `fog_team1.png` — screenshots from the sandbox run

This tree is **not** started by `make dev`. The WS0 fake match and placeholder page live under `runner/` and `web/`.
