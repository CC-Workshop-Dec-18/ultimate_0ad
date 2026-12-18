# Every page and API on arena.gameplan-science.com

| Page | What it's for |
|---|---|
| [/join](https://arena.gameplan-science.com/join) | Pick your team |
| [/team/&lt;nation&gt;](https://arena.gameplan-science.com/team/rome) | Your team's home: teammates, Slack, Linear, prompt box, your fogged map, your bot's status |
| [/live](https://arena.gameplan-science.com/live) | The live match: map, kill feed, standings, every team's growth (on a desktop: a full view with tooltips) |
| [/spectate](https://arena.gameplan-science.com/spectate) | The projector view |
| [/rounds](https://arena.gameplan-science.com/rounds) | Each finished round: results, every prompt, every bot's code, the map of the fights, the timeline, rejected orders |
| [/standings](https://arena.gameplan-science.com/standings) | The tournament table |
| [/report](https://arena.gameplan-science.com/report) | Report a bug: it goes straight to the organiser |
| [/docs](https://arena.gameplan-science.com/docs) | Interactive API docs |
| [/bot/AGENTS.md](https://arena.gameplan-science.com/bot/AGENTS.md) | The rules your engineer follows |
| [/bot/starter/general.py](https://arena.gameplan-science.com/bot/starter/general.py) | The starter bot every engineer builds on |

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
curl -sS "$ARENA_URL/api/tournament/standings"     # the standings
curl -sS -H 'Content-Type: application/json' \
  -d '{"sql": "SELECT * FROM leaderboard", "format": "json"}' "$ARENA_URL/api/data/sql"   # SQL over finished games
```

- Data: tables, columns and examples in **[docs/DATA.md](DATA.md)**; CSV and Parquet exports at
  `/api/data/export/<table>.csv`; a starter dashboard in **[notebooks/arena_starter.ipynb](../notebooks/arena_starter.ipynb)**.
- Live data is fogged and covers only your own team; the SQL data holds finished matches only.

[← Back to the README](../README.md)
