# End-to-end walkthrough: a workshop round, start to finish

This was run against branch `cursor/integration-main-deb8`, which contains everything except PR #8 (see "Open items").
The real web app and the real runner (`live/server_three.py` with `live/match_ctl.py`, `live_admin.py`, `history_*.py`) ran together.
The only fake part is the game engine: a timed stand-in for `zero_ad` (2 teams, CC + 6 infantry + 3 women each), because pyrogenesis is not installed on the test VM.
Two teams (`sparta`, `gaul`), countdown 8 s, auto-next 6 s. Screenshots are in `docs/e2e/`.

## Setup (what you run on the Omarchy machine)

```bash
# 1. runner (replaces the old server_three.py; same port 8000, admin on 127.0.0.1:8200)
python3 live/server_three.py          # writes <repo>/data/arena.db by default

# 2. web
ARENA_LEAGUE_DIR=/path/league ARENA_KEYS_FILE=/path/keys.json \
ARENA_RUNNER_WS="ws://127.0.0.1:8000/ws?key=<spectator key>" ARENA_RUNNER_ADMIN=http://127.0.0.1:8200 \
ARENA_ROUND_COUNTDOWN=60 ARENA_AUTO_NEXT=10 python3 -m web --no-fake --port 8003
```
Runner and web both default to `<repo>/data/arena.db` (git-ignored, not /tmp), which is what makes the history pages fill in; set `ARENA_DB` identically on both if you move it. If `ARENA_RUNNER_ADMIN` is empty the admin page shows a red STUB MODE notice.

## Steps

| # | What happens | Screenshot |
|---|---|---|
| 1 | Landing page | ![](e2e/01-home.png) |
| 2 | Admin page at `/admin/<admin key>`: Round 1 is open, no team has submitted | ![](e2e/02-admin-empty-round.png) |
| 3 | Sparta uploads a bot with a syntax error: status TEST FAILED with the reason, round does not arm (upload API answered 422) | ![](e2e/03-test-failed.png) |
| 4 | Sparta fixes it: TEST PASSED. Gaul still has nothing, so the round waits | ![](e2e/04-one-team-passed.png) |
| 5 | Gaul passes. Every team passes, so "Starting in Ns" appears | ![](e2e/05-countdown.png) |
| 6 | Mason cancels the countdown. It stays held | ![](e2e/06-countdown-cancelled.png) |
| 7 | Gaul uploads a new passing bot, which re-arms the countdown (a new bot changes the fingerprint) | ![](e2e/07-rearmed.png) |
| 8 | Countdown ends: round goes LIVE, uploads locked (a further upload answered 423), bots pinned by sha | ![](e2e/08-round-live-pinned.png) |
| 9 | Spectator page switched to the new match with no reload | ![](e2e/09-spectator-live.png) |
| 10 | Team page of Sparta | ![](e2e/10-team-page.png) |
| 11 | Speed 4x: runner reports `measured 4x` (sim s per wall s) | ![](e2e/11-speed-4x.png) |
| 12 | Pause: `running (paused)`, measured speed blank | ![](e2e/12-paused.png) |
| 13 | Win: auto-next countdown shown on admin, spectator shows the end screen | ![](e2e/13-win-auto-next-countdown.png) ![](e2e/13b-spectator-ended.png) |
| 14 | 6 s later `R1-M2` starts on its own, spectator follows without reload | ![](e2e/14-next-match-started.png) ![](e2e/14b-spectator-next-match.png) |
| 15 | End match from admin | ![](e2e/15-admin-ended.png) |
| 16 | Past matches (read from `arena.db`, written live by the runner, `record_match` at each end) | ![](e2e/16-history.png) |
| 17 | Runner killed, admin presses a button: red banner with the error and the exact CLI fallback | ![](e2e/17-runner-down-error-banner.png) |
| 18 | Runner restarted; CLI fallback used (see below); admin page recovers | ![](e2e/18-after-cli-fallback.png) |
| 19 | "Open next round": Round 2 opens, uploads unlock | ![](e2e/19-next-round-open.png) |
| 20 | Mobile admin (390 px wide) | ![](e2e/20-admin-mobile.png) |

## CLI fallback (run on the runner machine, outputs from this run)

```
$ python3 live/ctl.py status        # runner down
nothing answers at http://127.0.0.1:8200: Connection refused      (exit 2)
$ python3 live/ctl.py start 1       -> round 1 starting as R1-M1
$ python3 live/ctl.py speed 2       -> speed 2x
$ python3 live/ctl.py next          -> next match R1-M2 starting
$ python3 live/ctl.py end           -> R1-M2 ended by admin
```
`start N` pins each team's `league/active/<team>` bot (starter bot if none).

## Measured results
- Speed: set 4x gave measured 4x, set 1x gave 1x, set 8x gave about 6.4x (the fake engine's step cost caps it). With the real engine, verify 8x on the Omarchy machine.
- Every admin action reached the runner; each is on the feed and in the web log.

## Found and fixed during this run
- Integration merge: conflicts between the PRs resolved; `tests/test_runner_loop.py` updated for the WS4 fog (it asserts the bot code is not evaluated rather than zero evaluates).
- Setup finding: `server_three.py` imports a `resources` module that is not in the repo (only in the prototype dir). Copy it next to the runner on the Omarchy machine.

## Open items (not done)
1. **PR #8 (WS0 skeleton) is excluded**: it duplicates structure from #1 and #2 and conflicts. Decide whether to close it or rebase it.
2. **Real engine not tested here**: verify speed pacing and that `StatisticsTracker` returns kills and resources (the history mapping prefers it over the stockpile fallback).
3. Pinned bots are recorded and shown, but the runner's bot loading still uses whatever `server_three.py` already loads; hook the pins into it on the real machine.
4. An admin-ended match with no winner can still show a "WON" label on the past-matches page, because `record_match` infers a winner from the final state. This is the history module's rule; confirm it is intended.
5. Linear bridge (submission status from Linear) is not built; the panel is fed by uploads only.
6. (Since fixed: CI now runs `.github/workflows/check.yml`.) At the time no CI was configured, so the only checks were the tests run locally: `pytest web/tests tests` and `python -m unittest tests.test_live_control tests.test_live_history`.
