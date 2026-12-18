# Sending your prompt (participants)

Your team's bot is written by your team's **engineer**, a Claude Code session, from your team's **prompt**. Send it
from the prompt box on your team page `/team/<slug>`, or:

```bash
curl -F team=rome -F name=Ada -F prompt=@strategy.md "$ARENA_URL/api/submit"     # or -F prompt='Rush at minute 4 ...'
```

```json
{"status": "accepted", "id": "20261218T150201123456Z-rome-3f2a9c1b0d4e", "team": "rome", "name": "Ada", "round": 3, "queued_for_round": 3,
 "time": "2026-12-18T15:02:01.123+00:00", "note": "Prompt from Ada at 15:02, for round 3. ..."}
```

- No key, no Python. At most 8000 characters. The **last** prompt your team sends for a round wins.
- A prompt sent during a match or in the first 2 minutes of the review is for the next match (later: the one after).
  The engineer takes about 2–2.5 minutes to write and test the bot.
- The engineer follows your prompt faithfully, starts from your previous bot and last round's reveal, and tests the bot
  offline. If it fails the checks twice, your last good bot plays and the team page says why.
- `GET /api/prompts?team=rome`: your prompts and their status (`queued`, `writing`, `ready`, `failed`). A prompt's
  text and code are public once its match ends (`GET /api/rounds/<n>/prompts`, `/rounds/<n>`), hidden before.

Rules the engineer follows: `$ARENA_URL/bot/AGENTS.md`; the bot it starts from: `$ARENA_URL/bot/starter/strategy.py`.

# Uploading a bot file (organiser)

**Organiser only:** a direct file upload needs the admin key, plus `team=<slug>` and `name=<who>` (anyone else gets 403,
"send a prompt instead"). A single `strategy.py` or a zip with `strategy.py` at the top (an old `general.py` still works):

```bash
curl -H "Authorization: Bearer $ARENA_ADMIN_KEY" -F team=rome -F name=Ada -F bot=@strategy.py "$ARENA_URL/api/submit"
```

(Or `TEAM=rome NAME=Ada ARENA_ADMIN_KEY=... python tools/submit.py strategy.py`.) `ARENA_URL` is the server, e.g. `http://127.0.0.1:8000`.

```json
{"id": "20261214T093000123456Z-<sha256>", "hash": "<sha256>", "status": "accepted", "errors": [], "files": ["strategy.py"],
 "team": "rome", "uploaded_by": "Ada", "queued_for_round": 3,
 "note": "Submitted by Ada at 12:41. This is your team's bot for round 3 unless someone on your team submits again before it starts."}
```

- `accepted`: HTTP 200. A submit is final, with no confirm step: your team's **last** accepted upload before a match starts is the one that plays.
- `rejected`: HTTP 422 (413 if a zip is over 2 MB or a `strategy.py` over 1 MB), `errors` says why (`strategy.py:<line>: ...`); your previous bot stays active.
- `429`: too many uploads (6 per minute per team, 48 per minute per address); wait `Retry-After` seconds.
- `400`: missing or unknown team (send `team=<slug>`), or a bad name. `403`: no admin key on a file upload.

Rules: zip at most 2 MB; only `.py .md .json .toml .txt`; no `..` paths, absolute paths, hidden files or symlinks;
`strategy.py` (or an old `general.py`) must be at the top of the zip (a single wrapping folder is fine); every `.py` must parse,
must import nothing the sandbox blocks (`socket`, `subprocess`, `urllib.request`, ...), and the entry file must define a top-level `act`. A single `.py` upload is checked as a zip holding just `strategy.py`
(1 MB cap); it is stored as a deterministic one-file `upload.zip`, so the same source always gets the same hash.
An old `general.py` bot is stored as `strategy.py`, the name the runner loads (it still loads a `general.py` it finds in old uploads).

- Uploads are open at any time. During a match an accepted upload answers `queued_for_round: N+1`: it plays from the next match.

Results also show up on your team page feed and in `/api/rejects?team=<slug>`. Your live bot and recent uploads (no key):

```bash
curl -sS "$ARENA_URL/api/bot?team=rome"          # {"current": {...} | null, "history": [{id, hash, status, errors, time, uploaded_by}], "uploads_open": true}
curl -sS "$ARENA_URL/api/bot/source?team=rome"   # its strategy.py, once a revealed round played it (409 before)
```

Server layout (`ARENA_LEAGUE_DIR`, default `league/`, gitignored): every upload is kept forever in
`league/submissions/<team>/<timestamp>-<sha256>/` (`upload.zip`, plus `bot/` when accepted) with one row in
`league/submissions/manifest.jsonl`. `league/active/<team>` is a symlink, swapped atomically, to the newest accepted `bot/`.
