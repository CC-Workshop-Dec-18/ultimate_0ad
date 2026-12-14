# Uploading your bot

One line, from the folder that holds your bot files (`strategy.py` or `general.py` at the top):

```bash
zip -r bot.zip strategy.py strategy.md && curl -sS -H "X-Team-Key: $TEAM_KEY" -F bot=@bot.zip $ARENA_URL/api/submit
```

`TEAM_KEY` is the secret from your team page URL (`/t/<key>`); `ARENA_URL` is the server, e.g. `http://127.0.0.1:8000`.
Agents: run exactly that, then read the JSON.

```json
{"id": "20261214T093000123456Z-<sha256>", "hash": "<sha256>", "status": "accepted", "errors": []}
```

- `accepted`: your bot is now what the runner loads at the next round or match start. HTTP 200.
- `rejected`: HTTP 422 (413 if over 2 MB), `errors` says why; your previous bot stays active.
- `429`: too many uploads (6 per minute per team); wait `Retry-After` seconds.
- `403`: missing or wrong key.

Rules: zip at most 2 MB; only `.py .md .json .toml .txt`; no `..` paths, absolute paths, hidden files or symlinks;
`general.py` or `strategy.py` must be at the top of the zip (a single wrapping folder is fine); every `.py` must parse.
A `strategy.py` bot is also given a `general.py` copy, because that is the name the runner loads.

Results also show up on your team page feed and in `/api/rejects`. Your upload history:

```bash
curl -sS -H "X-Team-Key: $TEAM_KEY" $ARENA_URL/api/submissions
```

A spectator or admin key lists every team (`?team=<slug>` to filter), for the meta agent.

Server layout (`ARENA_LEAGUE_DIR`, default `league/`, gitignored): every upload is kept forever in
`league/submissions/<team>/<timestamp>-<sha256>/` (`upload.zip`, plus `bot/` when accepted) with one row in
`league/submissions/manifest.jsonl`. `league/active/<team>` is a symlink, swapped atomically, to the newest accepted `bot/`.
