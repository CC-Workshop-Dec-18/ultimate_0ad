# Working on an Arena team

**Read ME.md first:** it says who you're helping and their team. If it's missing, ask once ("What's
your name and team?") and write it: copy [ME.example.md](ME.example.md) to ME.md (gitignored) and fill
in that team's row from [docs/LINKS.md](docs/LINKS.md), where every link is.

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

- **Logging your work in Linear:** each team's Linear project (in the *CC Workshop Dec 18* workspace)
  has exactly three parent issues, one per role (`Scout: …`, `Analyst: …`, `Writer: …`). Each round,
  create a **sub-issue** under your person's role's parent, titled `R<N> <Role>: <one-line finding>`:
  with the Linear MCP, `list_issues` with `project=<Team>`, take the one titled `<Role>: …`, then
  `save_issue` with `parentId` set to it, `team="CC Workshop Dec 18"`, `project=<Team>`; without the
  MCP, ask your person to open the parent and click **Add sub-issue**. Never create top-level issues
  in the team project; never touch another team's project. Details:
  [docs/roles/README.md](docs/roles/README.md) rule 5.

- **Agent architecture** (several agents at once, run with herdr): ready-made prompts in
  [docs/agent-architecture/README.md](docs/agent-architecture/README.md). Use the `herdr` CLI for panes and agents.

@docs/roles/README.md
@docs/roles/SCOUT.md
@docs/roles/ANALYST.md
@docs/roles/WRITER.md
