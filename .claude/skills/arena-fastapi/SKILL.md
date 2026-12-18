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

- **The shared response cache is already there**: `web/response_cache.py` (ASGI, in `app.py`) answers every
  GET matching `DEFAULT_RULES` (rounds, reveals, standings, history, `/api/tournaments*` …) from one build per
  URL + credentials + tournament state (`tournament_token`): single flight (a burst waits for one build), 2 s
  TTL (30 s once finished), gzip made once, `ETag`/304, bounded. A new public read endpoint: add a rule there,
  don't build another cache. It never matches `/api/state`, logs, errors, rejects, `/ws`, admin or join.
- **Immutable only when the URL says which tournament**: `/api/rounds/4` is reused by the next tournament,
  so it gets a short `max-age` (the cache sends `public, max-age<=5`). A URL with the tournament id
  (`/api/tournaments/<id>/rounds/<n>`) may send `public, max-age=31536000, immutable` + `ETag` itself on a
  200 (never on a 409 before the reveal); the response cache keeps a route's own `Cache-Control`.
- **Cloudflare** caches by extension only (.css, .js, .zip …), not JSON, unless a Cache Rule says so: origin
  caching is what protects us. Static files with `?v=` get a year, immutable (`StaticCacheHeaders`).
- **Live but public** (standings, /api/public/tournament, live series): the response cache's 2 s TTL; the
  browser may keep it as long (`public, max-age=2`).
- **Never cache publicly** what depends on the viewer: `/api/state?team=…`, admin, anything with a key:
  `Cache-Control: private, no-store`.
- **Static files**: versioned by `?v=` in templates (bump it when a file changes), served with a long max-age.
- **Compression**: cached answers and `/api/state` are gzipped once per build/snapshot; `GZipMiddleware(minimum_size=1000)`
  covers the rest (it skips answers that already carry `Content-Encoding`, and zips).

## The live snapshot and /ws

- `Store.full` is replaced (never edited after publish) on every runner frame; the setter bumps `Store.version`.
  `Store.view_body(viewer)` serialises + gzips each viewer kind's view **once per snapshot** (admin's never:
  it shows pause/speed). `/api/state` returns those bytes (`no-store`, ETag). Don't return `view_for(...)` dicts
  from a handler: FastAPI's `jsonable_encoder` costs ~10x `json.dumps` on these (13 ms vs 1.7 ms for 260 KB).
- `/ws`: `Store.broadcast()` only wakes each client's pump; the pump sends the newest view at most
  `ARENA_WS_MAX_HZ` (4) a second. Never `await` a send per client in a loop: one slow phone stalled ingest.
- Ingest frames are 0.6-0.9 MB at 15-25 game-min and grow: `websockets.connect(max_size=32 MiB)` (the 1 MiB
  default drops the runner) and parse big frames in `asyncio.to_thread`.

## What load testing showed (Dec 17, tools/loadtest.py, 200 clients, real frames from tools/snap_publisher.py)

- Before: HTTP p50 1.1 s / p99 7.7 s at 92 req/s, reveal burst p50 8 s with errors, 1.6 cores; with 120 /ws
  clients every request failed (one core pinned by per-client JSON + deflate).
- After: HTTP p50 1.3 ms / p99 88 ms at 178 req/s, burst p50 0.3 s, 0 errors, 0.3 core; with /ws 0.67 core
  (permessage-deflate per client is the remaining cost: keep the 4 Hz cap), RSS ~150 MB.
- One NAT address for the whole room: per-address limits were refusing a third of the requests; they are now
  sized for it (`web/security.py`). Run `--same-ip` after touching limits.
- Profile first: `python tools/loadtest.py --base http://127.0.0.1:<your port> --ws` against your own web
  fed by `tools/snap_publisher.py --port <its ARENA_RUNNER_WS port> ~/.cache/arena-upload/states/snap_*.json`.
  Never against the live site.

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
- For anything on a hot path, run `tools/loadtest.py` (with `--ws`, and `--same-ip` for limits) and compare p95,
  p99 and errors before/after.
- Fog: `tests/test_fog_leaks.py` passes; nothing per-team became public or cached publicly.
