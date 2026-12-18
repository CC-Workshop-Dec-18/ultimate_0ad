---
name: arena-fastapi
description: How to write and change the Arena web server (FastAPI, web/): routers, handlers, caching, SQLite, async rules and load. Use for any change under web/ (routes_*.py, app.py, store.py, history.py, round_reveal.py …) or a new API endpoint, and before any performance work.
---

# Arena web: FastAPI the way this repo does it

The site must not fail during the workshop: ~40 people and their Claude agents hit it at once, and
the 0 A.D. engine runs on the same machine. Every change keeps it **correct under a burst, light on CPU
and RAM, and never blocks the event loop.** Style rules: `docs/python-style.md` (frozen dataclasses, pure
functions, full-word names). This file is how they apply to the web.

## Shape of the code

- **App factory**: `web/app.py:create_app(settings)` builds the app, a `lifespan` starts background tasks
  (runner ingest, the round director's tick), and `include_router(...)` mounts one router per area.
  No module-level app, no global state: everything shared lives on `AppContext` (frozen dataclass,
  `web/app_context.py`) or `app.state.settings`.
- **One router per area**, built by a function that takes its context: `def rounds_router(context: AppContext) -> APIRouter:`.
  Caches and helpers the routes share are locals of that function (see `SmallCache` in `web/routes_rounds.py`).
  Router order matters when paths overlap (`app.py` notes the tournament-maker router must come before admin's).
- **Handlers are thin edges**: read inputs (path, query, `Depends(request_key)` / `Depends(request_viewer)`),
  call a **pure function** that does the work on plain data (frozen dataclasses, dicts), write the response.
  Logic you want to test goes in the pure function, tested without FastAPI.
- **Settings** come from `web/config.py` (`Settings`, env-driven, `ARENA_*`). New knobs go there with a
  default and a line in `ops/env.example`; never read `os.environ` in a handler.
- **Auth**: `request_key` (header `X-Team-Key`, `Authorization: Bearer`, or `?key=`) and `require_admin(key)`.
  Every page is public except admin; the admin key is the only secret. Fogged per-team live data
  (`/api/state?team=`) must stay per team (`tests/test_fog_leaks.py`).

## Async rules (the ones that take a site down)

1. **Never block the event loop.** SQLite queries, file reads (bots, replay zips), zip building, JSON over
   ~100 KB, subprocesses, runner HTTP calls: `await asyncio.to_thread(fn, ...)`. A handler that does none of
   those may be `async def` and return directly.
2. **No per-request work that could be shared.** Data that changes once per tick (the live snapshot) is
   serialised **once** and the bytes reused by every request until the next tick. Use a short TTL
   (`RUNNER_STATUS_TTL_S` pattern in `routes_rounds.py`) for runner status and similar.
3. **Bounded everything**: caches have a size (LRU, `SmallCache(size=...)`), queues have a max, request
   bodies have a max (uploads already do), loops over teams/rounds/units are bounded by the match.
4. **Timeouts on every outbound call** (runner admin, Linear, Slack): a slow dependency must not hold workers.
5. **Fail soft**: a broken optional source (runner down, no snapshot yet) answers 503 with a plain reason
   (`no snapshot yet`), never a 500 and never a page that spins forever.

## Caching (most data stops changing)

- **Immutable once revealed**: a revealed round's reveal, stats, prompts, bots, replay and a finished
  tournament never change. Cache them in memory by `(tournament_id, round)` and send
  `Cache-Control: public, max-age=31536000, immutable` + a strong `ETag`; answer `If-None-Match` with 304.
  Cloudflare sits in front (arena.gameplan-science.com): public, immutable responses get cached there too.
- **Live but public** (standings, /api/public/tournament, live feed): `Cache-Control: public, max-age=2`
  (or 5) and a server-side TTL cache of the same length, so a burst becomes one computation.
- **Never cache publicly** what depends on the viewer: `/api/state?team=…`, admin, anything with a key:
  `Cache-Control: private, no-store`.
- **Static files**: versioned by `?v=` in templates (bump it when a file changes), served with a long max-age.
- **Compression**: gzip for JSON and HTML over ~1 KB (Starlette `GZipMiddleware(minimum_size=1000)`).

## SQLite

- Readers open **read-only** connections (`file:{path}?mode=ro`, `uri=True`, `timeout=5.0`), as
  `history.py`, `round_reveal.py`, `routes_teams.py` do. The DB is in **WAL** mode so readers never block the writer.
- One query per page section, not per row: fetch rounds/teams in one `SELECT … WHERE tournament_id = ?`
  and group in Python. Index what you filter on (migrations in `web/migrations/`, numbered).
- Writes (joins, prompts, reports) are short transactions in `asyncio.to_thread`.
- Schema changes are new numbered migrations; never edit an applied one. Regenerate `docs/DATA.md`
  (`python -m web.data_docs > docs/DATA.md`) when tables change.

## Responses

- JSON field names are a public contract (agents read them): add fields, don't rename or remove.
  Document new endpoints: they show at `/docs` (`web/api_docs.py`) and in `docs/DATA.md`.
- Errors: `JSONResponse({"ok": False, "error": "<plain sentence a participant understands>"}, status_code=…)`.
- Pages are server-rendered templates in `web/templates/` + small vanilla JS in `web/static/js/`; no CDN,
  no build step.

## Running it

- One process: `python -m web` (`web/__main__.py` → `uvicorn.run(create_app(settings), …)`), started by
  `ops/bin/run-web.sh` with the env file `~/.config/arena/env` (the live one is under `~/.cache/arena-live/home`).
  The interpreter is mise's Python (`~/.local/share/mise/installs/python/3.14.5/bin/python`); `/usr/bin/python3`
  has no fastapi.
- More uvicorn workers only if all shared state is in SQLite or rebuilt per process: the runner ingest
  and the round director live in-process and must run in exactly one.
- After a Python change the web must restart; static files go live on reload (bump `?v=`).

## Before you call it done

- `python -m pytest -q -p no:cacheprovider -W ignore tests web/tests` and `bash ops/repos/run-check.sh` pass.
- For anything on a hot path, run the load test (`tools/` load script) and compare p95 and errors before/after.
- Fog: `tests/test_fog_leaks.py` passes; nothing per-team became public or cached publicly.
