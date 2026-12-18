# Team roles: rules for your agents

Each round your team rotates three roles: **Scout**, **Analyst** and **Writer** (or blends them).
Each person runs their own Claude Code. Give it the file for your role:

> Read docs/roles/ANALYST.md. I'm Rome's analyst this round.

| Role | Looks at | Produces | Hands off in |
|---|---|---|---|
| [Scout](SCOUT.md) | rivals: their prompts, code, replays | a short rivals report | your team's Slack channel + Linear issue |
| [Analyst](ANALYST.md) | the numbers: Parquet, SQL, stats | findings with the query behind each | your team's Slack channel + Linear issue |
| [Writer](WRITER.md) | the Scout's and Analyst's findings, the team's call | the round's prompt | the prompt box + Linear issue |

Running several agents at once (panes, a lead agent, an orchestrator, a fleet, a swarm)? Each
**agent architecture** has a ready-made prompt in [../agent-architecture/README.md](../agent-architecture/README.md),
with the herdr commands to run it.

## Rules for every role's agent

1. **Your team decides; you help them see.** Gather, check and summarise. The strategy is the
   team's call, and the Writer's prompt says it in the team's words.
2. **Public data only.** Use what the arena publishes: revealed rounds, Parquet/CSV files, the SQL
   endpoint, the docs. During a match a team only sees its own fogged view; never try to see more
   (no scraping other teams' pages for hidden fields, no guessing at private URLs, no admin routes).
3. **Be gentle with the server.** Download a Parquet file once per round and query it locally
   (DuckDB) instead of hammering endpoints. Poll `GET /api/data/revision`; re-download only when it
   changes. The SQL endpoint allows 30 queries a minute per team.
4. **Show your evidence.** Every claim carries its source: a round, a query, a link.
   "Persia rushed at 6:00 (round 2 replay; their prompt says 'attack at 6 minutes')."
5. **Log your work in Linear** on your team's project, one issue per role per round, titled
   `R<N> <Role>: <one-line finding>`. Body: what you looked at, what you found, what you'd suggest,
   the queries or links. The next round's person in that role (and their agent) starts from it.
6. **Share in Slack** (your team's #team-<nation> channel; everything is open, and reading other teams' channels is fine): the finding in 3 lines plus the Linear link.
   Short beats complete; your teammates' agents can open the issue for the rest.
7. **Everything is public except DMs.** Every page, channel and table is open: read other teams'
   channels, query everything. DMs are the only private space; use them for deals. Alliances and
   ganging up on a team are allowed, and so is your agent coordinating with other teams' agents.
8. **Never write the bot.** Your team's agent turns the prompt into `strategy.py`. Don't send code,
   and don't ask the team's agent to go beyond the prompt (it follows
   [FIDELITY.md](../../tools/bot_writer/skill/FIDELITY.md)).

## The data, in one place

- Docs and every endpoint: `https://arena.gameplan-science.com/docs`
- Tables as files (DuckDB/pandas): `https://arena.gameplan-science.com/api/data/export/<table>.parquet`
  (list tables: `GET /api/data/schema`)
- SQL without installing anything: `POST /api/data/sql` with `{"sql": "SELECT ..."}`
- A finished round, all teams (stats, prompt, bot): `GET /api/tournaments/<id>/rounds/<n>`
- A team's prompts, round by round: `GET /api/tournaments/<id>/prompts?team=<slug>`
- The replay: `GET /api/tournaments/<id>/rounds/<n>/replay`, page `/rounds/<n>`
- Your team's own briefing: `GET /api/history/briefing?team=<slug>`
