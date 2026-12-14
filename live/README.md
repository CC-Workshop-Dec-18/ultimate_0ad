# Live match control (server_three.py on the Omarchy stack)

`server_three.py` is the live runner (:8000). This folder is its control layer.

- `match_ctl.py`: pure rules (frozen dataclasses). Commands, auto-next after a win, sim-speed pacing.
- `live_admin.py`: lock plus loopback HTTP admin on `127.0.0.1:8200`. Loopback only.
- `server_three.py`: the prototype runner with its game thread rebuilt around the controller. Reset is `g.reset(cfg)`, no pyro relaunch.
- `ctl.py`: manual CLI, one command per action.

Admin HTTP (`POST` JSON, `GET /status`): `/start {round, pins}`, `/next`, `/restart`, `/end`, `/pause`, `/resume`,
`/speed {speed}` or `{step: up|down}`, `/config {auto_next_s}`. A reset that the game thread does not pick up in 5 s answers 504.

Speed: the RL interface ignores `Engine.SetSimRate`, so speed is the number of sim seconds per wall second that the step
loop is paced to (`pace_sleep`). `1x` is real time. Top speed is whatever the engine can step; `/status.measured_speed`
reports the real rate.

Tests: `python3 -m unittest tests.test_live_control -v`.

## History in arena.db

The runner writes `<repo>/data/arena.db` by default (created on first use, git-ignored). Set `ARENA_DB=/path/arena.db` to move it, or `ARENA_DB=` (empty) to turn history off. Put the arena package (PR #18, `cursor/history-core-b96b`) on `PYTHONPATH`.
`history_sink.py` migrates the db (001 + 002), then per match writes `matches` (running, then ended with `winner_team`, `round`),
`teams`, `bot_versions` (pinned sha, or `starter`), `stats` and team-scoped `snapshots` every `ARENA_HISTORY_EVERY` game-seconds (5),
and `events`. After `status='ended'` is committed it calls `arena.history_db.record_match(conn, id, round_n=round)`.
A failed write is logged and shown on the feed as an engine error; the match keeps running. `history_rows.py` has the pure field mapping.
Kills and losses use the engine StatisticsTracker when it answers, else vanished-unit counts (the killer is named only in two-team matches).
Tests: `PYTHONPATH=<arena checkout> python3 -m unittest tests.test_live_history -v` (sink tests skip without arena).
