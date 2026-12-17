# Uploading your bot

Participants without the repo: read `$ARENA_URL/bot/AGENTS.md` (rules plus a "Tell Claude Code:" prompt) and start
from `$ARENA_URL/bot/starter/general.py`. A single `general.py` is enough:

```bash
curl -H "X-Team-Key: $TEAM_KEY" -F bot=@general.py https://arena.gameplan-science.com/api/submit
```

(No curl? `TEAM_KEY=... python tools/submit.py general.py`, also served at `/bot/submit.py`.)

The team page `/t/<key>` has an **Upload bot** box (paste or pick a file) with the verdict and upload history.

A zip still works, from the folder that holds your bot files (`strategy.py` or `general.py` at the top):

```bash
zip -r bot.zip strategy.py strategy.md && curl -H "X-Team-Key: $TEAM_KEY" -F bot=@bot.zip https://arena.gameplan-science.com/api/submit
```

`TEAM_KEY` is your team key `ccworkshop_<slug>_<PIN>`, shown on `/join` and in your team page URL (`/t/<key>`); `ARENA_URL` is the server, e.g. `http://127.0.0.1:8000`.
Agents: run exactly that, then read the JSON.

```json
{"id": "20261214T093000123456Z-<sha256>", "hash": "<sha256>", "status": "accepted", "errors": []}
```

- `accepted`: your bot is now what the runner loads at the next round or match start. HTTP 200.
- `rejected`: HTTP 422 (413 if a zip is over 2 MB or a `general.py` over 1 MB), `errors` says why (`general.py:<line>: ...`); your previous bot stays active.
- `429`: too many uploads (6 per minute per team); wait `Retry-After` seconds.
- `403`: missing or wrong key. `429` after 10 wrong keys in a minute from your address, for 5 minutes: check the key /join showed you.

Rules: zip at most 2 MB; only `.py .md .json .toml .txt`; no `..` paths, absolute paths, hidden files or symlinks;
`general.py` or `strategy.py` must be at the top of the zip (a single wrapping folder is fine); every `.py` must parse,
must import nothing the sandbox blocks (`socket`, `subprocess`, `urllib.request`, ...), and the entry file must define a top-level `act`. A single `.py` upload is checked as a zip holding just `general.py`
(1 MB cap); it is stored as a deterministic one-file `upload.zip`, so the same source always gets the same hash.
A `strategy.py` bot is also given a `general.py` copy, because that is the name the runner loads.

- Uploads are open at any time. During a match an accepted upload answers `queued_for_round: N+1`: it plays from the next match.

Results also show up on your team page feed and in `/api/rejects`. Your live bot and recent uploads:

```bash
curl -sS -H "X-Team-Key: $TEAM_KEY" $ARENA_URL/api/bot          # {"current": {...} | null, "history": [{id, hash, status, errors, time}], "uploads_open": true}
curl -sS -H "X-Team-Key: $TEAM_KEY" $ARENA_URL/api/bot/source   # the live general.py
curl -sS -H "X-Team-Key: $TEAM_KEY" $ARENA_URL/api/submissions  # full manifest rows
```

A spectator or admin key lists every team (`?team=<slug>` to filter), for the meta agent.

Server layout (`ARENA_LEAGUE_DIR`, default `league/`, gitignored): every upload is kept forever in
`league/submissions/<team>/<timestamp>-<sha256>/` (`upload.zip`, plus `bot/` when accepted) with one row in
`league/submissions/manifest.jsonl`. `league/active/<team>` is a symlink, swapped atomically, to the newest accepted `bot/`.
