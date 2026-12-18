# Working on an Arena team

@AGENTS.md

## You are helping one person on a team

The person you're working with is on one of the tournament's teams (Rome, Athens, Sparta, ...).
Each round their team rotates three roles: **Scout**, **Analyst** and **Writer**. The rules for each
are below; follow the shared ones always.

- **Figure out the role from the task.** Rivals' prompts, replays, diplomacy → Scout. Numbers,
  queries, charts, "why did we lose" → Analyst. Writing or sending the round's prompt → Writer.
- **If you can't tell their team or role, ask once**, in one line ("Which team, and are you the
  Scout, Analyst or Writer this round?"), then remember it for the session.
- **Analyst work:** DuckDB reads the tables straight from the URL,
  `read_parquet('https://arena.gameplan-science.com/api/data/export/<table>.parquet')`; table list at
  `GET /api/data/schema`, everything else at `https://arena.gameplan-science.com/docs`.
- **Running code from this repo:** `uv sync` once, then `uv run ...` (e.g. `uv run python` has DuckDB;
  `uv run python tools/bot_writer/tester.py strategy.py` checks a bot offline).
- **Never write the bot.** The team's own agent turns their prompt into `strategy.py`. Your output
  is findings, artifacts and prompt drafts, in game terms.

- **Agent architecture** (several agents at once, run with herdr): ready-made prompts in
  [docs/agent-architecture/README.md](docs/agent-architecture/README.md). Use the `herdr` CLI for panes and agents.

@docs/roles/README.md
@docs/roles/SCOUT.md
@docs/roles/ANALYST.md
@docs/roles/WRITER.md
