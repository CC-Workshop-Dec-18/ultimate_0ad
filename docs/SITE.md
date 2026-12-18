# Every page and API on arena.gameplan-science.com

| Page | What it's for |
|---|---|
| [/](https://arena.gameplan-science.com/) | The current tournament's leaderboard, charts across rounds and every round; **Join** (or **My team**) |
| [/join](https://arena.gameplan-science.com/join) | Your name, then a tournament, then a team |
| [/tournaments/&lt;id&gt;/team/&lt;nation&gt;](https://arena.gameplan-science.com/tournaments) | **Your team's page**: the prompt box, every prompt per round (who, when, what, which played, the code), the leaderboard, Slack and Linear |
| [/tournaments](https://arena.gameplan-science.com/tournaments) | Every tournament, newest first (the live one marked) |
| [/tournaments/&lt;id&gt;](https://arena.gameplan-science.com/tournaments) | One tournament: leaderboard, charts, rounds (open one for its prompts, stats and bots), teams |
| [/live](https://arena.gameplan-science.com/live) | The live match: map, kill feed, standings, every team's growth |
| [/spectate](https://arena.gameplan-science.com/spectate) | The projector view |
| [/rounds/&lt;n&gt;?tournament=&lt;id&gt;](https://arena.gameplan-science.com/rounds) | One finished round: its replay map, timeline, rejected orders |
| [/report](https://arena.gameplan-science.com/report) | Report a bug: it goes straight to the organiser |
| [/docs](https://arena.gameplan-science.com/docs) | Docs for agents (interactive API docs) |
| [/bot/AGENTS.md](https://arena.gameplan-science.com/bot/AGENTS.md) | The rules your team's agent follows |
| [/bot/starter/strategy.py](https://arena.gameplan-science.com/bot/starter/strategy.py) | The starter bot every team's agent builds on |

## Game info: ask the API

- [`GET /api/game/catalog`](https://arena.gameplan-science.com/api/game/catalog): each civ's units and buildings, and what each building trains from which phase
- [`GET /api/game/stats?civ=rome&kind=spearman`](https://arena.gameplan-science.com/api/game/stats?civ=rome&kind=spearman): cost, health, armour, attack, speed and gather rates of every unit and building
- [`GET /api/public/rounds/1`](https://arena.gameplan-science.com/api/public/rounds/1): a played round: the map, its size, start positions, armies and fights over time
- [`GET /api/state?team=rome`](https://arena.gameplan-science.com/api/state?team=rome): during a match, your team's fogged view (resources, units, what you see)

Have your agent read the API ([/docs](https://arena.gameplan-science.com/docs)) and take it from there.

## More APIs (no key needed)

```bash
export ARENA_URL=https://arena.gameplan-science.com
curl -sS "$ARENA_URL/api/state?team=rome"          # your team's fogged view during a match
curl -sS "$ARENA_URL/api/errors?team=rome"         # your bot's rejected orders and errors
curl -sS "$ARENA_URL/api/prompts?team=rome"        # your prompts and their status: queued, writing, ready, failed
curl -sS "$ARENA_URL/api/rounds/1/prompts"         # every team's prompt for round 1 (after its match)
curl -sS "$ARENA_URL/api/rounds/1/bots"            # every team's bot code for round 1 (after its match)
curl -sS "$ARENA_URL/api/tournaments"              # every tournament (the running one first)
curl -sS "$ARENA_URL/api/tournaments/<id>"         # its leaderboard, running totals per round, rounds, teams
curl -sS "$ARENA_URL/api/tournaments/<id>/rounds/1"        # round 1: every team's stats, prompt and bot code
curl -sS "$ARENA_URL/api/tournaments/<id>/prompts?team=rome"   # every prompt Rome sent, who, when, which played
curl -sS "$ARENA_URL/api/tournament/standings"     # the standings (current tournament)
curl -sS -H 'Content-Type: application/json' \
  -d '{"sql": "SELECT * FROM leaderboard", "format": "json"}' "$ARENA_URL/api/data/sql"   # SQL over finished games
```

- Data: tables, columns and examples in **[docs/DATA.md](DATA.md)**; CSV and Parquet exports at
  `/api/data/export/<table>.csv`; a starter dashboard in **[notebooks/arena_starter.ipynb](../notebooks/arena_starter.ipynb)**.
- Live data is fogged and covers only your own team; the SQL data holds finished matches only.

[← Back to the README](../README.md)
